"""Secciones 6 (KPIs de soporte) y 8 — Tickets de soporte."""
from datetime import timedelta
from uuid import UUID,NAMESPACE_URL,uuid5

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import case, func, or_, select,text

from app import models
from app.audit import audit
from app.deps import Db, require
from app.enums import (CATEGORY_NAMES, WRITE, AppRole, TicketCategory, TicketChannel, TicketPriority,
                       TicketStatus)
from app.errors import ApiError, conflict, not_found,invalid,forbidden
from app.app_support import support_reader,AppTicketCreateIn,AppReplyCreateIn,AppTicketOut,AppTicketDetailOut,app_ticket_out,AppSurveyOut,app_survey_out
from app.end_users_demo import demo_available
from app.schemas.common import Page
from app.schemas.support import (Assignee, ByCategoryOut, CategoryRow, Csat, ReplyCreateIn,
                                 ReplyOut, Requester, SupportDeltas, SupportSummaryOut,
                                 TicketCreateIn, TicketDetailOut, TicketOut, TicketPatchIn, SupportAgentOut)
from app.security import now_utc
from app.schemas.support import SurveyAnswerIn, SurveyDeliveryOut, SurveyPublicOut, SurveyTokenIn,AppSurveyAnswerIn
from app.schemas.support import AdminReplyOut,ReplyMailRetryIn
from app.ticket_reply_mail import prepare_reply_email,deliver_reply_email
from app.ticket_surveys import available_survey, answer_survey, answer_app_survey, queue_survey, revoke_survey,deliver_pending

router = APIRouter(prefix="/support", tags=["Soporte"])


@router.get('/agents', response_model=list[SupportAgentOut], dependencies=[require('support', write=True)])
async def list_support_agents(db: Db):
    # Catálogo mínimo para asignación; no expone correo, roles ni seguridad del personal.
    rows = await db.scalars(select(models.AdminUser).where(models.AdminUser.is_active.is_(True),
                            models.AdminUser.role.in_(WRITE['support']))
                            .order_by(models.AdminUser.full_name, models.AdminUser.id))
    return rows.all()

VALID_TRANSITIONS = {
    TicketStatus.open: {TicketStatus.in_progress, TicketStatus.resolved},
    TicketStatus.in_progress: {TicketStatus.waiting_user, TicketStatus.resolved},
    TicketStatus.waiting_user: {TicketStatus.in_progress, TicketStatus.resolved},
    TicketStatus.resolved: {TicketStatus.in_progress, TicketStatus.closed},  # reapertura o cierre
    TicketStatus.closed: set(),
}


def _ticket_out(t: models.Ticket) -> TicketOut:
    role_snapshot = (t.requester_context or {}).get('roles', {})
    roles = [role for role in AppRole if isinstance(role_snapshot, dict) and role_snapshot.get(role.value) is True]
    return TicketOut(
        id=t.id, number=t.number, subject=t.subject,
        requester=Requester(user_id=t.requester_user_id, name=t.requester_name,
                            role=AppRole(t.requester_role) if t.requester_role else None,
                            email=t.requester_email,
                            roles=roles),
        category=TicketCategory(t.category), priority=TicketPriority(t.priority),
        status=TicketStatus(t.status),
        assigned_to=Assignee(admin_id=t.assignee.id, name=t.assignee.full_name) if t.assignee else None,
        channel=TicketChannel(t.channel), created_at=t.created_at, updated_at=t.updated_at,
        first_response_at=t.first_response_at)


# ---------- 6.3 KPIs ----------
@router.get("/summary", response_model=SupportSummaryOut, dependencies=[require("support")])
async def support_summary(db: Db):
    now = now_utc()
    d30, d60 = now - timedelta(days=30), now - timedelta(days=60)

    async def count_status(status: TicketStatus) -> int:
        return (await db.execute(select(func.count()).select_from(models.Ticket)
                                 .where(models.Ticket.status == status))).scalar_one()

    resolved_30 = (await db.execute(select(func.count()).select_from(models.Ticket)
                                    .where(models.Ticket.resolved_at >= d30, models.Ticket.resolved_at <= now))).scalar_one()
    resolved_prev = (await db.execute(select(func.count()).select_from(models.Ticket)
                                      .where(models.Ticket.resolved_at >= d60, models.Ticket.resolved_at < d30))).scalar_one()

    async def avg_first_response(since, until) -> float | None:
        rows = (await db.execute(select(models.Ticket.created_at, models.Ticket.first_response_at)
                                 .where(models.Ticket.first_response_at.isnot(None),
                                        models.Ticket.first_response_at <= now,
                                        models.Ticket.first_response_at >= models.Ticket.created_at,
                                        models.Ticket.created_at >= since, models.Ticket.created_at < until))).all()
        if not rows:
            return None
        secs = [(fr - cr).total_seconds() for cr, fr in rows]
        return round(sum(secs) / len(secs) / 3600, 1)

    fr_now = await avg_first_response(d30, now)
    fr_prev = await avg_first_response(d60, d30)

    csat_q = (await db.execute(select(func.avg(models.Ticket.csat_score),
                                      func.count(models.Ticket.csat_score))
                               .where(models.Ticket.csat_score.isnot(None),
                                      models.Ticket.resolved_at >= d30, models.Ticket.resolved_at <= now))).one()
    open_now = await count_status(TicketStatus.open)

    return SupportSummaryOut(
        open=open_now,
        in_progress=await count_status(TicketStatus.in_progress),
        waiting_user=await count_status(TicketStatus.waiting_user),
        resolved_30d=resolved_30,
        first_response_hours_avg=fr_now,
        csat_avg=round(float(csat_q[0]), 1) if csat_q[0] is not None else None,
        csat_count=csat_q[1],
        deltas=SupportDeltas(
            open_wow=None,  # No existe una instantánea histórica para reconstruir esta cola.
            resolved_mom_pct=round((resolved_30 - resolved_prev) / resolved_prev, 4) if resolved_prev else None,
            first_response_mom_hours=round(fr_now - fr_prev, 1) if fr_now is not None and fr_prev is not None else None),
        computed_at=now)


# ---------- 6.4 Por categoría ----------
@router.get("/tickets/by-category", response_model=ByCategoryOut, dependencies=[require("support")])
async def by_category(db: Db, days: int = Query(default=30, ge=1, le=365)):
    since = now_utc() - timedelta(days=days)
    rows = (await db.execute(select(models.Ticket.category, func.count())
                             .where(models.Ticket.created_at >= since)
                             .group_by(models.Ticket.category)
                             .order_by(func.count().desc()))).all()
    total = sum(c for _, c in rows)
    return ByCategoryOut(days=days, total=total,
                         categories=[CategoryRow(category=TicketCategory(cat),
                                                 name=CATEGORY_NAMES[TicketCategory(cat)],
                                                 count=c, share=round(c / total, 4) if total else 0.0)
                                     for cat, c in rows])


# ---------- 8.1 Listar ----------
@router.get("/tickets", response_model=Page[TicketOut] | Page[AppTicketOut])
async def list_tickets(db: Db,
                       actor: models.AdminUser | models.AppAccount = support_reader(),
                       status_f: TicketStatus | None = Query(default=None, alias="status"),
                       priority: TicketPriority | None = None,
                       category: TicketCategory | None = None,
                       role: AppRole | None = None,
                       assigned_to: UUID | None = None,
                       q: str | None = Query(default=None, max_length=120),
                       order: str = Query(default="-created_at"),
                       page: int = Query(default=1, ge=1),
                       page_size: int = Query(default=25, ge=1, le=100)):
    stmt = select(models.Ticket)
    mobile=isinstance(actor,models.AppAccount)
    if mobile:stmt=stmt.where(models.Ticket.requester_user_id==actor.id)
    if status_f:
        stmt = stmt.where(models.Ticket.status == status_f)
    if priority:
        stmt = stmt.where(models.Ticket.priority == priority)
    if category:
        stmt = stmt.where(models.Ticket.category == category)
    if role:
        stmt = stmt.where(or_(models.Ticket.requester_role == role,
            models.Ticket.requester_context['roles'][role.value].as_boolean().is_(True)))
    if assigned_to:
        stmt = stmt.where(models.Ticket.assigned_to == assigned_to)
    if q:
        like = f"%{q.lstrip('#')}%"
        cond = models.Ticket.subject.ilike(like) | models.Ticket.requester_email.ilike(like)
        if q.lstrip("#").isdigit():
            cond = cond | (models.Ticket.number == int(q.lstrip("#")))
        stmt = stmt.where(cond)
    field = order.lstrip("-")
    priority_order = case((models.Ticket.priority == TicketPriority.low, 0),
                          (models.Ticket.priority == TicketPriority.medium, 1),
                          (models.Ticket.priority == TicketPriority.high, 2),
                          (models.Ticket.priority == TicketPriority.critical, 3), else_=4)
    col = {"created_at": models.Ticket.created_at, "updated_at": models.Ticket.updated_at,
           "priority": priority_order}.get(field, models.Ticket.created_at)
    stmt = stmt.order_by(col.desc() if order.startswith("-") else col.asc(), models.Ticket.id)
    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar_one()
    rows = (await db.execute(stmt.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    if mobile:return Page[AppTicketOut](items=[app_ticket_out(t) for t in rows],page=page,page_size=page_size,total=total)
    return Page[TicketOut](items=[_ticket_out(t) for t in rows], page=page, page_size=page_size, total=total)


async def _get_ticket(db, ticket_id: str, lock=False) -> models.Ticket:
    t = None
    raw = ticket_id.lstrip("#")
    if raw.isdigit():
        t = (await db.execute(select(models.Ticket)
                              .where(models.Ticket.number == int(raw)))).scalar_one_or_none()
    else:
        try:
            t = await db.scalar(select(models.Ticket).where(models.Ticket.id == UUID(raw)))
        except ValueError:
            t = None
    if t is None:
        raise not_found()
    if lock:
        await db.refresh(t, with_for_update={'of': models.Ticket})
    return t


# ---------- 8.2 Detalle ----------
@router.get("/tickets/{ticket_id}", response_model=TicketDetailOut | AppTicketDetailOut)
async def ticket_detail(ticket_id: str, db: Db,actor: models.AdminUser | models.AppAccount = support_reader()):
    t = await _get_ticket(db, ticket_id)
    if isinstance(actor,models.AppAccount):
        if t.requester_user_id!=actor.id:raise not_found()
        survey=await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id==t.id))
        return app_ticket_out(t,detail=True,survey=survey)
    replies = (await db.execute(select(func.count()).select_from(models.TicketReply)
                                .where(models.TicketReply.ticket_id == t.id))).scalar_one()
    base = _ticket_out(t).model_dump()
    survey = await db.scalar(select(models.TicketSurvey).where(models.TicketSurvey.ticket_id == t.id))
    return TicketDetailOut(**base, description=t.description,
                           requester_context=t.requester_context, replies_count=replies,
                           csat=Csat(score=t.csat_score, comment=t.csat_comment,
                               resolution=survey.resolution if survey else None,
                               answered_at=survey.answered_at if survey else None)
                           if t.csat_score is not None else None,
                           survey=SurveyDeliveryOut.model_validate(survey) if survey else None)


# ---------- 8.3 Crear ----------
@router.post("/tickets", response_model=TicketOut | AppTicketOut, status_code=201)
async def create_ticket(body: TicketCreateIn | AppTicketCreateIn, request: Request, db: Db,
                        actor: models.AdminUser | models.AppAccount = support_reader()):
    mobile=isinstance(actor,models.AppAccount)
    if not mobile and actor.role not in WRITE['support']:raise forbidden()
    if db.get_bind().dialect.name=='postgresql':
        await db.execute(text('SELECT pg_advisory_xact_lock(724008,1)'))
    if mobile:
        if not isinstance(body,AppTicketCreateIn):raise invalid('INVALID_APP_TICKET','La solicitud debe utilizar los datos de tu propia cuenta.')
        if not body.confirmed:raise invalid('CONFIRMATION_REQUIRED','Confirma el envío de la solicitud.')
        key=uuid5(NAMESPACE_URL,f'app-support:{actor.id}:{body.request_id}')
        previous=await db.get(models.Ticket,key)
        if previous is not None:
            if previous.requester_user_id!=actor.id or previous.channel!='app' or (previous.subject,previous.description,previous.category)!=(body.subject,body.description,body.category):
                raise conflict('REQUEST_CONFLICT','La solicitud ya se envió con otros datos. Abre un formulario nuevo.')
            return app_ticket_out(previous)
        account=actor
        roles=sorted(set(await db.scalars(select(models.AppMembership.role).where(models.AppMembership.user_id==actor.id))))
        email=actor.email
    else:
        if not isinstance(body,TicketCreateIn):raise invalid('INVALID_TICKET','Indica el correo de quien solicita ayuda.')
        # Un ticket anterior nunca acredita que el solicitante tenga cuenta.
        email = str(body.user_email).strip().lower()
        account = None
        roles = []
    if not mobile and demo_available():
        matches = (await db.scalars(select(models.AppAccount)
            .where(func.lower(models.AppAccount.email) == email).limit(2))).all()
        if len(matches) == 1:
            account = matches[0]
            roles = sorted(set(await db.scalars(select(models.AppMembership.role)
                .where(models.AppMembership.user_id == account.id))))
    if not mobile and account is None and not body.confirm_unlinked:
        raise ApiError(404, "USER_NOT_FOUND",
                       "No pudimos asociar el correo a una cuenta del directorio. Revisa el correo "
                       "o confirma la creación del ticket sin vincular una cuenta.")
    next_number = ((await db.execute(select(func.max(models.Ticket.number)))).scalar_one() or 1000) + 1
    t = models.Ticket(**({'id':key} if mobile else {}),number=next_number, subject=body.subject, description=body.description,
                      requester_user_id=account.id if account else None,
                      requester_name=account.full_name if account else email.split("@")[0],
                      requester_email=email,
                      requester_role=roles[0] if len(roles) == 1 else None,
                      requester_plan=None,
                      requester_context={'roles': {role: True for role in roles},
                          'account_state': 'Activa' if account.is_active else 'Inactiva'} if account else None,
                      category=body.category, priority=TicketPriority.medium if mobile else body.priority,
                      status=TicketStatus.open, channel=TicketChannel.app if mobile else body.channel)
    db.add(t)
    await db.flush()
    await db.refresh(t)
    await audit(db, request, "ticket.create", "ticket", t.id, after={"number": t.number})
    if mobile:await db.commit()
    return app_ticket_out(t) if mobile else _ticket_out(t)


# ---------- 8.4 Actualizar ----------
@router.patch("/tickets/{ticket_id}", response_model=TicketOut)
async def patch_ticket(ticket_id: str, body: TicketPatchIn, request: Request, db: Db,
                       admin: models.AdminUser = require("support", write=True)):
    t = await _get_ticket(db, ticket_id, lock=True)
    original_status = TicketStatus(t.status)
    before = {"status": t.status, "priority": t.priority, "category": t.category,
              "assigned_to": str(t.assigned_to) if t.assigned_to else None}
    if body.status is not None:
        current, target = TicketStatus(t.status), body.status
        if target != current and target not in VALID_TRANSITIONS[current]:
            msg = ("Transición de estado no permitida (p. ej. un ticket cerrado no puede reabrirse; "
                   "crea uno nuevo).")
            raise conflict("INVALID_TRANSITION", msg)
        t.status = target
        if target == TicketStatus.resolved and target != current:
            t.resolved_at = now_utc()
    if body.priority is not None:
        t.priority = body.priority
    if body.category is not None:
        t.category = body.category
    if "assigned_to" in body.model_fields_set:
        if body.assigned_to is not None:
            assignee = await db.get(models.AdminUser, body.assigned_to)
            if assignee is None or not assignee.is_active or assignee.role not in WRITE['support']:
                raise ApiError(404, "ASSIGNEE_NOT_FOUND", "El agente indicado no existe, está desactivado o no tiene permisos de soporte.")
        t.assigned_to = body.assigned_to
    await db.flush()
    await db.refresh(t)
    if t.status == TicketStatus.resolved and original_status != TicketStatus.resolved:
        await queue_survey(db, t, request)
    elif original_status == TicketStatus.resolved and t.status == TicketStatus.in_progress:
        await revoke_survey(db, t)
    await audit(db, request, "ticket.update", "ticket", t.id, before=before,
                after={"status": t.status, "priority": t.priority, "category": t.category,
                       "assigned_to": str(t.assigned_to) if t.assigned_to else None})
    return _ticket_out(t)


@router.post('/tickets/{ticket_id}/survey', response_model=SurveyDeliveryOut | AppSurveyOut)
async def retry_survey(ticket_id: str, request: Request, db: Db,
                       body: AppSurveyAnswerIn | None = None,
                       actor: models.AdminUser | models.AppAccount = support_reader()):
    t = await _get_ticket(db, ticket_id, lock=True)
    if isinstance(actor,models.AppAccount):
        if t.requester_user_id!=actor.id:raise not_found()
        if body is None:raise invalid('INVALID_SURVEY_RESPONSE','Completa la encuesta desde tu cuenta.')
        row=await answer_app_survey(db,t,body,request)
        return app_survey_out(t,row)
    if actor.role not in WRITE['support']:raise forbidden()
    if body is not None:raise invalid('INVALID_SURVEY_RESPONSE','Solo el solicitante puede responder la encuesta.')
    if t.status not in {'resolved', 'closed'}:
        raise conflict('TICKET_NOT_RESOLVED', 'La encuesta está disponible para tickets resueltos o cerrados.')
    if t.csat_score is not None:
        raise conflict('SURVEY_ANSWERED', 'La encuesta ya fue respondida.')
    row=await queue_survey(db,t,request)
    # Este botón autoriza un intento de esa encuesta, sin liberar otras colas.
    ticket_uuid=t.id;recipient=t.requester_email
    await db.commit()
    if row.delivery_status=='queued':
        await deliver_pending(ticket_id=ticket_uuid,recipient=recipient)
        await db.refresh(row)
    return SurveyDeliveryOut.model_validate(row)


@router.post('/surveys/inspect', response_model=SurveyPublicOut)
async def inspect_survey(body: SurveyTokenIn, response: Response, db: Db):
    response.headers['Cache-Control'] = 'no-store'
    row, ticket = await available_survey(db, body.token)
    return SurveyPublicOut(number=ticket.number, expires_at=row.expires_at,
                           answered=row.answered_at is not None or ticket.csat_score is not None)


@router.post('/surveys/answer')
async def submit_survey(body: SurveyAnswerIn, request: Request, response: Response, db: Db):
    response.headers['Cache-Control'] = 'no-store'
    await answer_survey(db, body, request)
    return {'message': 'Gracias por evaluar la atención.'}


# ---------- 8.5 Responder ----------
@router.post("/tickets/{ticket_id}/replies", response_model=AdminReplyOut | ReplyOut, status_code=201)
async def create_reply(ticket_id: str, body: AppReplyCreateIn | ReplyCreateIn | ReplyMailRetryIn, request: Request, db: Db,
                       actor: models.AdminUser | models.AppAccount = support_reader()):
    mobile=isinstance(actor,models.AppAccount)
    if not mobile and actor.role not in WRITE['support']:raise forbidden()
    t = await _get_ticket(db, ticket_id,lock=True)
    if mobile and t.requester_user_id!=actor.id:raise not_found()
    if isinstance(body,ReplyMailRetryIn):
        if mobile:raise forbidden()
        if not body.confirmed:raise invalid('CONFIRMATION_REQUIRED','Confirma el reintento de envío.')
        reply=await db.scalar(select(models.TicketReply).where(models.TicketReply.id==body.retry_email_id,
            models.TicketReply.ticket_id==t.id).with_for_update())
        if reply is None:raise not_found()
        if reply.mail_delivery_status=='sent':return AdminReplyOut.model_validate(reply)
        if reply.mail_delivery_status=='sending':raise conflict('MAIL_IN_PROGRESS','El envío está en curso o su resultado requiere comprobación; no se repetirá automáticamente.')
        if reply.mail_delivery_status=='not_requested':raise invalid('EMAIL_NOT_REQUESTED','Este mensaje se guardó sin envío por correo.')
        await prepare_reply_email(db,t,reply)
        await audit(db,request,'ticket.email_retry','ticket',t.id,after={'reply_id':str(reply.id),'delivery_status':reply.mail_delivery_status})
        await db.commit()
        if reply.mail_delivery_status=='queued':
            await deliver_reply_email(reply.id,request);await db.refresh(reply)
        return AdminReplyOut.model_validate(reply)
    if mobile:
        if not isinstance(body,AppReplyCreateIn):raise invalid('INVALID_APP_REPLY','Envía el mensaje desde tu propia cuenta, sin campos internos.')
        key=uuid5(NAMESPACE_URL,f'app-support-reply:{actor.id}:{t.id}:{body.request_id}')
        previous=await db.get(models.TicketReply,key)
        if previous is not None:
            if previous.ticket_id!=t.id or previous.author_id!=actor.id or previous.body!=body.body or previous.internal or previous.author_type!='user':
                raise conflict('REQUEST_CONFLICT','Este envío ya corresponde a otro mensaje. Actualiza antes de continuar.')
            return ReplyOut.model_validate(previous)
    else:
        if not isinstance(body,ReplyCreateIn):raise invalid('INVALID_REPLY','Utiliza el formulario de respuesta del personal.')
        if body.source=='email' and (body.internal or body.send_email):raise invalid('INVALID_EMAIL_MESSAGE','Registrar un correo recibido no puede enviarlo ni convertirlo en nota interna.')
        if body.send_email and body.internal:raise invalid('INVALID_EMAIL_MESSAGE','Las notas internas nunca se envían por correo.')
        if body.send_email or body.source=='email':
            if body.request_id is None or not body.confirmed:raise invalid('CONFIRMATION_REQUIRED','Confirma la operación con un identificador de envío.')
        if body.request_id is not None:
            key=uuid5(NAMESPACE_URL,f'admin-support-reply:{actor.id}:{t.id}:{body.request_id}')
            previous=await db.get(models.TicketReply,key)
            if previous is not None:
                if (previous.body,previous.internal,previous.source,previous.mail_delivery_status!='not_requested')!=(body.body,body.internal,body.source,body.send_email):
                    raise conflict('REQUEST_CONFLICT','Este intento ya guardó otro mensaje. Actualiza antes de continuar.')
                return AdminReplyOut.model_validate(previous)
    if TicketStatus(t.status) == TicketStatus.closed:
        raise conflict("TICKET_CLOSED", "El ticket está cerrado y no admite nuevas respuestas.")
    before={'status':t.status}
    internal=False if mobile else body.internal
    incoming=not mobile and body.source=='email'
    reply = models.TicketReply(**({'id':key} if mobile or body.request_id is not None else {}),ticket_id=t.id,
        author_type='user' if mobile or incoming else 'admin',
        author_id=t.requester_user_id if incoming else actor.id,author_name=t.requester_name if incoming else actor.full_name,
        source='app' if mobile else body.source,recorded_by_name=actor.full_name if incoming else None,
        body=body.body,internal=internal)
    db.add(reply)
    if (mobile or incoming) and t.status in (TicketStatus.waiting_user,TicketStatus.resolved):
        if t.status==TicketStatus.resolved:
            t.resolved_at=None
            await revoke_survey(db,t)
        t.status=TicketStatus.in_progress
    if not mobile and not incoming and not internal and t.first_response_at is None:
        t.first_response_at = now_utc()  # KPI de primera respuesta (6.3)
    t.updated_at=now_utc()
    await db.flush()
    if not mobile and body.send_email:await prepare_reply_email(db,t,reply)
    await audit(db, request, "ticket.reply", "ticket", t.id,before=before,
                after={"internal":internal,'author_type':reply.author_type,'source':reply.source,'status':t.status,
                       'delivery_status':reply.mail_delivery_status})
    await db.commit()
    if not mobile and reply.mail_delivery_status=='queued':
        await deliver_reply_email(reply.id,request);await db.refresh(reply)
    return ReplyOut.model_validate(reply) if mobile else AdminReplyOut.model_validate(reply)


# ---------- 8.6 Conversación ----------
@router.get("/tickets/{ticket_id}/replies", response_model=Page[AdminReplyOut] | Page[ReplyOut])
async def list_replies(ticket_id: str, request: Request, db: Db,
                       actor: models.AdminUser | models.AppAccount = support_reader(),
                       page: int = Query(default=1, ge=1),
                       page_size: int = Query(default=25, ge=1, le=100)):
    t = await _get_ticket(db, ticket_id)
    mobile=isinstance(actor,models.AppAccount)
    if mobile and t.requester_user_id!=actor.id:raise not_found()
    stmt = select(models.TicketReply).where(models.TicketReply.ticket_id == t.id)
    if mobile:stmt=stmt.where(models.TicketReply.internal.is_(False))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(models.TicketReply.created_at, models.TicketReply.id)
                             .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    await audit(db, request, "ticket.conversation_read", "ticket", t.id,
                metadata={"page": page, "page_size": page_size})
    if mobile:return Page[ReplyOut](items=[ReplyOut.model_validate(r) for r in rows],page=page,page_size=page_size,total=total)
    return Page[AdminReplyOut](items=[AdminReplyOut.model_validate(r) for r in rows],page=page,page_size=page_size,total=total)
