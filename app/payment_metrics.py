"""Una fuente financiera para Pagos y Uso comercial; sin pasarela ni cobros nuevos."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select, text, func
from app import models
from app.analytics_models import AnalyticsSource
from app.audit import audit
from app.config import get_settings
from app.errors import conflict
from app.security import as_utc, now_utc
from app.schemas.metrics import FreshnessOut, SourceFreshness

PLAN_CODES = {'Dorado': 'gold', 'Platino': 'platinum', 'Proveedor': 'provider'}
DEFAULT_PRICES = {'gold': 1000, 'platinum': 10000, 'provider': 5000}


async def lock_payments(db, *, write=False):
    if db.get_bind().dialect.name == 'postgresql':
        function = 'pg_advisory_xact_lock' if write else 'pg_advisory_xact_lock_shared'
        await db.execute(text(f'SELECT {function}(724019, 1)'))


async def prices(db):
    setting = await db.get(models.SystemSetting, 'plan_prices')
    value = setting.value if setting else DEFAULT_PRICES
    if not isinstance(value, dict) or any(type(value.get(key)) is not int or value[key] < 0 for key in DEFAULT_PRICES):
        raise conflict('INVALID_PLAN_PRICES', 'Revisa las tarifas de los planes en Configuración.')
    return {key: value[key] for key in DEFAULT_PRICES}


async def synchronize_prices(db, request, *, actor=None, reason):
    await lock_payments(db, write=True)
    rates = await prices(db)
    rows = (await db.scalars(select(models.PaymentSubscription).order_by(models.PaymentSubscription.id).with_for_update())).all()
    if any(row.data_origin != 'demo' or row.plan not in PLAN_CODES for row in rows):
        raise conflict('PAYMENT_SOURCE_CONFLICT', 'No se modificaron suscripciones de origen o plan desconocido.')
    at = now_utc()
    changed = 0
    for row in rows:
        new = rates[PLAN_CODES[row.plan]]
        if row.price == new:
            continue
        before = {'name': row.code, 'price': row.price, 'version': row.version, 'state': row.state}
        row.price = new
        row.version += 1
        row.history = [*row.history, dict(at=at.isoformat(), actor=actor.full_name if actor else 'Actualización de tarifas',
            description=f'Precio de renovación actualizado a ${new:,}'.replace(',', '.'), reason=reason)]
        await audit(db, request, 'payments.reprice', 'payment_subscriptions', row.id, before=before,
            after={'name': row.code, 'price': new, 'version': row.version, 'state': row.state, 'reason': reason}, actor=actor, occurred_at=at)
        changed += 1
    await db.flush()
    return changed


def cutoff_for_day(day, now=None):
    now = as_utc(now or now_utc())
    zone = ZoneInfo(get_settings().business_timezone)
    boundary = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
    return min(now, boundary - timedelta(microseconds=1))


async def current_cutoff(db, now=None):
    now = as_utc(now or now_utc())
    from app.unified_analytics import enabled
    if await enabled(db):
        from app.linked_cohorts import limit
        return limit(now)
    today = now.astimezone(ZoneInfo(get_settings().business_timezone)).date()
    source = await db.get(AnalyticsSource, ('daily', 'demo'))
    end = min(today, as_utc(source.available_through).astimezone(ZoneInfo(get_settings().business_timezone)).date()) if source else today
    day = await db.scalar(select(func.max(models.MetricsDailyUsers.day)).where(models.MetricsDailyUsers.day <= end))
    return cutoff_for_day(day, now) if day else now


class FinancialBook:
    def __init__(self, subscriptions, events):
        self.subscriptions = subscriptions
        self.events = defaultdict(list)
        self.last_change = max((as_utc(event.created_at) for event in events), default=None)
        for event in events:
            if event.entity_type == 'payment_subscriptions':
                self.events[event.entity_id].append(event)

    def freshness(self, cutoff):
        # Lectura completa de tablas transaccionales; sin esperar una ingesta externa.
        return FreshnessOut(status='fresh', calculation_stale=False, sources=[SourceFreshness(
            name='Suscripciones guardadas', updated_at=self.last_change, available_through=cutoff)])

    def at(self, cutoff):
        cutoff = as_utc(cutoff)
        result = []
        for row in self.subscriptions:
            if as_utc(row.started_at) > cutoff:
                continue
            state, end, price = row.state, as_utc(row.ends_at), row.price
            # Deshacer solo operaciones posteriores al corte, conservando su historia.
            for event in self.events[row.id]:
                if as_utc(event.created_at) <= cutoff:
                    continue
                before = event.before or {}
                state = before.get('state', state)
                price = before.get('price', price)
                if before.get('ends_at'):
                    end = as_utc(datetime.fromisoformat(before['ends_at']))
            if state == 'active' and cutoff < end:
                result.append(dict(id=row.id, code=PLAN_CODES[row.plan], price=price, ends_at=end))
        return result


async def financial_book(db):
    await lock_payments(db)
    subscriptions = (await db.scalars(select(models.PaymentSubscription))).all()
    if not subscriptions:
        if await db.get(AnalyticsSource, ('unified_analytics', 'demo')):
            return FinancialBook([], [])
        return None
    if any(row.data_origin != 'demo' or row.plan not in PLAN_CODES for row in subscriptions):
        raise conflict('PAYMENT_SOURCE_CONFLICT', 'La fuente de suscripciones requiere revisión antes de calcular indicadores.')
    events = (await db.scalars(select(models.AuditLog).where(
        models.AuditLog.action.in_(['payments.initialize', 'payments.cancel', 'payments.extend', 'payments.reprice', 'payments.refund']))
        .order_by(models.AuditLog.created_at.desc(), models.AuditLog.id.desc()))).all()
    return FinancialBook(subscriptions, events)


async def payment_summary(db, subscriptions, charges, now=None, *, book=None, cutoff=None):
    now = as_utc(now or now_utc())
    cutoff = cutoff or await current_cutoff(db, now)
    book = book or await financial_book(db)
    active = book.at(cutoff) if book else []
    lower = cutoff - timedelta(days=30)
    recent = [row for row in charges if lower <= as_utc(row.charged_at) <= cutoff]
    settled = [row for row in recent if row.state != 'pending']
    approved = [row for row in settled if row.state in ('approved', 'refunded')]
    received = sum(row.amount for row in approved)
    refunded = sum(row.amount for row in charges if row.state == 'refunded' and lower <= as_utc(
        datetime.fromisoformat(row.history[-1]['at']) if row.history else row.charged_at) <= cutoff)
    renewals = [row for row in active if cutoff <= row['ends_at'] <= cutoff + timedelta(days=7)]
    return dict(mrr=sum(row['price'] for row in active), active=len(active),
        overdue=sum(row.state == 'past_due' for row in subscriptions), pending=sum(row.state == 'pending' for row in charges),
        approval=100 * len(approved) / len(settled) if settled else None, net=received-refunded,
        renewals=len(renewals), renewalAmount=sum(row['price'] for row in renewals),
        asOf=cutoff.astimezone(ZoneInfo(get_settings().business_timezone)).date().isoformat())
