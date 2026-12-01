"""0029 y correo simulado, exclusivamente en una base temporal local vacía."""
import asyncio,importlib.util
from pathlib import Path
from uuid import uuid4
from sqlalchemy import text,select,func
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient,ASGITransport
from app import models,database,ticket_reply_mail
from app.config import get_settings
from app.main import app
from app.database import Base,get_db
from tests.test_caregiver_applications import staff

async def main():
    settings=get_settings();engine=create_async_engine(settings.database_url,hide_parameters=True)
    assert engine.url.host in ('localhost','127.0.0.1','db') and engine.url.database.startswith('agecare_ticket_mail_check_')
    factory=async_sessionmaker(engine,expire_on_commit=False)
    previous=(database._engine,database._session_factory,ticket_reply_mail.send_reply,ticket_reply_mail.ensure_mail_configured)
    database._engine=engine;database._session_factory=factory
    settings.encryption_key='MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA='
    sent=[];ticket_reply_mail.send_reply=lambda payload,key:sent.append(payload) or '<test@example.org>'
    ticket_reply_mail.ensure_mail_configured=lambda:None
    async def dependency():
        async with factory() as db:
            try:yield db;await db.commit()
            except Exception:await db.rollback();raise
    try:
        tid=uuid4();rid=uuid4()
        async with engine.begin() as conn:
            assert not await conn.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
            await conn.run_sync(Base.metadata.create_all)
            for column in ('source','recorded_by_name','mail_delivery_status','mail_payload_encrypted','mail_attempts','mail_message_id','mail_attempted_at'):
                await conn.execute(text('ALTER TABLE support_ticket_replies DROP COLUMN '+column))
            await conn.execute(text("INSERT INTO support_tickets(id,number,subject,description,requester_name,requester_email,category,priority,status,channel) VALUES (:id,1001,'Correo de prueba','Solicitud','Solicitante','persona@example.org','other','medium','open','email')"),{'id':tid})
            await conn.execute(text("INSERT INTO support_ticket_replies(id,ticket_id,author_type,author_name,body,internal) VALUES (:id,:ticket,'admin','Soporte','Mensaje anterior',true)"),{'id':rid,'ticket':tid})
            before=(await conn.execute(text('SELECT * FROM support_ticket_replies'))).mappings().one()
            spec=importlib.util.spec_from_file_location('migration0029',Path('alembic/versions/0029_ticket_reply_mail.py'))
            migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
            def upgrade(bind):migration.op=Operations(MigrationContext.configure(bind));migration.upgrade()
            await conn.run_sync(upgrade)
            after=(await conn.execute(text('SELECT * FROM support_ticket_replies'))).mappings().one()
            assert all(after[key]==value for key,value in before.items())
            assert after['source']=='legacy' and after['mail_delivery_status']=='not_requested'
        app.dependency_overrides[get_db]=dependency
        headers=await staff(factory,'support')
        async with factory() as db:
            agent=await db.scalar(select(models.AdminUser).where(models.AdminUser.role=='support'));agent.mfa_enabled=True;await db.commit()
        async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000') as client:
            path='/api/v1/admin/support/tickets/'+str(tid)+'/replies'
            payload={'body':'Respuesta pública por correo.','request_id':str(uuid4()),'send_email':True,'confirmed':True}
            results=await asyncio.gather(*[client.post(path,headers=headers,json=payload) for _ in range(2)])
            assert [r.status_code for r in results]==[201,201],[r.text for r in results]
            assert results[0].json()['id']==results[1].json()['id'] and len(sent)==1
            incoming=await client.post(path,headers=headers,json={'body':'Contestación del solicitante.','request_id':str(uuid4()),'source':'email','confirmed':True})
            assert incoming.status_code==201 and incoming.json()['author_type']=='user'
            assert incoming.json()['recorded_by_name'] and len(sent)==1
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(models.TicketReply))==3
        print('PostgreSQL:0029 conserva historial; dos guardados simultáneos envían un solo correo simulado; recibido manual conserva autor y responsable.')
    finally:
        app.dependency_overrides.pop(get_db,None)
        database._engine,database._session_factory,ticket_reply_mail.send_reply,ticket_reply_mail.ensure_mail_configured=previous
        await engine.dispose()

asyncio.run(main())
