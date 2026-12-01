from datetime import timedelta
from uuid import uuid4, UUID
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.analytics_models import AnalyticsSource, UsageSession
from app.config import get_settings
from app.database import Base, get_db
from app.main import app
from app.security import create_access_token, now_utc, hash_refresh
from app.unified_analytics import refresh_unified
from app.linked_cohorts import linked_funnel
from app.routers import metrics_commercial

BASE = '/api/v1/app-preview'
PASSWORD = 'LocalTest123!'


@pytest_asyncio.fixture
async def preview(monkeypatch):
    for key,value in dict(environment='dev',app_preview_enabled=True,end_users_demo_enabled=True,
        daily_account_growth_enabled=False,allows_origins='http://localhost:8080').items():
        monkeypatch.setattr(get_settings(),key,value)
    engine = create_async_engine('sqlite+aiosqlite://')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine,expire_on_commit=False)
    async with factory() as db:
        db.add(models.Feature(feature_key='test',name='Función',applicable_roles=['family']))
        db.add(models.SystemSetting(key='plan_prices',value={'gold':1000,'platinum':10000,'provider':5000},
            value_schema={},description='Planes',version=1))
        await db.flush()
        await refresh_unified(db,prepare=True)
        await db.commit()
    async def dependency():
        async with factory() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise
    app.dependency_overrides[get_db] = dependency
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost:8000',
                            headers={'Origin':'http://localhost:8080'}) as client:
        yield client,factory
    app.dependency_overrides.pop(get_db,None)
    await engine.dispose()


async def registration(client,email='persona@example.com'):
    response = await client.post(BASE+'/register',json=dict(full_name='Persona de Prueba',email=email,password=PASSWORD))
    assert response.status_code==201,response.text
    return response.json(),{'Authorization':'Bearer '+response.json()['access_token']}


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_mobile_review_report_applies_console_decision(preview, decision):
    client, factory = preview
    _, author = await registration(client)
    _, reporter = await registration(client, "reporter@example.com")
    async with factory() as db:
        profile = models.CaregiverProfile(
            name="Cuidadora de prueba", email="caregiver@example.com", zone="Santiago", status="approved",
            reviews_count=99, rating_avg=1,
        )
        moderator = models.AdminUser(full_name="Moderador", email="moderator@example.com", role="moderator")
        db.add_all([profile, moderator])
        await db.commit()
    admin = {"Authorization": f"Bearer {create_access_token(moderator.id, 'moderator')}"}
    async def assert_summary(count, rating):
        path = '/api/v1/admin/marketplace/caregivers'
        for headers in ({}, admin):
            result = await client.get(path, headers=headers, params={'caregiver_id': str(profile.id)})
            assert result.status_code == 200, result.text
            row = result.json()['items'][0]
            assert row['reviews_count'] == count
            assert row['rating_avg'] == rating

    await assert_summary(0, None)  # Los números precargados no sustituyen las reseñas.
    reviews = f"{BASE}/caregivers/{profile.id}/reviews"
    created = await client.post(reviews, headers=author, json={"rating": 5, "comment": "Reseña de prueba"})
    assert created.status_code == 201, created.text
    review_id = created.json()["id"]
    await assert_summary(1, 5)
    second_review = await client.post(reviews, headers=reporter, json={"rating": 4, "comment": "Segunda cuenta"})
    assert second_review.status_code == 201, second_review.text
    second_id = second_review.json()["id"]
    await assert_summary(2, 4.5)
    report = f"{BASE}/reviews/{review_id}/report"
    assert (await client.post(report, json={"reason": "spam"})).status_code == 401
    own_report = await client.post(report, headers=author, json={"reason": "spam"})
    assert own_report.json()["error"]["code"] == "REPORT_OWN_REVIEW"
    sent = await client.post(report, headers=reporter, json={"reason": "spam"})
    assert sent.status_code == 200, sent.text
    repeated = await client.post(report, headers=reporter, json={"reason": "spam"})
    assert repeated.json() == sent.json()
    await assert_summary(2, 4.5)  # Un reporte pendiente no oculta la reseña.

    queue = "/api/v1/admin/moderation/queue"
    pending = await client.get(queue, headers=admin, params={"type": "review"})
    assert pending.status_code == 200, pending.text
    assert [item["id"] for item in pending.json()["items"]] == [sent.json()["id"]]
    assert {row["id"] for row in (await client.get(reviews)).json()["items"]} == {review_id, second_id}
    body = {"reason_code": "spam"} if decision == "reject" else {}
    resolved = await client.post(f"{queue}/{sent.json()['id']}/{decision}", headers=admin, json=body)
    assert resolved.status_code == 200, resolved.text
    assert {row["id"] for row in (await client.get(reviews)).json()["items"]} == (
        {second_id} if decision == "reject" else {review_id, second_id}
    )
    if decision == 'reject':
        await assert_summary(1, 4)
    else:
        await assert_summary(2, 4.5)
    if decision == 'reject':
        last = await client.post(f'{BASE}/reviews/{second_id}/report', headers=author, json={'reason': 'spam'})
        assert last.status_code == 200
        result = await client.post(f"{queue}/{last.json()['id']}/reject", headers=admin, json={'reason_code': 'spam'})
        assert result.status_code == 200
        await assert_summary(0, None)
        async with factory() as db:
            # Ocultar conserva el contenido original y no borra las reseñas.
            assert await db.scalar(select(func.count()).select_from(models.CaregiverReview)) == 2


@pytest.mark.asyncio
async def test_review_summary_counts_all_visible_rows_not_only_comment_page(preview):
    client, factory = preview
    async with factory() as db:
        profile = models.CaregiverProfile(name='Perfil con reseñas', email='profile@example.com',
            zone='Santiago', status='approved', reviews_count=999, rating_avg=1)
        other = models.CaregiverProfile(name='Otro perfil', email='other@example.com', zone='Santiago', status='approved')
        db.add_all([profile, other])
        await db.flush()
        for index in range(53):
            author = models.AppAccount(full_name=f'Persona {index}', email=f'person{index}@example.com')
            db.add(author)
            await db.flush()
            db.add(models.CaregiverReview(caregiver_id=other.id if index == 52 else profile.id,
                author_id=author.id, rating=1 if index >= 51 else 5,
                comment='Comentario de prueba', hidden=index == 51))
        await db.commit()
    comments = await client.get(f'{BASE}/caregivers/{profile.id}/reviews')
    assert len(comments.json()['items']) == 50
    result = await client.get('/api/v1/admin/marketplace/caregivers', params={'caregiver_id': str(profile.id)})
    row = result.json()['items'][0]
    assert row['reviews_count'] == 51 and row['rating_avg'] == 5


@pytest.mark.asyncio
async def test_hidden_review_explains_duplicate_without_exposing_it_to_others(preview):
    client, factory = preview
    owner, owner_headers = await registration(client)
    _, other_headers = await registration(client, 'other@example.com')
    async with factory() as db:
        profile = models.CaregiverProfile(name='Cuidadora', email='profile@example.com', zone='Santiago', status='approved')
        db.add(profile)
        await db.flush()
        row = models.CaregiverReview(caregiver_id=profile.id, author_id=UUID(owner['user']['user_id']),
            rating=2, comment='Contenido oculto de prueba', hidden=True)
        db.add(row)
        await db.commit()
    path = f'{BASE}/caregivers/{profile.id}/reviews'
    for headers, status in [({}, None), (other_headers, None), (owner_headers, 'hidden')]:
        response = await client.get(path, headers=headers)
        assert response.status_code == 200
        assert response.json() == {'items': [], 'own_review_status': status}
        assert 'Contenido oculto' not in response.text
    denied = await client.get(path, headers={'Authorization': 'Bearer invalid'})
    assert denied.status_code == 401
    duplicate = await client.post(path, headers=owner_headers, json={'rating': 5, 'comment': 'Nuevo texto'})
    assert duplicate.status_code == 409
    assert duplicate.json()['error']['code'] == 'REVIEW_HIDDEN'
    async with factory() as db:
        stored = await db.get(models.CaregiverReview, row.id)
        assert stored.hidden and stored.comment == 'Contenido oculto de prueba'
        assert await db.scalar(select(func.count()).select_from(models.CaregiverReview)) == 1


@pytest.mark.asyncio
async def test_family_creates_elder_without_account_and_link_persists(preview):
    client,factory=preview
    created,headers=await registration(client)
    body={'full_name':'  José   Ramírez  ','request_id':str(uuid4())}
    response=await client.post(BASE+'/patients',headers=headers,json=body)
    assert response.status_code==201,response.text
    elder=response.json()
    assert elder['full_name']=='José Ramírez' and elder['role']=='family' and elder['is_owner']
    assert (await client.post(BASE+'/patients',headers=headers,json=body)).json()==elder
    assert (await client.get(BASE+'/patients',headers=headers)).json()['items']==[elder]
    me=(await client.get(BASE+'/me',headers=headers)).json()
    assert me['memberships']==[{'patient_id':elder['patient_id'],'patient_name':'José Ramírez','role':'family'}]
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==1
        assert await db.scalar(select(func.count()).select_from(models.AppPreviewAccess))==1
        assert await db.scalar(select(func.count()).select_from(models.AppPatient))==1
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==1
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==0
        assert await db.scalar(select(func.count()).select_from(models.PaymentCharge))==0
        from app.routers.end_users import user_detail
        account=await db.get(models.AppAccount,UUID(created['user']['user_id']))
        detail=await user_detail(db,account)
        assert detail.roles==['family'] and detail.memberships[0].patient_name=='José Ramírez'
        await refresh_unified(db)
        await db.commit()
        assert await db.scalar(select(func.count()).select_from(models.AuditLog).where(models.AuditLog.action=='app_preview.patient_create'))==1
    await client.post(BASE+'/logout',headers=headers)
    session=(await client.post(BASE+'/login',json={'email':'persona@example.com','password':PASSWORD})).json()
    assert session['user']['memberships']==me['memberships']
    assert (await client.get(BASE+'/patients',headers={'Authorization':'Bearer '+session['access_token']})).json()['items']==[elder]


@pytest.mark.asyncio
async def test_patient_access_is_scoped_and_only_family_can_be_created(preview):
    client,factory=preview
    _,headers=await registration(client)
    _,other=await registration(client,'otro@example.com')
    body={'full_name':'José Ramírez','request_id':str(uuid4())}
    first=await client.post(BASE+'/patients',headers=headers,json=body)
    assert (await client.get(BASE+'/patients',headers=other)).json()['items']==[]
    second=await client.post(BASE+'/patients',headers=other,json=body)
    assert second.json()['patient_id']!=first.json()['patient_id']  # No vincular personas por compartir nombre.
    assert (await client.get(BASE+'/patients')).status_code==401
    assert (await client.post(BASE+'/patients',json=body)).status_code==401
    for changed in ({'full_name':' '},{'request_id':'bad'},{'role':'caregiver'},{'email':'adulto@example.com'},
                    {'patient_id':first.json()['patient_id']}):
        assert (await client.post(BASE+'/patients',headers=headers,json={**body,**changed})).status_code==422
    assert (await client.post(BASE+'/patients',headers=headers,json={**body,'full_name':'Otro nombre'})).status_code==409
    assert (await client.post(BASE+'/patients',headers=headers,json={**body,'request_id':str(uuid4()),'full_name':'JOSÉ RAMÍREZ'})).status_code==409


@pytest.mark.asyncio
async def test_patient_and_membership_roll_back_if_audit_fails(preview,monkeypatch):
    from app.routers import app_preview
    client,factory=preview
    _,headers=await registration(client)
    async def fail(*args,**kwargs):
        raise RuntimeError('audit unavailable')
    monkeypatch.setattr(app_preview,'audit',fail)
    async with AsyncClient(transport=ASGITransport(app=app,raise_app_exceptions=False),base_url='http://localhost:8000',
            headers={'Origin':'http://localhost:8080',**headers}) as separate:
        response=await separate.post(BASE+'/patients',json={'full_name':'José Ramírez','request_id':str(uuid4())})
        assert response.status_code==500
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppPatient))==0
        assert await db.scalar(select(func.count()).select_from(models.AppMembership))==0
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==1


@pytest.mark.asyncio
async def test_registration_subscription_persistence_and_shared_finance(preview):
    client,factory = preview
    created,headers = await registration(client)
    assert (await client.get(BASE+'/me',headers=headers)).json()['user_id']==created['user']['user_id']
    offer = (await client.get(BASE+'/plans',headers=headers)).json()
    assert offer['subscription'] is None and offer['plans'][0]['price']==1000
    payload = dict(plan='gold',price=1000,version=1,confirmed=True)
    response = await client.post(BASE+'/subscription',headers=headers,json=payload)
    assert response.status_code==200,response.text
    assert response.json()['active'] and response.json()['plan']=='Dorado'
    assert (await client.post(BASE+'/subscription',headers=headers,json=payload)).json()['id']==response.json()['id']
    assert (await client.post(BASE+'/subscription',headers=headers,json={**payload,'plan':'platinum'})).status_code==409
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==1
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==1
        assert await db.scalar(select(func.count()).select_from(models.PaymentCharge))==1
        access = await db.scalar(select(models.AppPreviewAccess))
        assert access.password_hash!=PASSWORD and access.session_hash==hash_refresh(created['access_token'])
        assert await db.scalar(select(func.count()).select_from(models.AdminUser))==0
        # El worker acepta la observación del registro y no la elimina ni la duplica.
        await refresh_unified(db)
        await db.commit()
        summary = await metrics_commercial.commercial_summary(db,'current_month')
        mix = await metrics_commercial.plans(db)
        funnel = await linked_funnel(db,now=now_utc())
        assert summary.registered_users==mix.totals.users==funnel.accounts==1
        assert summary.paying_users==funnel.stages[-1].users==1
        assert summary.mrr_clp==mix.totals.mrr_clp==1000
        assert await db.scalar(select(func.count()).select_from(UsageSession))==1
        await refresh_unified(db,now_utc()+timedelta(days=2))
        assert await db.scalar(select(func.count()).select_from(UsageSession))==1  # No uso futuro inventado para esta cuenta.
    # Nueva petición y nuevo login conservan el plan. El token antiguo se revoca.
    login = await client.post(BASE+'/login',json={'email':'persona@example.com','password':PASSWORD})
    assert login.status_code==200
    new_headers = {'Authorization':'Bearer '+login.json()['access_token']}
    assert (await client.get(BASE+'/me',headers=headers)).status_code==401
    assert (await client.get(BASE+'/plans',headers=new_headers)).json()['subscription']['plan']=='Dorado'
    assert (await client.post(BASE+'/logout',headers=new_headers)).status_code==204
    assert (await client.get(BASE+'/me',headers=new_headers)).status_code==401


@pytest.mark.asyncio
async def test_tokens_do_not_cross_accounts_or_administration(preview):
    client,factory = preview
    first,headers = await registration(client)
    _,second = await registration(client,'segunda@example.com')
    assert (await client.get(BASE+'/plans',headers=second)).json()['subscription'] is None
    assert (await client.get('/api/v1/admin/payments',headers=headers)).status_code==401
    assert (await client.post(BASE+'/subscription',json=dict(plan='gold',price=1000,version=1,confirmed=True))).status_code==401
    assert (await client.get(BASE+'/me',headers={'Authorization':'Bearer mock-access'})).status_code==401
    assert (await client.post(BASE+'/register',json=dict(full_name='Otro',email='PERSONA@example.com',password=PASSWORD))).status_code==409
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==2
        access = await db.scalar(select(models.AppPreviewAccess).where(models.AppPreviewAccess.session_hash==hash_refresh(first['access_token'])))
        access.expires_at=now_utc()-timedelta(seconds=1)
        await db.commit()
    assert (await client.get(BASE+'/me',headers=headers)).status_code==401


@pytest.mark.asyncio
async def test_flags_local_origin_and_invalid_input(preview,monkeypatch):
    client,factory=preview
    body=dict(full_name='Persona',email='persona@example.com',password=PASSWORD)
    for key,value in [('app_preview_enabled',False),('environment','prod'),('end_users_demo_enabled',False)]:
        previous=getattr(get_settings(),key)
        monkeypatch.setattr(get_settings(),key,value)
        assert (await client.post(BASE+'/register',json=body)).status_code==404
        monkeypatch.setattr(get_settings(),key,previous)
    assert (await client.post(BASE+'/register',json=body,headers={'Origin':'https://evil.example'})).status_code==404
    assert (await client.post('https://public.example'+BASE+'/register',json=body)).status_code==404
    for changed in [dict(password='short'),dict(full_name=' '),dict(email='invalid'),dict(user_id='other')]:
        assert (await client.post(BASE+'/register',json={**body,**changed})).status_code==422
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==0


@pytest.mark.asyncio
async def test_two_different_accounts_login_refresh_and_logout_are_independent(preview):
    client, _ = preview
    first, first_headers = await registration(client, 'elena@example.com')
    second, second_headers = await registration(client, 'ana@example.com')
    for headers, identity in [(first_headers, first['user']['user_id']),
                              (second_headers, second['user']['user_id'])]:
        response = await client.get(BASE + '/me', headers=headers)
        assert response.status_code == 200
        assert response.json()['user_id'] == identity
    login = await client.post(BASE + '/login', json={'email': 'elena@example.com', 'password': PASSWORD})
    assert login.status_code == 200
    assert (await client.get(BASE + '/me', headers=second_headers)).status_code == 200
    renewed = {'Authorization': 'Bearer ' + login.json()['access_token']}
    assert (await client.post(BASE + '/logout', headers=renewed)).status_code == 204
    assert (await client.get(BASE + '/me', headers=renewed)).status_code == 401
    other = await client.get(BASE + '/me', headers=second_headers)
    assert other.status_code == 200 and other.json()['user_id'] == second['user']['user_id']


@pytest.mark.asyncio
async def test_price_version_and_confirmation_rejected_without_charge(preview):
    client,factory=preview
    _,headers=await registration(client)
    body=dict(plan='gold',price=1000,version=1,confirmed=True)
    for changed,status in [(dict(confirmed=False),422),(dict(price=1),409),(dict(version=0),409),(dict(plan='unknown'),422)]:
        assert (await client.post(BASE+'/subscription',headers=headers,json={**body,**changed})).status_code==status
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.PaymentCharge))==0
        setting=await db.get(models.SystemSetting,'plan_prices')
        setting.value={'gold':2000,'platinum':10000,'provider':5000}; setting.version=2
        await db.commit()
    assert (await client.post(BASE+'/subscription',headers=headers,json=body)).status_code==409
    assert (await client.post(BASE+'/subscription',headers=headers,json={**body,'price':2000,'version':2})).status_code==200


@pytest.mark.asyncio
async def test_rejected_login_lockout_and_sensitive_fields_not_in_audit(preview):
    client,factory=preview
    created,headers=await registration(client)
    for _ in range(5):
        assert (await client.post(BASE+'/login',json=dict(email='persona@example.com',password='Incorrect123!'))).status_code==401
    assert (await client.post(BASE+'/login',json=dict(email='persona@example.com',password=PASSWORD))).status_code==423
    async with factory() as db:
        events=(await db.scalars(select(models.AuditLog))).all()
        contents=str([(event.before,event.after) for event in events])
        assert PASSWORD not in contents and created['access_token'] not in contents
        assert (await db.scalar(select(models.AppPreviewAccess))).failed_attempts==0


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_registration_and_subscription(preview,monkeypatch):
    from app.routers import app_preview
    client,factory=preview
    original=app_preview.audit
    async def fail(*args,**kwargs):
        raise RuntimeError('isolated audit failure')
    monkeypatch.setattr(app_preview,'audit',fail)
    with pytest.raises(Exception):
        await registration(client)
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount))==0
        assert await db.scalar(select(func.count()).select_from(models.AppPreviewAccess))==0
    monkeypatch.setattr(app_preview,'audit',original)
    _,headers=await registration(client)
    monkeypatch.setattr(app_preview,'audit',fail)
    with pytest.raises(Exception):
        await client.post(BASE+'/subscription',headers=headers,json=dict(plan='gold',price=1000,version=1,confirmed=True))
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.PaymentCharge))==0
        assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription))==0
