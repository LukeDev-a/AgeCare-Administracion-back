"""Misma encuesta por sesión propia o enlace; sin mensajes ni proveedores reales."""
import json
from datetime import timedelta
from urllib.parse import parse_qs,urlsplit
from uuid import UUID
import pytest
from sqlalchemy import select,func
from app import models,ticket_surveys
from app.account_security import decrypt
from app.config import get_settings
from app.security import now_utc
from tests.test_app_preview import preview,registration
from tests.test_caregiver_applications import staff
from tests.test_app_support import body

BASE='/api/v1/admin/support'

async def prepared(preview):
    client,factory=preview
    person,own=await registration(client)
    support=await staff(factory,'support')
    created=await client.post(BASE+'/tickets',headers=own,json=body())
    assert created.status_code==201
    tid=created.json()['id']
    assert (await client.patch(BASE+'/tickets/'+tid,headers=support,json={'status':'resolved'})).status_code==200
    detail=(await client.get(BASE+'/tickets/'+tid,headers=own)).json()
    async with factory() as db:
        row=await db.scalar(select(models.TicketSurvey))
        token=parse_qs(urlsplit(json.loads(decrypt(row.payload_encrypted))['url']).fragment)['token'][0] if row.payload_encrypted else None
    return client,factory,own,support,tid,detail,token

def answer(detail):
    return {'score':5,'resolution':'yes','comment':'Buena atención.','expires_at':detail['survey']['expires_at']}

@pytest.mark.asyncio
@pytest.mark.parametrize('first',['app','email'])
async def test_one_survey_shared_between_app_and_email(preview,first):
    client,factory,own,support,tid,detail,token=await prepared(preview)
    assert detail['survey']['status']=='available'
    assert set(detail['survey'])=={'status','expires_at','answered_at','score','resolution','comment'}
    for secret in ['token_hash','payload_encrypted','delivery_status','requester_email']:
        assert secret not in str(detail)
    payload=answer(detail)
    async def app_answer():return await client.post(BASE+'/tickets/'+tid+'/survey',headers=own,json=payload)
    async def email_answer():return await client.post(BASE+'/surveys/answer',json={'token':token,**{k:v for k,v in payload.items() if k!='expires_at'}})
    first_call,second_call=(app_answer,email_answer) if first=='app' else (email_answer,app_answer)
    first_response=await first_call()
    assert first_response.status_code==200,first_response.text
    assert (await second_call()).status_code==409
    app_detail=(await client.get(BASE+'/tickets/'+tid,headers=own)).json()['survey']
    assert app_detail['status']=='answered' and app_detail['score']==5 and app_detail['resolution']=='yes'
    console=(await client.get(BASE+'/tickets/'+tid,headers=support)).json()
    assert console['csat']['score']==5 and console['csat']['comment']=='Buena atención.'
    assert (await client.post(BASE+'/surveys/inspect',json={'token':token})).json()['answered'] is True
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.TicketSurvey))==1
        assert await db.scalar(select(func.count()).select_from(models.AuditLog).where(models.AuditLog.action=='ticket.survey_answer'))==1
        row=await db.scalar(select(models.TicketSurvey));assert row.payload_encrypted is None
        event=await db.scalar(select(models.AuditLog).where(models.AuditLog.action=='ticket.survey_answer'))
        if first=='app':assert event.event_metadata['origin']=='application'
    summary=(await client.get(BASE+'/summary',headers=support)).json()
    assert summary['csat_count']==1 and summary['csat_avg']==5

@pytest.mark.asyncio
async def test_app_ownership_authentication_and_cannot_answer_as_staff(preview):
    client,_,own,support,tid,detail,_=await prepared(preview)
    _,foreign=await registration(client,'ajena@example.com')
    path=BASE+'/tickets/'+tid+'/survey';payload=answer(detail)
    assert (await client.post(path,headers=foreign,json=payload)).status_code==404
    assert (await client.post(path,json=payload)).status_code==401
    assert (await client.post(path,headers=support,json=payload)).status_code==422
    analyst=await staff(preview[1],'analyst')
    assert (await client.post(path,headers=analyst)).status_code==403
    assert (await client.post(path,headers=own)).status_code==422
    assert (await client.get(BASE+'/tickets/'+tid,headers=foreign)).status_code==404

@pytest.mark.asyncio
@pytest.mark.parametrize('changes',[{'score':0},{'score':6},{'score':True},{'resolution':'maybe'},
    {'comment':'x'*1001},{'token':'x'*64},{'internal':True},{'expires_at':None}])
async def test_app_survey_same_validation_as_public_form(preview,changes):
    client,_,own,_,tid,detail,_=await prepared(preview)
    response=await client.post(BASE+'/tickets/'+tid+'/survey',headers=own,json={**answer(detail),**changes})
    assert response.status_code==422
    assert (await client.get(BASE+'/tickets/'+tid,headers=own)).json()['survey']['status']=='available'

@pytest.mark.asyncio
async def test_app_survey_available_even_when_email_is_not_configured(preview,monkeypatch):
    monkeypatch.setattr(get_settings(),'smtp_host','')
    client,_,own,support,tid,detail,token=await prepared(preview)
    assert token is None and detail['survey']['status']=='available'
    assert (await client.post(BASE+'/tickets/'+tid+'/survey',headers=own,json=answer(detail))).status_code==200
    console=(await client.get(BASE+'/tickets/'+tid,headers=support)).json()
    assert console['csat']['score']==5

@pytest.mark.asyncio
async def test_expiration_reopening_and_new_issue_do_not_accept_stale_form(preview):
    client,factory,own,support,tid,detail,_=await prepared(preview)
    path=BASE+'/tickets/'+tid
    stale=answer(detail)
    async with factory() as db:
        row=await db.scalar(select(models.TicketSurvey));row.expires_at=now_utc()-timedelta(seconds=1);await db.commit()
    assert (await client.get(path,headers=own)).json()['survey']['status']=='expired'
    assert (await client.post(path+'/survey',headers=own,json=stale)).status_code==422
    assert (await client.patch(path,headers=support,json={'status':'in_progress'})).status_code==200
    assert (await client.get(path,headers=own)).json()['survey']['status']=='unavailable'
    assert (await client.post(path+'/survey',headers=own,json=stale)).status_code==422
    assert (await client.patch(path,headers=support,json={'status':'resolved'})).status_code==200
    assert (await client.post(path+'/survey',headers=own,json=stale)).status_code==409
    fresh=(await client.get(path,headers=own)).json()
    assert (await client.post(path+'/survey',headers=own,json=answer(fresh))).status_code==200
    assert (await client.patch(path,headers=support,json={'status':'closed'})).status_code==200
    assert (await client.get(path,headers=own)).json()['survey']['status']=='answered'

@pytest.mark.asyncio
async def test_closed_survey_is_answerable_but_deactivated_account_is_rejected(preview):
    client,factory,own,support,tid,detail,_=await prepared(preview)
    path=BASE+'/tickets/'+tid
    assert (await client.patch(path,headers=support,json={'status':'closed'})).status_code==200
    assert (await client.get(path,headers=own)).json()['survey']['status']=='available'
    async with factory() as db:
        ticket=await db.get(models.Ticket,UUID(tid));person=await db.get(models.AppAccount,ticket.requester_user_id)
        person.is_active=False;await db.commit()
    assert (await client.post(path+'/survey',headers=own,json=answer(detail))).status_code==401
