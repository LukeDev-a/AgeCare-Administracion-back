"""Esquemas de contenido, marketplace y moderación."""
from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, StrictBool, field_validator, model_validator

from app.enums import (CaregiverStatus, ContentStatus, ContentType, ModerationItemType,
                       ModerationStatus, RejectReason)


# ---- Contenido ----
class ContentItemOut(BaseModel):
    id: UUID
    type: ContentType
    title: str
    body: str
    audio_available: bool
    audio_status: str = "pending"
    audio_error: str | None = None
    audio_url: str | None = None
    text_version: int = 1
    approved_version: int | None = None
    reviewed_by_name: str | None = None
    reviewed_at: datetime | None = None
    source_candidate_id: UUID | None = None
    provenance: dict | None = None
    tags: list[str]
    status: ContentStatus
    publish_at: datetime | None
    scheduled_without_audio: bool = False
    scheduled_audio_exception_reason: str | None = None
    published_at: datetime | None
    created_by_name: str | None
    updated_at: datetime


class ContentCreateIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    type: ContentType
    title: str = Field(min_length=3, max_length=160)
    body: str = Field(min_length=10, max_length=4000)
    tags: list[str] = Field(default_factory=list, max_length=10)
    publish_at: datetime | None = None


class ContentPatchIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    title: str | None = Field(default=None, min_length=3, max_length=160)
    body: str | None = Field(default=None, min_length=10, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=10)
    publish_at: datetime | None = None


    @model_validator(mode='after')
    def reject_null_text(self):
        if any(getattr(self, field) is None for field in self.model_fields_set - {'publish_at'}):
            raise ValueError('Solo la programación admite null para quitar la fecha.')
        return self


class ContentPublishWithoutAudioIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    version: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=500)
    review_confirmed: StrictBool

    @field_validator('review_confirmed')
    @classmethod
    def require_review(cls, value):
        if value is not True:
            raise ValueError('Confirma la revisión del texto antes de publicar sin audio.')
        return value


class ContentScheduleWithoutAudioIn(ContentPublishWithoutAudioIn):
    publish_at: datetime


# ---- Marketplace ----
class CaregiverPublicOut(BaseModel):
    profession: Literal['caregiver','doctor'] = 'caregiver'
    accepts_requests: bool = False
    caregiver_id: UUID
    name: str
    zone: str
    specialties: list[str]
    languages: list[str]
    certifications_count: int
    certifications_verified: bool
    rating_avg: float | None
    reviews_count: int


class CaregiverOut(BaseModel):
    profession: Literal['caregiver','doctor'] = 'caregiver'
    registration_number: str | None = None
    version: int = 1
    caregiver_id: UUID
    name: str
    zone: str
    specialties: list[str]
    languages: list[str]
    certifications_count: int
    certifications_verified: bool
    rating_avg: float | None
    reviews_count: int
    status: CaregiverStatus
    submitted_at: datetime
    reviewed_by_name: str | None
    internal_note: str | None = None


class CaregiverPatchIn(BaseModel):
    model_config = {'extra':'forbid'}
    status: CaregiverStatus | None = None
    profile_version: int | None = Field(default=None, ge=1, strict=True)
    decision_confirmed: StrictBool | None = None
    reason: str | None = Field(default=None, min_length=10, max_length=1000)
    internal_note: str | None = Field(default=None, max_length=2000)
    certificate_id: UUID | None = None
    certificate_version: int | None = Field(default=None,ge=1)
    certificate_verified: StrictBool | None = None
    verification_confirmed: StrictBool | None = None
    verification_note: str | None = Field(default=None,min_length=5,max_length=500)

    @model_validator(mode='after')
    def certificate_fields(self):
        fields=('certificate_id','certificate_version','certificate_verified','verification_confirmed','verification_note')
        if any(getattr(self,f) is not None for f in fields):
            if any(getattr(self,f) is None for f in fields) or not self.verification_confirmed or self.status is not None or self.internal_note is not None:
                raise ValueError('Confirma la revisión del certificado con versión y motivo, en una operación separada.')
            if len(self.verification_note.strip())<5: raise ValueError('Explica el resultado de la revisión.')
        return self


class ProductOut(BaseModel):
    id: UUID
    name: str
    category: str
    vendor: str
    price_clp: int | None
    external_url: str
    image_url: str | None
    status: ContentStatus
    updated_at: datetime

    model_config = {"from_attributes": True}


class ProductCreateIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    name: str = Field(min_length=3, max_length=160)
    category: str = Field(min_length=2, max_length=60)
    vendor: str = Field(min_length=2, max_length=120)
    price_clp: int | None = Field(default=None, ge=0, strict=True)
    external_url: HttpUrl
    image_url: HttpUrl | None = None

    @field_validator("external_url")
    @classmethod
    def https_only(cls, v: HttpUrl) -> HttpUrl:
        if v.scheme != "https":
            raise ValueError("El enlace externo debe usar https.")
        return v


class ProductPatchIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    name: str | None = Field(default=None, min_length=3, max_length=160)
    category: str | None = Field(default=None, min_length=2, max_length=60)
    vendor: str | None = Field(default=None, min_length=2, max_length=120)
    price_clp: int | None = Field(default=None, ge=0, strict=True)
    external_url: HttpUrl | None = None
    image_url: HttpUrl | None = None
    status: ContentStatus | None = None

    @model_validator(mode='after')
    def validate_patch(self):
        for field in self.model_fields_set - {'price_clp', 'image_url'}:
            if getattr(self, field) is None:
                raise ValueError('Solo precio e imagen admiten null.')
        if self.external_url is not None and self.external_url.scheme != 'https':
            raise ValueError('El enlace externo debe usar https.')
        return self


# ---- Moderación ----
class ModerationItemOut(BaseModel):
    is_safety: bool = False
    decision_note: str | None = None
    reject_reason_code: RejectReason | None = None
    content_available: bool = True
    id: UUID
    type: ModerationItemType
    content: dict
    author: dict
    reported_by: dict | None
    report_reason: str | None
    status: ModerationStatus
    decided_by_name: str | None
    decided_at: datetime | None
    created_at: datetime


class ApproveIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    note: str | None = Field(default=None, max_length=1000)


class RejectIn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    reason_code: RejectReason
    note: str | None = Field(default=None, max_length=1000)
