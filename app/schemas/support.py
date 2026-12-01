from datetime import datetime
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, StrictBool

from app.enums import (AppRole, PlanCode, TicketCategory, TicketChannel, TicketPriority,
                       TicketStatus)


class SupportDeltas(BaseModel):
    open_wow: int | None
    resolved_mom_pct: float | None
    first_response_mom_hours: float | None


class SupportSummaryOut(BaseModel):
    open: int
    in_progress: int
    waiting_user: int
    resolved_30d: int
    first_response_hours_avg: float | None
    csat_avg: float | None
    csat_count: int
    deltas: SupportDeltas
    computed_at: datetime


class CategoryRow(BaseModel):
    category: TicketCategory
    name: str
    count: int
    share: float


class ByCategoryOut(BaseModel):
    days: int
    total: int
    categories: list[CategoryRow]


class Requester(BaseModel):
    user_id: UUID | None
    name: str
    role: AppRole | None
    email: EmailStr
    roles: list[AppRole] = Field(default_factory=list)


class Assignee(BaseModel):
    admin_id: UUID
    name: str


class SupportAgentOut(BaseModel):
    id: UUID
    full_name: str

    model_config = {"from_attributes": True}


class TicketOut(BaseModel):
    id: UUID
    number: int
    subject: str
    requester: Requester
    category: TicketCategory
    priority: TicketPriority
    status: TicketStatus
    assigned_to: Assignee | None
    channel: TicketChannel
    created_at: datetime
    updated_at: datetime
    first_response_at: datetime | None


class Csat(BaseModel):
    score: int
    comment: str | None
    resolution: Literal['yes', 'partially', 'no'] | None = None
    answered_at: datetime | None = None


class SurveyDeliveryOut(BaseModel):
    delivery_status: str
    expires_at: datetime
    answered_at: datetime | None
    revoked_at: datetime | None
    model_config = {'from_attributes': True}


class SurveyTokenIn(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    model_config = {'extra': 'forbid'}


class SurveyAnswerIn(SurveyTokenIn):
    score: int = Field(ge=1, le=5, strict=True)
    resolution: Literal['yes', 'partially', 'no']
    comment: str | None = Field(default=None, max_length=1000)


class SurveyPublicOut(BaseModel):
    number: int
    expires_at: datetime
    answered: bool
    model_config = {'from_attributes': True}


class SurveyTokenIn(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    model_config = {'extra': 'forbid'}


class SurveyAnswerIn(SurveyTokenIn):
    score: int = Field(ge=1, le=5, strict=True)
    resolution: Literal['yes', 'partially', 'no']
    comment: str | None = Field(default=None, max_length=1000)


class TicketDetailOut(TicketOut):
    description: str
    requester_context: dict | None
    replies_count: int
    csat: Csat | None
    survey: SurveyDeliveryOut | None = None
    survey: SurveyDeliveryOut | None = None


class TicketCreateIn(BaseModel):
    subject: str = Field(min_length=5, max_length=160)
    description: str = Field(min_length=1, max_length=8000)
    user_email: EmailStr
    category: TicketCategory
    priority: TicketPriority = TicketPriority.medium
    channel: TicketChannel = TicketChannel.console
    confirm_unlinked: bool = False


class TicketPatchIn(BaseModel):
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    category: TicketCategory | None = None
    assigned_to: UUID | None = None
    # distinguir "no enviado" de "null para desasignar":
    model_config = {"json_schema_extra": {"note": "assigned_to=null desasigna"}}


class ReplyCreateIn(BaseModel):
    model_config={'extra':'forbid','str_strip_whitespace':True}
    body: str = Field(min_length=1, max_length=8000)
    internal: bool = False
    request_id: UUID | None = None
    source: Literal['console','email'] = 'console'
    send_email: StrictBool = False
    confirmed: StrictBool = False

class ReplyMailRetryIn(BaseModel):
    model_config={'extra':'forbid'}
    retry_email_id: UUID
    confirmed: StrictBool


class ReplyOut(BaseModel):
    id: UUID
    ticket_id: UUID
    author_type: str
    author_name: str
    body: str
    internal: bool
    created_at: datetime
    source: str = 'legacy'

    model_config = {"from_attributes": True}

class AdminReplyOut(ReplyOut):
    recorded_by_name: str | None
    mail_delivery_status: str
    mail_attempts: int
