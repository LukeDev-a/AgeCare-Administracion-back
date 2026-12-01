"""Migraciones aditivas 0025 a 0030. Sin --apply solo consulta. No carga datos."""
import argparse
import asyncio
from datetime import datetime, timezone
import importlib.util
import json

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from cryptography.fernet import Fernet
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database_urls import database_connect_args
from scripts.copy_to_neon import ROOT, read_target
from scripts.prepare_render import owner_url, read_local
from scripts.migrate_neon_0016 import MigrationError, endpoint, manifest, profile_hashes, read_runtime, verify_tls
from scripts.migrate_neon_0021 import audit_protected, PRIVILEGES
from scripts.run_render import check_database

REVISION_TABLES = {'0026': 'caregiver_certificates', '0027': 'care_requests', '0030': 'caregiver_reviews'}
TABLES = tuple(REVISION_TABLES.values())
PHASE = 'configuración'


ADDED_COLUMNS = {
    '0026': {'marketplace_caregivers': ['app_account_id', 'application_hash']},
    '0028': {'marketplace_caregivers': ['profession', 'registration_number', 'version']},
    '0029': {'support_ticket_replies': [
        'source', 'recorded_by_name', 'mail_delivery_status', 'mail_payload_encrypted',
        'mail_attempts', 'mail_message_id', 'mail_attempted_at',
    ]},
    '0030': {'moderation_queue': ['review_id']},
}


async def preserved_manifest(conn, tables, pending):
    excluded = {}
    for revision in pending:
        for table, columns in ADDED_COLUMNS.get(revision, {}).items():
            excluded.setdefault(table, []).extend(columns)
    result = await manifest(conn, [name for name in tables if name not in excluded])
    for name, columns in excluded.items():
        quoted = conn.dialect.identifier_preparer.quote_identifier(name)
        row = (await conn.execute(text(f'''
            SELECT count(*) AS rows,
                   md5(coalesce(string_agg(hash, '' ORDER BY hash), '')) AS fingerprint
            FROM (SELECT md5((to_jsonb(r) - CAST(:columns AS text[]))::text) AS hash
                  FROM public.{quoted} r) fingerprints
        '''), {'columns': columns})).mappings().one()
        result[name] = dict(row)
    return result


def upgrade(bind, revision):
    script = ScriptDirectory.from_config(Config(str(ROOT / 'alembic.ini'))).get_revision(revision)
    script.module.op = Operations(MigrationContext.configure(bind))
    script.module.upgrade()


async def run(apply=False):
    global PHASE
    profiles = profile_hashes()
    owner, runtime = owner_url(read_target()), read_runtime()
    if (not runtime.username or runtime.username == owner.username or not runtime.password
            or not all((url.host or '').endswith('.neon.tech') for url in (owner, runtime))
            or (endpoint(owner.host), owner.database) != (endpoint(runtime.host), runtime.database)):
        raise MigrationError('Los perfiles no corresponden al mismo destino limitado.')
    if ScriptDirectory.from_config(Config(str(ROOT / 'alembic.ini'))).get_heads() != ['0030']:
        raise MigrationError('Este procedimiento solo admite head0030.')
    engine = create_async_engine(owner, hide_parameters=True,
        connect_args={**database_connect_args(owner), 'timeout': 20, 'command_timeout': 180})
    probe = create_async_engine(runtime, hide_parameters=True,
        connect_args={**database_connect_args(runtime), 'timeout': 20, 'command_timeout': 120})
    report, backup = {}, None
    try:
        PHASE = 'consulta previa'
        async with probe.connect() as conn:
            await verify_tls(conn)
            flags = (await conn.execute(text('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls '
                'FROM pg_roles WHERE rolname=current_user'))).one()
            if any(flags):
                raise MigrationError('El perfil runtime no es limitado.')
            await audit_protected(conn, runtime.username)
        async with engine.begin() as conn:
            await conn.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
            await verify_tls(conn)
            if apply:
                await conn.execute(text("SET LOCAL lock_timeout='10s'"))
                await conn.execute(text("SET LOCAL statement_timeout='180s'"))
                await conn.execute(text('SELECT pg_advisory_xact_lock(7240062625)'))
                await conn.execute(text('LOCK TABLE public.alembic_version IN SHARE ROW EXCLUSIVE MODE'))
            revisions = (await conn.execute(text('SELECT version_num FROM public.alembic_version'))).scalars().all()
            if len(revisions) != 1 or revisions[0] not in ('0025', '0026', '0027', '0028', '0029', '0030'):
                raise MigrationError('Revisión inesperada; se detiene sin migrar.')
            current = revisions[0]
            tables = (await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"))).scalars().all()
            expected = {name for revision, name in REVISION_TABLES.items() if revision <= current}
            pending = [f'{number:04d}' for number in range(int(current) + 1, 31)]
            if set(TABLES).intersection(tables) != expected:
                raise MigrationError('Las tablas y la revisión no coinciden; revisar antes de continuar.')
            print(json.dumps({'revision': current, 'pending': pending,
                'existing_tables': len(tables), 'tls_verified': True, 'audit_protected': True}), flush=True)
            if not apply:
                print('Solo consulta; datos y permisos intactos.', flush=True)
                return
            if pending:
                PHASE = 'respaldo cifrado de metadatos y huellas'
                retained = [name for name in tables if name != 'alembic_version']
                for name in retained:
                    quoted = conn.dialect.identifier_preparer.quote_identifier(name)
                    await conn.execute(text(f'LOCK TABLE public.{quoted} IN SHARE MODE'))
                before = await preserved_manifest(conn, retained, pending)
                backup = ROOT / 'backups' / ('neon-schema-0030-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
                backup.mkdir(parents=True, exist_ok=False)
                cipher = Fernet(read_local('ADMIN_ENCRYPTION_KEY').encode())
                payload = json.dumps({'revision': current, 'manifest': before,
                    'scope': 'Metadata and fingerprints only; fingerprints cover all pre-existing columns.'}).encode()
                (backup / 'before.enc').write_bytes(cipher.encrypt(payload))
                if cipher.decrypt((backup / 'before.enc').read_bytes()) != payload:
                    raise MigrationError('No se pudo verificar el respaldo de metadatos.')
                PHASE = 'migración transaccional'
                for revision in pending:
                    await conn.run_sync(upgrade, revision)
                    await conn.execute(text('UPDATE public.alembic_version SET version_num=:revision'), {'revision': revision})
                if await preserved_manifest(conn, retained, pending) != before:
                    raise MigrationError('Cambió una tabla existente; se revierte.')
                for revision in pending:
                    name = REVISION_TABLES.get(revision)
                    if name is None:
                        continue
                    if await conn.scalar(text(f'SELECT count(*) FROM public.{name}')) != 0:
                        raise MigrationError('Las tablas nuevas no están vacías; se revierte.')
                report.update(before_revision=current, after_revision='0030', preserved_tables=len(retained),
                    preserved_rows={name: value['rows'] for name, value in before.items()},
                    backup=str(backup.relative_to(ROOT)), backup_scope='revision_and_fingerprints')
            role = conn.dialect.identifier_preparer.quote_identifier(runtime.username)
            for name in TABLES:
                await conn.execute(text(f'GRANT SELECT,INSERT,UPDATE,DELETE ON public.{name} TO {role}'))
            from app.database import Base
            from app import models
            for name in TABLES:
                columns = await conn.run_sync(lambda bind, name=name: inspect(bind).get_columns(name))
                if {col['name'] for col in columns} != set(Base.metadata.tables[name].columns.keys()):
                    raise MigrationError('Las columnas nuevas no coinciden con los modelos; se revierte.')
            await audit_protected(conn, runtime.username)
            if profile_hashes() != profiles:
                raise MigrationError('Cambió un perfil privado; se detiene.')
        PHASE = 'verificación runtime posterior al commit'
        await check_database(runtime.render_as_string(hide_password=False), check_accounts=False)
        async with probe.connect() as conn:
            await verify_tls(conn)
            for name in TABLES:
                await conn.execute(text(f'SELECT 1 FROM public.{name} LIMIT 1'))
                for privilege in PRIVILEGES:
                    if not await conn.scalar(text('SELECT has_table_privilege(current_user,CAST(:table AS text),CAST(:p AS text))'),
                            {'table': 'public.' + name, 'p': privilege}):
                        raise MigrationError('Falta un permiso runtime de las tablas nuevas.')
        report.update(after_revision='0030', runtime_verified=True, audit_protected=True,
            private_profiles_unchanged=profile_hashes() == profiles, transaction='committed', business_data_loaded=False)
        if backup:
            (backup / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report), flush=True)
    finally:
        await engine.dispose()
        await probe.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    try:
        asyncio.run(run(parser.parse_args().apply))
    except Exception as error:
        if isinstance(error, MigrationError):
            print(str(error), flush=True)
        raise SystemExit(f'Operación detenida en {PHASE} ({type(error).__name__}); detalles privados omitidos.') from None
