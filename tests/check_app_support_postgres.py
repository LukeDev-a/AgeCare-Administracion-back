"""Soporte compartido y reintentos simultáneos solo en una base temporal local vacía."""
import asyncio
from sqlalchemy import text,select,func
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from httpx import AsyncClient,ASGITransport
from app import models
from app.database import Base,get_db
from app.config import get_settings
from app.main import app
from app.unified_analytics import refresh_unified
from tests.test_app_preview import registration
from tests.test_caregiver_applications import staff
from tests.test_app_support import body,URL

async def main():
    settings=get_settings();engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.host in ('localhost','127.0.0.1','db') and engine.url.database.startswith('agecare_support_check_')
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
        async with factory() as db:
            db.add(models.Feature(feature_key='activity',name='Actividad',applicable_roles=['family']))
            await db.flush();await refresh_unified(db,prepare=True);await db.commit()
        app.dependency_overrides[get_db]=dependency
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',headers={'Origin':'http://localhost:8080'}) as client:
            person,own=await registration(client,'soporte@example.com')
            support=await staff(factory,'support')
            async with factory() as db:
                agent=await db.scalar(select(models.AdminUser).where(models.AdminUser.role=='support'))
                agent.mfa_enabled=True
                await db.commit()
            payload=body()
            sent=await asyncio.gather(*[client.post(URL,headers=own,json=payload) for _ in range(2)])
            assert [r.status_code for r in sent]==[201,201]
            assert sent[0].json()==sent[1].json()
            item=sent[0].json()
            # La numeración es compartida también con los tickets recibidos por correo.
            manual=await client.post(URL,headers=support,json={'subject':'Solicitud recibida por correo',
                'description':'Prueba de canal y vínculo','user_email':'soporte@example.com','category':'other','channel':'email'})
            assert manual.status_code==201,manual.text
            assert manual.json()['number']==item['number']+1
            for internal in (True,False):
                result=await client.post(URL+'/'+item['id']+'/replies',headers=support,json={'body':'Respuesta de prueba','internal':internal})
                assert result.status_code==201,result.text
            replies=(await client.get(URL+'/'+item['id']+'/replies',headers=own)).json()
            assert replies['total']==1 and not replies['items'][0]['internal']
            # Dos reintentos del usuario producen un único mensaje público.
            from uuid import uuid4
            message={'request_id':str(uuid4()),'body':'El usuario agrega información.'}
            path=URL+'/'+item['id']+'/replies'
            messages=await asyncio.gather(*[client.post(path,headers=own,json=message) for _ in range(2)])
            assert [r.status_code for r in messages]==[201,201]
            assert messages[0].json()==messages[1].json()
            console=(await client.get(path,headers=support)).json()
            public=(await client.get(path,headers=own)).json()
            assert console['total']==3 and public['total']==2
            assert sum(row['author_type']=='user' for row in public['items'])==1
            own_rows=(await client.get(URL,headers=own)).json()
            assert own_rows['total']==2 and {row['channel'] for row in own_rows['items']}=={'app','email'}
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.Ticket))==2
        print('PostgreSQL: reintentos simultáneos sin duplicar ticket ni respuesta; numeración compartida y notas internas excluidas.')
    finally:
        app.dependency_overrides.pop(get_db,None);await engine.dispose()

asyncio.run(main())
