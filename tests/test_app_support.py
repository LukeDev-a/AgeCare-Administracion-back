from uuid import uuid4,UUID
from datetime import timedelta
import pytest
from sqlalchemy import select,func
from app import models
from app.config import get_settings
from app.security import now_utc
from tests.test_app_preview import preview,registration
from tests.test_caregiver_applications import staff

URL='/api/v1/admin/support/tickets'
def body():return {'request_id':str(uuid4()),'subject':'Necesito ayuda con mi cuenta','description':'No encuentro dónde consultar mi plan.',
                  'category':'billing_plans','confirmed':True}

@pytest.mark.asyncio
async def test_app_ticket_console_response_private_notes_and_ownership(preview):
    client,factory=preview
    person,own=await registration(client,'solicitante@example.com')
    other,foreign=await registration(client,'otra.cuenta@example.com')
    support=await staff(factory,'support')
    payload=body()
    response=await client.post(URL,headers=own,json=payload)
    assert response.status_code==201,response.text
    item=response.json();id=item['id']
    assert item['channel']=='app' and item['status']=='open'
    assert 'requester' not in item and 'assigned_to' not in item
    retry=await client.post(URL,headers=own,json=payload)
    assert retry.json()==item
    assert (await client.post(URL,headers=own,json={**payload,'description':'Distinta descripción'})).status_code==409
    console=(await client.get(URL+'/'+id,headers=support)).json()
    assert console['requester']['user_id']==person['user']['user_id']
    assert console['channel']=='app' and console['description']==payload['description']
    assert (await client.post(URL+'/'+id+'/replies',headers=support,json={'body':'Nota privada de revisión','internal':True})).status_code==201
    async with factory() as db:
        assert (await db.get(models.Ticket,UUID(id))).first_response_at is None
    assert (await client.post(URL+'/'+id+'/replies',headers=support,json={'body':'Puedes consultar tu plan desde Más → Mi plan.','internal':False})).status_code==201
    visible=(await client.get(URL+'/'+id+'/replies',headers=own)).json()
    assert visible['total']==1 and len(visible['items'])==1
    assert visible['items'][0]['internal'] is False
    assert 'Nota privada' not in str(visible)
    detail=(await client.get(URL+'/'+id,headers=own)).json()
    assert set(detail)=={'id','number','subject','category','status','channel','created_at','updated_at','description','survey'}
    assert 'requester_context' not in detail and 'csat' not in detail and detail['survey'] is None
    assert (await client.get(URL,headers=foreign)).json()['total']==0
    for ticket_key in (id,str(item['number'])):
        assert (await client.get(URL+'/'+ticket_key,headers=foreign)).status_code==404
        assert (await client.get(URL+'/'+ticket_key+'/replies',headers=foreign)).status_code==404
        assert (await client.post(URL+'/'+ticket_key+'/replies',headers=foreign,json={'retry_email_id':str(uuid4()),'confirmed':True})).status_code==404
    assert (await client.get(URL,headers=own,params={'q':'otra.cuenta@example.com'})).json()['total']==0
    assert (await client.get(URL+'/'+id+'/replies',headers=support)).json()['total']==2
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.Ticket))==1
        assert (await db.get(models.Ticket,UUID(id))).first_response_at is not None
        created=await db.scalar(select(models.AuditLog).where(models.AuditLog.action=='ticket.create'))
        assert created.actor_id is None and created.event_metadata['origin']=='application'
        assert created.event_metadata['app_account_id']==person['user']['user_id']

@pytest.mark.asyncio
async def test_app_cannot_choose_identity_channel_privilege_or_write_internal(preview,monkeypatch):
    client,factory=preview
    _,own=await registration(client,'seguridad@example.com')
    payload=body()
    for changes in ({'confirmed':False},{'channel':'email'},{'priority':'critical'},{'requester_user_id':str(uuid4())},
                    {'subject':'    '},{'description':'  '},{'assigned_to':str(uuid4())},
                    {'user_email':'ajeno@example.com','channel':'console'}):
        assert (await client.post(URL,headers=own,json={**payload,**changes})).status_code==422
    async with factory() as db:assert await db.scalar(select(func.count()).select_from(models.Ticket))==0
    item=(await client.post(URL,headers=own,json=payload)).json()
    assert (await client.patch(URL+'/'+item['id'],headers=own,json={'status':'resolved'})).status_code==401
    assert (await client.post(URL+'/'+item['id']+'/replies',headers=own,json={'body':'Intento privado','internal':True})).status_code==422
    assert (await client.get('/api/v1/admin/support/agents',headers=own)).status_code==401
    assert (await client.get('/api/v1/admin/support/summary',headers=own)).status_code==401
    assert (await client.get(URL)).status_code==401
    assert (await client.get(URL,headers={**own,'Origin':'https://ajeno.example'})).status_code==404
    monkeypatch.setattr(get_settings(),'app_preview_enabled',False)
    assert (await client.get(URL,headers=own)).status_code==401

@pytest.mark.asyncio
async def test_email_manual_link_and_unlinked_history_does_not_attach_by_email(preview):
    client,factory=preview
    support=await staff(factory,'support')
    raw={'subject':'Consulta recibida por correo','description':'Descripción registrada por personal.',
         'user_email':'correo@example.com','category':'other','channel':'email'}
    unlinked=(await client.post(URL,headers=support,json={**raw,'confirm_unlinked':True})).json()
    person,own=await registration(client,'correo@example.com')
    linked=(await client.post(URL,headers=support,json=raw)).json()
    assert linked['channel']=='email' and linked['requester']['user_id']==person['user']['user_id']
    visible=(await client.get(URL,headers=own)).json()
    assert visible['total']==1 and visible['items'][0]['id']==linked['id']
    assert (await client.get(URL+'/'+unlinked['id'],headers=own)).status_code==404
    async with factory() as db:
        account=await db.get(models.AppAccount,UUID(person['user']['user_id']));account.is_active=False;await db.commit()
    assert (await client.get(URL,headers=own)).status_code==401

@pytest.mark.asyncio
async def test_support_pagination_excludes_internal_counts(preview):
    client,factory=preview
    person,own=await registration(client,'paginas@example.com')
    item=(await client.post(URL,headers=own,json=body())).json()
    async with factory() as db:
        for i in range(5):
            db.add(models.TicketReply(ticket_id=UUID(item['id']),author_type='admin',author_name='Soporte',body=f'Respuesta {i}',internal=i%2==0,
                                     created_at=now_utc()+timedelta(seconds=i)))
        await db.commit()
    first=(await client.get(URL+'/'+item['id']+'/replies?page_size=1&page=1',headers=own)).json()
    second=(await client.get(URL+'/'+item['id']+'/replies?page_size=1&page=2',headers=own)).json()
    assert first['total']==second['total']==2
    assert first['items'][0]['body']=='Respuesta 1' and second['items'][0]['body']=='Respuesta 3'

@pytest.mark.asyncio
async def test_user_reply_is_public_owned_idempotent_and_visible_in_console(preview):
    client,factory=preview
    person,own=await registration(client,'responde@example.com')
    _,foreign=await registration(client,'ajena@example.com')
    support=await staff(factory,'support')
    item=(await client.post(URL,headers=own,json=body())).json()
    path=URL+'/'+item['id']+'/replies'
    message={'request_id':str(uuid4()),'body':'Ahora encontré el plan, pero tengo otra duda.'}
    assert (await client.post(path,headers=foreign,json=message)).status_code==404
    for changes in ({'internal':True},{'internal':False},{'author_type':'admin'},{'author_id':str(uuid4())},{'body':'  '}):
        assert (await client.post(path,headers=own,json={**message,**changes})).status_code==422
    sent=await client.post(path,headers=own,json=message)
    assert sent.status_code==201,sent.text
    reply=sent.json()
    assert reply['author_type']=='user' and not reply['internal'] and reply['author_name']==person['user']['full_name']
    assert (await client.post(path,headers=own,json=message)).json()==reply
    assert (await client.post(path,headers=own,json={**message,'body':'Otro mensaje distinto.'})).status_code==409
    console=(await client.get(path,headers=support)).json()
    assert console['total']==1 and console['items'][0]['author_type']=='user'
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(item['id']))
        assert ticket.first_response_at is None and ticket.status=='open'
        saved=await db.get(models.TicketReply,UUID(reply['id']))
        assert str(saved.author_id)==person['user']['user_id']
        event=await db.scalar(select(models.AuditLog).where(models.AuditLog.action=='ticket.reply'))
        assert event.event_metadata['origin']=='application' and 'body' not in event.after
    # Una respuesta del personal sigue siendo la primera respuesta de soporte.
    assert (await client.post(path,headers=support,json={'body':'Revisaremos tu consulta.','internal':False})).status_code==201
    async with factory() as db:assert (await db.get(models.Ticket,UUID(item['id']))).first_response_at is not None

@pytest.mark.asyncio
@pytest.mark.parametrize('status',['waiting_user','resolved','closed'])
async def test_user_reply_resumes_attention_and_closed_blocks_new_messages(preview,status):
    client,factory=preview
    _,own=await registration(client,'estado@example.com')
    item=(await client.post(URL,headers=own,json=body())).json()
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(item['id']));ticket.status=status
        if status=='resolved':
            ticket.resolved_at=now_utc()
            db.add(models.TicketSurvey(ticket_id=ticket.id,token_hash='a'*64,expires_at=now_utc()+timedelta(days=1),
                delivery_status='queued',payload_encrypted='contenido-cifrado-de-prueba'))
        await db.commit()
    result=await client.post(URL+'/'+item['id']+'/replies',headers=own,json={'request_id':str(uuid4()),'body':'Aquí está la información que faltaba.'})
    assert result.status_code==(409 if status=='closed' else 201),result.text
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(item['id']))
        assert ticket.status==('closed' if status=='closed' else 'in_progress')
        assert ticket.first_response_at is None
        assert await db.scalar(select(func.count()).select_from(models.TicketReply))==(0 if status=='closed' else 1)
        if status=='resolved':
            assert ticket.resolved_at is None
            survey=await db.scalar(select(models.TicketSurvey))
            assert survey.revoked_at and survey.delivery_status=='cancelled' and survey.payload_encrypted is None

@pytest.mark.asyncio
async def test_user_reply_failure_rolls_back_message_and_status(preview,monkeypatch):
    client,factory=preview
    _,own=await registration(client,'rollback@example.com')
    item=(await client.post(URL,headers=own,json=body())).json()
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(item['id']));ticket.status='waiting_user';await db.commit()
    from app.routers import support
    async def fail(*args,**kwargs):raise RuntimeError('Fallo de prueba de auditoría')
    monkeypatch.setattr(support,'audit',fail)
    with pytest.raises(RuntimeError):
        await client.post(URL+'/'+item['id']+'/replies',headers=own,json={'request_id':str(uuid4()),'body':'Respuesta de prueba'})
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.TicketReply))==0
        assert (await db.get(models.Ticket,UUID(item['id']))).status=='waiting_user'
