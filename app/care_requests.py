"""Solicitud propia, consentimiento del destinatario y vínculo transaccional."""
from typing import Literal
from uuid import UUID,NAMESPACE_URL,uuid5
from fastapi import Request
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select,or_
from app import models
from app.audit import audit
from app.errors import conflict,invalid,not_found
from app.security import now_utc
from app.preview_invitations import owner

class CareRequestIn(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    caregiver_id: UUID
    patient_id: UUID
    request_id: UUID
    message: str=Field(min_length=5,max_length=1000)
    confirmed: bool=Field(strict=True)

class CareDecisionIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    decision: Literal['accepted','rejected']
    version: int=Field(ge=1,strict=True)
    confirmed: bool=Field(strict=True)

async def present(db,row,user_id):
    profile=await db.get(models.CaregiverProfile,row.caregiver_id)
    patient=await db.get(models.AppPatient,row.patient_id)
    sender=await db.get(models.AppAccount,row.requester_id)
    return dict(id=str(row.id),patient_id=str(row.patient_id),patient_name=patient.full_name,
        caregiver_id=str(profile.id),caregiver_name=profile.name,requester_name=sender.full_name,
        profession=profile.profession,
        message=row.message,status=row.status,version=row.version,created_at=row.created_at,decided_at=row.decided_at,
        direction='sent' if row.requester_id==user_id else 'received',
        can_decide=profile.app_account_id==user_id and row.status=='pending')

async def request_options(db, user_id, caregiver_id):
    profile = await db.get(models.CaregiverProfile, caregiver_id)
    if profile is None or profile.status != 'approved':
        raise not_found()
    result = dict(state='unavailable', eligible_patients=[], linked_patients=[], pending_patients=[])
    if profile.app_account_id == user_id:
        return {**result, 'state': 'own_profile'}
    receiver = await db.get(models.AppAccount, profile.app_account_id) if profile.app_account_id else None
    sender = await db.get(models.AppAccount, user_id)
    if not profile.certifications_verified or not receiver or not receiver.is_active or not sender.is_active:
        return result
    patients = (await db.scalars(select(models.AppPatient).join(models.AppMembership,
        models.AppMembership.patient_id == models.AppPatient.id).where(
        models.AppMembership.user_id == user_id, models.AppMembership.role == 'family',
        models.AppMembership.is_owner.is_(True)).order_by(models.AppPatient.full_name, models.AppPatient.id))).all()
    if not patients:
        return {**result, 'state': 'no_patients'}
    ids = [p.id for p in patients]
    linked = set(await db.scalars(select(models.AppMembership.patient_id).where(
        models.AppMembership.user_id == receiver.id, models.AppMembership.patient_id.in_(ids))))
    pending = set(await db.scalars(select(models.CareRequest.patient_id).where(
        models.CareRequest.caregiver_id == caregiver_id, models.CareRequest.patient_id.in_(ids),
        models.CareRequest.status == 'pending')))
    for patient in patients:
        key = 'linked_patients' if patient.id in linked else 'pending_patients' if patient.id in pending else 'eligible_patients'
        result[key].append(dict(patient_id=str(patient.id), full_name=patient.full_name))
    result['state'] = 'available' if result['eligible_patients'] else 'pending' if result['pending_patients'] else 'linked'
    return result


async def list_requests(db,user_id,caregiver_id=None):
    stmt=select(models.CareRequest).join(models.CaregiverProfile,models.CaregiverProfile.id==models.CareRequest.caregiver_id).where(
        or_(models.CareRequest.requester_id==user_id,models.CaregiverProfile.app_account_id==user_id))
    if caregiver_id is not None:
        stmt = stmt.where(models.CareRequest.caregiver_id == caregiver_id)
    rows=(await db.scalars(stmt.order_by(models.CareRequest.created_at.desc(),models.CareRequest.id))).all()
    result = {'items':[await present(db,row,user_id) for row in rows]}
    if caregiver_id is not None:
        result['request_options'] = await request_options(db, user_id, caregiver_id)
    return result

async def create_request(db,request:Request,user_id,body:CareRequestIn):
    if not body.confirmed: raise invalid('CONFIRMATION_REQUIRED','Confirma el envío de la solicitud de cuidado.')
    await owner(db,user_id,body.patient_id)
    key=uuid5(NAMESPACE_URL,f'care-request:{user_id}:{body.request_id}')
    previous=await db.get(models.CareRequest,key)
    if previous:
        if previous.patient_id!=body.patient_id or previous.caregiver_id!=body.caregiver_id or previous.message!=body.message:
            raise conflict('REQUEST_CONFLICT','La solicitud ya fue enviada con otros datos. Abre el formulario nuevamente.')
        return await present(db,previous,user_id)
    profile=await db.get(models.CaregiverProfile,body.caregiver_id)
    if profile is None or profile.status!='approved' or not profile.certifications_verified: raise not_found()
    if profile.app_account_id is None: raise conflict('CARE_ACCOUNT_REQUIRED','Este perfil todavía no recibe solicitudes desde la app.')
    if profile.app_account_id==user_id: raise invalid('SELF_REQUEST','No puedes enviarte una solicitud a ti mismo.')
    sender=await db.get(models.AppAccount,user_id)
    receiver=await db.get(models.AppAccount,profile.app_account_id)
    if not sender.is_active or not receiver or not receiver.is_active:
        raise conflict('ACCOUNT_INACTIVE','Una de las cuentas no está habilitada para esta solicitud.')
    if await db.scalar(select(models.AppMembership.id).where(models.AppMembership.patient_id==body.patient_id,
            models.AppMembership.user_id==receiver.id)):
        raise conflict('ALREADY_LINKED','Esta persona ya participa en el círculo de este adulto mayor.')
    pending=await db.scalar(select(models.CareRequest.id).where(models.CareRequest.patient_id==body.patient_id,
        models.CareRequest.caregiver_id==body.caregiver_id,models.CareRequest.status=='pending'))
    if pending: raise conflict('REQUEST_PENDING','Ya existe una solicitud pendiente para este profesional y este adulto mayor.')
    row=models.CareRequest(id=key,patient_id=body.patient_id,caregiver_id=body.caregiver_id,requester_id=user_id,
        message=body.message,status='pending',version=1)
    db.add(row);await db.flush()
    await audit(db,request,'app_preview.care_request','care_request',row.id,
        after={'name':profile.name,'patient_id':str(row.patient_id),'status':'pending','source':'app_local'})
    return await present(db,row,user_id)

async def decide(db,request,user_id,request_id,body:CareDecisionIn):
    if not body.confirmed: raise invalid('CONFIRMATION_REQUIRED','Confirma tu decisión antes de continuar.')
    row=await db.scalar(select(models.CareRequest).where(models.CareRequest.id==request_id).with_for_update())
    if row is None: raise not_found()
    profile=await db.get(models.CaregiverProfile,row.caregiver_id)
    if profile.app_account_id!=user_id: raise not_found()
    if row.status!='pending':
        if row.status==body.decision:return await present(db,row,user_id)
        raise conflict('REQUEST_DECIDED','Esta solicitud ya tiene una decisión registrada.')
    if row.version!=body.version:raise conflict('VERSION_CONFLICT','La solicitud cambió. Actualiza y revisa antes de continuar.')
    if body.decision=='accepted':
        if profile.status!='approved' or not profile.certifications_verified:
            raise conflict('PROFILE_NOT_APPROVED','Tu perfil debe estar aprobado para aceptar solicitudes.')
        await owner(db,row.requester_id,row.patient_id)
        sender=await db.get(models.AppAccount,row.requester_id)
        receiver=await db.get(models.AppAccount,user_id)
        if not sender.is_active or not receiver.is_active:raise conflict('ACCOUNT_INACTIVE','Una de las cuentas no está habilitada.')
        member=await db.scalar(select(models.AppMembership).where(models.AppMembership.patient_id==row.patient_id,
            models.AppMembership.user_id==user_id))
        if member is not None:raise conflict('ALREADY_LINKED','Ya participas en el círculo. No se modificó tu rol.')
        db.add(models.AppMembership(patient_id=row.patient_id,user_id=user_id,role=profile.profession,is_owner=False))
    before={'status':row.status,'version':row.version}
    row.status=body.decision;row.version+=1;row.decided_at=now_utc()
    await db.flush()
    if body.decision=='accepted':
        from app.unified_analytics import refresh_unified
        await refresh_unified(db)
    await audit(db,request,'app_preview.care_decide','care_request',row.id,before=before,
        after={'name':profile.name,'status':row.status,'version':row.version,'patient_id':str(row.patient_id),
            'account_id':str(user_id),'profession':profile.profession,'role':profile.profession if row.status=='accepted' else None,'source':'app_local'})
    return await present(db,row,user_id)
