from uuid import UUID,uuid4
import pytest
from sqlalchemy import select,func
from app import models
from app.config import get_settings
from app.analytics_models import UsageAccount
from tests.test_app_preview import preview,registration,BASE
from tests.test_caregiver_applications import payload,staff

CAT='/api/v1/admin/marketplace/caregivers'

async def setup(preview,monkeypatch):
    monkeypatch.setattr(get_settings(),'encryption_key','MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    client,factory=preview
    family,fh=await registration(client,'family.med@example.com')
    doctor,dh=await registration(client,'doctor.med@example.com')
    stranger,sh=await registration(client,'other.med@example.com')
    patient=(await client.post(BASE+'/patients',headers=fh,json={'full_name':'José Ramírez','request_id':str(uuid4())})).json()
    data={**payload(),'profession':'doctor','registration_number':'MED-1234','specialties':['Medicina general']}
    profile=(await client.post(BASE+'/caregiver-profile',headers=dh,json=data)).json()['profile']
    admin=await staff(factory,'admin')
    async with factory() as db:
        reviewer=await db.scalar(select(models.AdminUser).where(models.AdminUser.role=='admin'))
        reviewer.mfa_enabled=True
        await db.commit()
    return client,factory,fh,dh,sh,patient,profile,admin,doctor,data

async def approve(client,profile,admin):
    path=CAT+'/'+profile['caregiver_id']
    files=(await client.get(path+'/certificates',headers=admin)).json()['items']
    result=await client.patch(path,headers=admin,json={'certificate_id':files[0]['id'],'certificate_version':1,
        'certificate_verified':True,'verification_confirmed':True,'verification_note':'Documento ficticio revisado para prueba.'})
    assert result.status_code==200,result.text
    current=result.json()
    approved=await client.patch(path,headers=admin,json={'status':'approved','profile_version':current['version'],'decision_confirmed':True})
    assert approved.status_code==200,approved.text
    return approved.json()

@pytest.mark.asyncio
async def test_medical_review_consent_shared_circle_and_audit(preview,monkeypatch):
    client,factory,fh,dh,sh,patient,profile,admin,doctor,data=await setup(preview,monkeypatch)
    path=CAT+'/'+profile['caregiver_id']
    assert profile['profession']=='doctor' and profile['status']=='pending'
    assert (await client.post(BASE+'/caregiver-profile',headers=dh,json=data)).json()['profile']==profile
    assert (await client.get(CAT,params={'profession':'doctor'})).json()['total']==0
    assert (await client.get(BASE+'/patients',headers=dh)).json()['items']==[]
    for role in ('editor','support','moderator','analyst'):
        headers=await staff(factory,role)
        assert (await client.patch(path,headers=headers,json={'status':'approved'})).status_code==403
        assert (await client.get(path+'/certificates',headers=headers)).status_code==403
    decision={'status':'approved','profile_version':1,'decision_confirmed':True}
    assert (await client.patch(path,headers=admin,json={**decision,'decision_confirmed':False})).status_code==422
    assert (await client.patch(path,headers=admin,json={**decision,'profile_version':2})).status_code==409
    assert (await client.patch(path,headers=admin,json=decision)).status_code==409
    approved=await approve(client,profile,admin)
    public=(await client.get(CAT,params={'profession':'doctor'})).json()['items']
    assert len(public)==1 and public[0]['profession']=='doctor'
    assert not {'registration_number','internal_note','email','version','certificates'} & public[0].keys()
    assert (await client.get(CAT)).json()['total']==0 # no mezclar con cuidadoras
    body={'caregiver_id':profile['caregiver_id'],'patient_id':patient['patient_id'],'request_id':str(uuid4()),
          'message':'Solicitamos acompañamiento médico para esta ficha.','confirmed':True}
    assert (await client.post(BASE+'/care-requests',headers=sh,json=body)).status_code==404
    sent=(await client.post(BASE+'/care-requests',headers=fh,json=body)).json()
    assert sent['profession']=='doctor'
    request_path=BASE+'/care-requests/'+sent['id']
    accept={'decision':'accepted','confirmed':True,'version':1}
    assert (await client.patch(request_path,headers=fh,json=accept)).status_code==404
    assert (await client.get(BASE+'/patients',headers=dh)).json()['items']==[]
    assert (await client.patch(request_path,headers=dh,json=accept)).status_code==200
    assert (await client.patch(request_path,headers=dh,json=accept)).status_code==200
    circle=(await client.get(BASE+'/patients',headers=dh)).json()['items'][0]
    assert circle['role']=='doctor' and not circle['is_owner']
    assert {r['role'] for r in circle['circle']}=={'doctor','family'}
    console=await client.get('/api/v1/admin/patients/'+patient['patient_id'],headers=admin)
    assert {r['role'] for r in console.json()['members']}=={'doctor','family'}
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==2
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==0
        account_id=UUID(doctor['user']['user_id'])
        assert (await db.get(UsageAccount,account_id)).profile=='doctor'
        events=(await db.scalars(select(models.AuditLog).where(models.AuditLog.action=='app_preview.care_decide'))).all()
        assert events[-1].event_metadata['origin']=='application'
        assert events[-1].after['role']=='doctor'
    # Suspender impide nuevas solicitudes y oculta el catálogo sin borrar vínculos previos.
    suspended=await client.patch(path,headers=admin,json={'status':'suspended','reason':'Revisión administrativa pendiente.',
        'profile_version':approved['version'],'decision_confirmed':True})
    assert suspended.status_code==200,suspended.text
    assert (await client.get(CAT,params={'profession':'doctor'})).json()['total']==0

@pytest.mark.asyncio
async def test_medical_rejection_registration_and_isolation(preview,monkeypatch):
    client,factory,fh,dh,sh,patient,profile,admin,doctor,data=await setup(preview,monkeypatch)
    path=CAT+'/'+profile['caregiver_id']
    assert (await client.post(BASE+'/caregiver-profile',headers=sh,json={**data,'registration_number':None})).status_code==422
    assert (await client.post(BASE+'/caregiver-profile',headers=sh,json={**data,'registration_number':'MED 1234'})).status_code==422
    assert (await client.post(BASE+'/caregiver-profile',headers=sh,json={**data,'registration_number':'med-1234'})).status_code==409
    assert (await client.get(BASE+'/caregiver-profile',headers=sh)).json()=={'profile':None}
    editor=await staff(factory,'editor')
    assert (await client.get(CAT,params={'caregiver_id':profile['caregiver_id']},headers=editor)).json()['total']==0
    rejected={'status':'rejected','profile_version':1,'decision_confirmed':True}
    assert (await client.patch(path,headers=admin,json=rejected)).status_code==422
    result=await client.patch(path,headers=admin,json={**rejected,'reason':'No se pudo acreditar la profesión indicada.'})
    assert result.status_code==200 and result.json()['status']=='rejected'
    own=(await client.get(BASE+'/caregiver-profile',headers=dh)).json()['profile']
    assert own['suspension_reason']=='No se pudo acreditar la profesión indicada.'
    assert (await client.get(BASE+'/caregiver-profile',headers=sh)).json()['profile'] is None
    sent=await client.post(BASE+'/care-requests',headers=fh,json={'caregiver_id':profile['caregiver_id'],
        'patient_id':patient['patient_id'],'request_id':str(uuid4()),'message':'Solicitud de prueba','confirmed':True})
    assert sent.status_code==404
    assert (await client.get(BASE+'/patients',headers=dh)).json()['items']==[]
    assert (await client.get(BASE+'/me',headers=dh)).status_code==200
