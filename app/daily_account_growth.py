"""Lotes ficticios autorizados: 20 altas/día, cuatro planes; sin identidad móvil ni correo."""
from datetime import date, datetime, time, timedelta, timezone
from unicodedata import normalize
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from fastapi import Request
from sqlalchemy import select, text, func
from app import models
from app.analytics_models import AnalyticsSource
from app.audit import audit
from app.config import get_settings
from app.payment_metrics import lock_payments, prices, PLAN_CODES
from app.security import as_utc, now_utc

START = date(2026, 11, 26)
END = date(2026, 12, 24)
MARKER = 'daily_account_growth'
PREFIX = 'agecare-daily-growth-v1:'
ROLES = ('family', 'family', 'caregiver', 'doctor', 'elder')
NAMES = ('Camila Sofía Valentina Isidora Catalina Fernanda Javiera Antonia Francisca Daniela '
         'Paula Andrea Carolina Constanza Claudia Patricia Verónica Marcela Alejandra Gabriela '
         'Matías Benjamín Vicente Tomás Joaquín Agustín Martín Lucas Diego Nicolás '
         'Sebastián Felipe Gabriel Cristóbal Ignacio Alonso Francisco Rodrigo Pablo Esteban').split()
SURNAMES = 'Vargas Reyes Morales Rojas Muñoz Castro Herrera Medina Aguilera Carrasco Pizarro Valdés Contreras Espinoza Tapia'.split()


def boundary(day):
    return datetime.combine(day, time.min, ZoneInfo(get_settings().business_timezone)).astimezone(timezone.utc)


def identifier(day, index, kind='account'):
    # Las cuatro cuentas de pago deben tener actividad previa al cobro en el embudo.
    attempt = 0
    while True:
        value = uuid5(NAMESPACE_URL, f'{PREFIX}{day}:{index}:{kind}:{attempt}')
        if kind != 'account' or index % 5 or value.int % 5:
            return value
        attempt += 1


def identity(day, index):
    ordinal = (day-START).days*20+index
    name = f'{NAMES[ordinal % len(NAMES)]} {SURNAMES[ordinal // len(NAMES)]}'
    address = normalize('NFKD', name.lower()).encode('ascii', 'ignore').decode().replace(' ', '.')+'@gmail.com'
    return name, address


async def available_email(db, day, index):
    """Conservar correos existentes; desambiguar solo la nueva identidad ficticia."""
    original = identity(day, index)[1]
    local, domain = original.rsplit('@', 1)
    candidate = original
    attempt = 0
    while await db.scalar(select(models.AppAccount.id).where(func.lower(models.AppAccount.email) == candidate)):
        attempt += 1
        candidate = f'{local}.{day:%Y%m%d}.{index + 1}.{attempt}@{domain}'
    return candidate


def first_activity(account_id, created):
    """Solo las altas de este generador tienen primera sesión el mismo día."""
    day = as_utc(created).astimezone(ZoneInfo(get_settings().business_timezone)).date()
    if START <= day <= END and any(account_id == identifier(day, i) for i in range(20)):
        return as_utc(created)+timedelta(minutes=30)
    return as_utc(created)+timedelta(days=1)


def request():
    return Request({'type':'http', 'method':'POST', 'path':'/local/daily-account-growth',
                    'headers':[], 'client':('127.0.0.1',0)})


async def prepare_growth(db, now=None):
    settings = get_settings()
    if settings.environment != 'dev' or not settings.end_users_demo_enabled:
        raise ValueError('GROWTH_DEV_ONLY')
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(2026112501)'))
    if not await db.get(AnalyticsSource, ('unified_analytics','demo')):
        raise ValueError('GROWTH_UNIFIED_REQUIRED')
    marker = await db.get(AnalyticsSource, (MARKER,'demo'))
    if marker is None:
        now = as_utc(now or now_utc())
        marker = AnalyticsSource(name=MARKER, data_origin='demo', available_through=boundary(START),
                                 updated_at=now, revision=0)
        db.add(marker)
        await audit(db, request(), 'metrics.growth_prepare', 'analytics_cohort_dataset', after={
            'name':'Altas diarias', 'start':str(START), 'end':str(END), 'accounts_per_day':20,
            'paid_per_day':4, 'data_origin':'demo'})
        await db.flush()
    return marker


async def refresh_growth(db, now):
    """Se llama bajo el lock unificado; commit incluye directorio, finanzas y agregados."""
    settings = get_settings()
    if not settings.daily_account_growth_enabled or settings.environment != 'dev' or not settings.end_users_demo_enabled:
        return {'status':'disabled'}
    marker = await db.get(AnalyticsSource, (MARKER,'demo'))
    if marker is None:
        return {'status':'not_prepared'}
    through = min(END, as_utc(now).astimezone(ZoneInfo(settings.business_timezone)).date()-timedelta(days=1))
    first = as_utc(marker.available_through).astimezone(ZoneInfo(settings.business_timezone)).date()
    if not START <= first <= END+timedelta(days=1):
        raise ValueError('GROWTH_INVALID_CURSOR')
    if first > through:
        return {'status':'current','accounts':0,'subscriptions':0}
    # Mismo orden que refresh_linked, seguido de finanzas y después uso.
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(7240062701)'))
    await lock_payments(db, write=True)
    rates = await prices(db)
    changes = (await db.scalars(select(models.AuditLog).where(models.AuditLog.action == 'settings.update')
        .order_by(models.AuditLog.created_at.desc(), models.AuditLog.id.desc()))).all()
    total = 0
    day = first
    while day <= through:
        created = boundary(day)+timedelta(hours=9)
        paid_at = created+timedelta(hours=1)
        historical = dict(rates)
        for event in changes:
            before = event.before or {}
            if as_utc(event.created_at) > paid_at and before.get('key') == 'plan_prices':
                historical = before['value']
        if not isinstance(historical, dict) or any(type(historical.get(k)) is not int or historical[k] < 0 for k in rates):
            raise ValueError('GROWTH_INVALID_HISTORICAL_PRICES')
        plans = [name for name, code in PLAN_CODES.items() if historical[code] > 0 and rates[code] > 0]
        if not plans:
            raise ValueError('GROWTH_PAID_PRICE_REQUIRED')
        for group in range(4):
            elder_index = group*5+4
            name, _ = identity(day, elder_index)
            patient_id = identifier(day, group, 'patient')
            if await db.get(models.AppPatient, patient_id):
                raise ValueError('GROWTH_EXISTING_BATCH_CONFLICT')
            db.add(models.AppPatient(id=patient_id, full_name=name, created_at=created))
        await db.flush()
        for index in range(20):
            account_id = identifier(day,index)
            name, email = identity(day,index)
            if await db.get(models.AppAccount,account_id):
                raise ValueError('GROWTH_EXISTING_BATCH_CONFLICT')
            email = await available_email(db, day, index)
            db.add(models.AppAccount(id=account_id, full_name=name, email=email, is_active=True, created_at=created))
            await db.flush()
            db.add(models.AppMembership(id=identifier(day,index,'membership'), patient_id=identifier(day,index//5,'patient'),
                user_id=account_id, role=ROLES[index%5], is_owner=index%5 == 4))
            if index % 5 == 0:
                plan = plans[((day-START).days*4+index//5) % len(plans)]
                price = historical[PLAN_CODES[plan]]
                code = day.strftime('%y%m%d')+f'-{index//5+1}'
                subscription = models.PaymentSubscription(id=identifier(day,index,'subscription'), code='SUS-'+code,
                    user_id=account_id, plan=plan, price=rates[PLAN_CODES[plan]], state='active',
                    started_at=paid_at, ends_at=paid_at+timedelta(days=30), version=1, data_origin='demo',
                    history=[dict(at=paid_at.isoformat(),actor='Proceso diario',
                        description='Alta de suscripción',reason='Escenario diario autorizado')])
                db.add(subscription)
                await db.flush()
                db.add(models.PaymentCharge(id=identifier(day,index,'charge'),code='COB-'+code,
                    subscription_id=subscription.id,amount=price,state='approved',charged_at=paid_at,
                    version=1,data_origin='demo',history=[dict(at=paid_at.isoformat(),actor='Proceso diario',
                        description='Cobro inicial registrado',reason='Escenario diario autorizado')]))
                # Renovación actual e importe cobrado en su fecha son conceptos distintos.
                if subscription.price != price:
                    subscription.version += 1
                    subscription.history = [*subscription.history,dict(at=as_utc(now).isoformat(),actor='Proceso diario',
                        description='Tarifa de renovación vigente',reason='Recuperación de días pendientes')]
                    await audit(db,request(),'payments.reprice','payment_subscriptions',subscription.id,
                        before={'price':price},after={'price':subscription.price},occurred_at=now)
        await audit(db,request(),'metrics.growth_batch','analytics_cohort_dataset',after={
            'name':'Altas del '+str(day),'day':str(day),'accounts':20,'subscriptions':4,'charges':4,'data_origin':'demo'})
        total += 20
        marker.available_through = boundary(day+timedelta(days=1))
        marker.updated_at = now
        marker.revision += 1
        day += timedelta(days=1)
    await db.flush()
    return {'status':'updated','accounts':total,'subscriptions':total//5,'through':str(through)}
