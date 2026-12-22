"""Mensajes: los chats de WhatsApp y los salientes que no son parte de un chat, en una lista por fecha
(docs/features/WHATSAPP.md). Mismo principal y alcance que /calls."""
import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query

from ...config import settings
from ...services.errors import Invalid, NotFound
from ...services.messages import MessageFilter, Messages
from ...services.reports import Reports
from ..deps import DB, CurrentPrincipal, Definitions, scoped_client_id
from ..schemas import MessageDetail, MessagePage
from .agents import FieldQuery, field_conditions

router = APIRouter(tags=["messages"])


@router.get("/messages", response_model=MessagePage)
def list_messages(
        p: CurrentPrincipal, db: DB, definitions: Definitions,
        client_id: str | None = None, account_id: Annotated[str | None, Query(description="Número de WhatsApp")] = None,
        direction: Literal["in", "out"] | None = None,
        type: Annotated[Literal["chat", "team_notice", "team_relay", "template", "app", "other"] | None, Query(
            description="chat: conversación; team_notice y team_relay: avisos y reenvíos al equipo; template: "
                        "plantilla de campaña o envío por API; app: escrito desde la app de WhatsApp Business; "
                        "other: el resto")] = None,
        status: Annotated[Literal["active", "closed", "sent", "delivered", "read", "failed"] | None, Query(
            description="active y closed: chats; el resto, salientes (failed incluye los que no llegaron a Meta)")] = None,
        agent_id: Annotated[str | None, Query(description="Solo los chats de ese agente (sin los salientes)")] = None,
        field: FieldQuery = None,
        date_from: datetime.date | None = None, date_to: datetime.date | None = None,
        tz: Annotated[str | None, Query(description="Zona IANA de las fechas; default BILLING_TIMEZONE")] = None,
        limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    """Chats y salientes, del más nuevo al más viejo."""
    try:
        zone = ZoneInfo(tz or settings.billing_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise Invalid(f"Zona horaria inexistente: {tz}") from None
    flt = MessageFilter(client_id=scoped_client_id(p, client_id), account_id=account_id, direction=direction,
                        type=type, status=status, date_from=date_from, date_to=date_to, tz=zone,
                        agent_id=agent_id, fields=field_conditions(db, p, agent_id, field))
    items, total = Messages(db, Reports(db, definitions)).page(flt, limit, offset)
    return MessagePage(items=items, total=total)


@router.get("/messages/{message_id}", response_model=MessageDetail)
def get_message(message_id: str, p: CurrentPrincipal, db: DB, definitions: Definitions):
    detail = Messages(db, Reports(db, definitions)).detail(message_id, None if p.is_admin else p.client_id)
    if detail is None:
        raise NotFound("Mensaje inexistente")
    return detail
