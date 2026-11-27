"""Indicadores comerciales: fuentes, fechas reales y cohortes comparables."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Query
from sqlalchemy import func, select, or_, true
from app import models
from app.analytics_models import AnalyticsSource
from app.deps import Db, require
from app.config import get_settings
from app.enums import PLAN_NAMES, PeriodKey, PlanCode
from app.errors import invalid
from app.periods import Period, buckets_for, resolve, business_today
from app.security import as_utc, now_utc
from app.commercial_analytics import freshness, cohort_funnel, COMMERCIAL_DEMO_START
from app.payment_metrics import financial_book, cutoff_for_day
from app.schemas.metrics import (BucketOut, CommercialDeltas, CommercialSummaryOut, FunnelOut,
                                 PeriodOut, PlanRow, PlansOut, PlanTotals, RegistrationsOut)

router = APIRouter(prefix='/metrics/commercial', tags=['Uso comercial'], dependencies=[require('metrics')])

def parse_period(value):
    try:
        return resolve(PeriodKey(value))
    except ValueError:
        raise invalid('INVALID_PERIOD', 'El período indicado no es válido.')

def period_out(period):
    return PeriodOut(key=period.key, start_date=period.start, end_date=period.end)

def data_origin(rows):
    origins = {row.data_origin for row in rows}
    return next(iter(origins)) if len(origins) == 1 else ('mixed' if origins else 'unknown')

def pct(current, previous):
    return round((current-previous)/previous, 4) if current is not None and previous is not None and previous > 0 else None

async def daily_rows(db, start, end):
    from app.unified_analytics import daily
    unified_rows = await daily(db, start, end)
    if unified_rows is not None:
        return unified_rows
    demo_end = await demo_cutoff(db, 'daily')
    history = await comparable_demo_history(db, models.MetricsDailyUsers.day, models.MetricsDailyUsers.data_origin)
    return (await db.scalars(select(models.MetricsDailyUsers).where(
        models.MetricsDailyUsers.day.between(start, min(end, business_today())), history,
        or_(models.MetricsDailyUsers.data_origin != 'demo', models.MetricsDailyUsers.day <= demo_end))
        .order_by(models.MetricsDailyUsers.day))).all()


async def demo_cutoff(db, name):
    source = await db.get(AnalyticsSource, (name, 'demo'))
    today = business_today()
    if source is None:
        return today
    available = as_utc(source.available_through).astimezone(ZoneInfo(get_settings().business_timezone)).date()
    return min(today, available)


async def comparable_demo_history(db, day_column, origin_column):
    # El conjunto anterior tenía otro saldo inicial; no mezclar sus comparaciones.
    marker = await db.get(AnalyticsSource, ('commercial_demo_refresh', 'demo'))
    return or_(origin_column != 'demo', day_column >= COMMERCIAL_DEMO_START) if marker else true()

async def latest_row(db, day):
    from app.unified_analytics import enabled, daily
    if await enabled(db):
        from app.linked_cohorts import limit
        target = min(day, limit(now_utc()).astimezone(ZoneInfo(get_settings().business_timezone)).date())
        rows = await daily(db, target, target)
        return rows[0] if rows else None
    demo_end = await demo_cutoff(db, 'daily')
    history = await comparable_demo_history(db, models.MetricsDailyUsers.day, models.MetricsDailyUsers.data_origin)
    return await db.scalar(select(models.MetricsDailyUsers).where(models.MetricsDailyUsers.day <= min(day, business_today()), history,
        or_(models.MetricsDailyUsers.data_origin != 'demo', models.MetricsDailyUsers.day <= demo_end))
                           .order_by(models.MetricsDailyUsers.day.desc()).limit(1))

def complete_total(rows, period, field):
    # Un hueco o una mezcla de orígenes no es un total comparable del período.
    if len(rows) != period.days or data_origin(rows) not in ('demo', 'real'):
        return None
    return sum(getattr(row, field) for row in rows)

@router.get('/summary', response_model=CommercialSummaryOut)
async def commercial_summary(db: Db, period: str = Query(...)):
    p = parse_period(period)
    rows = await daily_rows(db, p.start, p.end)
    latest = await latest_row(db, p.end)
    previous = p.previous()
    old_rows = await daily_rows(db, previous.start, previous.end)
    old = await latest_row(db, previous.end)
    start_row = await latest_row(db, p.start - timedelta(days=1))
    comparable_snapshots = bool(latest and old and p.start <= latest.day <= p.end
        and previous.start <= old.day <= previous.end and latest.data_origin == old.data_origin
        and latest.data_origin in ('demo', 'real'))
    # Un período sin observaciones no equivale a cero altas/descargas/bajas.
    signups = complete_total(rows, p, 'signups')
    cancellations = complete_total(rows, p, 'cancellations')
    downloads = complete_total(rows, p, 'downloads')
    active_at_start = start_row.active_users_eod if start_row else None
    origin = data_origin([*rows, *([latest] if latest else [])])
    computed = max((row.computed_at for row in rows), default=latest.computed_at if latest else None)
    book = await financial_book(db)
    current_finance = book.at(cutoff_for_day(latest.day)) if book and latest else None
    previous_finance = book.at(cutoff_for_day(old.day)) if book and old else None
    paying = len(current_finance) if current_finance is not None else latest.paying_users_eod if latest else None
    mrr = sum(row['price'] for row in current_finance) if current_finance is not None else latest.mrr_clp_eod if latest else None
    old_mrr = sum(row['price'] for row in previous_finance) if previous_finance is not None else old.mrr_clp_eod if old else None
    source_freshness = await freshness(db, ['daily'], origin, computed)
    registered = getattr(latest, 'registered_users_eod', None) if latest else None
    from app.unified_analytics import enabled
    unified = await enabled(db)
    if unified:
        from app.schemas.metrics import FreshnessOut, SourceFreshness
        stale = now_utc()-as_utc(unified.updated_at) > timedelta(hours=24)
        source_freshness = FreshnessOut(status='stale' if stale else 'fresh', calculation_stale=False,
            sources=[SourceFreshness(name='Cuentas y actividad', updated_at=unified.updated_at,
                available_through=unified.available_through, stale=stale)])
    if book and latest:
        source_freshness.sources.extend(book.freshness(cutoff_for_day(latest.day)).sources)
        computed = now_utc()
    return CommercialSummaryOut(period=period_out(p), downloads=downloads, new_users=signups,
        churned_users=cancellations,
        churn_rate=round(cancellations/active_at_start, 4) if cancellations is not None and active_at_start and start_row.data_origin == origin and start_row.day == p.start-timedelta(days=1) else None,
        active_users=latest.active_users_eod if latest else None,
        registered_users=registered,
        inactive_users=getattr(latest, 'inactive_users_eod', None) if latest else None,
        paying_users=paying,
        paying_share=round(paying/(registered if registered is not None else latest.active_users_eod), 4) if latest and (registered if registered is not None else latest.active_users_eod) and paying is not None else None,
        mrr_clp=mrr,
        deltas=CommercialDeltas(new_users_pct=pct(signups, complete_total(old_rows, previous, 'signups')) if origin == data_origin(old_rows) else None,
            mrr_pct=pct(mrr, old_mrr) if comparable_snapshots else None,
            active_users_pct=pct(latest.active_users_eod, old.active_users_eod) if comparable_snapshots else None),
        as_of=latest.day if latest else None, computed_at=computed, data_origin=origin,
        freshness=source_freshness)

@router.get('/registrations', response_model=RegistrationsOut)
async def registrations(db: Db, period: str = Query(...)):
    p = parse_period(period); zone = ZoneInfo(get_settings().business_timezone)
    buckets, signups, cancellations = [], [], []
    if p.granularity == 'hour':
        observed_until = now_utc()
        start = datetime.combine(p.start, time.min, tzinfo=zone).astimezone(timezone.utc)
        end = datetime.combine(p.end + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
        from app.unified_analytics import hourly
        unified_hours = await hourly(db, p.start, observed_until)
        rows = unified_hours if unified_hours is not None else (await db.scalars(select(models.MetricsHourlyUsers).where(
            models.MetricsHourlyUsers.ts_hour >= start, models.MetricsHourlyUsers.ts_hour < min(end, observed_until))
            .order_by(models.MetricsHourlyUsers.ts_hour))).all()
        for row in rows:
            if row.bucket_minutes <= 0:
                raise invalid('INVALID_DATA', 'La fuente contiene una duración de intervalo inválida.')
        if unified_hours is None:
            rows = [row for row in rows if as_utc(row.ts_hour) + timedelta(minutes=row.bucket_minutes) <= observed_until]
        for row in rows:
            local_start = as_utc(row.ts_hour).astimezone(zone)
            buckets.append(BucketOut(label=local_start.strftime('%H:%M %z'), start=as_utc(row.ts_hour),
                end=min(as_utc(row.ts_hour)+timedelta(minutes=row.bucket_minutes), end, observed_until)))
            signups.append(row.signups); cancellations.append(row.cancellations)
        source = 'hourly'
    else:
        rows = await daily_rows(db, p.start, p.end)
        by_day = {row.day: row for row in rows}
        for start, end, label in buckets_for(p):
            buckets.append(BucketOut(label=label,
                start=datetime.combine(start, time.min, tzinfo=zone).astimezone(timezone.utc),
                end=datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)))
            days = [by_day.get(start+timedelta(days=i)) for i in range((end-start).days+1)]
            complete = all(day is not None for day in days) and data_origin([day for day in days if day]) in ('demo', 'real')
            signups.append(sum(day.signups for day in days) if complete else None)
            cancellations.append(sum(day.cancellations for day in days) if complete else None)
        source = 'daily'
    computed = max((row.computed_at for row in rows), default=None)
    origin = data_origin(rows)
    from app.unified_analytics import enabled, metadata
    unified = await enabled(db)
    return RegistrationsOut(period=period_out(p), granularity=p.granularity, buckets=buckets,
        signups=signups, cancellations=cancellations, computed_at=computed, data_origin=origin,
        freshness=metadata(unified) if unified else await freshness(db, [source], origin, computed))

@router.get('/plans', response_model=PlansOut)
async def plans(db: Db):
    book = await financial_book(db)
    if book:
        base = await latest_row(db, business_today())
        if base is None:
            raise invalid('NO_DATA', 'Falta el saldo de cuentas para calcular su distribución.')
        cutoff = cutoff_for_day(base.day)
        current = book.at(cutoff)
        total_accounts = getattr(base, 'registered_users_eod', base.active_users_eod)
        if len(current) > total_accounts:
            raise invalid('INVALID_DATA', 'Las suscripciones superan el saldo de cuentas. Revisa sus fuentes.')
        opening_at = datetime.combine(base.day.replace(day=1), time.min,
            tzinfo=ZoneInfo(get_settings().business_timezone)).astimezone(timezone.utc) - timedelta(microseconds=1)
        opening = book.at(opening_at)
        current_ids = {row['id'] for row in current}
        plan_rows = []
        for code in (PlanCode.free, PlanCode.gold, PlanCode.platinum, PlanCode.provider):
            members = [row for row in current if row['code'] == code.value]
            initial = [row for row in opening if row['code'] == code.value]
            users = total_accounts-len(current) if code == PlanCode.free else len(members)
            amounts = {row['price'] for row in members}
            plan_rows.append(PlanRow(plan_code=code,
                name='Sin suscripción recurrente' if code == PlanCode.free else PLAN_NAMES[code],
                users=users, share=round(users/total_accounts, 4) if total_accounts else None,
                price_clp=next(iter(amounts)) if len(amounts) == 1 else None,
                mrr_clp=sum(row['price'] for row in members),
                monthly_churn=round(sum(row['id'] not in current_ids for row in initial)/len(initial), 4) if initial else None))
        return PlansOut(as_of=base.day, plans=plan_rows,
            totals=PlanTotals(users=total_accounts, mrr_clp=sum(row['price'] for row in current),
                monthly_churn=round(sum(row['id'] not in current_ids for row in opening)/len(opening), 4) if opening else None),
            computed_at=now_utc(), data_origin='demo', freshness=book.freshness(cutoff))
    demo_end = await demo_cutoff(db, 'plans')
    history = await comparable_demo_history(db, models.MetricsPlanSnapshot.as_of, models.MetricsPlanSnapshot.data_origin)
    last = await db.scalar(select(func.max(models.MetricsPlanSnapshot.as_of)).where(
        models.MetricsPlanSnapshot.as_of <= business_today(), history,
        or_(models.MetricsPlanSnapshot.data_origin != 'demo', models.MetricsPlanSnapshot.as_of <= demo_end)))
    if last is None:
        raise invalid('NO_DATA', 'Aún no hay snapshots de planes calculados.')
    rows = (await db.scalars(select(models.MetricsPlanSnapshot).where(models.MetricsPlanSnapshot.as_of == last))).all()
    order = [PlanCode.free, PlanCode.gold, PlanCode.platinum, PlanCode.provider]
    rows.sort(key=lambda row: order.index(PlanCode(row.plan_code)))
    total = sum(row.users for row in rows); origin = data_origin(rows)
    computed = max(row.computed_at for row in rows)
    return PlansOut(as_of=last, plans=[PlanRow(plan_code=row.plan_code, name=PLAN_NAMES[PlanCode(row.plan_code)],
        users=row.users, share=round(row.users/total, 4) if total else None,
        price_clp=row.price_clp, mrr_clp=row.mrr_clp, monthly_churn=row.monthly_churn) for row in rows],
        totals=PlanTotals(users=total, mrr_clp=sum(row.mrr_clp for row in rows),
            monthly_churn=round(sum(row.monthly_churn*row.users for row in rows)/total, 4) if total else None),
        computed_at=computed, data_origin=origin, freshness=await freshness(db, ['plans'], origin, computed))

@router.get('/funnel', response_model=FunnelOut)
async def funnel(db: Db, cohort_month: str | None = None):
    result = await cohort_funnel(db, cohort_month)
    if result.cohort_source != 'linked_directory_demo' and await financial_book(db):
        # Las identidades de las cohortes sintéticas no están enlazadas al directorio.
        stage = result.stages[-1]
        stage.users = stage.rate_vs_previous = stage.rate_vs_first = None
        stage.unavailable_reason = 'unlinked_billing_accounts'
    latest = await latest_row(db, business_today())
    if latest:
        if hasattr(latest, 'registered_users_eod'):
            result.downloads = latest.registered_users_eod
            result.downloads_as_of = latest.day
            result.downloads_computed_at = latest.computed_at
            result.downloads_data_origin = 'demo'
            result.downloads_stale = False
            return result
        result.downloads = await db.scalar(select(func.sum(models.MetricsDailyUsers.downloads)).where(
            models.MetricsDailyUsers.day <= latest.day))
        result.downloads_as_of = latest.day; result.downloads_computed_at = latest.computed_at
        rows = (await db.scalars(select(models.MetricsDailyUsers).where(models.MetricsDailyUsers.day <= latest.day))).all()
        result.downloads_data_origin = data_origin(rows)
        if result.downloads_data_origin not in ('demo', 'real'):
            result.downloads = None
        state = await freshness(db, ['daily'], result.downloads_data_origin, latest.computed_at)
        result.downloads_stale = state.status != 'fresh'
    return result
