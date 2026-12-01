from uuid import uuid4,UUID
import pytest
from sqlalchemy import select,func
from app import models
from app.analytics_models import AnalyticsAccount,UsageAccount
from app.config import get_settings
from app.unified_analytics import refresh_unified
from tests.test_app_preview import preview,registration,BASE,PASSWORD
from tests.test_caregiver_applications import payload
from app.security import create_access_token

async def setup(preview,monkeypatch):
    monkeypatch.setattr(get_settings(),'encryption_key','MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    client,factory=preview
    family,fh=await registration(client,'familiar@example.com')
    caregiver,ch=await registration(client,'cuidadora@example.com')
    stranger,sh=await registration(client,'tercera@example.com')
    first=(await client.post(BASE+'/patients',headers=fh,json={'full_name':'José Ramírez','request_id':str(uuid4())})).json()
    second=(await client.post(BASE+'/patients',headers=fh,json={'full_name':'Pedro Silva','request_id':str(uuid4())})).json()
    profile=(await client.post(BASE+'/caregiver-profile',headers=ch,json=payload())).json()['profile']
    async with factory() as db:
        stored=await db.get(models.CaregiverProfile,UUID(profile['caregiver_id']))
        stored.status='approved';stored.certifications_verified=True
        for cert in (await db.scalars(select(models.CaregiverCertificate))).all():cert.verified=True
        await db.commit()
    body={'caregiver_id':profile['caregiver_id'],'patient_id':first['patient_id'],
        'request_id':str(uuid4()),'message':'Buscamos apoyo de acompañamiento por las tardes.','confirmed':True}
    return client,factory,family,fh,caregiver,ch,stranger,sh,first,second,profile,body

@pytest.mark.asyncio
async def test_acceptance_shared_membership_console_visibility_and_isolation(preview,monkeypatch):
    client,factory,family,fh,caregiver,ch,_,sh,first,second,profile,body=await setup(preview,monkeypatch)
    public=await client.get('/api/v1/admin/marketplace/caregivers',params={'caregiver_id':profile['caregiver_id']})
    assert public.json()['items'][0]['accepts_requests']
    sent=await client.post(BASE+'/care-requests',headers=fh,json=body)
    assert sent.status_code==201,sent.text
    item=sent.json();path=BASE+'/care-requests/'+item['id']
    assert (await client.post(BASE+'/care-requests',headers=fh,json=body)).json()==item
    assert (await client.get(BASE+'/patients',headers=ch)).json()['items']==[]
    assert (await client.get(BASE+'/care-requests',headers=sh)).json()['items']==[]
    incoming=(await client.get(BASE+'/care-requests',headers=ch)).json()['items'][0]
    assert incoming['direction']=='received' and incoming['can_decide']
    decision={'decision':'accepted','version':1,'confirmed':True}
    assert (await client.patch(path,headers=sh,json=decision)).status_code==404
    assert (await client.patch(path,headers=fh,json=decision)).status_code==404
    assert (await client.patch(path,headers=ch,json={**decision,'version':2})).status_code==409
    assert (await client.patch(path,headers=ch,json={**decision,'confirmed':False})).status_code==422
    accepted=await client.patch(path,headers=ch,json=decision)
    assert accepted.status_code==200,accepted.text
    assert accepted.json()['status']=='accepted'
    assert (await client.patch(path,headers=ch,json=decision)).status_code==200
    assert (await client.patch(path,headers=ch,json={**decision,'decision':'rejected'})).status_code==409
    own=(await client.get(BASE+'/patients',headers=ch)).json()['items']
    assert len(own)==1 and own[0]['patient_id']==first['patient_id']
    assert own[0]['role']=='caregiver' and own[0]['is_owner'] is False
    assert 'email' not in str(own[0]['access'])
    assert {r['role'] for r in own[0]['circle']}=={'family','caregiver'}
    assert (await client.get(BASE+'/me',headers=ch)).json()['memberships'][0]['role']=='caregiver'
    async with factory() as db:
        admin=models.AdminUser(full_name='Administrador de prueba',email='admin.circulo@example.com',role='admin',is_active=True,mfa_enabled=True)
        db.add(admin);await db.commit()
        admin_headers={'Authorization':'Bearer '+create_access_token(admin.id,'admin',mfa_verified=True)}
    console_patient=await client.get('/api/v1/admin/patients/'+first['patient_id'],headers=admin_headers)
    assert console_patient.status_code==200,console_patient.text
    assert {(row['user_id'],row['role'],row['is_owner']) for row in console_patient.json()['members']}=={
        (family['user']['user_id'],'family',True),(caregiver['user']['user_id'],'caregiver',False)}
    console_user=await client.get('/api/v1/admin/end-users/'+caregiver['user']['user_id'],headers=admin_headers)
    assert console_user.status_code==200 and console_user.json()['roles']==['caregiver']
    other=next(p for p in (await client.get(BASE+'/patients',headers=fh)).json()['items'] if p['patient_id']==second['patient_id'])
    assert len(other['circle'])==1
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==3
        assert await db.scalar(select(func.count()).select_from(models.AppPatient))==2
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==3
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==0
        from app.routers.end_users import user_detail
        account=await db.get(models.AppAccount,UUID(caregiver['user']['user_id']))
        console=await user_detail(db,account)
        assert console.roles==['caregiver'] and str(console.memberships[0].patient_id)==first['patient_id']
        assert (await db.get(AnalyticsAccount,account.id)).profile=='caregiver'
        assert (await db.get(UsageAccount,account.id)).profile=='caregiver'
        await refresh_unified(db);await db.commit()
        assert {'app_preview.care_request','app_preview.care_decide'} <= set((await db.scalars(select(models.AuditLog.action))).all())

@pytest.mark.asyncio
async def test_rejection_no_link_and_ownership_and_pending_retries(preview,monkeypatch):
    client,factory,_,fh,_,ch,_,sh,first,second,profile,body=await setup(preview,monkeypatch)
    assert (await client.post(BASE+'/care-requests',headers=sh,json=body)).status_code==404
    assert (await client.post(BASE+'/care-requests',headers=fh,json={**body,'confirmed':False})).status_code==422
    assert (await client.post(BASE+'/care-requests',headers=fh,json={**body,'requester_id':str(uuid4())})).status_code==422
    sent=(await client.post(BASE+'/care-requests',headers=fh,json=body)).json()
    assert (await client.post(BASE+'/care-requests',headers=fh,json={**body,'message':'Otra solicitud distinta'})).status_code==409
    assert (await client.post(BASE+'/care-requests',headers=fh,json={**body,'request_id':str(uuid4())})).status_code==409
    result=await client.patch(BASE+'/care-requests/'+sent['id'],headers=ch,json={'decision':'rejected','version':1,'confirmed':True})
    assert result.status_code==200 and result.json()['status']=='rejected'
    assert (await client.get(BASE+'/patients',headers=ch)).json()['items']==[]
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==2

@pytest.mark.asyncio
async def test_accept_rechecks_suspension_and_existing_roles_without_overwrite(preview,monkeypatch):
    client,factory,_,fh,caregiver,ch,_,_,first,second,profile,body=await setup(preview,monkeypatch)
    sent=(await client.post(BASE+'/care-requests',headers=fh,json=body)).json()
    path=BASE+'/care-requests/'+sent['id'];decision={'decision':'accepted','version':1,'confirmed':True}
    async with factory() as db:
        stored=await db.get(models.CaregiverProfile,UUID(profile['caregiver_id']));stored.status='suspended';await db.commit()
    assert (await client.patch(path,headers=ch,json=decision)).status_code==409
    async with factory() as db:
        stored=await db.get(models.CaregiverProfile,UUID(profile['caregiver_id']));stored.status='approved'
        db.add(models.AppMembership(patient_id=UUID(first['patient_id']),user_id=UUID(caregiver['user']['user_id']),role='family',is_owner=False));await db.commit()
    assert (await client.patch(path,headers=ch,json=decision)).status_code==409
    async with factory() as db:
        row=await db.scalar(select(models.AppMembership).where(models.AppMembership.user_id==UUID(caregiver['user']['user_id'])))
        assert row.role=='family' and not row.is_owner
        assert (await db.get(models.CareRequest,UUID(sent['id']))).status=='pending'

@pytest.mark.asyncio
async def test_accept_failure_rolls_back_request_and_membership(preview,monkeypatch):
    client,factory,_,fh,caregiver,ch,_,_,first,second,profile,body=await setup(preview,monkeypatch)
    sent=(await client.post(BASE+'/care-requests',headers=fh,json=body)).json()
    from app import care_requests
    async def failure(*args,**kwargs):raise RuntimeError('Test audit failure')
    monkeypatch.setattr(care_requests,'audit',failure)
    with pytest.raises(RuntimeError):
        await client.patch(BASE+'/care-requests/'+sent['id'],headers=ch,json={'decision':'accepted','version':1,'confirmed':True})
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==2
        assert (await db.get(models.CareRequest,UUID(sent['id']))).status=='pending'
        assert (await db.get(AnalyticsAccount,UUID(caregiver['user']['user_id']))).profile=='family'


@pytest.mark.asyncio
async def test_options_scope_current_links_pending_and_self_profile(preview, monkeypatch):
    client, factory, _, fh, caregiver, ch, _, sh, first, second, profile, body = await setup(preview, monkeypatch)
    path = BASE + '/care-requests'
    params = {'caregiver_id': profile['caregiver_id']}
    assert (await client.get(path, params=params)).status_code == 401
    own = (await client.get(path, params=params, headers=ch)).json()['request_options']
    assert own['state'] == 'own_profile' and own['eligible_patients'] == []
    stranger = (await client.get(path, params=params, headers=sh)).json()['request_options']
    assert stranger['state'] == 'no_patients'
    assert first['patient_id'] not in str(stranger) and second['patient_id'] not in str(stranger)
    options = (await client.get(path, params=params, headers=fh)).json()['request_options']
    assert options['state'] == 'available' and len(options['eligible_patients']) == 2
    sent = (await client.post(path, headers=fh, json=body)).json()
    options = (await client.get(path, params=params, headers=fh)).json()['request_options']
    assert [p['patient_id'] for p in options['pending_patients']] == [first['patient_id']]
    assert [p['patient_id'] for p in options['eligible_patients']] == [second['patient_id']]
    result = await client.patch(path + '/' + sent['id'], headers=ch,
        json={'decision': 'accepted', 'version': 1, 'confirmed': True})
    assert result.status_code == 200
    options = (await client.get(path, params=params, headers=fh)).json()['request_options']
    assert [p['patient_id'] for p in options['linked_patients']] == [first['patient_id']]
    assert [p['patient_id'] for p in options['eligible_patients']] == [second['patient_id']]
    # Un vínculo ya existente, aunque no venga de una solicitud, tampoco es elegible.
    async with factory() as db:
        db.add(models.AppMembership(patient_id=UUID(second['patient_id']), user_id=UUID(caregiver['user']['user_id']),
            role='caregiver', is_owner=False))
        await db.commit()
    options = (await client.get(path, params=params, headers=fh)).json()['request_options']
    assert options['state'] == 'linked' and options['eligible_patients'] == []
    assert len(options['linked_patients']) == 2
    repeated = await client.post(path, headers=fh, json={**body, 'request_id': str(uuid4())})
    assert repeated.status_code == 409 and repeated.json()['error']['code'] == 'ALREADY_LINKED'
