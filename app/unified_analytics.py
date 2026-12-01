"""Escenario único: directorio, suscripciones y sesiones con los mismos UUID."""
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo
from sqlalchemy import select, text
from app import models
from app.analytics_models import AnalyticsAccount, AnalyticsSource, UsageAccount, UsageSession
from app.config import get_settings
from app.security import as_utc, now_utc
from app.linked_cohorts import PREFIX as COHORT_PREFIX, refresh_linked, limit

MARKER = 'unified_analytics'
SESSION_PREFIX = 'unified-session-v1:'


async def enabled(db):
    return await db.get(AnalyticsSource, (MARKER, 'demo'))


def metadata(marker, now=None):
    from app.schemas.metrics import FreshnessOut, SourceFreshness
    now = as_utc(now or now_utc())
    stale = now-as_utc(marker.updated_at) > timedelta(hours=24)
    return FreshnessOut(status='stale' if stale else 'fresh', calculation_stale=False,
        sources=[SourceFreshness(name='Cuentas y actividad', updated_at=marker.updated_at,
            available_through=marker.available_through, stale=stale)])


def zone():
    return ZoneInfo(get_settings().business_timezone)


def boundary(day):
    return datetime.combine(day, time.min, tzinfo=zone()).astimezone(timezone.utc)


async def population(db):
    return (await db.execute(select(AnalyticsAccount, models.AppAccount).join(models.AppAccount,
        models.AppAccount.id == AnalyticsAccount.id).where(AnalyticsAccount.external_id.startswith(COHORT_PREFIX),
        AnalyticsAccount.data_origin == 'demo'))).all()


def inactive_at(user):
    return as_utc(user.deactivated_at or user.created_at) if not user.is_active else None


async def daily(db, first, last, now=None):
    marker = await enabled(db)
    if marker is None:
        return None
    now = limit(now or now_utc())
    last = min(last, now.astimezone(zone()).date())
    members = await population(db)
    rows = []
    day = first
    while day <= last:
        cutoff = min(now, boundary(day+timedelta(days=1))-timedelta(microseconds=1))
        born = [(a,u) for a,u in members if as_utc(a.created_at) <= cutoff]
        signups = sum(as_utc(a.created_at).astimezone(zone()).date() == day for a,u in born)
        disabled = sum(inactive_at(u) is not None and inactive_at(u) <= cutoff for a,u in born)
        departures = sum(inactive_at(u) is not None and inactive_at(u).astimezone(zone()).date() == day for a,u in born)
        rows.append(SimpleNamespace(day=day, data_origin='demo', computed_at=now, signups=signups,
            cancellations=departures, downloads=signups, active_users_eod=len(born)-disabled,
            registered_users_eod=len(born), inactive_users_eod=disabled, paying_users_eod=0, mrr_clp_eod=0))
        day += timedelta(days=1)
    return rows


async def hourly(db, day, now=None):
    if await enabled(db) is None:
        return None
    now = limit(now or now_utc())
    members = await population(db)
    rows = []
    start, end = boundary(day), min(boundary(day+timedelta(days=1)), now)
    hour = start
    while hour < end:
        stop = min(hour+timedelta(hours=1), end)
        rows.append(SimpleNamespace(ts_hour=hour, bucket_minutes=60, computed_at=now, data_origin='demo',
            signups=sum(hour <= as_utc(a.created_at) < stop for a,u in members),
            cancellations=sum(inactive_at(u) is not None and hour <= inactive_at(u) < stop for a,u in members)))
        hour += timedelta(hours=1)
    return rows


async def refresh_unified(db, now=None, *, prepare=False):
    settings = get_settings()
    if settings.environment != 'dev' or not settings.end_users_demo_enabled:
        return {'status':'disabled'}
    marker = await enabled(db)
    if marker is None and not prepare:
        return {'status':'not_prepared'}
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(2026112501)'))
    now = as_utc(now or now_utc())
    from app.daily_account_growth import refresh_growth, first_activity
    growth = await refresh_growth(db, now)
    await refresh_linked(db, now, prepare=prepare, all_accounts=True)
    from app.usage_demo import number, aggregates
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(2026111902)'))
    through = min(limit(now).astimezone(zone()).date(), now.astimezone(zone()).date()-timedelta(days=1))
    end = boundary(through+timedelta(days=1))
    members = await population(db)
    ids = {a.id for a,u in members}
    features = (await db.scalars(select(models.Feature).order_by(models.Feature.sort_order))).all()
    if not features:
        raise ValueError('UNIFIED_FEATURES_MISSING')
    if await db.scalar(select(UsageAccount.id).where(UsageAccount.data_origin != 'demo').limit(1)):
        raise ValueError('UNIFIED_FOREIGN_SOURCE')
    known_accounts = {r.id:r for r in (await db.scalars(select(UsageAccount).where(UsageAccount.id.in_(ids)))).all()}
    known_sessions = {r.id:r for r in (await db.scalars(select(UsageSession).where(UsageSession.account_id.in_(ids)))).all()}
    from app.preview_activity import session_id
    preview_ids = set((await db.scalars(select(models.AppPreviewAccess.user_id))).all())
    # Las observaciones del recorrido local no pertenecen al generador sintético.
    observed_keys = {key for key,row in known_sessions.items() if row.account_id in preview_ids
        and key==session_id(row.account_id,row.started_at) and row.data_origin=='demo'}
    added_accounts, added_sessions, changed_profiles = 0, 0, 0
    expected_keys = set()
    for account, user in members:
        known = known_accounts.get(account.id)
        if known and (known.data_origin != 'demo'
                or as_utc(known.created_at) != as_utc(account.created_at)):
            raise ValueError('UNIFIED_ACCOUNT_CHANGED')
        if known and known.profile != account.profile:
            if account.id not in preview_ids or any(row.account_id==account.id and key not in observed_keys
                    for key,row in known_sessions.items()):
                raise ValueError('UNIFIED_ACCOUNT_CHANGED')
            known.profile=account.profile
            changed_profiles+=1
        if known is None:
            db.add(UsageAccount(id=account.id, profile=account.profile, created_at=account.created_at, data_origin='demo'))
            added_accounts += 1
        if account.id in preview_ids or account.id.int % 5 == 0:
            continue
        created = as_utc(account.created_at)
        first_at = first_activity(account.id, created)
        day = first_at.astimezone(zone()).date()
        while day <= through:
            ordinal = (day-created.astimezone(zone()).date()).days
            at = first_at if ordinal == 0 else created+timedelta(days=ordinal)
            if at >= end or (inactive_at(user) is not None and at >= inactive_at(user)):
                day += timedelta(days=1); continue
            if at != first_at and number(f'{account.id}:{day}') % 4 >= 2:
                day += timedelta(days=1); continue
            key = uuid5(NAMESPACE_URL, SESSION_PREFIX+str(account.id)+':'+str(day))
            expected_keys.add(key)
            applicable = [f for f in features if account.profile in f.applicable_roles]
            selected = [f.feature_key for f in applicable if number(f'{account.id}:{f.feature_key}') % 100
                < (3 if f.expected_low else 20+number(f.feature_key)%65)]
            if not selected and applicable:
                selected = [applicable[0].feature_key]
            duration = {'family':180,'caregiver':360,'elder':450,'doctor':120}[account.profile]+number(account.id)%120
            old = known_sessions.get(key)
            if old and (old.data_origin != 'demo' or as_utc(old.started_at) != at
                    or old.duration_seconds != duration or old.feature_keys != selected):
                raise ValueError('UNIFIED_SESSION_CHANGED')
            if old is None:
                db.add(UsageSession(id=key, account_id=account.id, started_at=at,
                    duration_seconds=duration, feature_keys=selected, data_origin='demo'))
                added_sessions += 1
            day += timedelta(days=1)
    if set(known_sessions)-expected_keys-observed_keys:
        raise ValueError('UNIFIED_UNKNOWN_SESSIONS')
    await db.flush()
    if marker and as_utc(marker.available_through) >= end and not added_accounts and not added_sessions and not changed_profiles:
        return {'status':'current','through':str(through)}
    await aggregates(db, through, features, now, account_ids=ids)
    if marker is None:
        marker = AnalyticsSource(name=MARKER, data_origin='demo', available_through=end, updated_at=now, revision=0)
        db.add(marker)
    marker.available_through = end
    marker.updated_at = now
    marker.revision += 1
    await db.flush()
    return {'status':'updated','day':str(limit(now).astimezone(zone()).date()),'through':str(through),
        'daily_rows':0,'accounts':len(ids),'new_accounts':added_accounts,'new_sessions':added_sessions,'growth':growth}
