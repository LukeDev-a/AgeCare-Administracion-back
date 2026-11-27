from datetime import datetime, timedelta, timezone
from uuid import UUID
import pytest
import pytest_asyncio
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app import models
from app.analytics_models import AnalyticsAccount, AnalyticsActivity, AnalyticsPayment, AnalyticsSource
from app.config import get_settings
from app.linked_cohorts import refresh_linked, linked_funnel, MARKER, PREFIX, limit
from app.commercial_analytics import cohort_funnel
from app.security import as_utc
from scripts.prepare_linked_cohorts import protected_hashes

NOW = datetime(2026,11,25,18,tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def db(monkeypatch):
    monkeypatch.setattr(get_settings(), 'environment', 'dev')
    monkeypatch.setattr(get_settings(), 'end_users_demo_enabled', True)
    engine = create_async_engine('sqlite+aiosqlite://')
    from app.database import Base
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        for number, month, day, delay, state in [(1,9,1,28,'active'), (2,9,10,28,'past_due'),
                (3,8,10,36,'active'), (5,9,15,28,'active')]:
            account = models.AppAccount(id=UUID(int=number), full_name='Nombre compartido',
                email=f'person{number}@example.test', is_active=True,
                created_at=datetime(2026,10,26,12,tzinfo=timezone.utc))
            session.add(account); await session.flush()
            start = datetime(2026,month,day,15,tzinfo=timezone.utc)
            sub = models.PaymentSubscription(code=f'SUS-{number}', user_id=account.id, plan='Dorado', price=1000,
                state=state, started_at=start, ends_at=NOW+timedelta(days=20), data_origin='demo', version=1, history=[])
            session.add(sub); await session.flush()
            session.add(models.PaymentCharge(code=f'COB-{number}', subscription_id=sub.id, amount=1000,
                state='refunded' if number == 1 else 'approved', charged_at=start+timedelta(days=delay),
                data_origin='demo', version=1, history=[]))
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_links_by_uuid_preserves_all_business_rows_and_uses_actual_charges(db):
    before = await protected_hashes(db)
    assert (await refresh_linked(db, NOW))['status'] == 'not_prepared'
    result = await refresh_linked(db, NOW, prepare=True)
    assert result['new_accounts'] == 4 and result['new_activities'] == 3
    assert before == await protected_hashes(db)
    assert await db.scalar(select(func.count()).select_from(AnalyticsPayment)) == 0  # No cobros duplicados.
    view = await cohort_funnel(db, now=NOW)
    assert view.cohort_source == 'linked_directory_demo' and view.cohort_month == '2026-09'
    assert [row.users for row in view.stages] == [3,2,1]
    assert view.stages[-1].rate_vs_first == round(1/3,4)
    assert view.stages[-1].rate_vs_previous == .5
    assert view.observed_accounts == 3 and not view.provisional
    from app.routers.metrics_commercial import funnel
    public_view = await funnel(db)
    assert public_view.cohort_source == 'linked_directory_demo'
    assert [row.users for row in public_view.stages] == [3,2,1]
    assert (await db.get(AnalyticsAccount, UUID(int=1))).created_at == datetime(2026,9,1,15)
    assert (await db.get(models.AppAccount, UUID(int=1))).created_at == datetime(2026,10,26,12)
    # Un primer pago fuera de los30días no se convierte en una conversión de esa ventana.
    august = await cohort_funnel(db, '2026-08', now=NOW)
    assert [row.users for row in august.stages] == [1,1,0]
    assert (await refresh_linked(db, NOW, prepare=True))['status'] == 'current'
    assert await db.scalar(select(func.count()).select_from(AnalyticsAccount)) == 4
    assert before == await protected_hashes(db)


@pytest.mark.asyncio
async def test_partial_followup_has_no_future_activity_or_payment_and_recovers_days(db):
    early = datetime(2026,9,1,16,tzinfo=timezone.utc)
    await refresh_linked(db, early, prepare=True)
    view = await linked_funnel(db, '2026-09', early)
    assert [row.users for row in view.stages] == [1,0,0]
    assert view.observed_accounts == 0 and view.provisional
    events = (await db.scalars(select(AnalyticsActivity))).all()
    assert all(as_utc(row.occurred_at) <= early for row in events)
    await refresh_linked(db, NOW)
    late = await linked_funnel(db, '2026-09', NOW)
    assert [row.users for row in late.stages] == [3,2,1]
    assert await db.scalar(select(func.count()).select_from(models.PaymentCharge)) == 4


@pytest.mark.asyncio
async def test_unknown_existing_identity_is_not_replaced_and_rollback_keeps_marker_absent(db):
    db.add(AnalyticsAccount(id=UUID(int=1), external_id='another-dataset', profile='family', data_origin='demo', created_at=NOW))
    await db.commit()
    with pytest.raises(ValueError, match='LINKED_COHORT_ACCOUNT_CHANGED'):
        await refresh_linked(db, NOW, prepare=True)
    await db.rollback()
    assert (await db.get(AnalyticsAccount, UUID(int=1))).external_id == 'another-dataset'
    assert await db.get(AnalyticsSource, (MARKER, 'demo')) is None


@pytest.mark.asyncio
async def test_modified_activity_is_not_overwritten_or_marked_fresh(db):
    await refresh_linked(db, NOW, prepare=True)
    await db.commit()
    marker = await db.get(AnalyticsSource, (MARKER, 'demo'))
    stamp = marker.updated_at
    event = await db.scalar(select(AnalyticsActivity).where(AnalyticsActivity.account_id == UUID(int=1)))
    event.occurred_at = as_utc(event.occurred_at)+timedelta(hours=2)
    await db.commit()
    with pytest.raises(ValueError, match='LINKED_COHORT_ACTIVITY_CHANGED'):
        await refresh_linked(db, NOW+timedelta(days=1))
    await db.rollback()
    assert (await db.get(AnalyticsSource, (MARKER,'demo'))).updated_at == stamp


@pytest.mark.asyncio
async def test_expiry_caps_december24_and_production_never_prepares_examples(db, monkeypatch):
    await refresh_linked(db, NOW, prepare=True)
    future = datetime(2027,1,10,tzinfo=timezone.utc)
    await refresh_linked(db, future)
    marker = await db.get(AnalyticsSource, (MARKER,'demo'))
    assert as_utc(marker.available_through) == limit(future)
    stamp = marker.updated_at
    assert (await refresh_linked(db, future+timedelta(days=2)))['status'] == 'current'
    assert marker.updated_at == stamp
    assert (await linked_funnel(db, now=future)).freshness.status == 'stale'
    monkeypatch.setattr(get_settings(), 'environment', 'prod')
    assert (await refresh_linked(db, NOW, prepare=True))['status'] == 'disabled'


@pytest.mark.asyncio
async def test_invalid_month_remains_a_validation_error(db):
    from app.errors import ApiError
    await refresh_linked(db, NOW, prepare=True)
    for month in ('bad', '2026-99', '2027-01'):
        with pytest.raises(ApiError) as error:
            await linked_funnel(db, month, NOW)
        assert error.value.code == 'INVALID_COHORT'


@pytest.mark.asyncio
async def test_unified_scenario_reconciles_all_views_and_does_not_create_subscriptions(db, monkeypatch):
    from app import unified_analytics as unified, payment_metrics, commercial_analytics, periods
    from app.routers import metrics_commercial as commercial, metrics_roles, metrics_features
    from app.analytics_models import UsageAccount, UsageSession
    from app import usage_demo, demo_analytics
    for module in (unified,payment_metrics,commercial_analytics,commercial):
        monkeypatch.setattr(module,'now_utc',lambda: NOW)
    monkeypatch.setattr(periods,'business_today',lambda: NOW.date())
    monkeypatch.setattr(commercial,'business_today',lambda: NOW.date())
    monkeypatch.setattr(get_settings(),'usage_demo_refresh_enabled',True)
    monkeypatch.setattr(get_settings(),'commercial_demo_refresh_enabled',True)
    # Una cuenta sin plan pertenece al mismo universo; no se le inventa una suscripción.
    db.add(models.AppAccount(id=UUID(int=7), full_name='Sin suscripción', email='no-plan@example.test',
        is_active=True, created_at=datetime(2026,9,20,15,tzinfo=timezone.utc)))
    user = await db.get(models.AppAccount,UUID(int=3))
    user.is_active=False; user.deactivated_at=NOW-timedelta(hours=2)
    db.add(models.Feature(feature_key='family_feature',name='Familia',applicable_roles=['family'],sort_order=1))
    db.add(models.Feature(feature_key='elder_feature',name='Adulto mayor',applicable_roles=['elder'],sort_order=2))
    # Un conjunto antiguo permanece guardado, pero no puede contaminar los porcentajes.
    db.add(UsageAccount(id=UUID(int=999),profile='family',created_at=NOW-timedelta(days=80),data_origin='demo'))
    await db.flush()
    db.add(UsageSession(account_id=UUID(int=999),started_at=NOW-timedelta(days=3),
        duration_seconds=99999,feature_keys=['family_feature'],data_origin='demo'))
    await db.commit()
    protected = await protected_hashes(db)
    assert (await unified.refresh_unified(db,NOW,prepare=True))['accounts'] == 5
    await db.commit()
    assert protected == await protected_hashes(db)
    summary = await commercial.commercial_summary(db,'ytd')
    plans = await commercial.plans(db)
    funnel = await commercial.funnel(db)
    assert summary.registered_users == sum(row.accounts for row in funnel.cohorts) == plans.totals.users == 5
    assert summary.new_users == summary.downloads == funnel.downloads == 5
    assert summary.churned_users == summary.inactive_users == 1
    assert summary.active_users == 4 and summary.new_users-summary.churned_users == summary.active_users
    assert summary.mrr_clp == plans.totals.mrr_clp == 3000 and summary.paying_users == 3
    assert sum(row.users for row in plans.plans if row.plan_code != 'free') == 3
    month = await commercial.commercial_summary(db,'current_month')
    chart = await commercial.registrations(db,'current_month')
    hourly = await commercial.registrations(db,'today')
    assert month.new_users == sum(chart.signups) == 0
    assert month.churned_users == sum(chart.cancellations) == sum(hourly.cancellations) == 1
    assert sum(row.active_users for row in (await metrics_roles.roles_summary(db,30)).roles) <= 5
    for days in (7,30,90):
        roles = await metrics_roles.roles_summary(db,days)
        matrix = await metrics_features.adoption(db,days)
        counts = {row.role:row.active_users for row in roles.roles}
        assert sum(counts.values()) <= 5
        for feature in matrix.features:
            for cell in feature.calculation_details:
                if cell.applicable:
                    assert cell.active_users == counts[cell.role] and 0 <= cell.users <= counts[cell.role]
    assert (await unified.refresh_unified(db,NOW))['status'] == 'current'
    # Los dos procesos periódicos pasan por el mismo conjunto y no añaden personas/cobros.
    await usage_demo.refresh_usage(db,NOW+timedelta(days=1))
    assert (await demo_analytics.refresh_demo(db,NOW+timedelta(days=1)))['status'] == 'current'
    assert await db.scalar(select(func.count()).select_from(models.AppAccount)) == 5
    assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription)) == 4
    assert await db.scalar(select(func.count()).select_from(models.PaymentCharge)) == 4
    assert protected == await protected_hashes(db)
    assert await db.scalar(select(UsageSession.id).where(UsageSession.account_id == UUID(int=999))) is not None


@pytest.mark.asyncio
async def test_unified_includes_new_accounts_without_creating_subscriptions(db):
    from app.unified_analytics import refresh_unified, daily
    from app.payment_metrics import financial_book
    db.add(models.Feature(feature_key='feature',name='Función',applicable_roles=['family']))
    await db.commit()
    await refresh_unified(db,NOW,prepare=True)
    db.add(models.AppAccount(id=UUID(int=20),full_name='Nueva cuenta',email='new@example.test',
        is_active=True,created_at=NOW-timedelta(days=2)))
    await db.commit()
    await refresh_unified(db,NOW)
    rows = await daily(db,NOW.date(),NOW.date(),NOW)
    assert rows[0].registered_users_eod == 5
    assert len((await financial_book(db)).subscriptions) == 4
    assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription)) == 4


@pytest.mark.asyncio
async def test_unified_accounts_without_billing_keep_zero_financial_totals(db):
    from sqlalchemy import delete
    from app.unified_analytics import refresh_unified
    from app.routers.metrics_commercial import commercial_summary, plans, funnel
    from app.payment_metrics import financial_book
    await db.execute(delete(models.PaymentCharge))
    await db.execute(delete(models.PaymentSubscription))
    db.add(models.Feature(feature_key='feature',name='Función',applicable_roles=['family']))
    await db.commit()
    await refresh_unified(db,NOW,prepare=True)
    summary = await commercial_summary(db,'current_month')
    distribution = await plans(db)
    cohort = await funnel(db)
    assert summary.registered_users == distribution.totals.users == sum(row.accounts for row in cohort.cohorts) == 4
    assert summary.paying_users == summary.mrr_clp == distribution.totals.mrr_clp == 0
    assert cohort.stages[-1].users == 0
    assert (await financial_book(db)).subscriptions == []
    assert await db.scalar(select(func.count()).select_from(models.PaymentSubscription)) == 0
