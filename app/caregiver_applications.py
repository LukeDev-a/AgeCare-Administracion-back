"""Postulación local propia y documentos privados; nunca crea sesiones administrativas."""
import base64
import binascii
import hashlib
import json
from uuid import UUID
from typing import Literal
import re
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from fastapi import Request
from app import models
from app.account_security import encrypt
from app.audit import audit
from app.errors import conflict, invalid

MAX_FILE = 1024 * 1024

class CertificateIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    filename: str = Field(min_length=1,max_length=120)
    data: str = Field(min_length=1,max_length=1400000,repr=False)

class ApplicationIn(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)
    profession: Literal['caregiver','doctor'] = 'caregiver'
    registration_number: str | None = Field(default=None,min_length=3,max_length=60)
    zone: str = Field(min_length=2,max_length=80)
    specialties: list[str] = Field(min_length=1,max_length=10)
    languages: list[str] = Field(min_length=1,max_length=10)
    certificates: list[CertificateIn] = Field(min_length=1,max_length=3)
    confirmed: bool = Field(strict=True)

    @model_validator(mode='after')
    def medical_registration(self):
        if self.profession=='doctor':
            if not self.registration_number or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{2,59}',self.registration_number):
                raise ValueError('Indica tu número de registro profesional (3–60 letras, números, puntos o guiones).')
            self.registration_number=self.registration_number.upper()
        elif self.registration_number is not None:
            raise ValueError('El registro profesional corresponde al perfil médico.')
        return self

    @field_validator('specialties','languages')
    @classmethod
    def entries(cls, values):
        clean = list(dict.fromkeys(v.strip() for v in values))
        if any(not 2 <= len(v) <= 60 for v in clean):
            raise ValueError('Cada especialidad o idioma debe tener entre 2 y 60 caracteres.')
        return clean

def validate_file(file):
    if any(c in file.filename for c in '/\\\r\n\x00') or any(ord(c)<32 for c in file.filename):
        raise invalid('INVALID_CERTIFICATE','El nombre del archivo no es válido.')
    try:
        content = base64.b64decode(file.data,validate=True)
    except (ValueError,binascii.Error):
        raise invalid('INVALID_CERTIFICATE','No se pudo leer el certificado.') from None
    extension = file.filename.rsplit('.',1)[-1].lower()
    media = None
    if extension=='pdf' and content.startswith(b'%PDF-') and b'%%EOF' in content[-1024:]: media='application/pdf'
    if extension=='png' and content.startswith(b'\x89PNG\r\n\x1a\n'): media='image/png'
    if extension in ('jpg','jpeg') and content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9'): media='image/jpeg'
    if not media or not 1 <= len(content) <= MAX_FILE:
        raise invalid('INVALID_CERTIFICATE','Adjunta PDF, PNG o JPG de hasta 1 MB cada uno.')
    return content,media

async def own_profile(db,user_id):
    return await db.scalar(select(models.CaregiverProfile).where(models.CaregiverProfile.app_account_id==user_id))

async def application_out(db, profile):
    if profile is None: return {'profile':None}
    files=(await db.scalars(select(models.CaregiverCertificate).where(models.CaregiverCertificate.caregiver_id==profile.id)
        .order_by(models.CaregiverCertificate.created_at,models.CaregiverCertificate.id))).all()
    return {'profile':dict(caregiver_id=str(profile.id),name=profile.name,zone=profile.zone,specialties=profile.specialties,
        profession=profile.profession,registration_number=profile.registration_number,version=profile.version,
        languages=profile.languages,status=profile.status,certifications_verified=profile.certifications_verified,
        suspension_reason=profile.status_reason if profile.status in ('suspended','rejected') else None,
        certificates=[dict(id=str(f.id),filename=f.filename,verified=f.verified) for f in files])}

async def submit(db,request:Request,user_id,body:ApplicationIn):
    if not body.confirmed: raise invalid('CONFIRMATION_REQUIRED','Confirma el envío de tu postulación.')
    # Validate all documents before making changes. The global scenario lock serializes retries.
    decoded=[validate_file(f) for f in body.certificates]
    if len({hashlib.sha256(data).hexdigest() for data,media in decoded}) != len(decoded):
        raise invalid('DUPLICATE_CERTIFICATE','No adjuntes el mismo certificado más de una vez.')
    fingerprint=hashlib.sha256(json.dumps(body.model_dump(),sort_keys=True).encode()).hexdigest()
    previous=await own_profile(db,user_id)
    if previous:
        if previous.application_hash==fingerprint: return await application_out(db,previous)
        raise conflict('APPLICATION_EXISTS','Ya tienes una postulación. Consulta su estado antes de enviar otra.')
    if body.registration_number and await db.scalar(select(models.CaregiverProfile.id).where(
            models.CaregiverProfile.registration_number==body.registration_number)):
        raise conflict('REGISTRATION_EXISTS','Ese registro profesional ya tiene una postulación. Revisa los datos con administración.')
    account=await db.get(models.AppAccount,user_id)
    if not account.is_active: raise conflict('ACCOUNT_INACTIVE','La cuenta no está habilitada para postular.')
    profile=models.CaregiverProfile(app_account_id=user_id,application_hash=fingerprint,name=account.full_name,email=account.email,
        profession=body.profession,registration_number=body.registration_number,
        zone=body.zone,specialties=body.specialties,languages=body.languages,status='pending',
        certifications_count=len(decoded),certifications_verified=False,reviews_count=0)
    db.add(profile); await db.flush()
    for file,(data,media) in zip(body.certificates,decoded):
        db.add(models.CaregiverCertificate(caregiver_id=profile.id,filename=file.filename,media_type=media,
            size_bytes=len(data),file_encrypted=encrypt(base64.b64encode(data).decode()),verified=False,version=1))
    await db.flush()
    await audit(db,request,'app_preview.caregiver_apply','caregiver_profile',profile.id,
        after={'name':profile.name,'profession':profile.profession,'status':'pending','certificates_count':len(decoded),'source':'app_local'})
    return await application_out(db,profile)
