from uuid import UUID,uuid4
import pytest
from sqlalchemy import select
from app import models
from app.security import create_access_token
from tests.test_app_preview import preview,BASE
from tests.test_care_requests import setup

@pytest.mark.asyncio
async def test_app_identity_snapshot_historical_resolution_unknown_and_csv(preview,monkeypatch):
    client,factory,family,fh,caregiver,ch,_,_,first,_,profile,body=await setup(preview,monkeypatch)
    sent=(await client.post(BASE+'/care-requests',headers=fh,json=body)).json()
    accepted=await client.patch(BASE+'/care-requests/'+sent['id'],headers=ch,json={'decision':'accepted','version':1,'confirmed':True})
    assert accepted.status_code==200
    async with factory() as db:
        admin=models.AdminUser(full_name='Admin auditoría',email='admin.audit@example.com',role='admin',is_active=True,mfa_enabled=True)
        db.add(admin);await db.flush()
        headers={'Authorization':'Bearer '+create_access_token(admin.id,'admin',mfa_verified=True)}
        fresh=await db.scalar(select(models.AuditLog).where(models.AuditLog.action=='app_preview.care_decide'))
        assert fresh.actor_id is None
        assert fresh.event_metadata['app_account_id']==caregiver['user']['user_id']
        original_name=fresh.event_metadata['app_account_name'];fresh_id=str(fresh.id)
        account=await db.get(models.AppAccount,UUID(caregiver['user']['user_id']));account.full_name='Nombre actual distinto'
        old=models.AuditLog(action='app_preview.care_decide',entity_type='care_request',entity_id=UUID(sent['id']),after={'name':'Nombre del perfil, no del actor'})
        missing=models.AuditLog(action='app_preview.invite',entity_type='app_patients',entity_id=uuid4(),after={'name':'No atribuir esta persona'})
        automatic=models.AuditLog(action='metrics.growth_batch',entity_type='analytics_cohort_dataset',after={'name':'Lote diario'})
        failed=models.AuditLog(action='auth.login_failed',entity_type='admin_user',after={})
        db.add_all([old,missing,automatic,failed]);await db.commit()
        ids={'old':str(old.id),'missing':str(missing.id),'automatic':str(automatic.id),'failed':str(failed.id)}
    # Consulta administrativa real: origen consola y responsable administrativo.
    assert (await client.get('/api/v1/admin/patients/'+first['patient_id'],headers=headers)).status_code==200
    response=await client.get('/api/v1/admin/audit-log',headers=headers,params={'page_size':100})
    assert response.status_code==200,response.text
    rows={r['id']:r for r in response.json()['items']}
    assert rows[fresh_id]['origin']=='application' and rows[fresh_id]['origin_label']=='Aplicación AgeCare'
    assert rows[fresh_id]['actor']['name']==original_name
    assert rows[fresh_id]['actor']['admin_id'] is None and rows[fresh_id]['actor']['role']=='app_user'
    assert rows[ids['old']]['actor']['name']=='Nombre actual distinto' and rows[ids['old']]['actor']['identity_recovered']
    assert rows[ids['missing']]['responsible_label']=='Cuenta de la aplicación sin identificar'
    assert rows[ids['automatic']]['origin']=='system' and rows[ids['automatic']]['responsible_label']=='Sistema'
    assert rows[ids['failed']]['origin']=='console' and rows[ids['failed']]['responsible_label']=='Sin autenticación'
    console=[r for r in rows.values() if r['action']=='patients.demo_read'][-1]
    assert console['origin']=='console' and console['actor']['name']=='Admin auditoría'
    assert all('app_account_name' not in r['metadata'] for r in rows.values())
    filtered=await client.get('/api/v1/admin/audit-log',headers=headers,params={'actor_id':caregiver['user']['user_id'],'action':'app_preview.care_decide'})
    assert {r['id'] for r in filtered.json()['items']}=={fresh_id,ids['old']}
    named=await client.get('/api/v1/admin/audit-log',headers=headers,params={'q':'Nombre actual distinto','action':'app_preview.care_decide'})
    assert {r['id'] for r in named.json()['items']}=={ids['old']}
    export=await client.get('/api/v1/admin/audit-log/export',headers=headers,params={'action':'app_preview.care_decide'})
    assert 'Origen' in export.text and 'Aplicación AgeCare' in export.text and 'Nombre actual distinto' in export.text
    async with factory() as db:
        assert (await db.get(models.AuditLog,UUID(ids['old']))).event_metadata is None
        assert (await db.get(models.AuditLog,UUID(fresh_id))).event_metadata['app_account_name']==original_name
