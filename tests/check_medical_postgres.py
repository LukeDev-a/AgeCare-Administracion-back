"""Migración conservadora y consentimiento concurrente solo en una base temporal local vacía."""
import asyncio,importlib.util
from pathlib import Path
from uuid import uuid4
from sqlalchemy import text,select,func
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient,ASGITransport
from app import models
from app.database import Base,get_db
from app.config import get_settings
from app.main import app
from app.unified_analytics import refresh_unified
from tests.test_medical_profiles import setup,approve

class Patch:
    def setattr(self,obj,key,value):setattr(obj,key,value)

async def main():
    settings=get_settings();engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.host in ('localhost','127.0.0.1','db') and engine.url.database.startswith('agecare_medical_check_')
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
            # Simular la tabla anterior, exclusivamente en esta base temporal vacía.
            await conn.execute(text('ALTER TABLE marketplace_caregivers DROP COLUMN registration_number, DROP COLUMN profession, DROP COLUMN version'))
            await conn.execute(text("INSERT INTO marketplace_caregivers(id,name,email,zone,specialties,languages,certifications_count,certifications_verified,reviews_count,status) VALUES (:id,'María Torres','maria@example.com','Centro','[]','[]',1,true,0,'approved')"),{'id':uuid4()})
            before=(await conn.execute(text('SELECT id,name,email,status FROM marketplace_caregivers'))).mappings().all()
            spec=importlib.util.spec_from_file_location('migration0028',Path('alembic/versions/0028_medical_profiles.py'))
            migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
            def upgrade(bind):migration.op=Operations(MigrationContext.configure(bind));migration.upgrade()
            await conn.run_sync(upgrade)
            after=(await conn.execute(text('SELECT id,name,email,status FROM marketplace_caregivers'))).mappings().all()
            assert before==after
            assert await conn.scalar(text("SELECT profession FROM marketplace_caregivers"))=='caregiver'
        async with factory() as db:
            db.add(models.Feature(feature_key='activity',name='Actividad',applicable_roles=['family','doctor']))
            await db.flush();await refresh_unified(db,prepare=True);await db.commit()
        app.dependency_overrides[get_db]=dependency
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',headers={'Origin':'http://localhost:8080'}) as client:
            client,_,fh,dh,_,patient,profile,admin,_,_=await setup((client,factory),Patch())
            await approve(client,profile,admin)
            body={'caregiver_id':profile['caregiver_id'],'patient_id':patient['patient_id'],'request_id':str(uuid4()),
                  'message':'Solicitud de vínculo para prueba aislada.','confirmed':True}
            sends=await asyncio.gather(*[client.post('/api/v1/app-preview/care-requests',headers=fh,json=body) for _ in range(2)])
            assert [r.status_code for r in sends]==[201,201]
            assert sends[0].json()==sends[1].json()
            path='/api/v1/app-preview/care-requests/'+sends[0].json()['id']
            decisions=await asyncio.gather(*[client.patch(path,headers=dh,json={'decision':'accepted','version':1,'confirmed':True}) for _ in range(2)])
            assert [r.status_code for r in decisions]==[200,200]
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.CareRequest))==1
            assert await db.scalar(select(func.count()).select_from(models.AppMembership).where(models.AppMembership.role=='doctor'))==1
            assert await db.scalar(select(func.count()).select_from(models.AppPatient))==1
        print('PostgreSQL: migración conserva perfiles; concurrencia produce una solicitud y un vínculo médico, sin duplicados.')
    finally:
        app.dependency_overrides.pop(get_db,None);await engine.dispose()

asyncio.run(main())
