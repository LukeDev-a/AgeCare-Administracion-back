import base64
from uuid import uuid4, UUID
import pytest
from sqlalchemy import select,func
from app import models
from app.config import get_settings
from app.security import create_access_token
from tests.test_app_preview import preview,registration,BASE

PDF=b'%PDF-1.4\nDocumento de prueba\n%%EOF'
def payload():
    return dict(zone='Providencia',specialties=['Acompañamiento'],languages=['Español'],confirmed=True,
        certificates=[dict(filename='certificado.pdf',data=base64.b64encode(PDF).decode())])

async def staff(factory,role='editor'):
    async with factory() as db:
        user=models.AdminUser(full_name='Revisora de prueba',email=uuid4().hex+'@example.test',role=role,is_active=True)
        db.add(user);await db.commit()
        return {'Authorization':'Bearer '+create_access_token(user.id,role,mfa_verified=True)}

@pytest.mark.asyncio
async def test_application_verification_approval_suspension_and_private_files(preview,monkeypatch):
    monkeypatch.setattr(get_settings(),'encryption_key','MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    client,factory=preview
    account,headers=await registration(client)
    other,other_headers=await registration(client,'otra@example.com')
    assert (await client.get(BASE+'/caregiver-profile',headers=headers)).json()=={'profile':None}
    response=await client.post(BASE+'/caregiver-profile',headers=headers,json=payload())
    assert response.status_code==201,response.text
    profile=response.json()['profile'];id=profile['caregiver_id']
    assert profile['status']=='pending' and not profile['certifications_verified']
    assert (await client.post(BASE+'/caregiver-profile',headers=headers,json=payload())).json()==response.json()
    assert (await client.get(BASE+'/caregiver-profile',headers=other_headers)).json()=={'profile':None}
    bad=payload();bad['zone']='Otra zona'
    assert (await client.post(BASE+'/caregiver-profile',headers=headers,json=bad)).status_code==409
    path='/api/v1/admin/marketplace/caregivers/'+id
    public='/api/v1/admin/marketplace/caregivers'
    assert (await client.get(public,params={'caregiver_id':id})).json()['total']==0
    assert (await client.get(path+'/certificates')).status_code==401
    assert (await client.get(path+'/certificates',headers=headers)).status_code==401
    read_headers=await staff(factory,'moderator')
    assert (await client.get(path+'/certificates',headers=read_headers)).status_code==403
    editor=await staff(factory)
    assert (await client.patch(path,headers=editor,json={'status':'approved'})).status_code==409
    files=(await client.get(path+'/certificates',headers=editor)).json()['items']
    file=files[0]
    assert file['version']==1 and not file['verified']
    download=await client.get(path+'/certificates',headers=editor,params={'certificate_id':file['id']})
    assert download.content==PDF and download.headers['x-content-type-options']=='nosniff'
    review=dict(certificate_id=file['id'],certificate_version=1,certificate_verified=True,
        verification_confirmed=True,verification_note='Documento revisado manualmente.')
    assert (await client.patch(path,headers=editor,json={**review,'verification_confirmed':False})).status_code==422
    assert (await client.patch(path,headers=editor,json=review)).json()['certifications_verified'] is True
    assert (await client.patch(path,headers=editor,json=review)).status_code==409
    assert (await client.patch(path,headers=editor,json={'status':'approved'})).status_code==200
    shown=(await client.get(public,params={'caregiver_id':id})).json()['items'][0]
    assert not {'email','app_account_id','certificates','internal_note'} & shown.keys()
    assert (await client.get(BASE+'/caregiver-profile',headers=headers)).json()['profile']['status']=='approved'
    assert (await client.patch(path,headers=editor,json={'status':'suspended','reason':'Revisión adicional de los antecedentes.'})).status_code==200
    assert (await client.get(public,params={'caregiver_id':id})).json()['items']==[]
    own=(await client.get(BASE+'/caregiver-profile',headers=headers)).json()['profile']
    assert own['suspension_reason']=='Revisión adicional de los antecedentes.'
    assert (await client.get(BASE+'/me',headers=headers)).status_code==200
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.CaregiverProfile))==1
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==0
        certificate=await db.scalar(select(models.CaregiverCertificate))
        assert certificate.file_encrypted.startswith('enc:') and 'Documento' not in certificate.file_encrypted
        events=(await db.scalars(select(models.AuditLog))).all()
        assert {'app_preview.caregiver_apply','marketplace.certificate_review','marketplace.certificate_download'} <= {e.action for e in events}
        assert not any('file_encrypted' in str(e.after) or payload()['certificates'][0]['data'] in str(e.after) for e in events)

@pytest.mark.asyncio
@pytest.mark.parametrize('change',[{'certificates':[]},{'confirmed':False},{'app_account_id':str(uuid4())},
    {'certificates':[{'filename':'malicioso.html','data':base64.b64encode(b'<script>bad</script>').decode()}]},
    {'certificates':[{'filename':'falso.pdf','data':base64.b64encode(b'no es un pdf').decode()}]},
    {'certificates':[{'filename':'../cert.pdf','data':base64.b64encode(PDF).decode()}]}])
async def test_invalid_applications_do_not_create_profiles(preview,change):
    client,factory=preview
    _,headers=await registration(client)
    response=await client.post(BASE+'/caregiver-profile',headers=headers,json={**payload(),**change})
    assert response.status_code==422,response.text
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.CaregiverProfile))==0
