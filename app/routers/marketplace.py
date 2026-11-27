"""Sección 10 — Catálogos del marketplace."""
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, select

from app import models
from app.audit import audit
from app.deps import Db, require, catalog_reader
from app.enums import CaregiverStatus, ContentStatus, WRITE
from app.errors import conflict, invalid, not_found, forbidden
from app.schemas.common import Page
from app.schemas.operation import (CaregiverOut, CaregiverPatchIn, ProductCreateIn, ProductOut,
                                   ProductPatchIn)
from app.security import now_utc
from pydantic import ValidationError

router = APIRouter(prefix="/marketplace", tags=["Catálogos marketplace"])


def _cg_out(c: models.CaregiverProfile, include_note: bool = False) -> CaregiverOut:
    return CaregiverOut(caregiver_id=c.id, name=c.name, zone=c.zone,
                        specialties=c.specialties or [], languages=c.languages or [],
                        certifications_count=c.certifications_count, certifications_verified=c.certifications_verified,
                        rating_avg=c.rating_avg,
                        reviews_count=c.reviews_count, status=CaregiverStatus(c.status),
                        submitted_at=c.submitted_at, reviewed_by_name=c.reviewed_by_name,
                        internal_note=c.internal_note if include_note else None)


# ---------- 10.1 Listar cuidadoras ----------
@router.get("/caregivers", response_model=Page[CaregiverOut])
async def list_caregivers(db: Db,
                          status_f: CaregiverStatus | None = Query(default=None, alias="status"),
                          zone: str | None = None,
                          specialty: str | None = None,
                          q: str | None = Query(default=None, max_length=120),
                          page: int = Query(default=1, ge=1),
                          page_size: int = Query(default=25, ge=1, le=100),
                          admin: models.AdminUser = require("marketplace")):
    stmt = select(models.CaregiverProfile)
    if status_f:
        stmt = stmt.where(models.CaregiverProfile.status == status_f)
    if zone:
        stmt = stmt.where(models.CaregiverProfile.zone.ilike(f"%{zone}%"))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(models.CaregiverProfile.name.ilike(like) |
                          models.CaregiverProfile.email.ilike(like))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(models.CaregiverProfile.submitted_at.desc())
                             .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    if specialty:  # las especialidades viven en JSON; filtro en memoria sobre la página
        rows = [r for r in rows if specialty.lower() in [s.lower() for s in (r.specialties or [])]]
    return Page(items=[_cg_out(c, include_note=admin.role in WRITE['marketplace']) for c in rows],
                page=page, page_size=page_size, total=total)


# ---------- 10.2 Aprobar / suspender / anotar ----------
@router.patch("/caregivers/{caregiver_id}", response_model=CaregiverOut)
async def patch_caregiver(caregiver_id: UUID, body: CaregiverPatchIn, request: Request, db: Db,
                          admin: models.AdminUser = require("marketplace", write=True)):
    c = await db.get(models.CaregiverProfile, caregiver_id)
    if c is None:
        raise not_found()
    before = {"status": c.status, "reason": c.status_reason, "internal_note": c.internal_note}
    if body.status is not None:
        if body.status == CaregiverStatus.approved and not c.certifications_verified:
            raise conflict("CERTIFICATION_REQUIRED",
                           "No puede aprobarse un perfil sin certificación verificada.")
        if body.status == CaregiverStatus.suspended and not body.reason:
            raise invalid("REASON_REQUIRED", "Para suspender un perfil debes indicar el motivo.")
        c.status = body.status
        c.status_reason = body.reason
        c.reviewed_by = admin.id
        c.reviewed_by_name = admin.full_name
        # Al suspender se notificaría a la cuidadora con el motivo.
    if body.internal_note is not None:
        c.internal_note = body.internal_note
    await audit(db, request, "marketplace.caregiver_update", "caregiver_profile", c.id,
                before=before, after={"status": c.status, "reason": c.status_reason, "internal_note": c.internal_note})
    return _cg_out(c, include_note=True)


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
