"""Verificación SOLO en base PostgreSQL temporal vacía agecare_caregiver_check_*."""
import asyncio, importlib.util
from pathlib import Path
from uuid import uuid4
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import ASGITransport,AsyncClient
from sqlalchemy import select,text,func
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app import models
from app.database import Base,get_db
from app.config import get_settings
from app.main import app
from app.unified_analytics import refresh_unified
from tests.test_caregiver_applications import payload

async def main():
    settings=get_settings()
    engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.host in ('localhost','127.0.0.1','db') and engine.url.database.startswith('agecare_caregiver_check_')
    settings.environment='dev';settings.app_preview_enabled=True;settings.end_users_demo_enabled=True
    settings.daily_account_growth_enabled=False;settings.allows_origins='http://localhost:8080'
    settings.encryption_key='MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA='
    factory=async_sessionmaker(engine,expire_on_commit=False)
    async def dependency():
        async with factory() as db:
            try: yield db;await db.commit()
            except Exception: await db.rollback();raise
    try:
        async with engine.begin() as conn:
            assert not await conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(lambda bind:models.CaregiverCertificate.__table__.drop(bind))
            await conn.execute(text('ALTER TABLE marketplace_caregivers DROP COLUMN app_account_id CASCADE'))
            await conn.execute(text('ALTER TABLE marketplace_caregivers DROP COLUMN application_hash'))
            old=uuid4()
            await conn.execute(text("INSERT INTO marketplace_caregivers (id,name,email,zone,specialties,languages,certifications_count,certifications_verified,reviews_count,status) VALUES (:id,'Perfil conservado','conservado@example.com','Centro','[]','[]',1,true,0,'approved')"),{'id':old})
            spec=importlib.util.spec_from_file_location('migration0026',Path('alembic/versions/0026_caregiver_applications.py'))
            migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
            def upgrade(bind):migration.op=Operations(MigrationContext.configure(bind));migration.upgrade()
            await conn.run_sync(upgrade)
        async with factory() as db:
            previous=await db.get(models.CaregiverProfile,old)
            assert previous.certifications_verified and previous.app_account_id is None and previous.name=='Perfil conservado'
            db.add(models.Feature(feature_key='feature',name='Actividad',applicable_roles=['family']))
            await db.flush();await refresh_unified(db,prepare=True);await db.commit()
        app.dependency_overrides[get_db]=dependency
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',headers={'Origin':'http://localhost:8080'}) as client:
            account=await client.post('/api/v1/app-preview/register',json={'full_name':'Cuenta de prueba','email':'prueba@example.com','password':'IsolatedTest123!'})
            assert account.status_code==201,account.status_code
            headers={'Authorization':'Bearer '+account.json()['access_token']}
            responses=await asyncio.gather(*[client.post('/api/v1/app-preview/caregiver-profile',headers=headers,json=payload()) for _ in range(2)])
            assert [r.status_code for r in responses]==[201,201]
            assert responses[0].json()==responses[1].json()
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.CaregiverProfile))==2
            assert await db.scalar(select(func.count()).select_from(models.CaregiverCertificate))==1
        print('PostgreSQL: migración preserva perfil previo; dos envíos crean una postulación y un certificado.')
    finally:
        app.dependency_overrides.pop(get_db,None)
        await engine.dispose()
asyncio.run(main())
