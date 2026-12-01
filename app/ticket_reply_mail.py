"""Entrega puntual de una respuesta pública. Sin worker ni lectura automática del buzón."""
import asyncio,json
from email.message import EmailMessage
from email.utils import parseaddr
from sqlalchemy import select
from app import models
from app.account_security import encrypt,decrypt
from app.audit import audit
from app.config import get_settings
from app.database import get_session_factory
from app.errors import ApiError,conflict
from app.invitation_mail import ensure_mail_configured,send_message
from app.security import now_utc
from app.ticket_surveys import recipient_block

async def prepare_reply_email(db,ticket,reply):
    if reply.internal or reply.author_type!='admin' or reply.source!='console':
        raise conflict('INVALID_EMAIL_MESSAGE','Solo se envían respuestas públicas del equipo.')
    block=await recipient_block(db,ticket)
    reply.mail_payload_encrypted=None
    if block:
        reply.mail_delivery_status=block
        return
    try:ensure_mail_configured()
    except ApiError:
        reply.mail_delivery_status='not_configured'
        return
    reply.mail_payload_encrypted=encrypt(json.dumps({'email':ticket.requester_email,'number':ticket.number,
        'subject':ticket.subject,'body':reply.body}))
    reply.mail_delivery_status='queued'

def send_reply(payload,message_key):
    message=EmailMessage()
    sender=get_settings().mail_from
    domain=parseaddr(sender)[1].rsplit('@',1)[-1]
    message['From']=sender;message['To']=payload['email'];message['Reply-To']=sender
    message['Subject']=f"Re: [AgeCare #{payload['number']}] {payload['subject']}"
    message['Message-ID']=f'<agecare-reply-{message_key}@{domain}>'
    message.set_content(f"Respuesta del equipo de AgeCare al ticket #{payload['number']}:\n\n{payload['body']}\n\n"
        'Puedes responder a este correo manteniendo el número del ticket en el asunto.\n'
        'No incluyas contraseñas ni códigos de acceso.\n')
    result=send_message(message)
    return result.get('messageId') if isinstance(result,dict) else (result or str(message['Message-ID']))

async def deliver_reply_email(reply_id,request):
    async with get_session_factory()() as db:
        reply=await db.get(models.TicketReply,reply_id)
        if reply is None:return
        # Orden de bloqueos compartido con escritura/reintento: ticket y después mensaje.
        ticket=await db.scalar(select(models.Ticket).where(models.Ticket.id==reply.ticket_id).with_for_update(of=models.Ticket))
        await db.refresh(reply,with_for_update=True)
        if reply.mail_delivery_status!='queued':return
        block=await recipient_block(db,ticket)
        if reply.internal or reply.author_type!='admin' or reply.source!='console':block='cancelled'
        try:
            payload=json.loads(decrypt(reply.mail_payload_encrypted)) if not block else None
            if payload and (payload.get('email')!=ticket.requester_email or payload.get('body')!=reply.body):block='recipient_unavailable'
        except Exception:
            block='failed';payload=None
        if block:
            reply.mail_delivery_status=block;reply.mail_payload_encrypted=None
            await db.commit();return
        reply.mail_delivery_status='sending';reply.mail_attempts+=1;reply.mail_attempted_at=now_utc()
        await db.commit()  # Un reinicio durante SMTP no permite repetir silenciosamente el envío.
        try:
            message_id=await asyncio.to_thread(send_reply,payload,reply_id.hex)
            status='sent'
        except Exception:
            message_id=None;status='failed'  # No confirmar recepción ante un error ambiguo del proveedor.
        await db.refresh(reply,with_for_update=True)
        if reply.mail_delivery_status!='sending':return
        reply.mail_delivery_status=status
        if status=='sent':
            reply.mail_message_id=str(message_id)[:254] if message_id else None
            reply.mail_payload_encrypted=None
        await audit(db,request,'ticket.email_delivery','ticket',ticket.id,
            after={'reply_id':str(reply.id),'delivery_status':status,'attempts':reply.mail_attempts})
        await db.commit()
