"""Encuestas aisladas; transporte de correo siempre simulado."""
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app import database, models, ticket_surveys
from app.account_security import decrypt
from app.config import get_settings
from app.database import Base
from app.main import app
from app.security import create_access_token, hash_refresh, now_utc

BASE = '/api/v1/admin/support'
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def setup(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite://')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, '_engine', engine)
    monkeypatch.setattr(database, '_session_factory', factory)
    monkeypatch.setattr(get_settings(), 'smtp_host', 'localhost')
    monkeypatch.setattr(get_settings(), 'mail_from', 'tests@example.org')
    monkeypatch.setattr(ticket_surveys,'send_survey',lambda payload:None)
    headers = {}
    async with factory() as db:
        for role in ('admin', 'support', 'analyst', 'editor', 'moderator'):
            user = models.AdminUser(full_name=role, role=role, email=f'{role}@example.org', password_hash='test', is_active=True)
            db.add(user); await db.flush()
            headers[role] = {'Authorization': 'Bearer ' + create_access_token(user.id, role)}
        await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        yield client, headers, factory
    await engine.dispose()


async def prepared(setup):
    client, headers, factory = setup
    response = await client.post(f'{BASE}/tickets', headers=headers['support'], json={
        'subject': 'Ayuda para acceder', 'description': 'Solicitud ficticia',
        'user_email': 'solicitante@example.org', 'category': 'other', 'confirm_unlinked': True})
    assert response.status_code == 201
    tid = response.json()['id']
    result = await client.patch(f'{BASE}/tickets/{tid}', headers=headers['support'], json={'status': 'resolved'})
    assert result.status_code == 200, result.text
    async with factory() as db:
        survey = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id == UUID(tid)))
        if not survey.payload_encrypted:
            return tid, None
        payload = json.loads(decrypt(survey.payload_encrypted))
        token = parse_qs(urlsplit(payload['url']).fragment)['token'][0]
        assert survey.token_hash == hash_refresh(token) and token not in survey.payload_encrypted
    return tid, token


async def test_lifecycle_private_readonly_and_single_response(setup, monkeypatch):
    client, headers, factory = setup
    tid, token = await prepared(setup)
    sent = []
    monkeypatch.setattr(ticket_surveys, 'send_survey', lambda payload: sent.append(payload))
    assert await ticket_surveys.deliver_pending()
    assert len(sent) == 1 and sent[0]['email'] == 'solicitante@example.org'
    info = await client.post(f'{BASE}/surveys/inspect', json={'token': token})
    assert info.status_code == 200 and info.json()['answered'] is False
    assert set(info.json()) == {'number', 'expires_at', 'answered'}
    assert info.headers['cache-control'] == 'no-store'
    answer = {'token': token, 'score': 4, 'resolution': 'partially', 'comment': '<script>texto literal</script>'}
    assert (await client.post(f'{BASE}/surveys/answer', json=answer)).status_code == 200
    assert (await client.post(f'{BASE}/surveys/answer', json={**answer, 'score': 1})).status_code == 409
    for role in ('admin', 'support', 'analyst'):
        detail = await client.get(f'{BASE}/tickets/{tid}', headers=headers[role])
        assert detail.status_code == 200
        csat = detail.json()['csat']
        assert csat['score'] == 4 and csat['resolution'] == 'partially' and csat['answered_at']
        assert csat['comment'] == answer['comment']
        assert token not in detail.text and 'payload_encrypted' not in detail.text and 'token_hash' not in detail.text
    assert (await client.get(f'{BASE}/tickets/{tid}')).status_code == 401
    summary = (await client.get(f'{BASE}/summary', headers=headers['admin'])).json()
    assert summary['csat_avg'] == 4 and summary['csat_count'] == 1
    await client.patch(f'{BASE}/tickets/{tid}', headers=headers['support'], json={'status': 'closed'})
    assert (await client.post(f'{BASE}/surveys/inspect', json={'token': token})).json()['answered']
    async with factory() as db:
        logs = (await db.scalars(select(models.AuditLog).where(models.AuditLog.action == 'ticket.survey_answer'))).all()
        assert len(logs) == 1 and logs[0].actor_id is None
        assert token not in str(logs[0].after) and answer['comment'] not in str(logs[0].after)


@pytest.mark.parametrize('changes', [{'score': 0}, {'score': 6}, {'score': True}, {'score': '3'},
    {'resolution': 'maybe'}, {'comment': 'x' * 1001}, {'score': None}])
async def test_validation_does_not_consume_token(setup, changes):
    client, _, _ = setup
    _, token = await prepared(setup)
    valid = {'token': token, 'score': 5, 'resolution': 'yes'}
    assert (await client.post(f'{BASE}/surveys/answer', json={**valid, **changes})).status_code == 422
    assert (await client.post(f'{BASE}/surveys/answer', json=valid)).status_code == 200


async def test_reopen_revokes_pending_link_and_reresolve_reissues(setup):
    client, headers, _ = setup
    tid, token = await prepared(setup)
    await client.patch(f'{BASE}/tickets/{tid}', headers=headers['support'], json={'status': 'in_progress'})
    assert (await client.post(f'{BASE}/surveys/inspect', json={'token': token})).status_code == 422
    assert not await ticket_surveys.deliver_pending()
    await client.patch(f'{BASE}/tickets/{tid}', headers=headers['support'], json={'status': 'resolved'})
    assert (await client.post(f'{BASE}/surveys/inspect', json={'token': token})).status_code == 422
    assert (await client.get(f'{BASE}/tickets/{tid}', headers=headers['support'])).json()['survey']['delivery_status'] == 'queued'


async def test_expiration_invalid_token_and_duplicate_emission(setup):
    client, headers, factory = setup
    tid, token = await prepared(setup)
    await client.patch(f'{BASE}/tickets/{tid}', headers=headers['support'], json={'status': 'resolved'})
    assert (await client.post(f'{BASE}/tickets/{tid}/survey', headers=headers['support'])).status_code == 200
    async with factory() as db:
        rows = (await db.scalars(select(models.TicketSurvey))).all()
        assert len(rows) == 1 and rows[0].token_hash == hash_refresh(token)
        rows[0].expires_at = now_utc() - timedelta(seconds=1)
        await db.commit()
    for value in (token, 'x' * 64):
        response = await client.post(f'{BASE}/surveys/inspect', json={'token': value})
        assert response.status_code == 422 and value not in response.text
    assert (await client.post(f'{BASE}/surveys/answer', json={'token': token, 'score': 4, 'resolution': 'yes'})).status_code == 422


@pytest.mark.parametrize('role,expected', [('admin', 200), ('support', 200), ('analyst', 403), ('editor', 403), ('moderator', 403), (None, 401)])
async def test_send_permissions(setup, role, expected):
    client, headers, _ = setup
    tid, _ = await prepared(setup)
    response = await client.post(f'{BASE}/tickets/{tid}/survey', headers=headers.get(role, {}))
    assert response.status_code == expected
    if expected == 200:
        assert set(response.json()) == {'delivery_status', 'expires_at', 'answered_at', 'revoked_at'}


async def test_missing_mail_preserves_resolution_and_can_retry(setup, monkeypatch):
    client, headers, _ = setup
    monkeypatch.setattr(get_settings(), 'smtp_host', '')
    tid, token = await prepared(setup)
    assert token is None
    detail = (await client.get(f'{BASE}/tickets/{tid}', headers=headers['support'])).json()
    assert detail['status'] == 'resolved' and detail['survey']['delivery_status'] == 'not_configured'
    monkeypatch.setattr(get_settings(), 'smtp_host', 'localhost')
    assert (await client.post(f'{BASE}/tickets/{tid}/survey', headers=headers['support'])).json()['delivery_status'] == 'sent'


async def test_mail_retries_without_network(setup, monkeypatch):
    _, _, factory = setup
    await prepared(setup)
    def fail(_):
        raise RuntimeError('Simulación sin conexión externa')
    monkeypatch.setattr(ticket_surveys, 'send_survey', fail)
    for attempt in range(5):
        assert await ticket_surveys.deliver_pending()
        async with factory() as db:
            row = await db.scalar(select(models.TicketSurvey))
            assert row.attempts == attempt + 1
            row.next_attempt_at = now_utc()
            await db.commit()
    async with factory() as db:
        row = await db.scalar(select(models.TicketSurvey))
        assert row.delivery_status == 'failed' and row.payload_encrypted is None


async def test_fictitious_directory_address_never_queues_email(setup,monkeypatch):
    client, headers, factory = setup
    async with factory() as db:
        account = models.AppAccount(full_name='Ejemplo autorizado', email='example@gmail.com', is_active=True)
        db.add(account); await db.flush()
        ticket = models.Ticket(number=9001, subject='Caso del directorio', description='Ejemplo ficticio',
            requester_name=account.full_name, requester_email=account.email, requester_user_id=account.id,
            category='other', priority='medium', status='open', channel='console')
        db.add(ticket); await db.flush(); tid = str(ticket.id); await db.commit()
    assert (await client.patch(f'{BASE}/tickets/{tid}', headers=headers['support'], json={'status': 'resolved'})).status_code == 200
    detail = (await client.get(f'{BASE}/tickets/{tid}', headers=headers['support'])).json()
    assert detail['survey']['delivery_status'] == 'demo_recipient'
    sent=[];monkeypatch.setattr(ticket_surveys,'send_survey',lambda payload:sent.append(payload))
    assert (await client.post(f'{BASE}/tickets/{tid}/survey',headers=headers['support'])).json()['delivery_status']=='demo_recipient'
    assert sent==[]
    assert not await ticket_surveys.deliver_pending()


async def test_targeted_delivery_leaves_other_surveys_queued(setup, monkeypatch):
    _, _, factory = setup
    other_id, _ = await prepared(setup)
    target_id, _ = await prepared(setup)
    sent = []
    monkeypatch.setattr(ticket_surveys, 'send_survey', lambda payload: sent.append(payload))
    assert not await ticket_surveys.deliver_pending(ticket_id=UUID(target_id), recipient='another@example.org')
    assert await ticket_surveys.deliver_pending(ticket_id=UUID(target_id), recipient='solicitante@example.org')
    assert len(sent) == 1
    async with factory() as db:
        rows = {str(row.ticket_id): row.delivery_status for row in await db.scalars(select(models.TicketSurvey))}
        assert rows == {other_id: 'queued', target_id: 'sent'}


async def app_recipient_ticket(setup):
    client,headers,factory=setup
    async with factory() as db:
        account=models.AppAccount(full_name='Persona registrada desde la app',email='persona@example.org',is_active=True)
        db.add(account);await db.flush()
        db.add(models.AppPreviewAccess(user_id=account.id,password_hash='hash-de-prueba',failed_attempts=0))
        ticket=models.Ticket(number=9100,subject='Consulta desde la app',description='Solicitud de prueba',
            requester_user_id=account.id,requester_name=account.full_name,requester_email=account.email,
            category='other',priority='medium',status='open',channel='app')
        db.add(ticket);await db.flush();tid=str(ticket.id);account_id=account.id;await db.commit()
    result=await client.patch(f'{BASE}/tickets/{tid}',headers=headers['support'],json={'status':'resolved'})
    assert result.status_code==200,result.text
    return tid,account_id


async def test_app_registered_account_can_receive_survey_and_explicit_retry_recovers_old_block(setup,monkeypatch):
    client,headers,factory=setup
    tid,_=await app_recipient_ticket(setup)
    async with factory() as db:
        row=await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id==UUID(tid)))
        assert row.delivery_status=='queued' and row.payload_encrypted
        # Estado anterior al ajuste: el botón debe permitir recuperarlo sin tocar el ticket.
        row.delivery_status='demo_recipient';row.payload_encrypted=None;await db.commit()
    sent=[];monkeypatch.setattr(ticket_surveys,'send_survey',lambda payload:sent.append(payload))
    response=await client.post(f'{BASE}/tickets/{tid}/survey',headers=headers['support'])
    assert response.status_code==200 and response.json()['delivery_status']=='sent'
    assert len(sent)==1 and sent[0]['email']=='persona@example.org'
    assert (await client.post(f'{BASE}/tickets/{tid}/survey',headers=headers['support'])).json()['delivery_status']=='sent'
    assert len(sent)==1
    token=parse_qs(urlsplit(sent[0]['url']).fragment)['token'][0]
    answered=await client.post(f'{BASE}/surveys/answer',json={'token':token,'score':5,'resolution':'yes'})
    assert answered.status_code==200
    async with factory() as db:
        assert (await db.get(models.Ticket,UUID(tid))).csat_score==5


@pytest.mark.parametrize('change,expected',[('inactive','recipient_unavailable'),('email','recipient_unavailable'),('no_access','demo_recipient')])
async def test_delivery_rechecks_recipient_before_mail(setup,monkeypatch,change,expected):
    _,_,factory=setup
    tid,account_id=await app_recipient_ticket(setup)
    async with factory() as db:
        account=await db.get(models.AppAccount,account_id)
        if change=='inactive':account.is_active=False
        if change=='email':account.email='nuevo@example.org'
        if change=='no_access':await db.delete(await db.get(models.AppPreviewAccess,account_id))
        await db.commit()
    sent=[];monkeypatch.setattr(ticket_surveys,'send_survey',lambda payload:sent.append(payload))
    assert await ticket_surveys.deliver_pending(ticket_id=UUID(tid))
    assert sent==[]
    async with factory() as db:
        row=await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id==UUID(tid)))
        assert row.delivery_status==expected and row.payload_encrypted is None


async def test_survey_button_delivers_only_its_ticket_with_worker_disabled(setup,monkeypatch):
    client,headers,factory=setup
    other_id,_=await prepared(setup)
    target_id,_=await prepared(setup)
    monkeypatch.setattr(get_settings(),'mail_worker_enabled',False)
    sent=[];monkeypatch.setattr(ticket_surveys,'send_survey',lambda payload:sent.append(payload))
    response=await client.post(f'{BASE}/tickets/{target_id}/survey',headers=headers['support'])
    assert response.json()['delivery_status']=='sent' and len(sent)==1
    async with factory() as db:
        states={str(row.ticket_id):row.delivery_status for row in await db.scalars(select(models.TicketSurvey))}
        assert states=={other_id:'queued',target_id:'sent'}
