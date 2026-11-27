from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.pool import StaticPool
from app import database, models
from app.database import Base
from app.config import get_settings
from app.end_users_demo import seed_demo_directory
from app.security import create_access_token

BASE = '/api/v1/admin/payments'
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def payments(client, monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite://', poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, '_engine', engine)
    monkeypatch.setattr(database, '_session_factory', factory)
    monkeypatch.setattr(get_settings(), 'environment', 'dev')
    monkeypatch.setattr(get_settings(), 'end_users_demo_enabled', True)
    async with factory() as db:
        admin = models.AdminUser(full_name='Administrador', email='admin@example.test', role='admin', is_active=True)
        db.add(admin); await db.flush()
        await seed_demo_directory(db); await db.commit()
        headers = {'Authorization': 'Bearer '+create_access_token(admin.id, 'admin')}
    yield factory, headers
    await engine.dispose()


async def start(client, headers):
    response = await client.post(BASE+'/initialize', headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def operation(action, row, **kwargs):
    return dict(action=action, version=row['version'], reason='Solicitud revisada por administración', confirmed=True, **kwargs)


async def test_initialize_preserves_directory_and_is_idempotent(client, payments):
    factory, headers = payments
    assert (await client.get(BASE, headers=headers)).json()['subscriptions'] == []
    data = await start(client, headers)
    assert len(data['subscriptions']) == 32 and len(data['charges']) == 64
    assert data == await start(client, headers)
    assert data == (await client.get(BASE, headers=headers)).json()
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(models.AppAccount)) == 32
        audits = (await db.scalars(select(models.AuditLog).where(models.AuditLog.action == 'payments.initialize'))).all()
        assert len(audits) == 1
        s = data['subscriptions'][0]
        from uuid import UUID
        account = await db.get(models.AppAccount, UUID(s['userId']))
        assert account.full_name == s['name'] and account.email == s['email']
        account.full_name = 'Nombre actualizado'; await db.commit()
    assert (await client.get(BASE, headers=headers)).json()['subscriptions'][0]['name'] == 'Nombre actualizado'


async def test_cancel_extend_refund_persist_across_new_requests_and_audit(client, payments):
    factory, headers = payments
    data = await start(client, headers)
    s = next(s for s in data['subscriptions'] if s['state'] == 'active')
    url = BASE+'/subscriptions/'+s['id']+'/operate'
    extended = await client.post(url, headers=headers, json=operation('extend', s, days=7))
    assert extended.status_code == 200, extended.text
    updated = next(r for r in extended.json()['subscriptions'] if r['id'] == s['id'])
    from datetime import datetime
    assert (datetime.fromisoformat(updated['endsAt'])-datetime.fromisoformat(s['endsAt'])).days == 7
    assert updated['version'] == 2 and len(updated['history']) == 1
    stale = await client.post(url, headers=headers, json=operation('cancel', s))
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'VERSION_CONFLICT'
    cancelled = await client.post(url, headers=headers, json=operation('cancel', updated))
    assert cancelled.status_code == 200
    c = next(c for c in data['charges'] if c['state'] == 'approved')
    refund_url = BASE+'/charges/'+c['id']+'/operate'
    refunded = await client.post(refund_url, headers=headers, json=operation('refund', c))
    assert refunded.status_code == 200
    saved = (await client.get(BASE, headers=headers)).json()
    s_after = next(r for r in saved['subscriptions'] if r['id'] == s['id'])
    c_after = next(r for r in saved['charges'] if r['id'] == c['id'])
    assert s_after['state'] == 'cancelled' and s_after['endsAt'] == updated['endsAt']
    assert len(s_after['history']) == 2 and c_after['state'] == 'refunded'
    assert (await client.post(refund_url, headers=headers, json=operation('refund', c_after))).status_code == 409
    async with factory() as db:
        actions = set((await db.scalars(select(models.AuditLog.action).where(models.AuditLog.action.like('payments.%')))).all())
        assert actions == {'payments.initialize', 'payments.read', 'payments.cancel', 'payments.extend', 'payments.refund'}
        assert await db.scalar(select(func.count()).select_from(models.AppAccount).where(models.AppAccount.is_active)) == 31


async def test_invalid_requests_do_not_modify_records(client, payments):
    _, headers = payments
    data = await start(client, headers)
    s = next(s for s in data['subscriptions'] if s['state'] == 'active')
    url = BASE+'/subscriptions/'+s['id']+'/operate'
    for patch in [dict(confirmed=False), dict(confirmed='true'), dict(reason='hola'), dict(reason='x'*501),
                  dict(version=0), dict(version=True), dict(action='refund'), dict(days=5), dict(extra=True)]:
        body = operation('cancel', s); body.update(patch)
        assert (await client.post(url, headers=headers, json=body)).status_code == 422
    for days in [0, 91, 1.5, True, '7', None]:
        assert (await client.post(url, headers=headers, json=operation('extend', s, days=days))).status_code == 422
    assert (await client.get(BASE, headers=headers)).json() == data
    assert (await client.post(BASE+'/subscriptions/'+str(uuid4())+'/operate', headers=headers, json=operation('cancel', s))).status_code == 404


async def test_permissions_and_demo_guard(client, payments):
    factory, headers = payments
    assert (await client.get(BASE)).status_code == 401
    for role in ['editor', 'analyst', 'support', 'moderator']:
        async with factory() as db:
            user = models.AdminUser(full_name=role, email=role+'@example.test', role=role, is_active=True)
            db.add(user); await db.commit()
            other = {'Authorization': 'Bearer '+create_access_token(user.id, role)}
        assert (await client.get(BASE, headers=other)).status_code == 403
        assert (await client.post(BASE+'/initialize', headers=other)).status_code == 403
        assert (await client.post(BASE+'/subscriptions/'+str(uuid4())+'/operate', headers=other,
            json={'action': 'cancel', 'version': 1, 'reason': 'Intento sin acceso', 'confirmed': True})).status_code == 403
    get_settings().end_users_demo_enabled = False
    assert (await client.get(BASE, headers=headers)).status_code == 503
    assert (await client.post(BASE+'/initialize', headers=headers)).status_code == 503


async def test_rollback_when_audit_fails(client, payments, monkeypatch):
    from app.routers import payments as router
    original_audit = router.audit
    _, headers = payments
    data = await start(client, headers)
    s = next(s for s in data['subscriptions'] if s['state'] == 'active')
    async def fail(*args, **kwargs):
        raise RuntimeError('Fallo de auditoría simulado')
    monkeypatch.setattr(router, 'audit', fail)
    with pytest.raises(RuntimeError):
        await client.post(BASE+'/subscriptions/'+s['id']+'/operate', headers=headers, json=operation('cancel', s))
    monkeypatch.setattr(router, 'audit', original_audit)
    assert (await client.get(BASE, headers=headers)).json() == data


async def test_shared_financial_source_prices_history_expiry_and_operations(client, payments):
    from datetime import timedelta
    from uuid import UUID
    from app.security import now_utc
    from app.payment_metrics import financial_book
    from app.periods import business_today
    factory, headers = payments
    data = await start(client, headers)
    originals = {row['id']: row['amount'] for row in data['charges']}
    at = now_utc()
    async with factory() as db:
        db.add(models.MetricsDailyUsers(day=business_today(), signups=10, cancellations=1, downloads=20,
            active_users_eod=100, paying_users_eod=90, mrr_clp_eod=999999, data_origin='demo', computed_at=at))
        db.add(models.SystemSetting(key='plan_prices', value={'gold':1000,'platinum':10000,'provider':5000},
            value_schema={'type':'object', 'properties':{key:{'type':'integer','minimum':0} for key in ('gold','platinum','provider')},
                'required':['gold','platinum','provider'], 'additionalProperties':False}, description='Tarifas', version=1))
        expired = next(row for row in data['subscriptions'] if row['state'] == 'active')
        row = await db.get(models.PaymentSubscription, UUID(expired['id']))
        row.ends_at = at-timedelta(days=1)
        await db.commit()
    data = (await client.get(BASE, headers=headers)).json()
    assert not next(row for row in data['subscriptions'] if row['id'] == expired['id'])['financialActive']
    response = await client.put('/api/v1/admin/settings/plan_prices', headers=headers,
        json={'version':1,'value':{'gold':2000,'platinum':12000,'provider':6000},'change_note':'Tarifas vigentes revisadas'})
    assert response.status_code == 200, response.text
    data = (await client.get(BASE, headers=headers)).json()
    assert {row['id']:row['amount'] for row in data['charges']} == originals
    assert all(row['price'] == {'Dorado':2000,'Platino':12000,'Proveedor':6000}[row['plan']] for row in data['subscriptions'])
    assert any(row['history'] for row in data['subscriptions'])
    async with factory() as db:
        book = await financial_book(db)
        historic = book.at(at-timedelta(hours=1))
        assert all(row['price'] == {'gold':1000,'platinum':10000,'provider':5000}[row['code']] for row in historic)
    async def compare():
        saved = (await client.get(BASE, headers=headers)).json()
        summary = (await client.get('/api/v1/admin/metrics/commercial/summary?period=current_month', headers=headers)).json()
        plans = (await client.get('/api/v1/admin/metrics/commercial/plans', headers=headers)).json()
        assert summary['mrr_clp'] == plans['totals']['mrr_clp'] == saved['summary']['mrr']
        assert summary['paying_users'] == saved['summary']['active'] == sum(row['users'] for row in plans['plans'] if row['plan_code'] != 'free')
        assert sum(row['users'] for row in plans['plans']) == 100
        return saved
    data = await compare()
    old_mrr = data['summary']['mrr']
    before_extension = now_utc()
    extension = next(row for row in data['subscriptions'] if row['id'] == expired['id'])
    result = await client.post(BASE+'/subscriptions/'+extension['id']+'/operate', headers=headers,
        json=operation('extend', extension, days=7))
    assert result.status_code == 200, result.text
    data = await compare()
    assert data['summary']['mrr'] == old_mrr+extension['price']
    current = next(row for row in data['subscriptions'] if row['id'] == expired['id'])
    assert (await client.post(BASE+'/subscriptions/'+current['id']+'/operate', headers=headers,
        json=operation('cancel', current))).status_code == 200
    data = await compare()
    assert data['summary']['mrr'] == old_mrr
    async with factory() as db:
        historic = (await financial_book(db)).at(before_extension)
        assert sum(row['price'] for row in historic) == old_mrr
        assert UUID(expired['id']) not in {row['id'] for row in historic}
    charge = next(row for row in data['charges'] if row['state']=='approved' and row['code']=='COB-0001')
    net = data['summary']['net']
    assert (await client.post(BASE+'/charges/'+charge['id']+'/operate', headers=headers,
        json=operation('refund', charge))).status_code == 200
    data = await compare()
    assert data['summary']['mrr'] == old_mrr and data['summary']['net'] == net-charge['amount']
    # Una conversión de otro conjunto no se puede presentar como una de estas suscripciones.
    from app.analytics_models import AnalyticsAccount, AnalyticsActivity, AnalyticsPayment, AnalyticsSource
    async with factory() as db:
        created = at-timedelta(days=60)
        owner = AnalyticsAccount(external_id='isolated-cohort', profile='family', data_origin='demo', created_at=created)
        db.add(owner); await db.flush()
        db.add(AnalyticsActivity(account_id=owner.id, external_id='isolated-use', action='elder_status_viewed',
            data_origin='demo', occurred_at=created+timedelta(days=1)))
        db.add(AnalyticsPayment(account_id=owner.id, external_id='isolated-payment', amount_minor=1000,
            successful=True, subscription_active=True, data_origin='demo', occurred_at=created+timedelta(days=2)))
        for name in ('accounts','activity','payments'):
            db.add(AnalyticsSource(name=name, data_origin='demo', available_through=at, updated_at=at))
        await db.commit()
    funnel = (await client.get('/api/v1/admin/metrics/commercial/funnel', headers=headers)).json()
    assert [row['users'] for row in funnel['stages']] == [1, 1, None]
    assert funnel['stages'][-1]['unavailable_reason'] == 'unlinked_billing_accounts'


async def test_zero_tariffs_do_not_create_invalid_zero_charges(client, payments):
    factory, headers = payments
    async with factory() as db:
        db.add(models.SystemSetting(key='plan_prices', value={'gold':0,'platinum':0,'provider':0},
            value_schema={}, description='Promoción', version=1))
        await db.commit()
    data = await start(client, headers)
    assert len(data['subscriptions']) == 32 and data['charges'] == [] and data['summary']['mrr'] == 0


async def test_price_audit_failure_rolls_back_settings_subscriptions_and_charges(client, payments, monkeypatch):
    from app import payment_metrics
    factory, headers = payments
    initial = await start(client, headers)
    async with factory() as db:
        db.add(models.SystemSetting(key='plan_prices', value={'gold':1000,'platinum':10000,'provider':5000},
            value_schema={}, description='Tarifas', version=1))
        await db.commit()
    async def fail(*args, **kwargs):
        raise RuntimeError('Prueba de atomicidad')
    monkeypatch.setattr(payment_metrics, 'audit', fail)
    with pytest.raises(RuntimeError):
        await client.put('/api/v1/admin/settings/plan_prices', headers=headers,
            json={'version':1,'value':{'gold':2000,'platinum':12000,'provider':6000},'change_note':'Ajuste controlado de tarifas'})
    assert (await client.get(BASE, headers=headers)).json() == initial
    setting = (await client.get('/api/v1/admin/settings?key=plan_prices', headers=headers)).json()['settings'][0]
    assert setting['version'] == 1 and setting['value']['gold'] == 1000
