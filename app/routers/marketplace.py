"""Sección 10 — Catálogos del marketplace."""
from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, select

from app import models
from app.audit import audit
from app.caregiver_reviews import visible_review_summaries
from app.deps import Db, require, catalog_reader
from app.enums import CaregiverStatus, ContentStatus, WRITE
from app.errors import conflict, invalid, not_found, forbidden
from app.schemas.common import Page
from app.schemas.operation import (CaregiverOut, CaregiverPublicOut, CaregiverPatchIn, ProductCreateIn, ProductOut,
                                   ProductPatchIn)
from app.security import now_utc
from pydantic import ValidationError

router = APIRouter(prefix="/marketplace", tags=["Catálogos marketplace"])


def _cg_out(c: models.CaregiverProfile, include_note: bool = False, summaries=None) -> CaregiverOut:
    count, rating = (summaries or {}).get(c.id, (0, None)) if c.profession == 'caregiver' else (c.reviews_count, c.rating_avg)
    return CaregiverOut(caregiver_id=c.id, name=c.name, zone=c.zone,
                        profession=c.profession,registration_number=c.registration_number if include_note else None,version=c.version,
                        specialties=c.specialties or [], languages=c.languages or [],
                        certifications_count=c.certifications_count, certifications_verified=c.certifications_verified,
                        rating_avg=rating,
                        reviews_count=count, status=CaregiverStatus(c.status),
                        submitted_at=c.submitted_at, reviewed_by_name=c.reviewed_by_name,
                        internal_note=c.internal_note if include_note else None)


# ---------- 10.1 Listar cuidadoras ----------
@router.get("/caregivers", response_model=Page[CaregiverOut] | Page[CaregiverPublicOut])
async def list_caregivers(db: Db,
                          response: Response,
                          caregiver_id: UUID | None = None,
                          profession: Literal['caregiver','doctor'] | None = None,
                          status_f: CaregiverStatus | None = Query(default=None, alias="status"),
                          zone: str | None = None,
                          specialty: str | None = None,
                          q: str | None = Query(default=None, max_length=120),
                          page: int = Query(default=1, ge=1),
                          page_size: int = Query(default=25, ge=1, le=100),
                          admin: models.AdminUser | None = catalog_reader("marketplace")):
    response.headers['Cache-Control'] = 'no-store'
    stmt = select(models.CaregiverProfile)
    if profession is not None or caregiver_id is None:
        stmt=stmt.where(models.CaregiverProfile.profession==(profession or 'caregiver'))
    if profession=='doctor' and admin is not None and admin.role!='admin':raise forbidden()
    if admin is not None and admin.role!='admin':
        stmt=stmt.where(models.CaregiverProfile.profession=='caregiver')
    if admin is None:
        if status_f is not None and status_f != CaregiverStatus.approved:
            raise forbidden()
        stmt = stmt.where(models.CaregiverProfile.status == CaregiverStatus.approved)
        stmt = stmt.where((models.CaregiverProfile.profession!='doctor') | (
            models.CaregiverProfile.certifications_verified.is_(True) & models.CaregiverProfile.app_account_id.in_(
                select(models.AppAccount.id).where(models.AppAccount.is_active.is_(True)))))
    if caregiver_id is not None:
        stmt = stmt.where(models.CaregiverProfile.id == caregiver_id)
    if status_f:
        stmt = stmt.where(models.CaregiverProfile.status == status_f)
    if zone:
        stmt = stmt.where(models.CaregiverProfile.zone.ilike(f"%{zone}%"))
    if q:
        like = f"%{q}%"
        predicate = models.CaregiverProfile.name.ilike(like)
        if admin is not None:
            predicate = predicate | models.CaregiverProfile.email.ilike(like)
        stmt = stmt.where(predicate)
    ordered = stmt.order_by(models.CaregiverProfile.submitted_at.desc(), models.CaregiverProfile.id)
    if specialty:  # Filtrar antes de paginar, compatible con PostgreSQL y SQLite.
        rows = (await db.scalars(ordered)).all()
        rows = [r for r in rows if specialty.lower() in [s.lower() for s in (r.specialties or [])]]
        total = len(rows)
        rows = rows[(page - 1) * page_size:page * page_size]
    else:
        total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
        rows = (await db.scalars(ordered.offset((page - 1) * page_size).limit(page_size))).all()
    summaries = await visible_review_summaries(db, [c.id for c in rows if c.profession == 'caregiver'])
    if admin is None:
        return Page[CaregiverPublicOut](items=[CaregiverPublicOut.model_validate({**_cg_out(c, summaries=summaries).model_dump(),
            'accepts_requests':c.app_account_id is not None}) for c in rows],
                    page=page, page_size=page_size, total=total)
    return Page[CaregiverOut](items=[_cg_out(c, include_note=admin.role in WRITE['marketplace'], summaries=summaries) for c in rows],
                page=page, page_size=page_size, total=total)


# ---------- 10.2 Aprobar / suspender / anotar ----------
@router.patch("/caregivers/{caregiver_id}", response_model=CaregiverOut)
async def patch_caregiver(caregiver_id: UUID, body: CaregiverPatchIn, request: Request, db: Db,
                          admin: models.AdminUser = require("marketplace", write=True)):
    c = await db.scalar(select(models.CaregiverProfile).where(models.CaregiverProfile.id==caregiver_id).with_for_update())
    if c is None:
        raise not_found()
    if c.profession=='doctor':
        if admin.role!='admin':raise forbidden()
        if body.status is not None:
            if body.decision_confirmed is not True:raise invalid('CONFIRMATION_REQUIRED','Confirma la decisión sobre el perfil médico.')
            if body.profile_version!=c.version:raise conflict('VERSION_CONFLICT','El perfil cambió. Actualiza y revisa antes de continuar.')
            if c.status=='rejected':raise conflict('APPLICATION_REJECTED','Esta postulación ya fue rechazada.')
            if body.status==CaregiverStatus.rejected and c.status!='pending':
                raise conflict('INVALID_TRANSITION','Solo se rechazan postulaciones pendientes. Para un perfil aprobado utiliza Suspender.')
    elif body.status==CaregiverStatus.rejected:
        raise invalid('INVALID_TRANSITION','El rechazo corresponde al flujo de postulación médica.')
    before = {"status": c.status, "reason": c.status_reason, "internal_note": c.internal_note}
    if body.certificate_id is not None:
        if c.status == CaregiverStatus.approved:
            raise conflict('PROFILE_ALREADY_APPROVED','Suspende el perfil antes de modificar la verificación de sus certificados.')
        certificate=await db.scalar(select(models.CaregiverCertificate).where(
            models.CaregiverCertificate.id==body.certificate_id,models.CaregiverCertificate.caregiver_id==c.id).with_for_update())
        if certificate is None: raise not_found()
        if certificate.version != body.certificate_version:
            raise conflict('VERSION_CONFLICT','Otro integrante revisó este certificado. Actualiza antes de continuar.')
        old={'verified':certificate.verified,'version':certificate.version}
        certificate.verified=body.certificate_verified
        certificate.version+=1
        certificate.verified_at=now_utc()
        certificate.verified_by_name=admin.full_name
        certificate.review_note=body.verification_note.strip()
        await db.flush()
        files=(await db.scalars(select(models.CaregiverCertificate).where(models.CaregiverCertificate.caregiver_id==c.id))).all()
        c.certifications_count=len(files)
        c.certifications_verified=bool(files) and all(f.verified for f in files)
        c.version+=1
        await audit(db,request,'marketplace.certificate_review','caregiver_certificate',certificate.id,actor=admin,
            before=old,after={'profession':c.profession,'verified':certificate.verified,'version':certificate.version,'reason':certificate.review_note})
        return _cg_out(c, include_note=True, summaries=await visible_review_summaries(db, [c.id]))
    if body.status is not None:
        if body.status == CaregiverStatus.approved and not c.certifications_verified:
            raise conflict("CERTIFICATION_REQUIRED",
                           "No puede aprobarse un perfil sin certificación verificada.")
        if body.status == CaregiverStatus.approved and c.app_account_id is not None:
            files=(await db.scalars(select(models.CaregiverCertificate).where(models.CaregiverCertificate.caregiver_id==c.id))).all()
            if not files or not all(f.verified for f in files):
                raise conflict('CERTIFICATION_REQUIRED','Revisa y verifica todos los certificados antes de aprobar.')
        if body.status in (CaregiverStatus.suspended,CaregiverStatus.rejected) and (not body.reason or len(body.reason.strip())<10):
            raise invalid("REASON_REQUIRED", "Para suspender o rechazar un perfil debes indicar el motivo (10–1000 caracteres).")
        if c.profession=='doctor' and body.status==CaregiverStatus.approved and not c.registration_number:
            raise conflict('REGISTRATION_REQUIRED','Falta el registro profesional.')
        c.status = body.status
        c.status_reason = body.reason
        c.reviewed_by = admin.id
        c.reviewed_by_name = admin.full_name
        # Al suspender se notificaría a la cuidadora con el motivo.
    if body.internal_note is not None:
        c.internal_note = body.internal_note
    c.version+=1
    await audit(db, request, "marketplace.caregiver_update", "caregiver_profile", c.id,
                before=before, after={"name":c.name,"profession":c.profession,"status": c.status, "reason": c.status_reason, "internal_note": c.internal_note})
    return _cg_out(c, include_note=True, summaries=await visible_review_summaries(db, [c.id]))


@router.get('/caregivers/{caregiver_id}/certificates')
async def caregiver_certificates(caregiver_id: UUID,request: Request,db: Db,response: Response,
                                 certificate_id: UUID | None=None,
                                 admin: models.AdminUser = require('marketplace',write=True)):
    response.headers['Cache-Control']='no-store'
    profile=await db.get(models.CaregiverProfile,caregiver_id)
    if profile is None: raise not_found()
    if profile.profession=='doctor' and admin.role!='admin':raise forbidden()
    files=(await db.scalars(select(models.CaregiverCertificate).where(models.CaregiverCertificate.caregiver_id==caregiver_id)
        .order_by(models.CaregiverCertificate.created_at,models.CaregiverCertificate.id))).all()
    if certificate_id is not None:
        certificate=next((f for f in files if f.id==certificate_id),None)
        if certificate is None: raise not_found()
        import base64
        from urllib.parse import quote
        from app.account_security import decrypt
        await audit(db,request,'marketplace.certificate_download','caregiver_certificate',certificate.id,actor=admin,
            after={'caregiver_id':str(caregiver_id),'profession':profile.profession})
        return Response(content=base64.b64decode(decrypt(certificate.file_encrypted)),media_type='application/octet-stream',
            headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
                'Content-Disposition':"attachment; filename*=UTF-8''"+quote(certificate.filename,safe='')})
    return {'items':[dict(id=str(f.id),filename=f.filename,media_type=f.media_type,size_bytes=f.size_bytes,
        verified=f.verified,version=f.version,verified_at=f.verified_at,verified_by_name=f.verified_by_name,
        review_note=f.review_note) for f in files]}


# ---------- 10.3 Listar artículos ----------
@router.get("/products", response_model=Page[ProductOut])
async def list_products(db: Db,
                        response: Response,
                        category: str | None = None,
                        status_f: ContentStatus | None = Query(default=None, alias="status"),
                        q: str | None = Query(default=None, max_length=120),
                        page: int = Query(default=1, ge=1),
                        page_size: int = Query(default=25, ge=1, le=100),
                        admin: models.AdminUser | None = catalog_reader('marketplace')):
    response.headers['Cache-Control'] = 'no-store'
    stmt = select(models.Product)
    if admin is None:
        if status_f is not None and status_f != ContentStatus.published:
            raise forbidden()
        stmt = stmt.where(models.Product.status == ContentStatus.published)
    if category:
        stmt = stmt.where(models.Product.category.ilike(f"%{category}%"))
    if status_f:
        stmt = stmt.where(models.Product.status == status_f)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(models.Product.name.ilike(like) | models.Product.vendor.ilike(like))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(models.Product.updated_at.desc(), models.Product.id)
                             .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return Page(items=[ProductOut.model_validate(p) for p in rows],
                page=page, page_size=page_size, total=total)


# ---------- 10.4 Crear artículo ----------
@router.post("/products", response_model=ProductOut, status_code=201)
async def create_product(body: ProductCreateIn, request: Request, db: Db,
                         admin: models.AdminUser = require("marketplace", write=True)):
    p = models.Product(name=body.name, category=body.category, vendor=body.vendor,
                       price_clp=body.price_clp, external_url=str(body.external_url),
                       image_url=str(body.image_url) if body.image_url else None, status=ContentStatus.draft)
    db.add(p)
    await db.flush()
    await db.refresh(p)
    await audit(db, request, "marketplace.product_create", "product", p.id, after=_product_snapshot(p))
    return ProductOut.model_validate(p)


# ---------- 10.5 Editar / archivar artículo ----------
@router.patch("/products/{product_id}", response_model=ProductOut)
async def patch_product(product_id: UUID, body: ProductPatchIn, request: Request, db: Db,
                        admin: models.AdminUser = require("marketplace", write=True)):
    p = await db.scalar(select(models.Product).where(models.Product.id == product_id).with_for_update())
    if p is None:
        raise not_found()
    before = _product_snapshot(p)
    target = body.status if body.status is not None else ContentStatus(p.status)
    transitions = {ContentStatus.draft: {ContentStatus.published},
                   ContentStatus.published: {ContentStatus.draft, ContentStatus.archived},
                   ContentStatus.archived: {ContentStatus.draft}}
    if target != p.status and target not in transitions[ContentStatus(p.status)]:
        raise conflict('INVALID_TRANSITION', 'Cambio de estado no permitido para este artículo.')
    changes = body.model_dump(exclude_unset=True)
    for field in ('external_url', 'image_url'):
        if changes.get(field) is not None:
            changes[field] = str(changes[field])
    if target == ContentStatus.published:
        candidate = {**{field: getattr(p, field) for field in ProductCreateIn.model_fields}, **changes}
        candidate.pop('status', None)
        try:
            ProductCreateIn.model_validate(candidate)
        except ValidationError as exc:
            raise invalid('INVALID_PRODUCT', 'Revisa los datos obligatorios y enlaces antes de publicar.') from exc
    if all(getattr(p, field) == value for field, value in changes.items()):
        return ProductOut.model_validate(p)
    for field, value in changes.items():
        setattr(p, field, value)
    p.updated_at = now_utc()
    await db.flush()
    await db.refresh(p)
    await audit(db, request, "marketplace.product_update", "product", p.id, before=before,
                after=_product_snapshot(p))
    return ProductOut.model_validate(p)


def _product_snapshot(product):
    return {field: getattr(product, field) for field in (
        'name', 'category', 'vendor', 'price_clp', 'external_url', 'image_url', 'status')}
