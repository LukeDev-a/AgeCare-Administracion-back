"""Recorrido local de presentación. No expone escrituras administrativas ni una pasarela."""
import secrets
from datetime import timedelta
from urllib.parse import urlparse
from typing import Annotated
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import func, select, text
from app import models
from app.analytics_models import AnalyticsSource, UsageSession
from app.audit import audit
from app.config import get_settings
from app.deps import Db
from app.enums import RejectReason
from app.errors import ApiError, conflict, invalid, not_found, unauthorized
from app.payment_metrics import prices, PLAN_CODES, lock_payments
from app.security import as_utc, now_utc, hash_password, verify_password, hash_refresh
from app.unified_analytics import refresh_unified
from app.preview_activity import session_id

router = APIRouter(prefix='/api/v1/app-preview',tags=['Presentación local'])


def local_only(request: Request, response: Response):
    settings = get_settings()
    if not settings.app_preview_enabled or settings.environment != 'dev' or not settings.end_users_demo_enabled:
        raise not_found()
    allowed = {'localhost','127.0.0.1','::1','10.0.2.2'}
    if request.url.hostname not in allowed:
        raise not_found()
    origin = request.headers.get('origin')
    if origin and (origin not in settings.allows_origins.split(',') or urlparse(origin).hostname not in allowed):
        raise not_found()
    response.headers['Cache-Control'] = 'no-store'


router.dependencies.append(Depends(local_only))


class LoginIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=8,max_length=128,repr=False)


class RegisterIn(LoginIn):
    full_name: str = Field(min_length=2,max_length=120)

    @field_validator('full_name')
    @classmethod
    def name_valid(cls,value):
        value = ' '.join(value.split())
        if len(value) < 2:
            raise ValueError('Escribe tu nombre completo.')
        return value

    @field_validator('password')
    @classmethod
    def password_valid(cls,value):
        if not any(c.isalpha() for c in value) or not any(c.isdigit() for c in value):
            raise ValueError('Incluye al menos una letra y un número.')
        return value


class SubscribeIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    plan: str
    price: int = Field(ge=0,strict=True)
    version: int = Field(ge=0,strict=True)
    confirmed: bool = Field(strict=True)


class PatientIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    full_name: str = Field(min_length=2,max_length=120)
    request_id: UUID

    @field_validator('full_name')
    @classmethod
    def valid_name(cls,value):
        value=' '.join(value.split())
        if len(value)<2:
            raise ValueError('Escribe el nombre del adulto mayor.')
        return value


class InviteIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    email: EmailStr=Field(max_length=254)
    request_id: UUID
    confirmed: bool=Field(strict=True)


class InviteTokenIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    token: str=Field(min_length=40,max_length=200,repr=False)


class AcceptInviteIn(InviteTokenIn):
    password: str=Field(min_length=8,max_length=128,repr=False)

    @field_validator('password')
    @classmethod
    def password_valid(cls,value):
        return RegisterIn.password_valid(value)


async def lock_scenario(db):
    if db.get_bind().dialect.name == 'postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(2026112501)'))
        await db.execute(text('SELECT pg_advisory_xact_lock(7240062701)'))
    if await db.get(AnalyticsSource,('unified_analytics','demo')) is None:
        raise conflict('SCENARIO_NOT_PREPARED','Prepara primero el escenario local de cuentas.')


async def current_access(request: Request,db: Db):
    token = request.headers.get('authorization','')
    if not token.startswith('Bearer ') or not 40 <= len(token[7:]) <= 200:
        raise unauthorized('Inicia sesión en la app.','APP_SESSION_REQUIRED')
    access = await db.scalar(select(models.AppPreviewAccess).where(
        models.AppPreviewAccess.session_hash == hash_refresh(token[7:])))
    if access is None or access.expires_at is None or as_utc(access.expires_at) <= now_utc():
        raise unauthorized('Tu sesión de la app expiró. Vuelve a ingresar.','APP_SESSION_EXPIRED')
    request.state.app_account = await db.get(models.AppAccount,access.user_id)
    return access


Access = Annotated[models.AppPreviewAccess,Depends(current_access)]


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rating: int = Field(ge=1, le=5, strict=True)
    comment: str = Field(min_length=1, max_length=1000)


class ReviewReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: RejectReason


async def review_profile(db, profile_id: UUID, *, lock: bool = False):
    query = select(models.CaregiverProfile).where(
        models.CaregiverProfile.id == profile_id,
        models.CaregiverProfile.status == "approved",
        models.CaregiverProfile.profession == "caregiver",
    )
    profile = await db.scalar(query.with_for_update() if lock else query)
    if profile is None:
        raise not_found()
    return profile


@router.get("/caregivers/{profile_id}/reviews")
async def caregiver_reviews(profile_id: UUID, request: Request, db: Db):
    await review_profile(db, profile_id)
    review = models.CaregiverReview
    account = models.AppAccount
    own_status = None
    if request.headers.get('authorization'):
        access = await current_access(request, db)
        own = await db.scalar(select(review).where(
            review.caregiver_id == profile_id, review.author_id == access.user_id))
        if own is not None:
            own_status = 'hidden' if own.hidden else 'visible'
    rows = await db.execute(
        select(review, account.full_name)
        .join(account, account.id == review.author_id)
        .where(review.caregiver_id == profile_id, review.hidden.is_(False))
        .order_by(review.created_at.desc(), review.id)
        .limit(50)
    )
    return {"own_review_status": own_status, "items": [
        {"id": row.id, "author_name": " ".join(f"{part[0]}." for part in name.split()[:2]),
         "rating": row.rating, "comment": row.comment}
        for row, name in rows
    ]}


@router.post("/caregivers/{profile_id}/reviews", status_code=201)
async def create_review(profile_id: UUID, body: ReviewIn, request: Request, db: Db, access: Access):
    profile = await review_profile(db, profile_id, lock=True)
    if not request.state.app_account.is_active or profile.app_account_id == access.user_id:
        raise invalid("REVIEW_NOT_ALLOWED", "Esta cuenta no puede reseñar este perfil.")
    review = models.CaregiverReview
    existing = await db.scalar(select(review).where(
        review.caregiver_id == profile_id, review.author_id == access.user_id,
    ))
    if existing is not None:
        if existing.hidden:
            raise conflict("REVIEW_HIDDEN", "Tu reseña anterior fue ocultada por moderación. Se conserva en el historial y no cuenta en la calificación. Solo se admite una reseña por cuenta y perfil.")
        raise conflict("REVIEW_EXISTS", "Ya tienes una reseña para este perfil.")
    row = review(caregiver_id=profile_id, author_id=access.user_id, rating=body.rating, comment=body.comment)
    db.add(row)
    await db.flush()
    return {"id": row.id}


@router.post("/reviews/{review_id}/report")
async def report_review(review_id: UUID, body: ReviewReportIn, request: Request, db: Db, access: Access):
    review = await db.get(models.CaregiverReview, review_id, with_for_update=True)
    if review is None or review.hidden:
        raise not_found()
    profile = await review_profile(db, review.caregiver_id)
    reporter = request.state.app_account
    if not reporter.is_active:
        raise invalid("REPORT_ACCOUNT_INACTIVE", "Tu cuenta está desactivada y no puede enviar reportes.")
    if review.author_id == access.user_id:
        raise invalid("REPORT_OWN_REVIEW", "Esta reseña fue publicada desde tu cuenta. Puedes reportar reseñas de otras personas.")
    item = models.ModerationItem
    existing = await db.scalar(select(item.id).where(item.review_id == review_id, item.status == "pending"))
    if existing is not None:
        return {"id": existing}
    author = await db.get(models.AppAccount, review.author_id)
    row = item(
        type="review",
        status="pending",
        review_id=review.id,
        content={"text": review.comment, "rating": review.rating, "caregiver_name": profile.name},
        author_user_id=author.id,
        author_name=author.full_name,
        reported_by={"user_id": str(reporter.id), "name": reporter.full_name},
        report_reason=body.reason.value,
    )
    db.add(row)
    await db.flush()
    return {"id": row.id}

from app.caregiver_applications import ApplicationIn, application_out, own_profile, submit
from app.care_requests import CareRequestIn,CareDecisionIn,list_requests,create_request,decide

@router.get('/care-requests')
async def my_care_requests(db: Db,access: Access,caregiver_id: UUID | None = None):
    return await list_requests(db,access.user_id,caregiver_id)

@router.post('/care-requests',status_code=201)
async def send_care_request(body:CareRequestIn,request:Request,db:Db,access:Access):
    await lock_scenario(db)
    return await create_request(db,request,access.user_id,body)

@router.patch('/care-requests/{request_id}')
async def decide_care_request(request_id:UUID,body:CareDecisionIn,request:Request,db:Db,access:Access):
    await lock_scenario(db)
    return await decide(db,request,access.user_id,request_id,body)

@router.get('/caregiver-profile')
async def caregiver_application(db: Db,access: Access):
    return await application_out(db,await own_profile(db,access.user_id))

@router.post('/caregiver-profile',status_code=201)
async def submit_caregiver(body: ApplicationIn,request: Request,db: Db,access: Access):
    await lock_scenario(db)
    return await submit(db,request,access.user_id,body)


async def user_out(db,user_id):
    user = await db.get(models.AppAccount,user_id)
    members=await patient_rows(db,user_id)
    return dict(user_id=str(user.id),full_name=user.full_name,email=user.email,
                memberships=[dict(patient_id=row['patient_id'],patient_name=row['full_name'],role=row['role']) for row in members])


async def patient_rows(db,user_id):
    rows=(await db.execute(select(models.AppPatient,models.AppMembership)
        .join(models.AppMembership,models.AppMembership.patient_id==models.AppPatient.id)
        .where(models.AppMembership.user_id==user_id)
        .order_by(models.AppPatient.created_at,models.AppPatient.id))).all()
    from app.preview_invitations import access_summary
    states=await access_summary(db,[p.id for p,m in rows])
    ids=[p.id for p,m in rows]
    circle=(await db.execute(select(models.AppMembership,models.AppAccount).join(models.AppAccount,
        models.AppAccount.id==models.AppMembership.user_id).where(models.AppMembership.patient_id.in_(ids))
        .order_by(models.AppAccount.full_name,models.AppAccount.id))).all() if ids else []
    return [dict(patient_id=str(p.id),full_name=p.full_name,role=m.role,is_owner=m.is_owner,
        access=states[p.id] if m.role=='family' and m.is_owner else {'state':'enabled' if states[p.id]['state']=='enabled' else 'none'},
        circle=[dict(name=account.full_name,role=member.role,is_owner=member.is_owner) for member,account in circle if member.patient_id==p.id]) for p,m in rows]


@router.get('/patients')
async def patients(db: Db,access: Access):
    return dict(items=await patient_rows(db,access.user_id))


@router.post('/patients',status_code=201)
async def create_patient(body: PatientIn,request: Request,db: Db,access: Access):
    await lock_scenario(db)
    if await db.scalar(select(models.AppMembership.id).where(models.AppMembership.user_id==access.user_id,
            models.AppMembership.role=='elder').limit(1)):
        raise ApiError(403,'FAMILY_ONLY','Esta acción corresponde a la cuenta del familiar.')
    key=uuid5(NAMESPACE_URL,'app-preview-patient:'+str(access.user_id)+':'+str(body.request_id))
    existing=await db.get(models.AppPatient,key)
    if existing:
        membership=await db.scalar(select(models.AppMembership).where(models.AppMembership.patient_id==key,
            models.AppMembership.user_id==access.user_id))
        if not membership or existing.full_name!=body.full_name:
            raise conflict('PATIENT_REQUEST_CONFLICT','La solicitud ya se utilizó con otros datos. Abre el formulario de nuevo.')
        return next(row for row in await patient_rows(db,access.user_id) if row['patient_id']==str(key))
    own=await patient_rows(db,access.user_id)
    if any(row['full_name'].casefold()==body.full_name.casefold() for row in own):
        raise conflict('PATIENT_ALREADY_LINKED','Ya tienes una ficha con ese nombre en tu círculo de cuidado.')
    patient=models.AppPatient(id=key,full_name=body.full_name,created_at=now_utc())
    db.add(patient)
    await db.flush()
    db.add(models.AppMembership(user_id=access.user_id,patient_id=key,role='family',is_owner=True))
    await audit(db,request,'app_preview.patient_create','app_patients',key,
        after={'name':patient.full_name,'account_id':str(access.user_id),'role':'family','is_owner':True,'source':'app_local'})
    await db.flush()
    return next(row for row in await patient_rows(db,access.user_id) if row['patient_id']==str(key))


def issue(access,at):
    token = secrets.token_urlsafe(48)
    access.session_hash = hash_refresh(token)
    access.expires_at = at+timedelta(days=7)
    return token


async def observe(db,user_id,at):
    # Una observación de acceso real de la prueba local, sin inventar uso de funciones.
    key = session_id(user_id,at)
    if await db.get(UsageSession,key) is None:
        db.add(UsageSession(id=key,account_id=user_id,started_at=at,duration_seconds=1,
                            feature_keys=[],data_origin='demo'))
        await db.flush()


@router.post('/register',status_code=201)
async def register(body: RegisterIn,request: Request,db: Db):
    await lock_scenario(db)
    email = str(body.email).strip().lower()
    if await db.scalar(select(models.AppAccount.id).where(func.lower(models.AppAccount.email)==email)):
        raise conflict('EMAIL_ALREADY_EXISTS','Ya existe una cuenta con ese correo. Usa otro o inicia sesión.')
    at = now_utc()
    user = models.AppAccount(full_name=body.full_name,email=email,is_active=True,created_at=at)
    db.add(user)
    await db.flush()
    access = models.AppPreviewAccess(user_id=user.id,password_hash=hash_password(body.password),failed_attempts=0,created_at=at)
    db.add(access)
    token = issue(access,at)
    await db.flush()
    await refresh_unified(db,at)
    await observe(db,user.id,at)
    request.state.app_account = user
    await audit(db,request,'app_preview.register','app_accounts',user.id,
        after={'name':user.full_name,'source':'app_local','data_origin':'demo'})
    return dict(user=await user_out(db,user.id),access_token=token)


@router.post('/patients/{patient_id}/access')
async def invite_access(patient_id: UUID,body: InviteIn,request: Request,db: Db,access: Access):
    if not body.confirmed:
        raise invalid('INVITE_CONFIRMATION_REQUIRED','Confirma el envío al correo del adulto mayor.')
    await lock_scenario(db)
    from app.preview_invitations import queue
    return await queue(db,request,access.user_id,patient_id,str(body.email).lower(),body.request_id)


@router.post('/invitations/inspect')
async def inspect_invitation(body: InviteTokenIn,db: Db):
    from app.preview_invitations import inspect
    return await inspect(db,body.token)


@router.post('/invitations/accept',status_code=201)
async def accept_invitation(body: AcceptInviteIn,request: Request,db: Db):
    await lock_scenario(db)
    from app.preview_invitations import accept
    return await accept(db,request,body.token,body.password)


@router.post('/login')
async def login(body: LoginIn,db: Db):
    row = (await db.execute(select(models.AppPreviewAccess,models.AppAccount)
        .join(models.AppAccount,models.AppAccount.id==models.AppPreviewAccess.user_id)
        .where(func.lower(models.AppAccount.email)==str(body.email).lower()).with_for_update())).first()
    at = now_utc()
    if row and row[0].locked_until and as_utc(row[0].locked_until)>at:
        raise ApiError(423,'APP_LOGIN_LOCKED','Espera diez minutos antes de volver a intentar.')
    if row is None or not verify_password(body.password,row[0].password_hash):
        if row:
            access = row[0]
            access.failed_attempts += 1
            if access.failed_attempts >= 5:
                access.locked_until = at+timedelta(minutes=10)
                access.failed_attempts = 0
            await db.commit()  # Conservar intentos rechazados, como en el acceso administrativo.
        raise unauthorized('Correo o contraseña incorrectos.','INVALID_CREDENTIALS')
    access,user = row
    access.failed_attempts = 0
    access.locked_until = None
    token = issue(access,at)
    await db.flush()
    await observe(db,user.id,at)
    return dict(user=await user_out(db,user.id),access_token=token)


@router.get('/me')
async def me(db: Db,access: Access):
    return await user_out(db,access.user_id)


@router.post('/logout',status_code=204)
async def logout(db: Db,access: Access):
    access.session_hash = None
    access.expires_at = None


async def plans_out(db):
    rates = await prices(db)
    setting = await db.get(models.SystemSetting,'plan_prices')
    return dict(version=setting.version if setting else 0,currency='CLP',plans=[
        dict(code=code,name=name,price=rates[code]) for name,code in PLAN_CODES.items()])


async def subscription_out(db,user_id):
    row = await db.scalar(select(models.PaymentSubscription).where(models.PaymentSubscription.user_id==user_id))
    if row is None:
        return None
    at = now_utc()
    return dict(id=str(row.id),code=row.code,plan=row.plan,price=row.price,
        state='expired' if row.state=='active' and as_utc(row.ends_at)<=at else row.state,
        started_at=as_utc(row.started_at),ends_at=as_utc(row.ends_at),version=row.version,
        active=row.state=='active' and as_utc(row.started_at)<=at<as_utc(row.ends_at))


@router.get('/plans')
async def plans(db: Db,access: Access):
    return dict(**await plans_out(db),subscription=await subscription_out(db,access.user_id))


@router.post('/subscription')
async def subscribe(body: SubscribeIn,request: Request,db: Db,access: Access):
    if not body.confirmed or body.plan not in PLAN_CODES.values():
        raise invalid('PLAN_CONFIRMATION_REQUIRED','Selecciona y confirma un plan válido.')
    await lock_scenario(db)
    await lock_payments(db,write=True)
    existing = await db.scalar(select(models.PaymentSubscription).where(models.PaymentSubscription.user_id==access.user_id))
    if existing:
        if PLAN_CODES.get(existing.plan)!=body.plan:
            raise conflict('PLAN_ALREADY_EXISTS','Esta cuenta ya tiene una suscripción registrada.')
        return await subscription_out(db,access.user_id)  # Reintentar no duplica el cobro.
    offer = await plans_out(db)
    selected = next(row for row in offer['plans'] if row['code']==body.plan)
    if offer['version']!=body.version or selected['price']!=body.price:
        raise conflict('PLAN_PRICE_CHANGED','El precio cambió. Actualiza los planes antes de confirmar.')
    if selected['price']<=0:
        raise invalid('PAID_PRICE_REQUIRED','Este plan no tiene una tarifa de pago disponible.')
    at = now_utc()
    code = secrets.token_hex(6).upper()
    history = [dict(at=at.isoformat(),actor='App local',description='Plan registrado desde la app',
                    reason='Elección confirmada para presentación')]
    row = models.PaymentSubscription(code='SUS-APP-'+code,user_id=access.user_id,
        plan=selected['name'],price=selected['price'],state='active',started_at=at,
        ends_at=at+timedelta(days=30),version=1,history=history,data_origin='demo')
    db.add(row)
    await db.flush()
    db.add(models.PaymentCharge(code='COB-APP-'+code,subscription_id=row.id,amount=row.price,
        state='approved',charged_at=at,version=1,history=history,data_origin='demo'))
    await observe(db,access.user_id,at)
    await audit(db,request,'app_preview.subscribe','payment_subscriptions',row.id,
        after={'name':row.code,'plan':row.plan,'price':row.price,'state':row.state,'source':'app_local','data_origin':'demo'})
    await refresh_unified(db,at)
    return await subscription_out(db,access.user_id)
