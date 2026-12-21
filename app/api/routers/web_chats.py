"""Chat web: la pestaña del panel con la lista y el detalle de las conversaciones del chat embebible
(docs/features/CHAT_WEB.md, "Panel: Chat web"). Mismo alcance que /calls: el cliente ve lo suyo; el admin
elige el cliente o ve todos. El detalle trae las trazas del LLM (es la vista privada, no la del visitante)."""
import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query

from ...config import settings
from ...services.errors import Invalid, NotFound
from ...services.web_chats import WebChatFilter
from ...services import web_chats as service
from ..deps import DB, CurrentPrincipal, Definitions, scoped_client_id
from ..schemas import WebChatDetail, WebChatPage
from .agents import FieldQuery, field_conditions

router = APIRouter(tags=["web-chats"])


@router.get("/web-chats", response_model=WebChatPage)
def list_web_chats(
        p: CurrentPrincipal, db: DB, definitions: Definitions,
        client_id: Annotated[str | None, Query(description="Admin: un cliente (vacío = todos). Cliente: el suyo")] = None,
        agent_id: Annotated[str | None, Query(description="Solo las conversaciones de ese agente")] = None,
        status: Annotated[Literal["active", "idle", "closed"] | None, Query(
            description="active: en curso (mensaje en 5 min); idle: abierta sin mensajes; closed: cerrada")] = None,
        date_from: datetime.date | None = None, date_to: datetime.date | None = None,
        tz: Annotated[str | None, Query(description="Zona IANA de las fechas; default BILLING_TIMEZONE")] = None,
        field: FieldQuery = None,
        limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    """Las conversaciones del chat web, de la más nueva a la más vieja."""
    try:
        zone = ZoneInfo(tz or settings.billing_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise Invalid(f"Zona horaria inexistente: {tz}") from None
    flt = WebChatFilter(client_id=scoped_client_id(p, client_id), agent_id=agent_id, status=status,
                        date_from=date_from, date_to=date_to, tz=zone,
                        fields=field_conditions(db, p, agent_id, field))
    items, total = service.page(db, flt, definitions, limit, offset)
    return WebChatPage(items=items, total=total)


@router.get("/web-chats/{conversation_id}", response_model=WebChatDetail)
def get_web_chat(conversation_id: str, p: CurrentPrincipal, db: DB, definitions: Definitions):
    """Un chat web con su transcripción (con las trazas), los datos y el post-call."""
    item = service.detail(db, conversation_id, definitions)
    if item is None or not p.can_access(item["client_id"]):
        raise NotFound("Chat web inexistente")
    return item
