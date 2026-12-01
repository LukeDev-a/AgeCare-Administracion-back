"""Concurrencia de encuesta compartida, solo base temporal local vacía con prefijo estricto."""
import asyncio,json
from urllib.parse import parse_qs,urlsplit
from uuid import UUID
from httpx import AsyncClient,ASGITransport
from sqlalchemy import select,func,text
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app import models,ticket_surveys
from app.config import get_settings
from app.database import Base,get_db
from app.account_security import decrypt
from app.main import app
from app.unified_analytics import refresh_unified
from tests.test_app_preview import registration
from tests.test_caregiver_applications import staff
from tests.test_app_support import body

async def main():
    settings=get_settings()
    engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.host in ('localhost','127.0.0.1') and engine.url.database.startswith('agecare_survey_check_')
    factory=async_sessionmaker(engine,expire_on_commit=False)
    sent=[]
    original_send=ticket_surveys.send_survey
    ticket_surveys.send_survey=lambda payload:sent.append(True)
    async def dependency():
        async with factory() as db:
            try:yield db;await db.commit()
            except Exception:await db.rollback();raise
    try:
        async with engine.begin() as conn:
            assert not await conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as db:
            db.add(models.Feature(feature_key='test',name='Función',applicable_roles=['family']))
            db.add(models.SystemSetting(key='plan_prices',value={'gold':1000,'platinum':10000,'provider':5000},value_schema={},description='Planes',version=1))
            await db.flush();await refresh_unified(db,prepare=True);await db.commit()
        app.dependency_overrides[get_db]=dependency
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',headers={'Origin':'http://localhost:8080'}) as client:
            _,own=await registration(client)
            support=await staff(factory,'support')
            for scenario in ['app_email','app_app']:
                ticket=(await client.post('/api/v1/admin/support/tickets',headers=own,json=body())).json()
                path='/api/v1/admin/support/tickets/'+ticket['id']
                assert (await client.patch(path,headers=support,json={'status':'resolved'})).status_code==200
                detail=(await client.get(path,headers=own)).json()
                async with factory() as db:
                    row=await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id==UUID(ticket['id'])))
                    token=parse_qs(urlsplit(json.loads(decrypt(row.payload_encrypted))['url']).fragment)['token'][0]
                payload={'score':5,'resolution':'yes','comment':'Encuesta de prueba','expires_at':detail['survey']['expires_at']}
                app_response=client.post(path+'/survey',headers=own,json=payload)
                other=(client.post('/api/v1/admin/support/surveys/answer',json={'token':token,'score':2,'resolution':'partially'})
                    if scenario=='app_email' else client.post(path+'/survey',headers=own,json=payload))
                responses=await asyncio.gather(app_response,other)
                assert sorted(r.status_code for r in responses)==[200,409],[r.status_code for r in responses]
                async with factory() as db:
                    assert await db.scalar(select(func.count()).select_from(models.TicketSurvey).where(models.TicketSurvey.ticket_id==UUID(ticket['id'])))==1
                    assert await db.scalar(select(func.count()).select_from(models.AuditLog).where(models.AuditLog.entity_id==UUID(ticket['id']),models.AuditLog.action=='ticket.survey_answer'))==1
                    row=await db.get(models.Ticket,UUID(ticket['id']))
                    assert row.csat_score==(5 if scenario=='app_app' or responses[0].status_code==200 else 2)
            assert not sent
        print('PostgreSQL: app/correo y app/app simultáneos conservan una respuesta y un evento; sin envíos reales.')
    finally:
        app.dependency_overrides.pop(get_db,None)
        ticket_surveys.send_survey=original_send
        await engine.dispose()

if __name__=='__main__':asyncio.run(main())
