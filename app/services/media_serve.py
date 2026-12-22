"""Servido de las imagenes y videos que devuelven las herramientas (docs/features/CHAT_WEB.md).

- Chat web publico: URL firmada `/api/v1/public/web-widgets/{token}/media/{media_id}?e=&s=`.
  Firma HMAC-SHA256 con una clave derivada de AUTH_SECRET (`|web-chat-media`) sobre
  `widget_id|media_id|exp`; `exp` es el del JWT del visitante. Rotar el token del widget crea otro
  widget (otro id y otro token) y la invalida. Cualquier fallo es 404 `media_not_found`, sin detalle.
- Panel: `panel_media` arma la lista de medios de una conversacion para el detalle; el archivo se
  sirve por `/api/v1/calls/{id}/media/{media_id}` con sesion.
- Disponible (`available`): fila viva y no rechazada (`media_store.live`) y archivo presente.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import utcnow
from ..models import Agent, Client, ConversationMedia, WebChat, WebWidget
from . import media_store
from .errors import NotFound

NOT_FOUND_MESSAGE = "Medio inexistente"
NOT_FOUND_CODE = "media_not_found"


def _key() -> bytes:
    # Clave propia, derivada de la de sesion: una firma de medio no vale como sesion ni al reves.
    return hashlib.sha256(f"{settings.auth_secret}|web-chat-media".encode()).digest()


def sign(widget_id: str, media_id: str, exp: int) -> str:
    message = f"{widget_id}|{media_id}|{int(exp)}".encode()
    return hmac.new(_key(), message, hashlib.sha256).hexdigest()


def _now_epoch() -> int:
    return int(utcnow().replace(tzinfo=datetime.UTC).timestamp())


def verify(widget_id: str, media_id: str, exp: int, signature: str | None, now: int | None = None) -> bool:
    """True si la firma es de este widget y medio, y `exp` todavia no vencio."""
    if not isinstance(signature, str) or not signature:
        return False
    try:
        exp = int(exp)
    except (TypeError, ValueError):
        return False
    if exp <= (now if now is not None else _now_epoch()):
        return False
    return hmac.compare_digest(sign(widget_id, media_id, exp), signature)


def public_url(token: str, widget_id: str, media_id: str, exp: int) -> str:
    return (f"/api/v1/public/web-widgets/{token}/media/{media_id}"
            f"?e={int(exp)}&s={sign(widget_id, media_id, exp)}")


def media_type(row: ConversationMedia) -> str | None:
    mime = (row.mime or "").lower()
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    return None


def available(row: ConversationMedia, now: datetime.datetime | None = None) -> bool:
    """La fila se puede servir ahora: viva, no rechazada y con el archivo en disco."""
    if not media_store.live(row, now):
        return False
    try:
        return media_store.path_of(row).is_file()
    except ValueError:
        return False


def _rows_by_id(s: Session, client_id: str, conversation_id: str, ids: list[str] | None
                ) -> dict[str, ConversationMedia]:
    clean = [i for i in dict.fromkeys(ids or []) if isinstance(i, str) and i]
    if not clean:
        return {}
    rows = s.scalars(select(ConversationMedia).where(
        ConversationMedia.client_id == client_id,
        ConversationMedia.conversation_id == conversation_id,
        ConversationMedia.id.in_(clean))).all()
    return {row.id: row for row in rows}


def done_media(s: Session, client_id: str, conversation_id: str, ids: list[str] | None, *,
               widget_id: str, token: str, exp: int, rows: dict[str, ConversationMedia] | None = None,
               now: datetime.datetime | None = None) -> list[dict]:
    """Los medios disponibles de una respuesta, con su URL firmada: [{type, url, caption}]."""
    if rows is None:
        rows = _rows_by_id(s, client_id, conversation_id, ids)
    out = []
    for media_id in dict.fromkeys(ids or []):
        row = rows.get(media_id)
        if row is None:
            continue
        kind = media_type(row)
        if kind is None or not available(row, now):
            continue
        out.append({"type": kind, "url": public_url(token, widget_id, row.id, exp), "caption": row.caption})
    return out


def transcript_media(s: Session, client_id: str, conversation_id: str, ids: list[str] | None, *,
                     widget_id: str, token: str, exp: int,
                     rows: dict[str, ConversationMedia] | None = None,
                     now: datetime.datetime | None = None) -> list[dict]:
    """Los medios de un mensaje para la transcripcion: [{type, url | null, caption, available}]."""
    if rows is None:
        rows = _rows_by_id(s, client_id, conversation_id, ids)
    out = []
    for media_id in dict.fromkeys(ids or []):
        row = rows.get(media_id)
        if row is None:
            continue
        kind = media_type(row)
        if kind is None:
            continue
        ok = available(row, now)
        out.append({
            "type": kind,
            "url": public_url(token, widget_id, row.id, exp) if ok else None,
            "caption": row.caption,
            "available": ok,
        })
    return out


def load_rows(s: Session, client_id: str, conversation_id: str, ids: list[str] | None
              ) -> dict[str, ConversationMedia]:
    """Carga en una consulta las filas de una conversacion para armar varios mensajes."""
    return _rows_by_id(s, client_id, conversation_id, ids)


def panel_media(s: Session, conversation_id: str, now: datetime.datetime | None = None) -> list[dict]:
    """Los medios de una conversacion para el detalle del panel (llamadas y chat web)."""
    rows = s.scalars(select(ConversationMedia).where(
        ConversationMedia.conversation_id == conversation_id)
        .order_by(ConversationMedia.turn, ConversationMedia.created_at, ConversationMedia.id)).all()
    return [{
        "id": row.id,
        "type": media_type(row),
        "mime": row.mime,
        "caption": row.caption,
        "width": row.width,
        "height": row.height,
        "duration_ms": row.duration_ms,
        "status": row.status,
        "available": available(row, now),
    } for row in rows]


def public_file(s: Session, token: str, media_id: str, e: str | None, signature: str | None
                ) -> tuple[Path, str, int]:
    """El archivo de un medio publico del chat web: (ruta, mime, segundos de cache hasta `exp`).
    Widget activo por token, firma y vencimiento, fila viva, conversacion del widget y archivo presente;
    si no, NotFound sin detalle."""
    def not_found() -> NotFound:
        return NotFound(NOT_FOUND_MESSAGE, NOT_FOUND_CODE)

    try:
        exp = int(e) if e is not None else 0
    except (TypeError, ValueError):
        raise not_found() from None
    if exp <= 0 or not signature:
        raise not_found()
    widget = s.scalar(select(WebWidget).where(WebWidget.token == token, WebWidget.revoked_at.is_(None)))
    if widget is None:
        raise not_found()
    now = _now_epoch()
    if not verify(widget.id, media_id, exp, signature, now=now):
        raise not_found()
    agent = s.get(Agent, widget.agent_id)
    client = s.get(Client, widget.client_id)
    if (agent is None or agent.archived_at is not None or client is None or not client.active
            or widget.paused):
        raise not_found()
    row = media_store.get(s, widget.client_id, media_id)
    if row is None:
        raise not_found()
    chat = s.get(WebChat, row.conversation_id)
    if chat is None or chat.widget_id != widget.id or chat.client_id != widget.client_id:
        raise not_found()
    if not available(row):
        raise not_found()
    path = media_store.path_of(row)
    return path, row.mime or "application/octet-stream", max(0, exp - now)
