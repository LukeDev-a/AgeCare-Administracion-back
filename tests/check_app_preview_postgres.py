"""Migración y concurrencia SOLO en base temporal agecare_app_preview_check_* vacía."""
import asyncio
import json
import importlib.util
from pathlib import Path
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select,func,text
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app import models
from app.config import get_settings
from app.database import Base,get_db
from app.main import app
from app.security import now_utc
from app.unified_analytics import refresh_unified
from app import preview_invitations as invites
from app.account_security import decrypt


async def main():
    settings=get_settings()
    engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.database.startswith('agecare_app_preview_check_') and engine.url.database!='agecare_admin'
    assert engine.url.host in ('db','localhost','127.0.0.1')
    settings.environment='dev'; settings.app_preview_enabled=True; settings.end_users_demo_enabled=True
    settings.daily_account_growth_enabled=False
    settings.app_preview_invite_worker_enabled=True
    settings.encryption_key='MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA='
    invites.ensure_mail_configured=lambda:None
    settings.allows_origins='http://localhost:8080'
    factory=async_sessionmaker(engine,expire_on_commit=False)
    async def dependency():
        async with factory() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise
    try:
        async with engine.begin() as connection:
            assert not await connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
            await connection.run_sync(Base.metadata.create_all)
            await connection.run_sync(lambda conn: models.AppPreviewInvitation.__table__.drop(conn))
            await connection.run_sync(lambda conn: models.AppPreviewAccess.__table__.drop(conn))
        async with factory() as db:
            original=models.AppAccount(full_name='Cuenta previa',email='previa@example.com',created_at=now_utc(),is_active=True)
            db.add(original); await db.flush(); original_id=original.id
            await db.commit()
        def migrate(conn):
            spec=importlib.util.spec_from_file_location('preview_migration',Path('alembic/versions/0024_app_preview_access.py'))
            module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            module.op=Operations(MigrationContext.configure(conn)); module.upgrade()
            spec=importlib.util.spec_from_file_location('elder_invitation_migration',Path('alembic/versions/0025_app_preview_invitations.py'))
            module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            module.op=Operations(MigrationContext.configure(conn)); module.upgrade()
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
        async with factory() as db:
            assert (await db.get(models.AppAccount,original_id)).full_name=='Cuenta previa'
            assert await db.scalar(select(func.count()).select_from(models.AppPreviewAccess))==0
            db.add(models.Feature(feature_key='feature',name='Actividad',applicable_roles=['family']))
            await db.flush(); await refresh_unified(db,prepare=True); await db.commit()
        app.dependency_overrides[get_db]=dependency
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',
            headers={'Origin':'http://localhost:8080'}) as client:
            payload=dict(full_name='Lucía Campos',email='lucia@example.com',password='IsolatedTest123!')
            results=await asyncio.wait_for(asyncio.gather(*[client.post('/api/v1/app-preview/register',json=payload) for _ in range(2)]),timeout=60)
            assert sorted(row.status_code for row in results)==[201,409]
            created=next(row.json() for row in results if row.status_code==201)
            headers={'Authorization':'Bearer '+created['access_token']}
            offer=(await client.get('/api/v1/app-preview/plans',headers=headers)).json()
            plan=offer['plans'][0]
            purchase=dict(plan=plan['code'],price=plan['price'],version=offer['version'],confirmed=True)
            results=await asyncio.wait_for(asyncio.gather(*[client.post('/api/v1/app-preview/subscription',headers=headers,json=purchase) for _ in range(2)]),timeout=60)
            assert [row.status_code for row in results]==[200,200]
            assert results[0].json()['id']==results[1].json()['id']
            person=dict(full_name='José Ramírez',request_id='0be92984-8038-4e0c-88ea-f319d7db5c51')
            linked=await asyncio.wait_for(asyncio.gather(*[client.post('/api/v1/app-preview/patients',headers=headers,json=person) for _ in range(2)]),timeout=60)
            assert [row.status_code for row in linked]==[201,201]
            assert linked[0].json()['patient_id']==linked[1].json()['patient_id']
            own=(await client.get('/api/v1/app-preview/patients',headers=headers)).json()['items']
            assert len(own)==1 and own[0]['role']=='family'
            payload=dict(email='adulto@example.com',request_id='59867109-08f9-4ad1-9fb3-05b6f37b7c15',confirmed=True)
            target='/api/v1/app-preview/patients/'+own[0]['patient_id']+'/access'
            queued=await asyncio.wait_for(asyncio.gather(*[client.post(target,headers=headers,json=payload) for _ in range(2)]),timeout=60)
            assert [r.status_code for r in queued]==[200,200]
            async with factory() as db:
                pending=(await db.scalars(select(models.AppPreviewInvitation))).all()
                assert len(pending)==1
                token=json.loads(decrypt(pending[0].payload_encrypted))['url'].split('token=')[1]
            accepted=await asyncio.wait_for(asyncio.gather(*[client.post('/api/v1/app-preview/invitations/accept',
                json={'token':token,'password':'IsolatedTest123!'}) for _ in range(2)]),timeout=60)
            assert sorted(r.status_code for r in accepted)==[201,422]
            adult=(await client.post('/api/v1/app-preview/login',json={'email':'adulto@example.com','password':'IsolatedTest123!'})).json()
            assert adult['user']['memberships'][0]['role']=='elder'
            assert adult['user']['memberships'][0]['patient_id']==own[0]['patient_id']
            assert (await client.get('/api/v1/app-preview/me',headers=headers)).json()['memberships'][0]['role']=='family'
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.AppAccount))==3
            assert await db.scalar(select(func.count()).select_from(models.PaymentCharge))==1
            assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==1
            assert await db.scalar(select(func.count()).select_from(models.AppPatient))==1
            assert await db.scalar(select(func.count()).select_from(models.AppMembership))==2
            assert (await db.get(models.AppAccount,original_id)).full_name=='Cuenta previa'
        print('PostgreSQL OK: migraciones conservan datos; registro, plan, ficha e invitación concurrentes; una activación para la misma ficha con Familiar+Adulto mayor. Sin envíos reales.')
    finally:
        app.dependency_overrides.pop(get_db,None)
        await engine.dispose()


if __name__=='__main__':
    asyncio.run(main())
