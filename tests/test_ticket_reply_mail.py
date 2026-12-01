from uuid import uuid4,UUID
import pytest
from sqlalchemy import select,func
from app import models,ticket_reply_mail
from tests.test_ticket_surveys import setup,BASE

pytestmark=pytest.mark.asyncio
send_reply_message=ticket_reply_mail.send_reply

@pytest.fixture(autouse=True)
def transport(monkeypatch):
    sent=[]
    monkeypatch.setattr(ticket_reply_mail,'send_reply',lambda payload,key:sent.append((payload,key)) or '<test@example.org>')
    return sent

async def new_ticket(setup):
    client,headers,factory=setup
    result=await client.post(BASE+'/tickets',headers=headers['support'],json={'subject':'Consulta por correo',
        'description':'Solicitud de prueba','user_email':'persona@example.org','category':'other','channel':'email','confirm_unlinked':True})
    assert result.status_code==201,result.text
    return result.json()['id']

def message(**changes):
    return {'body':'Respuesta pública del equipo.','request_id':str(uuid4()),'source':'console','send_email':True,'confirmed':True,**changes}

async def test_public_email_saved_sent_and_retry_does_not_duplicate(setup,transport):
    client,headers,factory=setup;tid=await new_ticket(setup)
    path=BASE+'/tickets/'+tid+'/replies';payload=message()
    result=await client.post(path,headers=headers['support'],json=payload)
    assert result.status_code==201,result.text
    saved=result.json();assert saved['mail_delivery_status']=='sent' and saved['mail_attempts']==1
    assert len(transport)==1 and transport[0][0]['email']=='persona@example.org'
    assert transport[0][0]['body']==payload['body']
    assert (await client.post(path,headers=headers['support'],json=payload)).json()['id']==saved['id']
    assert (await client.post(path,headers=headers['support'],json={'retry_email_id':saved['id'],'confirmed':True})).json()['mail_delivery_status']=='sent'
    assert len(transport)==1
    assert (await client.post(path,headers=headers['support'],json={**payload,'body':'Otro texto distinto.'})).status_code==409
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.TicketReply))==1
        row=await db.get(models.TicketReply,UUID(saved['id']))
        assert row.mail_payload_encrypted is None and row.mail_message_id=='<test@example.org>'
        log=await db.scalar(select(models.AuditLog).where(models.AuditLog.action=='ticket.email_delivery'))
        assert log.actor_id and log.after['delivery_status']=='sent' and 'body' not in log.after

async def test_failure_preserves_message_and_explicit_retry_only_resends_email(setup,monkeypatch,transport):
    client,headers,factory=setup;tid=await new_ticket(setup);path=BASE+'/tickets/'+tid+'/replies'
    def fail(*args):raise RuntimeError('Fallo de transporte simulado')
    monkeypatch.setattr(ticket_reply_mail,'send_reply',fail)
    result=await client.post(path,headers=headers['support'],json=message())
    assert result.status_code==201 and result.json()['mail_delivery_status']=='failed'
    reply_id=result.json()['id']
    async with factory() as db:
        row=await db.get(models.TicketReply,UUID(reply_id))
        assert row.mail_payload_encrypted and 'persona@example.org' not in row.mail_payload_encrypted
    monkeypatch.setattr(ticket_reply_mail,'send_reply',lambda payload,key:transport.append((payload,key)) or '<test@example.org>')
    assert (await client.post(path,headers=headers['support'],json={'retry_email_id':reply_id,'confirmed':False})).status_code==422
    retry=await client.post(path,headers=headers['support'],json={'retry_email_id':reply_id,'confirmed':True})
    assert retry.json()['mail_delivery_status']=='sent' and retry.json()['mail_attempts']==2
    assert len(transport)==1
    async with factory() as db:assert await db.scalar(select(func.count()).select_from(models.TicketReply))==1

async def test_internal_incoming_and_unconfirmed_never_send(setup,transport):
    client,headers,factory=setup;tid=await new_ticket(setup);path=BASE+'/tickets/'+tid+'/replies'
    for changes in ({'internal':True},{'confirmed':False},{'request_id':None},{'source':'email'}):
        assert (await client.post(path,headers=headers['support'],json=message(**changes))).status_code==422
    note=await client.post(path,headers=headers['support'],json={'body':'Nota interna privada','internal':True})
    assert note.status_code==201 and note.json()['mail_delivery_status']=='not_requested'
    assert (await client.post(path,headers=headers['support'],json={'retry_email_id':note.json()['id'],'confirmed':True})).status_code==422
    incoming=message(source='email',send_email=False,body='Respuesta recibida en el buzón.')
    result=await client.post(path,headers=headers['support'],json=incoming)
    assert result.status_code==201,result.text
    assert result.json()['source']=='email' and result.json()['author_type']=='user'
    assert result.json()['recorded_by_name']=='support' and not result.json()['internal']
    assert (await client.post(path,headers=headers['support'],json=incoming)).json()['id']==result.json()['id']
    assert transport==[]

async def test_email_reply_keeps_requester_as_author_and_reopens(setup,transport):
    client,headers,factory=setup;tid=await new_ticket(setup)
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(tid));ticket.status='resolved';await db.commit()
    result=await client.post(BASE+'/tickets/'+tid+'/replies',headers=headers['support'],json=message(source='email',send_email=False))
    assert result.status_code==201
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(tid));reply=await db.get(models.TicketReply,UUID(result.json()['id']))
        assert ticket.status=='in_progress' and ticket.first_response_at is None
        assert reply.author_name==ticket.requester_name and reply.author_id is None and reply.recorded_by_name=='support'
        from app.routers.auditing import entry_out
        event=await db.scalar(select(models.AuditLog).where(models.AuditLog.action=='ticket.reply'))
        assert entry_out(event).action_label=='Registró un correo recibido del solicitante'
    assert transport==[]

@pytest.mark.parametrize('role,expected',[('analyst',403),('editor',403),('moderator',403),(None,401)])
async def test_only_support_and_admin_can_record_or_send(setup,role,expected,transport):
    client,headers,_=setup;tid=await new_ticket(setup)
    result=await client.post(BASE+'/tickets/'+tid+'/replies',headers=headers.get(role,{}),json=message())
    assert result.status_code==expected and transport==[]

async def test_seed_recipient_blocked_and_delivery_state_private_to_app(setup,transport,monkeypatch):
    from app.config import get_settings
    from app.security import hash_refresh,now_utc
    from datetime import timedelta
    from httpx import AsyncClient,ASGITransport
    from app.main import app
    client,headers,factory=setup;tid=await new_ticket(setup)
    token='a'*48
    async with factory() as db:
        account=models.AppAccount(full_name='Cuenta del directorio',email='persona@example.org',is_active=True)
        db.add(account);await db.flush()
        ticket=await db.get(models.Ticket,UUID(tid));ticket.requester_user_id=account.id;await db.commit();account_id=account.id
    result=await client.post(BASE+'/tickets/'+tid+'/replies',headers=headers['support'],json=message())
    assert result.json()['mail_delivery_status']=='demo_recipient' and transport==[]
    async with factory() as db:
        db.add(models.AppPreviewAccess(user_id=account_id,password_hash='test',session_hash=hash_refresh(token),expires_at=now_utc()+timedelta(hours=1)))
        await db.commit()
    for key,value in {'environment':'dev','app_preview_enabled':True,'end_users_demo_enabled':True,'allows_origins':'http://localhost:8080'}.items():monkeypatch.setattr(get_settings(),key,value)
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000') as mobile:
        own={'Authorization':'Bearer '+token,'Origin':'http://localhost:8080'}
        response=await mobile.get(BASE+'/tickets/'+tid+'/replies',headers=own)
        assert response.status_code==200,response.text
        public=response.json()['items'][0]
        assert 'mail_delivery_status' not in public and 'recorded_by_name' not in public and 'mail_payload_encrypted' not in public
        assert (await mobile.post(BASE+'/tickets/'+tid+'/replies',headers=own,json={'retry_email_id':result.json()['id'],'confirmed':True})).status_code==403

async def test_email_message_is_plain_text_and_has_reply_address(monkeypatch):
    from app.config import get_settings
    captured=[];monkeypatch.setattr(ticket_reply_mail,'send_message',lambda message:captured.append(message))
    monkeypatch.setattr(get_settings(),'mail_from','Soporte AgeCare <support@example.org>')
    send_reply_message({'email':'persona@example.org','number':101,'subject':'Consulta','body':'Texto público'},'a'*32)
    email=captured[0]
    assert email['Reply-To']=='Soporte AgeCare <support@example.org>' and '#101' in email['Subject']
    assert email.get_content_type()=='text/plain' and 'Texto público' in email.get_content()
