"""Seguimiento ficticio explícito de identidades del directorio, con cobros guardados."""
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo
from sqlalchemy import select, text, or_
from app import models
from app.analytics_models import AnalyticsAccount, AnalyticsActivity, AnalyticsSource
from app.config import get_settings
from app.errors import invalid, not_found
from app.payment_metrics import current_cutoff, financial_book
from app.security import as_utc, now_utc
from app.schemas.metrics import CohortOption, FunnelOut, FreshnessOut, SourceFreshness

PREFIX = 'billing-cohort-demo-v1-'
MARKER = 'billing_cohort_demo'
END = date(2026, 12, 24)


def limit(now):
    zone = ZoneInfo(get_settings().business_timezone)
    end = datetime.combine(END+timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
    return min(as_utc(now), end-timedelta(microseconds=1))


async def refresh_linked(db, now=None, *, prepare=False, all_accounts=False):
    settings = get_settings()
    if settings.environment != 'dev' or not settings.end_users_demo_enabled:
        return {'status': 'disabled'}
    marker = await db.get(AnalyticsSource, (MARKER, 'demo'))
    if marker is None and not prepare:
        return {'status': 'not_prepared'}
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(7240062701)'))
    now = as_utc(now or now_utc())
    through = min(limit(now), await current_cutoff(db, now))
    book = await financial_book(db)
    unified = await db.get(AnalyticsSource, ('unified_analytics','demo'))
    if book is None and not all_accounts:
        return {'status': 'subscriptions_missing'}
    # No introducir observaciones ficticias donde ya se haya conectado otra fuente.
    if await db.scalar(select(AnalyticsAccount.id).where(AnalyticsAccount.data_origin != 'demo').limit(1)):
        raise ValueError('LINKED_COHORT_FOREIGN_SOURCE')
    subscriptions_by_user = {row.user_id:row for row in book.subscriptions} if book else {}
    ids = set((await db.scalars(select(models.AppAccount.id))).all()) if all_accounts or unified else set(subscriptions_by_user)
    accounts = {row.id: row for row in (await db.scalars(select(models.AppAccount).where(models.AppAccount.id.in_(ids)))).all()}
    if set(accounts) != ids:
        raise ValueError('LINKED_COHORT_MISSING_ACCOUNT')
    memberships = (await db.scalars(select(models.AppMembership).where(models.AppMembership.user_id.in_(ids)))).all()
    roles = {key: sorted({row.role for row in memberships if row.user_id == key}) for key in ids}
    existing = {row.id: row for row in (await db.scalars(select(AnalyticsAccount).where(
        or_(AnalyticsAccount.id.in_(ids), AnalyticsAccount.external_id.startswith(PREFIX))))).all()}
    activities = (await db.scalars(select(AnalyticsActivity).where(AnalyticsActivity.account_id.in_(ids)))).all()
    known_activities = {row.external_id: row for row in activities}
    if any(row.external_id != PREFIX+str(row.account_id)+'-activity' or row.data_origin != 'demo'
            or row.id != uuid5(NAMESPACE_URL, row.external_id) for row in activities):
        raise ValueError('LINKED_COHORT_FOREIGN_ACTIVITY')
    from app.commercial_analytics import VALID_ACTIONS
    new_accounts, new_activities, changed_profiles = 0, 0, 0
    preview_ids = set((await db.scalars(select(models.AppPreviewAccess.user_id))).all())
    for account in accounts.values():
        subscription = subscriptions_by_user.get(account.id)
        # Fecha de alta DEL EJEMPLO, no registro de autenticación móvil ni fecha de importación.
        created = min(as_utc(account.created_at), as_utc(subscription.started_at)) if subscription else as_utc(account.created_at)
        profile = roles[account.id][0] if roles[account.id] else 'family'
        external = PREFIX+str(account.id)
        stored = existing.get(account.id)
        if stored is not None:
            if (stored.external_id != external or stored.data_origin != 'demo'
                    or as_utc(stored.created_at) != created):
                raise ValueError('LINKED_COHORT_ACCOUNT_CHANGED')
            if stored.profile != profile:
                # Solo identidades registradas en la app, sin actividad sintética previa.
                if account.id not in preview_ids or any(a.account_id==account.id for a in activities):
                    raise ValueError('LINKED_COHORT_ACCOUNT_CHANGED')
                stored.profile=profile
                changed_profiles+=1
        else:
            db.add(AnalyticsAccount(id=account.id, external_id=external,
                profile=profile, data_origin='demo', created_at=created))
            new_accounts += 1
        from app.daily_account_growth import first_activity
        event_at = first_activity(account.id, created)
        event_id = external+'-activity'
        event = known_activities.get(event_id)
        expected_activity = account.id not in preview_ids and account.id.int % 5 != 0
        action = sorted(VALID_ACTIONS[profile])[0]
        if event is not None and (not expected_activity or event.account_id != account.id
                or as_utc(event.occurred_at) != event_at or event.action != action):
            raise ValueError('LINKED_COHORT_ACTIVITY_CHANGED')
        if expected_activity and event_at <= through and event is None:
            db.add(AnalyticsActivity(id=uuid5(NAMESPACE_URL, event_id), account_id=account.id,
                external_id=event_id, action=action, data_origin='demo', occurred_at=event_at))
            new_activities += 1
    if marker is None:
        marker = AnalyticsSource(name=MARKER, data_origin='demo', available_through=through, updated_at=now, revision=0)
        db.add(marker)
    elif as_utc(marker.available_through) >= through and not new_accounts and not new_activities and not changed_profiles:
        return {'status': 'current', 'accounts': len(ids)}
    marker.available_through = through
    marker.updated_at = now
    marker.revision += 1
    await db.flush()
    return {'status': 'updated', 'accounts': len(ids), 'new_accounts': new_accounts, 'new_activities': new_activities}


async def linked_funnel(db, month=None, now=None):
    marker = await db.get(AnalyticsSource, (MARKER, 'demo'))
    if marker is None:
        return None
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock_shared(7240062701)'))
    now = as_utc(now or now_utc())
    cutoff = min(limit(now), as_utc(marker.available_through), await current_cutoff(db, now))
    book = await financial_book(db)
    if book is None:
        return None
    unified = await db.get(AnalyticsSource, ('unified_analytics','demo'))
    ids = set((await db.scalars(select(models.AppAccount.id))).all()) if unified else {row.user_id for row in book.subscriptions}
    accounts = (await db.scalars(select(AnalyticsAccount).where(AnalyticsAccount.external_id.startswith(PREFIX),
        AnalyticsAccount.data_origin == 'demo', AnalyticsAccount.id.in_(ids), AnalyticsAccount.created_at <= cutoff))).all()
    from app.commercial_analytics import month_of, calculate, REQUIRED
    if month:
        try:
            if date.fromisoformat(month+'-01').strftime('%Y-%m') != month or month > month_of(now):
                raise ValueError()
        except ValueError:
            raise invalid('INVALID_COHORT', 'Selecciona un mes válido, sin fechas futuras.')
    options = []
    for key in sorted({month_of(row.created_at) for row in accounts}, reverse=True):
        members = [row for row in accounts if month_of(row.created_at) == key]
        observed = sum(as_utc(row.created_at)+timedelta(days=30) <= cutoff for row in members)
        options.append(CohortOption(month=key, accounts=len(members), observed_accounts=observed,
            provisional=observed != len(members)))
    if month and not any(option.month == month for option in options):
        raise not_found('No hay cuentas vinculadas observables para ese mes.')
    chosen = next((row for row in options if row.month == month), None) if month else next(
        (row for row in options if not row.provisional), options[0] if options else None)
    members = [row for row in accounts if chosen and month_of(row.created_at) == chosen.month]
    member_ids = {row.id for row in members}
    activities = (await db.scalars(select(AnalyticsActivity).where(AnalyticsActivity.account_id.in_(member_ids),
        AnalyticsActivity.external_id.startswith(PREFIX), AnalyticsActivity.data_origin == 'demo'))).all()
    if unified:
        from app.analytics_models import UsageSession
        profiles = {row.id:row.profile for row in members}
        from app.commercial_analytics import VALID_ACTIONS
        sessions = (await db.scalars(select(UsageSession).where(UsageSession.account_id.in_(member_ids),
            UsageSession.data_origin == 'demo', UsageSession.started_at <= cutoff))).all()
        activities = [SimpleNamespace(account_id=row.account_id, occurred_at=row.started_at, data_origin='demo',
            action=sorted(VALID_ACTIONS[profiles[row.account_id]])[0]) for row in sessions]
    subscriptions = {row.id: row for row in book.subscriptions if row.user_id in member_ids}
    charges = (await db.scalars(select(models.PaymentCharge).where(models.PaymentCharge.subscription_id.in_(subscriptions)))).all()
    if any(row.data_origin != 'demo' for row in charges):
        raise ValueError('LINKED_COHORT_FOREIGN_PAYMENT')
    payments = [SimpleNamespace(account_id=subscriptions[row.subscription_id].user_id,
        occurred_at=row.charged_at, amount_minor=row.amount, data_origin='demo',
        successful=row.state in ('approved', 'refunded'),
        subscription_active=row.subscription_id in {entry['id'] for entry in book.at(row.charged_at)}) for row in charges]
    sources = [SimpleNamespace(name=name, available_through=cutoff) for name in REQUIRED]
    _, total, observed, stages = calculate(members, activities, payments, sources, cutoff)
    stale = now-as_utc(marker.updated_at) > timedelta(hours=24) or now-cutoff > timedelta(hours=24)
    return FunnelOut(as_of=cutoff.astimezone(ZoneInfo(get_settings().business_timezone)).date(),
        cutoff_at=cutoff, computed_at=now, data_origin='demo', cohort_source='linked_directory_demo',
        cohorts=options, cohort_month=chosen.month if chosen else None, accounts=total, observed_accounts=observed,
        provisional=observed < total, stages=stages, freshness=FreshnessOut(status='stale' if stale else 'fresh',
            calculation_stale=False, sources=[SourceFreshness(name='Actividad de demostración vinculada',
                updated_at=marker.updated_at, available_through=cutoff, stale=stale), *book.freshness(cutoff).sources]))
