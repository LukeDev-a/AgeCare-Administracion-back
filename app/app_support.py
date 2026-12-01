"""Acceso local del solicitante a las rutas de soporte existentes; nunca concede permisos de personal."""
from datetime import datetime
from uuid import UUID
from typing import Literal
from fastapi import Depends,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from app import models
from app.deps import Db,get_current_admin
from app.enums import READ,TicketCategory,TicketStatus,TicketChannel
from app.config import get_settings
from app.errors import forbidden,unauthorized
from app.security import as_utc,now_utc

class AppSurveyOut(BaseModel):
    status: Literal['available','answered','expired','unavailable']
    expires_at: datetime | None = None
    answered_at: datetime | None = None
    score: int | None = None
    resolution: Literal['yes','partially','no'] | None = None
    comment: str | None = None

def app_survey_out(ticket, row):
    if ticket.csat_score is not None or (row and row.answered_at):
        return AppSurveyOut(status='answered',expires_at=row.expires_at if row else None,
            answered_at=row.answered_at if row else None,score=ticket.csat_score,
            resolution=row.resolution if row else None,comment=ticket.csat_comment)
    if row is None:return None
    status=('unavailable' if row.revoked_at or ticket.status not in {'resolved','closed'}
        else 'expired' if as_utc(row.expires_at)<=now_utc() else 'available')
    return AppSurveyOut(status=status,expires_at=row.expires_at)

def support_reader():
    async def reader(request:Request,response:Response,db:Db):
        response.headers['Cache-Control']='no-store'
        token=request.headers.get('authorization','').removeprefix('Bearer ')
        settings=get_settings()
        if (settings.environment=='dev' and settings.app_preview_enabled and settings.end_users_demo_enabled
            and request.headers.get('authorization','').startswith('Bearer ') and '.' not in token and 40<=len(token)<=200):
            from app.routers.app_preview import local_only,current_access
            local_only(request,response)
            await current_access(request,db)
            account=request.state.app_account
            if account is None or not account.is_active:raise unauthorized('Esta cuenta no está habilitada.')
            return account
        admin=await get_current_admin(request,db)
        if admin.role not in READ['support']:raise forbidden()
        return admin
    return Depends(reader)

class AppTicketCreateIn(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id:UUID
    subject:str=Field(min_length=5,max_length=160)
    description:str=Field(min_length=1,max_length=8000)
    category:TicketCategory
    confirmed:bool=Field(strict=True)

class AppReplyCreateIn(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id:UUID
    body:str=Field(min_length=1,max_length=8000)

class AppTicketOut(BaseModel):
    id:UUID
    number:int
    subject:str
    category:TicketCategory
    status:TicketStatus
    channel:TicketChannel
    created_at:datetime
    updated_at:datetime

class AppTicketDetailOut(AppTicketOut):
    description:str
    survey:AppSurveyOut | None = None

def app_ticket_out(ticket,detail=False,survey=None):
    values={key:getattr(ticket,key) for key in AppTicketOut.model_fields}
    if detail:return AppTicketDetailOut(**values,description=ticket.description,survey=app_survey_out(ticket,survey))
    return AppTicketOut(**values)
