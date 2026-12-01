"""Encuesta única por ticket; tokens opacos y cola de correo en la misma transacción."""
import asyncio
import json
import secrets
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import select, update

from app import models
from app.account_security import decrypt, encrypt
from app.audit import audit
from app.config import get_settings
from app.database import get_session_factory
from app.errors import ApiError, conflict, invalid
from app.invitation_mail import ensure_mail_configured, send_message
from app.security import as_utc, hash_refresh, now_utc

SURVEY_DAYS = 14


async def recipient_block(db,ticket):
    account=await db.get(models.AppAccount,ticket.requester_user_id) if ticket.requester_user_id else None
    if account is None:return None  # Solicitante externo registrado expresamente por el personal.
    # El seed no crea acceso: las cuentas registradas/invitadas por la app sí lo tienen.
    if await db.get(models.AppPreviewAccess,account.id) is None:return 'demo_recipient'
    if not account.is_active or account.email.strip().lower()!=ticket.requester_email.strip().lower():
        return 'recipient_unavailable'
    return None


async def queue_survey(db, ticket, request):
    # El llamador bloquea primero el ticket para serializar emisión, reapertura y respuesta.
    row = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id == ticket.id))
    if ticket.csat_score is not None or (row and row.answered_at):
        return row
    if row and not row.revoked_at and as_utc(row.expires_at) > now_utc() and row.delivery_status in {'queued', 'sent'}:
        return row
    token = secrets.token_urlsafe(48)
    if row is None:
        row = models.TicketSurvey(ticket_id=ticket.id)
        db.add(row)
    row.token_hash = hash_refresh(token)
    row.expires_at = now_utc() + timedelta(days=SURVEY_DAYS)
    row.revoked_at = None
    row.attempts = 0
    row.next_attempt_at = now_utc()
    row.payload_encrypted = None
    block=await recipient_block(db,ticket)
    try:
        ensure_mail_configured()
    except ApiError:
        row.delivery_status = 'not_configured'
    else:
        if block:
            row.delivery_status = block
        else:
            row.payload_encrypted = encrypt(json.dumps({'email': ticket.requester_email,
                'number': ticket.number, 'url': get_settings().frontend_url.rstrip('/')
                + '/encuesta-soporte#token=' + token}))
            row.delivery_status = 'queued'
    await db.flush()
    await audit(db, request, 'ticket.survey_request', 'ticket', ticket.id,
                after={'delivery_status': row.delivery_status})
    return row


async def revoke_survey(db, ticket):
    row = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id == ticket.id))
    if row and not row.answered_at:
        row.revoked_at = now_utc()
        row.delivery_status = 'cancelled'
        row.payload_encrypted = None


async def available_survey(db, token):
    row = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.token_hash == hash_refresh(token)))
    if row:
        ticket = await db.scalar(select(models.Ticket).where(models.Ticket.id == row.ticket_id).with_for_update(of=models.Ticket))
        await db.refresh(row, with_for_update=True)
        if (ticket and row.token_hash == hash_refresh(token) and not row.revoked_at
                and ticket.status in {'resolved', 'closed'} and as_utc(row.expires_at) > now_utc()):
            return row, ticket
    raise invalid('INVALID_SURVEY', 'El enlace no es válido, venció o el ticket se reabrió.')


async def answer_survey(db, body, request):
    row, ticket = await available_survey(db, body.token)
    await record_survey_answer(db,row,ticket,body,request)


async def answer_app_survey(db,ticket,body,request):
    # El router comprobó propietario y bloqueó el ticket, igual que el enlace público.
    row=await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id==ticket.id)
        .with_for_update().execution_options(populate_existing=True))
    if ticket.csat_score is not None or (row and row.answered_at):
        raise conflict('SURVEY_ANSWERED','Esta encuesta ya fue respondida. Gracias por tu opinión.')
    if (row is None or row.revoked_at or ticket.status not in {'resolved','closed'}
            or as_utc(row.expires_at)<=now_utc()):
        raise invalid('INVALID_SURVEY','La encuesta no está disponible, venció o el ticket se reabrió.')
    if as_utc(body.expires_at)!=as_utc(row.expires_at):
        raise conflict('SURVEY_UPDATED','La encuesta cambió. Actualiza el ticket antes de responder.')
    await record_survey_answer(db,row,ticket,body,request)
    await db.flush()
    await db.refresh(row)
    return row


async def record_survey_answer(db,row,ticket,body,request):
    if row.answered_at or ticket.csat_score is not None:
        raise conflict('SURVEY_ANSWERED', 'Esta encuesta ya fue respondida. Gracias por tu opinión.')
    answered = now_utc()
    result = await db.execute(update(models.TicketSurvey).where(models.TicketSurvey.id == row.id,
        models.TicketSurvey.answered_at.is_(None), models.TicketSurvey.revoked_at.is_(None),
        models.TicketSurvey.token_hash == row.token_hash, models.TicketSurvey.expires_at > answered)
        .values(answered_at=answered, resolution=body.resolution, payload_encrypted=None)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise conflict('SURVEY_ANSWERED', 'La encuesta ya no admite respuestas.')
    ticket.csat_score = body.score
    ticket.csat_comment = body.comment.strip() or None if body.comment else None
    # El comentario queda solo en el detalle protegido, no se copia a auditoría.
    await audit(db, request, 'ticket.survey_answer', 'ticket', ticket.id,
                after={'score': body.score, 'resolution': body.resolution, 'answered_at': answered.isoformat()})


def send_survey(payload):
    message = EmailMessage()
    message['From'] = get_settings().mail_from
    message['To'] = payload['email']
    message['Subject'] = 'AgeCare: cuéntanos cómo fue la atención'
    message.set_content(f"Tu ticket #{payload['number']} se marcó como resuelto.\n\n"
        f"Puedes evaluar la atención aquí:\n{payload['url']}\n\n"
        'Responder es voluntario. El enlace dura 14 días y admite una sola respuesta.\n'
        'No incluyas contraseñas ni información médica o personal innecesaria.\n')
    send_message(message)


async def deliver_pending(ticket_id=None, recipient=None):
    async with get_session_factory()() as db:
        query = select(models.TicketSurvey).where(models.TicketSurvey.delivery_status == 'queued',
            models.TicketSurvey.next_attempt_at <= now_utc())
        if ticket_id is not None:
            query = query.where(models.TicketSurvey.ticket_id == ticket_id)
        row = await db.scalar(query.order_by(models.TicketSurvey.created_at).limit(1))
        if row is None:
            return False
        ticket = await db.scalar(select(models.Ticket).where(models.Ticket.id == row.ticket_id).with_for_update(skip_locked=True, of=models.Ticket))
        if ticket is None:
            return False
        if recipient is not None and ticket.requester_email.lower() != recipient.lower():
            return False
        await db.refresh(row, with_for_update=True)
        if row.delivery_status != 'queued':
            return True
        block=await recipient_block(db,ticket)
        if block:
            row.delivery_status = block
            row.payload_encrypted = None
        elif row.answered_at or row.revoked_at or as_utc(row.expires_at) <= now_utc() or ticket.status not in {'resolved', 'closed'}:
            row.delivery_status = 'cancelled'
            row.payload_encrypted = None
        else:
            try:
                payload = json.loads(decrypt(row.payload_encrypted))
                if payload['email'] != ticket.requester_email:
                    row.delivery_status = 'cancelled'
                else:
                    await asyncio.to_thread(send_survey, payload)
                    row.delivery_status = 'sent'
                row.payload_encrypted = None
            except Exception:
                # Sin tokens, destinatarios ni errores del proveedor en logs.
                row.attempts += 1
                if row.attempts >= 5:
                    row.delivery_status = 'failed'
                    row.payload_encrypted = None
                else:
                    row.next_attempt_at = now_utc() + timedelta(seconds=30 * 2 ** row.attempts)
        await db.commit()
        return True


async def survey_mail_worker():
    while True:
        try:
            found = await deliver_pending()
        except Exception:
            found = False
        await asyncio.sleep(1 if found else 5)
