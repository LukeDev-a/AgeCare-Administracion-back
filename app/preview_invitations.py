"""Invitaciones de adulto mayor: token de un uso, cola cifrada y ficha conservada."""
import asyncio
import json
import logging
import secrets
from datetime import timedelta
from email.message import EmailMessage
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, uuid5
from sqlalchemy import select,func
from app import models
from app.account_security import encrypt,decrypt
from app.audit import audit
from app.config import get_settings
from app.database import get_session_factory
from app.errors import ApiError,conflict,invalid,not_found
from app.invitation_mail import ensure_mail_configured,send_message
from app.security import now_utc,as_utc,hash_refresh,hash_password
from app.unified_analytics import refresh_unified

logger=logging.getLogger('uvicorn.error')


async def access_summary(db,patient_ids):
    enabled=set((await db.scalars(select(models.AppMembership.patient_id).where(
        models.AppMembership.patient_id.in_(patient_ids),models.AppMembership.role=='elder'))).all())
    pending=(await db.scalars(select(models.AppPreviewInvitation).where(
        models.AppPreviewInvitation.patient_id.in_(patient_ids)).order_by(models.AppPreviewInvitation.created_at.desc()))).all()
    latest={}
    for row in pending:
        latest.setdefault(row.patient_id,row)
    result={}
    for key in patient_ids:
        row=latest.get(key)
        if key in enabled:
            result[key]={'state':'enabled'}
        elif row and not row.revoked_at and not row.accepted_at:
            result[key]=dict(state='expired' if as_utc(row.expires_at)<=now_utc() else 'invited',
                delivery_status=row.delivery_status,email=row.email,expires_at=as_utc(row.expires_at))
        else:
            result[key]={'state':'none'}
    return result


def delivery_ready():
    settings=get_settings()
    if not settings.app_preview_invite_worker_enabled:
        raise ApiError(503,'APP_INVITE_UNAVAILABLE','El envío de invitaciones no está disponible en este momento.')
    url=urlparse(settings.app_preview_web_url)
    if url.scheme not in ('http','https') or url.hostname not in {'localhost','127.0.0.1','::1'} or url.query or url.fragment or url.username or url.password:
        raise ApiError(503,'APP_INVITE_UNAVAILABLE','La dirección local para activar cuentas no está configurada.')
    ensure_mail_configured()


async def owner(db,user_id,patient_id):
    member=await db.scalar(select(models.AppMembership).where(models.AppMembership.patient_id==patient_id,
        models.AppMembership.user_id==user_id,models.AppMembership.role=='family',models.AppMembership.is_owner.is_(True)))
    if member is None:
        raise not_found()
    patient=await db.get(models.AppPatient,patient_id)
    if patient is None:
        raise not_found()
    return patient


async def has_elder(db,patient_id):
    return await db.scalar(select(models.AppMembership.id).where(
        models.AppMembership.patient_id==patient_id,models.AppMembership.role=='elder').limit(1)) is not None


async def queue(db,request,user_id,patient_id,email,request_id):
    patient=await owner(db,user_id,patient_id)
    if await has_elder(db,patient_id):
        return {'state':'enabled'}
    key=uuid5(NAMESPACE_URL,f'app-preview-invite:{user_id}:{patient_id}:{request_id}')
    old=await db.get(models.AppPreviewInvitation,key)
    if old:
        if old.email!=email:
            raise conflict('INVITATION_REQUEST_CHANGED','Vuelve a abrir el formulario antes de cambiar el correo.')
        return (await access_summary(db,[patient_id]))[patient_id]
    if await db.scalar(select(models.AppAccount.id).where(func.lower(models.AppAccount.email)==email)):
        raise conflict('EMAIL_ALREADY_EXISTS','Ese correo ya pertenece a una cuenta. Usa otro para el acceso del adulto mayor.')
    delivery_ready()
    at=now_utc()
    previous=(await db.scalars(select(models.AppPreviewInvitation).where(
        models.AppPreviewInvitation.patient_id==patient_id).order_by(models.AppPreviewInvitation.created_at.desc()).with_for_update())).all()
    if previous and at-as_utc(previous[0].created_at)<timedelta(minutes=1):
        raise ApiError(429,'APP_INVITE_WAIT','Espera un minuto antes de enviar otra invitación.')
    count=await db.scalar(select(func.count()).select_from(models.AppPreviewInvitation).where(
        models.AppPreviewInvitation.inviter_id==user_id,models.AppPreviewInvitation.created_at>=at-timedelta(hours=1)))
    if count>=5:
        raise ApiError(429,'APP_INVITE_WAIT','Se alcanzó el límite de invitaciones de esta hora. Intenta más tarde.')
    for row in previous:
        if not row.accepted_at and not row.revoked_at:
            row.revoked_at=at
            row.delivery_status='cancelled'
            row.payload_encrypted=None
    token=secrets.token_urlsafe(48)
    expires=at+timedelta(hours=48)
    link=get_settings().app_preview_web_url.rstrip('/')+'/#/activar-acceso?token='+token
    row=models.AppPreviewInvitation(id=key,patient_id=patient_id,inviter_id=user_id,email=email,
        token_hash=hash_refresh(token),expires_at=expires,delivery_status='queued',attempts=0,
        next_attempt_at=at,created_at=at,payload_encrypted=encrypt(json.dumps(dict(email=email,name=patient.full_name,
            url=link,expires_at=expires.isoformat()))))
    db.add(row)
    await audit(db,request,'app_preview.invite','app_patients',patient_id,
        after={'name':patient.full_name,'account_id':str(user_id),'invitation_id':str(key),'delivery_status':'queued'})
    await db.flush()
    return (await access_summary(db,[patient_id]))[patient_id]


async def valid(db,token,*,lock=False):
    stmt=select(models.AppPreviewInvitation).where(models.AppPreviewInvitation.token_hash==hash_refresh(token))
    if lock:
        stmt=stmt.with_for_update()
    row=await db.scalar(stmt)
    if row is None or row.accepted_at or row.revoked_at or as_utc(row.expires_at)<=now_utc():
        raise invalid('APP_INVITE_INVALID','La invitación venció o ya fue utilizada. Solicita una nueva al familiar.')
    await owner(db,row.inviter_id,row.patient_id)
    if await has_elder(db,row.patient_id):
        raise invalid('APP_INVITE_INVALID','Esta ficha ya tiene una cuenta asociada.')
    if await db.scalar(select(models.AppAccount.id).where(func.lower(models.AppAccount.email)==row.email)):
        raise conflict('EMAIL_ALREADY_EXISTS','El correo ya tiene una cuenta. Solicita otra invitación con un correo diferente.')
    return row


async def inspect(db,token):
    row=await valid(db,token)
    patient=await db.get(models.AppPatient,row.patient_id)
    return dict(full_name=patient.full_name,email=row.email,expires_at=as_utc(row.expires_at))


async def accept(db,request,token,password):
    # El llamador adquiere primero los locks globales del escenario.
    row=await valid(db,token,lock=True)
    patient=await db.get(models.AppPatient,row.patient_id)
    at=now_utc()
    user=models.AppAccount(full_name=patient.full_name,email=row.email,is_active=True,created_at=at)
    db.add(user)
    await db.flush()
    db.add(models.AppPreviewAccess(user_id=user.id,password_hash=hash_password(password),failed_attempts=0,created_at=at))
    db.add(models.AppMembership(user_id=user.id,patient_id=patient.id,role='elder',is_owner=False))
    row.accepted_at=at
    row.accepted_user_id=user.id
    row.payload_encrypted=None
    await db.flush()
    await refresh_unified(db,at)
    request.state.app_account = user
    await audit(db,request,'app_preview.accept_invite','app_accounts',user.id,
        after={'name':user.full_name,'patient_id':str(patient.id),'role':'elder','source':'app_local'})
    return {'activated':True,'email':row.email}


def send(payload):
    message=EmailMessage()
    message['Subject']='Activa tu acceso a AgeCare'
    message['From']=get_settings().mail_from
    message['To']=payload['email']
    message.set_content(f"Hola {payload['name']},\n\nTu familiar te invitó a acceder a AgeCare con tu propia cuenta.\n"
        f"Elige tu contraseña en este enlace de un solo uso:\n{payload['url']}\n\n"
        'El enlace vence en 48 horas. No compartas tu contraseña.\n'
        'Esta presentación es local: abre el enlace en el mismo computador donde está funcionando AgeCare.\n'
        'Si no esperabas esta invitación, puedes ignorar este correo.\n')
    send_message(message)


async def deliver(db):
    settings=get_settings()
    if not (settings.app_preview_enabled and settings.app_preview_invite_worker_enabled
            and settings.environment=='dev' and settings.end_users_demo_enabled):
        return False
    row=await db.scalar(select(models.AppPreviewInvitation).where(models.AppPreviewInvitation.delivery_status=='queued',
        models.AppPreviewInvitation.next_attempt_at<=now_utc()).order_by(models.AppPreviewInvitation.created_at)
        .with_for_update(skip_locked=True).limit(1))
    if row is None:
        return False
    if row.revoked_at or row.accepted_at or as_utc(row.expires_at)<=now_utc() or await has_elder(db,row.patient_id):
        row.delivery_status='cancelled'; row.payload_encrypted=None
        return True
    try:
        await owner(db,row.inviter_id,row.patient_id)
        if await db.scalar(select(models.AppAccount.id).where(func.lower(models.AppAccount.email)==row.email)):
            row.delivery_status='cancelled'; row.payload_encrypted=None
            return True
        await asyncio.to_thread(send,json.loads(decrypt(row.payload_encrypted)))
        row.delivery_status='sent'; row.payload_encrypted=None
    except Exception:
        row.attempts+=1
        if row.attempts>=5:
            row.delivery_status='failed'; row.payload_encrypted=None
        else:
            row.next_attempt_at=now_utc()+timedelta(seconds=30*2**row.attempts)
    return True


async def worker():
    while True:
        try:
            async with get_session_factory()() as db:
                async with db.begin():
                    await deliver(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('AGECARE_APP_INVITE delivery_failed; no sensitive details logged')
        await asyncio.sleep(5)
