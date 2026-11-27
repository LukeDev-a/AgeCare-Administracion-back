"""Identificación de observaciones de acceso del recorrido móvil local."""
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo
from app.config import get_settings
from app.security import as_utc


def session_id(user_id,at):
    day = as_utc(at).astimezone(ZoneInfo(get_settings().business_timezone)).date()
    return uuid5(NAMESPACE_URL,'app-preview-session:'+str(user_id)+':'+str(day))
