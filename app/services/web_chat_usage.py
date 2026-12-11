"""Consumo del chat web por cliente (docs/features/CHAT_WEB.md): conversaciones y turnos del mes,
chats a la vez y widgets activos. Lo usa la API del cliente, el Plan y la admision del chat.

Como los minutos, una conversacion y sus turnos cuentan en el mes en que empezo (billing_timezone).
Un chat esta "a la vez" mientras tenga un mensaje del visitante en la ventana de 5 min y no este
cerrado. No se guarda ni se cuenta la IP.
"""
import datetime
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Client, WebChat, WebWidget
from . import limits
from .quota import month_bounds

# Sin un mensaje del visitante en esta ventana, el chat deja de contar como "a la vez".
ACTIVE_WINDOW = datetime.timedelta(minutes=5)


@dataclass(frozen=True)
class Usage:
    used: int
    limit: int | None     # None = sin tope


@dataclass(frozen=True)
class WebChatUsage:
    widgets: Usage
    conversations: Usage
    turns: Usage
    active: Usage


def _bounds(now: datetime.datetime | None) -> tuple[datetime.datetime, datetime.datetime]:
    """El mes calendario en billing_timezone, en UTC naive (como `quota.month_bounds`)."""
    return month_bounds(now.replace(tzinfo=datetime.UTC) if now else None)


def month_conversations(s: Session, client_id: str, now: datetime.datetime | None = None) -> int:
    """Conversaciones del cliente creadas en el mes en curso."""
    start, end = _bounds(now)
    return s.scalar(select(func.count()).select_from(WebChat).where(
        WebChat.client_id == client_id, WebChat.created_at >= start, WebChat.created_at < end)) or 0


def month_turns(s: Session, client_id: str, now: datetime.datetime | None = None) -> int:
    """Turnos completados de las conversaciones creadas en el mes (no de las que siguen de otro mes)."""
    start, end = _bounds(now)
    return s.scalar(select(func.coalesce(func.sum(WebChat.turns), 0)).select_from(WebChat).where(
        WebChat.client_id == client_id, WebChat.created_at >= start, WebChat.created_at < end)) or 0


def active_where(now: datetime.datetime | None = None) -> list:
    """Condiciones de un chat en curso: abierto con un mensaje del visitante en la ventana de 5 min."""
    since = (now or utcnow()) - ACTIVE_WINDOW
    return [WebChat.closed_at.is_(None), WebChat.last_user_at >= since]


def active_chats(s: Session, client_id: str | None = None, now: datetime.datetime | None = None) -> int:
    """Chats abiertos con un mensaje del visitante en la ventana de 5 min. Sin `client_id`, los de
    todos los clientes (tope global `WEB_CHAT_MAX_CONCURRENT`)."""
    where = active_where(now)
    if client_id is not None:
        where.append(WebChat.client_id == client_id)
    return s.scalar(select(func.count()).select_from(WebChat).where(*where)) or 0


def active_widgets(s: Session, client_id: str) -> int:
    """Widgets no revocados del cliente (pausados tambien existen)."""
    return s.scalar(select(func.count()).select_from(WebWidget).where(
        WebWidget.client_id == client_id, WebWidget.revoked_at.is_(None))) or 0


def usage(s: Session, client: Client, now: datetime.datetime | None = None) -> WebChatUsage:
    """Lo usado y el tope efectivo (tier + ajustes) de cada limite del chat web."""
    lim = limits.effective_limits(s, client, now)
    return WebChatUsage(
        widgets=Usage(active_widgets(s, client.id), lim.max_web_widgets),
        conversations=Usage(month_conversations(s, client.id, now), lim.web_chat_conversations_month),
        turns=Usage(month_turns(s, client.id, now), lim.web_chat_turns_month),
        active=Usage(active_chats(s, client.id, now), lim.web_chat_max_concurrent),
    )
