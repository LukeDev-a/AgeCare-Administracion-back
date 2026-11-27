import json
from datetime import timedelta
from uuid import uuid4,UUID
import pytest
from httpx import ASGITransport,AsyncClient
from sqlalchemy import select,func
from app import models,preview_invitations as invites
from app.account_security import decrypt
from app.config import get_settings
from app.main import app
from app.security import now_utc,as_utc,hash_refresh
from tests.test_app_preview import preview,registration,BASE,PASSWORD


async def setup(preview,monkeypatch):
    client,factory=preview
    monkeypatch.setattr(get_settings(),'app_preview_invite_worker_enabled',True)
    monkeypatch.setattr(invites,'ensure_mail_configured',lambda:None)
    created,headers=await registration(client)
    patient=(await client.post(BASE+'/patients',headers=headers,json={'full_name':'José Ramírez','request_id':str(uuid4())})).json()
    return client,factory,created,headers,patient


async def invitation(client,factory,headers,patient,*,email='jose@example.com',request_id=None):
    body=dict(email=email,request_id=request_id or str(uuid4()),confirmed=True)
    response=await client.post(BASE+f"/patients/{patient['patient_id']}/access",headers=headers,json=body)
    assert response.status_code==200,response.text
    async with factory() as db:
        row=await db.scalar(select(models.AppPreviewInvitation).order_by(models.AppPreviewInvitation.created_at.desc()))
        token=json.loads(decrypt(row.payload_encrypted))['url'].split('token=')[1]
        assert token not in response.text and row.token_hash==hash_refresh(token)
        return token,row.id,body


@pytest.mark.asyncio
async def test_invite_deliver_activate_same_patient_and_independent_login(preview,monkeypatch):
    client,factory,parent,headers,patient=await setup(preview,monkeypatch)
    assert (await client.post(BASE+'/subscription',headers=headers,json={'plan':'gold','price':1000,'version':1,'confirmed':True})).status_code==200
    token,key,_=await invitation(client,factory,headers,patient)
    sent=[]
    monkeypatch.setattr(invites,'send',lambda payload:sent.append(payload))
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==1
        assert await invites.deliver(db)
        await db.commit()
        row=await db.get(models.AppPreviewInvitation,key)
        assert row.delivery_status=='sent' and row.payload_encrypted is None
    assert len(sent)==1 and sent[0]['email']=='jose@example.com'
    info=await client.post(BASE+'/invitations/inspect',json={'token':token})
    assert info.json()['full_name']=='José Ramírez'
    result=await client.post(BASE+'/invitations/accept',json={'token':token,'password':PASSWORD})
    assert result.status_code==201,result.text
    assert 'access_token' not in result.json()  # No sustituye la sesión del familiar.
    assert (await client.post(BASE+'/invitations/accept',json={'token':token,'password':PASSWORD})).status_code==422
    elder=(await client.post(BASE+'/login',json={'email':'jose@example.com','password':PASSWORD})).json()
    assert elder['user']['memberships']==[dict(patient_id=patient['patient_id'],patient_name='José Ramírez',role='elder')]
    adult_headers={'Authorization':'Bearer '+elder['access_token']}
    assert (await client.get(BASE+'/plans',headers=adult_headers)).json()['subscription'] is None
    assert (await client.get(BASE+'/me',headers=headers)).json()['memberships'][0]['role']=='family'
    assert (await client.get(BASE+'/patients',headers=headers)).json()['items'][0]['access']['state']=='enabled'
    assert (await client.post(BASE+'/patients',headers=adult_headers,json={'full_name':'Otro','request_id':str(uuid4())})).status_code==403
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppPatient))==1
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==2
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==2
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==1
        assert await db.scalar(select(func.count()).select_from(models.PaymentCharge))==1
        parent_link=await db.scalar(select(models.AppMembership).where(models.AppMembership.user_id==UUID(parent['user']['user_id'])))
        assert parent_link.role=='family' and parent_link.is_owner
        contents=str([(r.before,r.after) for r in (await db.scalars(select(models.AuditLog))).all()])
        assert token not in contents and PASSWORD not in contents


@pytest.mark.asyncio
async def test_owner_scope_confirmation_and_existing_email(preview,monkeypatch):
    client,factory,parent,headers,patient=await setup(preview,monkeypatch)
    _,other=await registration(client,'otra@example.com')
    path=BASE+f"/patients/{patient['patient_id']}/access"
    body=dict(email='jose@example.com',request_id=str(uuid4()),confirmed=True)
    assert (await client.post(path,json=body)).status_code==401
    assert (await client.post(path,headers=other,json=body)).status_code==404
    assert (await client.post(path,headers=headers,json={**body,'confirmed':False})).status_code==422
    assert (await client.post(path,headers=headers,json={**body,'email':'persona@example.com'})).status_code==409
    assert (await client.post(path,headers=headers,json={**body,'role':'admin'})).status_code==422
    monkeypatch.setattr(get_settings(),'app_preview_invite_worker_enabled',False)
    assert (await client.post(path,headers=headers,json=body)).status_code==503
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppPreviewInvitation))==0


@pytest.mark.asyncio
async def test_idempotency_resend_revocation_and_expiration(preview,monkeypatch):
    client,factory,parent,headers,patient=await setup(preview,monkeypatch)
    token,key,body=await invitation(client,factory,headers,patient)
    path=BASE+f"/patients/{patient['patient_id']}/access"
    assert (await client.post(path,headers=headers,json=body)).status_code==200
    assert (await client.post(path,headers=headers,json={**body,'email':'otro@example.com'})).status_code==409
    assert (await client.post(path,headers=headers,json={**body,'request_id':str(uuid4())})).status_code==429
    at=now_utc()+timedelta(seconds=61)
    monkeypatch.setattr(invites,'now_utc',lambda:at)
    newer,new_key,_=await invitation(client,factory,headers,patient)
    assert key!=new_key and token!=newer
    assert (await client.post(BASE+'/invitations/inspect',json={'token':token})).status_code==422
    async with factory() as db:
        old=await db.get(models.AppPreviewInvitation,key)
        assert old.revoked_at and old.payload_encrypted is None
        row=await db.get(models.AppPreviewInvitation,new_key)
        row.expires_at=at-timedelta(seconds=1)
        await db.commit()
    assert (await client.post(BASE+'/invitations/accept',json={'token':newer,'password':PASSWORD})).status_code==422


@pytest.mark.asyncio
async def test_delivery_retries_and_never_sends_revoked_or_expired(preview,monkeypatch):
    client,factory,parent,headers,patient=await setup(preview,monkeypatch)
    _,key,_=await invitation(client,factory,headers,patient)
    def failed(payload):
        raise RuntimeError('private provider details')
    monkeypatch.setattr(invites,'send',failed)
    async with factory() as db:
        for _ in range(5):
            row=await db.get(models.AppPreviewInvitation,key)
            row.next_attempt_at=now_utc()-timedelta(seconds=1)
            assert await invites.deliver(db)
        await db.commit()
        assert row.delivery_status=='failed' and row.payload_encrypted is None
        row.delivery_status='queued'; row.expires_at=now_utc()-timedelta(seconds=1)
        row.next_attempt_at=now_utc()-timedelta(seconds=1)
        assert await invites.deliver(db)
        assert row.delivery_status=='cancelled'


@pytest.mark.asyncio
async def test_accept_rejects_email_claimed_after_invitation(preview,monkeypatch):
    client,factory,parent,headers,patient=await setup(preview,monkeypatch)
    token,_,_=await invitation(client,factory,headers,patient)
    await registration(client,'jose@example.com')
    assert (await client.post(BASE+'/invitations/accept',json={'token':token,'password':PASSWORD})).status_code==409
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==1


@pytest.mark.asyncio
async def test_accept_audit_failure_rolls_back_account_link_and_token_use(preview,monkeypatch):
    client,factory,parent,headers,patient=await setup(preview,monkeypatch)
    token,key,_=await invitation(client,factory,headers,patient)
    async def broken(*args,**kwargs):
        raise RuntimeError('audit unavailable')
    monkeypatch.setattr(invites,'audit',broken)
    async with AsyncClient(transport=ASGITransport(app=app,raise_app_exceptions=False),base_url='http://localhost:8000') as safe:
        response=await safe.post(BASE+'/invitations/accept',json={'token':token,'password':PASSWORD})
        assert response.status_code==500
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==1
        assert await db.scalar(select(func.count()).select_from(models.AppPreviewAccess))==1
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==1
        assert (await db.get(models.AppPreviewInvitation,key)).accepted_at is None
