from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.database import Base
from app.analytics_models import AnalyticsAccount, AnalyticsSource, UsageSession
from app.config import get_settings
from app.daily_account_growth import prepare_growth, MARKER, START, END, identifier, identity, boundary
from app.unified_analytics import refresh_unified, daily
from app.linked_cohorts import linked_funnel
from app.payment_metrics import financial_book, payment_summary
from app.security import as_utc

NOW = datetime(2026,11,25,18,tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def db(monkeypatch):
    settings = get_settings()
    for key,value in dict(environment='dev',end_users_demo_enabled=True,daily_account_growth_enabled=True,
                          business_timezone='America/Santiago').items():
        monkeypatch.setattr(settings,key,value)
    engine = create_async_engine('sqlite+aiosqlite://')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine,expire_on_commit=False)() as session:
        session.add(models.Feature(feature_key='feature',name='Actividad',
                    applicable_roles=['family','caregiver','doctor','elder']))
        session.add(models.SystemSetting(key='plan_prices',value={'gold':1000,'platinum':10000,'provider':5000},
                    value_schema={},description='Tarifas',version=1))
        await session.flush()
        await refresh_unified(session,NOW,prepare=True)
        await session.commit()
        yield session
    await engine.dispose()


async def count(db,model):
    return await db.scalar(select(func.count()).select_from(model))


@pytest.mark.asyncio
async def test_explicit_activation_and_closed_day_no_future_or_duplicate(db):
    later = boundary(START+timedelta(days=1))
    await refresh_unified(db,later)
    assert await count(db,models.AppAccount) == 0
    await prepare_growth(db,NOW)
    await refresh_unified(db,boundary(START)+timedelta(hours=23,minutes=59))
    assert await count(db,models.AppAccount) == 0
    result = await refresh_unified(db,later)
    await db.commit()
    assert result['growth']['accounts'] == 20
    assert await count(db,models.AppAccount) == await count(db,models.AppMembership) == 20
    assert await count(db,models.AppPatient) == 4
    assert await count(db,models.PaymentSubscription) == await count(db,models.PaymentCharge) == 4
    assert (await refresh_unified(db,later))['status'] == 'current'
    assert await count(db,models.AppAccount) == 20
    assert await count(db,models.PaymentCharge) == 4
    assert await db.scalar(select(func.count()).select_from(models.AuditLog).where(models.AuditLog.action=='metrics.growth_batch')) == 1
    assert (await daily(db,START,START,later))[0].signups == 20
    assert all(as_utc(row.created_at) < later for row in (await db.scalars(select(models.AppAccount))).all())
    assert all(as_utc(row.started_at) < later for row in (await db.scalars(select(UsageSession))).all())
    view = await linked_funnel(db,'2026-11',later)
    assert view.accounts == 20 and view.stages[-1].users == 4 and view.provisional
    book = await financial_book(db)
    assert len(book.at(later)) == 4
    subscriptions = (await db.scalars(select(models.PaymentSubscription))).all()
    charges = (await db.scalars(select(models.PaymentCharge))).all()
    summary = await payment_summary(db,subscriptions,charges,later,book=book,cutoff=later)
    assert summary['mrr'] == sum(row.price for row in subscriptions)


@pytest.mark.asyncio
async def test_catchup_keeps_operations_and_preserves_historical_tariffs(db):
    await prepare_growth(db,NOW)
    first = boundary(START+timedelta(days=1))
    await refresh_unified(db,first)
    sub = await db.get(models.PaymentSubscription,identifier(START,0,'subscription'))
    sub.state = 'cancelled'; sub.version = 2
    db.add(models.AuditLog(action='payments.cancel',entity_type='payment_subscriptions',entity_id=sub.id,
        created_at=first+timedelta(hours=1),before={'state':'active','version':1},
        after={'state':'cancelled','version':2}))
    charge = await db.get(models.PaymentCharge,identifier(START,0,'charge'))
    charge.state = 'refunded'; charge.version = 2
    setting = await db.get(models.SystemSetting,'plan_prices')
    setting.value = {'gold':2000,'platinum':12000,'provider':6000}
    db.add(models.AuditLog(action='settings.update',entity_type='system_setting',created_at=first+timedelta(hours=18),
        before={'key':'plan_prices','value':{'gold':1000,'platinum':10000,'provider':5000}},
        after={'key':'plan_prices','value':setting.value}))
    await db.commit()
    result = await refresh_unified(db,boundary(START+timedelta(days=4)))
    assert result['growth']['accounts'] == 60
    assert await count(db,models.AppAccount) == 80
    assert await count(db,models.PaymentSubscription) == 16
    assert sub.state == 'cancelled' and sub.version == 2 and charge.state == 'refunded'
    # Día27 antes del cambio: cobro10000, precio de renovación actual12000.
    recovered = await db.get(models.PaymentSubscription,identifier(START+timedelta(days=1),0,'subscription'))
    old_charge = await db.get(models.PaymentCharge,identifier(START+timedelta(days=1),0,'charge'))
    assert recovered.price == 12000 and old_charge.amount == 10000
    book = await financial_book(db)
    historic = next(row for row in book.at(first+timedelta(hours=12)) if row['id']==recovered.id)
    assert historic['price'] == 10000
    assert (await linked_funnel(db,'2026-11',boundary(START+timedelta(days=4)))).stages[-1].users == 16


@pytest.mark.asyncio
async def test_horizon_all_29_batches_and_unique_human_names(db,monkeypatch):
    await prepare_growth(db,NOW)
    await refresh_unified(db,boundary(END+timedelta(days=2)))
    assert await count(db,models.AppAccount) == 580
    assert await count(db,models.PaymentSubscription) == await count(db,models.PaymentCharge) == 116
    assert await count(db,models.AppPatient) == 116
    assert as_utc((await db.get(AnalyticsSource,(MARKER,'demo'))).available_through) == boundary(END+timedelta(days=1))
    assert (await refresh_unified(db,boundary(END+timedelta(days=5))))['status'] == 'current'
    accounts = (await db.scalars(select(models.AppAccount))).all()
    assert len({row.email for row in accounts}) == len({row.full_name for row in accounts}) == 580
    assert all(as_utc(row.created_at) < boundary(END+timedelta(days=1)) for row in accounts)
    from app.routers import metrics_commercial as commercial, metrics_roles, metrics_features
    from app import unified_analytics, payment_metrics, commercial_analytics, periods
    at = boundary(END+timedelta(days=1))-timedelta(microseconds=1)
    for module in (commercial,unified_analytics,payment_metrics,commercial_analytics):
        monkeypatch.setattr(module,'now_utc',lambda:at)
    monkeypatch.setattr(commercial,'business_today',lambda:END)
    monkeypatch.setattr(periods,'business_today',lambda:END)
    summary = await commercial.commercial_summary(db,'ytd')
    distribution = await commercial.plans(db)
    cohort = await commercial.funnel(db)
    assert summary.registered_users == distribution.totals.users == sum(row.accounts for row in cohort.cohorts) == 580
    assert summary.new_users == summary.downloads == cohort.downloads == 580
    assert summary.paying_users == 116
    book = await financial_book(db)
    assert summary.mrr_clp == distribution.totals.mrr_clp == sum(row['price'] for row in book.at(at))
    for days in (7,30,90):
        roles = await metrics_roles.roles_summary(db,days)
        matrix = await metrics_features.adoption(db,days)
        denominators = {row.role:row.active_users for row in roles.roles}
        assert sum(denominators.values()) <= 580
        for feature in matrix.features:
            for cell in feature.calculation_details:
                if cell.applicable:
                    assert cell.active_users == denominators[cell.role] and 0 <= cell.users <= cell.active_users


@pytest.mark.asyncio
async def test_existing_email_is_preserved_and_new_batch_uses_another_address(db):
    await prepare_growth(db,NOW)
    _,email = identity(START,19)
    db.add(models.AppAccount(full_name='Cuenta conservada',email=email,is_active=True,created_at=NOW))
    await db.commit()
    await refresh_unified(db,boundary(START+timedelta(days=1)))
    await db.commit()
    assert await count(db,models.AppAccount) == 21
    original = await db.scalar(select(models.AppAccount).where(models.AppAccount.email == email))
    assert original.full_name == 'Cuenta conservada'
    added = await db.get(models.AppAccount, identifier(START,19))
    assert added.email != email and added.email.endswith('@gmail.com')
    assert (await refresh_unified(db,boundary(START+timedelta(days=1))))['status'] == 'current'
    assert await count(db,models.AppAccount) == 21


@pytest.mark.asyncio
async def test_id_collision_rolls_back_entire_batch_and_does_not_advance_cursor(db):
    await prepare_growth(db,NOW)
    db.add(models.AppAccount(id=identifier(START,19),full_name='Cuenta conservada',email='conservada@example.test',is_active=True,created_at=NOW))
    await db.commit()
    with pytest.raises(ValueError,match='GROWTH_EXISTING_BATCH_CONFLICT'):
        await refresh_unified(db,boundary(START+timedelta(days=1)))
    await db.rollback()
    assert await count(db,models.AppAccount) == 1
    assert await count(db,models.PaymentSubscription) == await count(db,models.AppPatient) == 0
    assert as_utc((await db.get(AnalyticsSource,(MARKER,'demo'))).available_through) == boundary(START)


@pytest.mark.asyncio
async def test_flags_and_zero_prices_prevent_unapproved_generation(db,monkeypatch):
    await prepare_growth(db,NOW)
    at = boundary(START+timedelta(days=1))
    monkeypatch.setattr(get_settings(),'daily_account_growth_enabled',False)
    await refresh_unified(db,at)
    assert await count(db,models.AppAccount) == 0
    monkeypatch.setattr(get_settings(),'daily_account_growth_enabled',True)
    monkeypatch.setattr(get_settings(),'environment','prod')
    assert (await refresh_unified(db,at))['status'] == 'disabled'
    monkeypatch.setattr(get_settings(),'environment','dev')
    (await db.get(models.SystemSetting,'plan_prices')).value = {'gold':0,'platinum':0,'provider':0}
    await db.commit()
    with pytest.raises(ValueError,match='GROWTH_PAID_PRICE_REQUIRED'):
        await refresh_unified(db,at)
    await db.rollback()
    assert await count(db,models.AppAccount) == 0
