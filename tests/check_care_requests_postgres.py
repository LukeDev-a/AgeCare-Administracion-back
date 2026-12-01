"""Migración/concurrencia SOLO en base local temporal agecare_care_request_check_*."""
import asyncio,importlib.util
from pathlib import Path
from uuid import uuid4
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text,select,func
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from httpx import ASGITransport,AsyncClient
from app import models
from app.database import Base,get_db
from app.config import get_settings
from app.main import app
from app.unified_analytics import refresh_unified
from tests.test_care_requests import setup

class SettingsPatch:
    def setattr(self,obj,key,value):setattr(obj,key,value)

async def main():
    settings=get_settings();engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.host in ('localhost','127.0.0.1','db') and engine.url.database.startswith('agecare_care_request_check_')
    settings.environment='dev';settings.app_preview_enabled=True;settings.end_users_demo_enabled=True
    settings.daily_account_growth_enabled=False;settings.allows_origins='http://localhost:8080'
    factory=async_sessionmaker(engine,expire_on_commit=False)
    async def dependency():
        async with factory() as db:
            try:yield db;await db.commit()
            except Exception:await db.rollback();raise
    try:
        async with engine.begin() as conn:
            assert not await conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(lambda bind:models.CareRequest.__table__.drop(bind))
            spec=importlib.util.spec_from_file_location('migration0027',Path('alembic/versions/0027_care_requests.py'))
            migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
            def upgrade(bind):migration.op=Operations(MigrationContext.configure(bind));migration.upgrade()
            await conn.run_sync(upgrade)
        async with factory() as db:
            db.add(models.Feature(feature_key='feature',name='Actividad',applicable_roles=['family','caregiver']))
            await db.flush();await refresh_unified(db,prepare=True);await db.commit()
        app.dependency_overrides[get_db]=dependency
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',headers={'Origin':'http://localhost:8080'}) as client:
            client,factory,_,fh,_,ch,_,_,first,second,profile,body=await setup((client,factory),SettingsPatch())
            sends=await asyncio.gather(*[client.post('/api/v1/app-preview/care-requests',headers=fh,json=body) for _ in range(2)])
            assert [r.status_code for r in sends]==[201,201]
            assert sends[0].json()==sends[1].json()
            path='/api/v1/app-preview/care-requests/'+sends[0].json()['id']
            decisions=await asyncio.gather(*[client.patch(path,headers=ch,json={'decision':'accepted','version':1,'confirmed':True}) for _ in range(2)])
            assert [r.status_code for r in decisions]==[200,200]
            own=(await client.get('/api/v1/app-preview/patients',headers=ch)).json()['items']
            assert len(own)==1 and own[0]['patient_id']==first['patient_id'] and not own[0]['is_owner']
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.CareRequest))==1
            assert await db.scalar(select(func.count()).select_from(models.AppMembership))==3
            assert await db.scalar(select(func.count()).select_from(models.AppPatient))==2
        print('PostgreSQL: migración correcta; envío y aceptación simultáneos sin duplicar solicitudes, vínculos ni fichas.')
    finally:
        app.dependency_overrides.pop(get_db,None);await engine.dispose()
asyncio.run(main())
