"""Sesiones y mensajes publicos del chat web (docs/features/CHAT_WEB.md).

- Admision (`start_session`): Turnstile y limites por IP, origen del sitio, y en la misma transaccion la
  conversacion y su fila de `web_chats`, con el lock del cliente (`quota.lock_client`, el mismo de la voz).
- Mensajes (`send_message`): el turno corre en una tarea propia que empuja a una cola; el SSE solo lee la cola,
  asi un visitante que cierra la pestana no corta la respuesta (se guarda y el GET la muestra al volver).
- Nada de `DB` (`get_db`) en los pedidos con stream: cada consulta abre su sesion en `asyncio.to_thread`
  (`get_sessionmaker`, ARQUITECTURA "por una sola conexion"); el pedido no retiene una conexion minutos.
- Cierre (`close_chat`): `UPDATE ... WHERE closed_at IS NULL` (la base decide con el mensaje), arma el post-call
  `always` y, tras el commit, corre `engine.finish` y `mark_ended`. El barrido de chats sin mensajes (30 min)
  corre cada minuto en la app; pausar, regenerar o borrar un widget cierra los chats abiertos (`close_widget_chats`,
  `widget_off`) y `end_chats` agenda su fin.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..conversation import workflows
from ..conversation.models import WEB_CHAT_CHANNEL, Progress
from ..conversation.store import ConversationStore
from ..db import get_sessionmaker, utcnow
from ..models import Agent, Client, ConversationRow, WebChat, WebWidget
from . import demo as demo_service
from . import field_filters
from . import limits as limits_service
from . import media_serve, quota, security, web_chat_usage, web_widgets
from .errors import Forbidden, Invalid, NotFound, QuotaExceeded, ServiceError
from .field_filters import FieldCondition
from .ratelimit import Limit, RateLimiter, client_key
from .reports import Reports, _utc, iso

if TYPE_CHECKING:
    from ..conversation.engine import ConversationEngine

logger = logging.getLogger(__name__)

# Sin un mensaje del visitante en este tiempo, el chat se cierra (idle).
IDLE = datetime.timedelta(minutes=30)
MAX_MESSAGE_CHARS = 1000
# Un turno puede tardar (herramientas): un ping cada 15 s mantiene abierto el tunel de Cloudflare.
PING = 15.0
SWEEP_SECONDS = 60
HOUR, DAY, MINUTE = 3600, 86_400, 60

UNAVAILABLE = "El chat no está disponible en este momento."
BUSY = "El chat está muy ocupado. Probá en un momento."
SESSION_INVALID = "La conversación no es válida o venció. Empezá una nueva."
CHAT_CLOSED = "La conversación terminó. Empezá una nueva."
TURN_IN_PROGRESS = "Estamos respondiendo tu mensaje anterior. Esperá un momento."

# Codigos de QuotaExceeded que se le dicen al visitante como "ocupado"; el resto, "no disponible".
BUSY_CODES = {"web_chat_concurrency", "web_chat_global_limit"}

limiter = RateLimiter()
_tasks: set[asyncio.Task] = set()
_locks: dict[str, asyncio.Lock] = {}


class ChatUnavailable(ServiceError):
    status_code = 503
    default_code = "unavailable"


class ChatBusy(ServiceError):
    status_code = 429
    default_code = "busy"


class SessionInvalid(ServiceError):
    status_code = 401
    default_code = "session_invalid"


class ChatClosed(ServiceError):
    status_code = 410
    default_code = "chat_closed"


class TurnInProgress(ServiceError):
    status_code = 409
    default_code = "turn_in_progress"


# ---------- tareas y locks en memoria (un worker de uvicorn) ----------

def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_done)
    return task


def _done(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("chat web: tarea fallida: %s", type(task.exception()).__name__, exc_info=task.exception())


async def drain() -> None:
    """Espera las tareas en curso (tests y apagado)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
        await asyncio.sleep(0)


def _lock_for(conversation_id: str) -> asyncio.Lock:
    lock = _locks.get(conversation_id)
    if lock is None:
        lock = _locks[conversation_id] = asyncio.Lock()
    return lock


def _prune_locks() -> None:
    if len(_locks) > 512:
        for key in [k for k, lock in _locks.items() if not lock.locked()]:
            _locks.pop(key, None)


# ---------- sitio y pagina ----------

def _host_of(value: str | None) -> str:
    """Host del origen. En localhost se conserva el puerto (los dominios permitidos no llevan puerto), como
    `web_widgets.host_matches`."""
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if "//" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").rstrip(".")
        if host == "localhost" and parsed.port:
            return f"localhost:{parsed.port}"
    except ValueError:
        return ""
    return host[:255]


def _own_hosts() -> set[str]:
    """Los hosts propios que no necesitan estar en `allowed_origins`: el del chat y los del panel."""
    hosts = set()
    for url in [web_widgets.base_url(), *settings.app_origins.split(",")]:
        host = _host_of(url.strip())
        if host:
            hosts.add(host)
    return hosts


def _site_of(site: str | None, info: "_WidgetInfo") -> str:
    """Host del sitio del visitante: vacio, uno permitido por el widget o uno propio. Si no, 403."""
    raw = (site or "").strip()
    if not raw:
        return ""
    host = _host_of(raw)
    if host and (web_widgets.host_matches(host, info.allowed_origins) or host in _own_hosts()):
        return host
    raise Forbidden("Origen no permitido", "origin_not_allowed")


def _page_url_of(raw: str | None, site_host: str) -> str:
    """La pagina del sitio donde esta embebido: solo si es del mismo host que `site`, sin query ni hash y <= 500."""
    url = (raw or "").strip()
    if not url or not site_host:
        return ""
    url = url.split("#", 1)[0].split("?", 1)[0]
    if len(url) > 500 or _host_of(url) != site_host:
        return ""
    return url


# ---------- panel: lista y detalle (docs/features/CHAT_WEB.md, "Panel: Chat web") ----------

@dataclass
class WebChatFilter:
    client_id: str | None = None
    agent_id: str | None = None
    status: str | None = None           # active | idle | closed
    date_from: datetime.date | None = None
    date_to: datetime.date | None = None
    fields: list[FieldCondition] = field(default_factory=list)   # datos del analisis, en AND
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))

    def where(self, now: datetime.datetime | None = None) -> list:
        conds = []
        if self.client_id:
            conds.append(WebChat.client_id == self.client_id)
        if self.agent_id:
            conds.append(WebChat.agent_id == self.agent_id)
        since = (now or utcnow()) - web_chat_usage.ACTIVE_WINDOW
        if self.status == "closed":
            conds.append(WebChat.closed_at.is_not(None))
        elif self.status == "active":
            conds += [WebChat.closed_at.is_(None), WebChat.last_user_at >= since]
        elif self.status == "idle":
            conds += [WebChat.closed_at.is_(None), WebChat.last_user_at < since]
        if self.date_from:
            conds.append(WebChat.created_at >= _utc(self.date_from, self.tz))
        if self.date_to:
            conds.append(WebChat.created_at < _utc(self.date_to + datetime.timedelta(days=1), self.tz))
        return conds + field_filters.conditions(self.fields)


def _status(chat: WebChat, now: datetime.datetime) -> str:
    """active: abierto con un mensaje del visitante en la ventana de 5 min; idle: abierto; closed."""
    if chat.closed_at is not None:
        return "closed"
    return "active" if chat.last_user_at >= now - web_chat_usage.ACTIVE_WINDOW else "idle"


def _has_analysis(workflow) -> bool:
    """Mismo cálculo que el resumen de llamadas (app/services/reports.py)."""
    return workflow is not None and workflow.analysis is not None and workflow.external is None


def _item(chat: WebChat, conv: ConversationRow, agent_name: str | None, client_name: str | None,
          workflow, now: datetime.datetime) -> dict:
    return {
        "id": chat.conversation_id, "client_id": chat.client_id, "client_name": client_name,
        "agent_id": chat.agent_id, "agent_name": agent_name, "site_host": chat.site_host,
        "started_at": iso(chat.created_at), "last_message_at": iso(chat.last_user_at),
        "turns": chat.turns,
        "duration_seconds": max(0, int((chat.last_user_at - chat.created_at).total_seconds())),
        "status": _status(chat, now), "conversion": conv.conversion,
        "has_analysis": _has_analysis(workflow), "analysis_status": conv.analysis_status,
    }


def _base_query():
    return (select(WebChat, ConversationRow, Agent.name, Client.name)
            .join(ConversationRow, ConversationRow.id == WebChat.conversation_id)
            .outerjoin(Agent, Agent.id == WebChat.agent_id)
            .outerjoin(Client, Client.id == WebChat.client_id))


def page(s: Session, flt: WebChatFilter, definitions, limit: int = 100, offset: int = 0) -> tuple[list[dict], int]:
    """Los chats web del filtro, del más nuevo al más viejo, con agente y cliente en una sola consulta."""
    now = utcnow()
    conds = flt.where(now)
    total = s.scalar(select(func.count()).select_from(WebChat)
                     .join(ConversationRow, ConversationRow.id == WebChat.conversation_id).where(*conds)) or 0
    rows = s.execute(_base_query().where(*conds).order_by(WebChat.created_at.desc())
                     .limit(limit).offset(offset)).all()
    reports = Reports(s, definitions)
    return [_item(chat, conv, agent_name, client_name, reports.analysis_workflow(conv), now)
            for chat, conv, agent_name, client_name in rows], total


def detail(s: Session, conversation_id: str, definitions) -> dict | None:
    """Un chat web con sus mensajes (con las trazas del LLM: es la vista privada), los datos que tomó el
    agente y el post-call. Sin IP (no se guarda). None si no existe."""
    row = s.execute(_base_query().where(WebChat.conversation_id == conversation_id)).first()
    if row is None:
        return None
    chat, conv, agent_name, client_name = row
    reports = Reports(s, definitions)
    analysis = reports.analysis_workflow(conv)
    progress = Progress.model_validate(conv.progress or {})
    if analysis:
        fields = [{"name": n, "label": spec.label or n, "description": spec.description.strip(),
                   "value": conv.fields.get(n)} for n, spec in analysis.analysis_fields.items()]
    else:
        fields = [{"name": n, "label": n, "description": n, "value": v} for n, v in (conv.fields or {}).items()]
    for f in fields:
        f["rejected"] = progress.rejected.get(f["name"])
    item = _item(chat, conv, agent_name, client_name, analysis, utcnow())
    item.update({
        "agent_version": conv.agent_version, "page_url": chat.page_url, "close_reason": chat.close_reason,
        "messages": conv.messages or [], "media": media_serve.panel_media(s, conversation_id),
        "fields": fields, "outcome": reports.outcome(conv),
        "summary": progress.summary, "post_call_status": conv.post_call_status,
        "post_call_note": conv.post_call_note,
    })
    return item


# ---------- lectura publica ----------

@dataclass
class _WidgetInfo:
    id: str
    agent_id: str
    client_id: str
    client_slug: str
    allowed_origins: list[str]
    paused: bool
    active: bool


def _widget_info(token: str) -> _WidgetInfo:
    sessions = get_sessionmaker()
    with sessions() as s:
        widget, agent, client = web_widgets._resolve(s, token)
        return _WidgetInfo(id=widget.id, agent_id=agent.id, client_id=client.id, client_slug=client.slug,
                           allowed_origins=list(widget.allowed_origins or []), paused=bool(widget.paused),
                           active=bool(client.active))


# ---------- admision ----------

def _admit(engine: ConversationEngine, info: _WidgetInfo, site_host: str, page_url: str) -> tuple[str, str]:
    """Bajo el lock del cliente: plan, conversaciones del mes, chats a la vez (del cliente y globales) y el
    alta de la conversacion junto con su fila de `web_chats`, por una sola conexion. Devuelve la conversacion y
    la apertura que se guardo (el primer mensaje del agente, o "")."""
    sessions = get_sessionmaker()
    with sessions() as s:
        client = quota.lock_client(s, info.client_id)
        limits = limits_service.effective_limits(s, client)
        if limits.max_web_widgets == 0:
            raise QuotaExceeded("El plan no incluye el chat web", "web_chat_not_in_plan")
        if (limits.web_chat_conversations_month is not None
                and web_chat_usage.month_conversations(s, client.id) >= limits.web_chat_conversations_month):
            raise QuotaExceeded("Se agotaron las conversaciones del mes", "web_chat_limit")
        if (limits.web_chat_max_concurrent is not None
                and web_chat_usage.active_chats(s, client.id) >= limits.web_chat_max_concurrent):
            raise QuotaExceeded("Se agotaron los chats a la vez", "web_chat_concurrency")
        if web_chat_usage.active_chats(s, None) >= settings.web_chat_max_concurrent:
            raise QuotaExceeded("Se agotaron los chats a la vez de la plataforma", "web_chat_global_limit")
        widget = s.get(WebWidget, info.id)
        if widget is None or widget.revoked_at is not None or widget.paused:
            logger.info("chat web %s (cliente %s): sesión rechazada (paused)", info.id, client.slug)
            raise ChatUnavailable(UNAVAILABLE)
        agent = s.get(Agent, info.agent_id)
        if agent is None or agent.archived_at is not None:
            raise NotFound("Este chat ya no está activo.", "widget_not_found")
        try:
            workflow = engine.definitions.get(agent.id, agent.version, s)
            has_pre_call = bool(workflow.workflows and workflow.workflows.pre_call)
            state, text = engine.new_conversation(
                agent.id, client.id, session=s, channel=WEB_CHAT_CHANNEL,
                opening=bool(workflow.first_message.strip()), call=web_widgets.OPENING_CALL)
        except KeyError:
            raise NotFound("Este chat ya no está activo.", "widget_not_found") from None
        # Sin pre-call y con el primer mensaje vacio (solo variables sin valor): nunca un mensaje del asistente
        # vacio. Con pre-call se renderiza despues y se guarda igual que en voz.
        if not has_pre_call and not text.strip():
            state.messages = []
            text = ""
        ConversationStore.add(s, state)
        now = utcnow()
        s.add(WebChat(conversation_id=state.conversation_id, widget_id=widget.id, client_id=client.id,
                      agent_id=agent.id, site_host=site_host or None, page_url=page_url, last_user_at=now))
        if site_host:
            widget.last_seen_host = site_host
            widget.last_seen_at = now
        s.commit()
        return state.conversation_id, text


async def start_session(engine: ConversationEngine, token: str, turnstile_token: str, site: str,
                        page_url: str, ip: str) -> tuple[str, int, str]:
    """Canjea el Turnstile por la sesion del visitante. Devuelve (JWT, segundos, apertura guardada). El motivo
    real de un rechazo queda en el log con el widget y el cliente; al visitante solo le llega `unavailable` o
    `busy`."""
    if not web_widgets.enabled():
        raise ChatUnavailable(UNAVAILABLE)
    key = f"chat-session:{client_key(ip)}"
    limiter.check(key, [Limit(settings.web_chat_ip_sessions_per_hour, HOUR),
                        Limit(settings.web_chat_ip_sessions_per_day, DAY)],
                  "Hiciste varios intentos seguidos. Probá más tarde.")
    info = await asyncio.to_thread(_widget_info, token)
    if info.paused or not info.active:
        logger.info("chat web %s (cliente %s): sesión rechazada (paused)", info.id, info.client_slug)
        raise ChatUnavailable(UNAVAILABLE)
    site_host = _site_of(site, info)
    clean_page = _page_url_of(page_url, site_host)
    if not await demo_service.verify_turnstile(turnstile_token, ip):
        raise Forbidden("No pudimos verificar que seas una persona. Recargá la página.", "captcha_failed")
    try:
        conversation_id, opening = await asyncio.to_thread(_admit, engine, info, site_host, clean_page)
    except QuotaExceeded as e:
        logger.info("chat web %s (cliente %s): sesión rechazada (%s)", info.id, info.client_slug, e.code)
        if e.code in BUSY_CODES:
            raise ChatBusy(BUSY) from None
        raise ChatUnavailable(UNAVAILABLE) from None
    limiter.hit(key)
    try:
        pre_call = await engine.run_pre_call(conversation_id, actor=f"webchat:{site_host or 'web'}")
    except Exception:
        pre_call = None
        logger.exception("chat web %s: fallo el pre-call", conversation_id)
    if pre_call is not None:
        opening = pre_call
    session_token, expires = security.create_widget_session(conversation_id, info.id)
    return session_token, int((expires - datetime.datetime.now(datetime.UTC)).total_seconds()), opening


# ---------- mensajes ----------

def _prepare_turn(conversation_id: str, info: _WidgetInfo, definitions) -> str | None:
    """Antes del LLM, con el lock del cliente: widget activo, marca de `last_user_at` (si el chat ya se cerro, 410)
    y el tope de turnos del mes. Devuelve el motivo si cerro el chat por un tope (para que el que llama haga el fin)."""
    sessions = get_sessionmaker()
    with sessions() as s:
        chat = s.get(WebChat, conversation_id)
        if chat is None or chat.widget_id != info.id:
            raise SessionInvalid(SESSION_INVALID)
        client = quota.lock_client(s, chat.client_id)
        widget = s.get(WebWidget, info.id)
        if widget is None or widget.revoked_at is not None or widget.paused:
            logger.info("chat web %s (cliente %s): mensaje con el widget pausado o revocado (paused)",
                        info.id, client.slug)
            raise ChatUnavailable(UNAVAILABLE)
        updated = s.execute(update(WebChat).where(
            WebChat.conversation_id == conversation_id, WebChat.closed_at.is_(None)).values(last_user_at=utcnow()))
        if not updated.rowcount:
            raise ChatClosed(CHAT_CLOSED)
        limits = limits_service.effective_limits(s, client)
        if (limits.web_chat_turns_month is not None
                and web_chat_usage.month_turns(s, client.id) >= limits.web_chat_turns_month):
            close_chat(s, chat, "limit", definitions)
            s.commit()
            logger.info("chat web %s (cliente %s): tope de turnos del mes (web_chat_turns)", info.id, client.slug)
            return "limit"
        s.commit()
        return None


def _count_turn(conversation_id: str) -> None:
    sessions = get_sessionmaker()
    with sessions() as s:
        s.execute(update(WebChat).where(WebChat.conversation_id == conversation_id)
                  .values(turns=WebChat.turns + 1))
        s.commit()


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _stream(queue: asyncio.Queue) -> AsyncIterator[str]:
    while True:
        try:
            kind, payload = await asyncio.wait_for(queue.get(), timeout=PING)
        except asyncio.TimeoutError:
            yield ": ping\n\n"
            continue
        if kind == "delta":
            yield _event("delta", {"text": payload})
        elif kind == "done":
            yield _event("done", {"message": payload["message"], "ended": False, "media": payload["media"]})
        elif kind == "error":
            yield _event("error", {"code": "unavailable", "detail": UNAVAILABLE})
        elif kind == "end":
            return


def _done_media(conversation_id: str, client_id: str, ids: list[str] | None, widget_id: str, token: str,
                exp: int) -> list[dict]:
    try:
        sessions = get_sessionmaker()
        with sessions() as s:
            return media_serve.done_media(s, client_id, conversation_id, ids, widget_id=widget_id, token=token,
                                          exp=exp)
    except Exception:
        logger.exception("chat web %s: no se pudieron armar los medios del turno", conversation_id)
        return []


async def _turn(engine: ConversationEngine, conversation_id: str, text: str, queue: asyncio.Queue,
                lock: asyncio.Lock, info: _WidgetInfo, token: str, exp: int) -> None:
    try:
        _, turn = await engine.process_turn(
            conversation_id, text, on_message=lambda chunk: queue.put_nowait(("delta", chunk)))
        try:
            await asyncio.to_thread(_count_turn, conversation_id)
        except Exception:
            logger.exception("chat web %s: no se pudo contar el turno", conversation_id)
        media = await asyncio.to_thread(_done_media, conversation_id, info.client_id, turn.media,
                                        info.id, token, exp)
        queue.put_nowait(("done", {"message": turn.assistant_message, "media": media}))
    except Exception:
        logger.exception("chat web %s: fallo el turno", conversation_id)
        queue.put_nowait(("error", "unavailable"))
    finally:
        queue.put_nowait(("end", None))
        lock.release()


async def send_message(engine: ConversationEngine, token: str, session_token: str, text: str,
                       ip: str) -> AsyncIterator[str]:
    """Valida la sesion y el texto, toma el lock del chat y devuelve el stream del turno. Los rechazos (401, 409,
    410, 422, 429, 503) salen antes de abrir el stream."""
    claims = security.decode_widget_session(session_token)
    if claims is None:
        raise SessionInvalid(SESSION_INVALID)
    info = await asyncio.to_thread(_widget_info, token)
    if claims.get("wid") != info.id:
        raise SessionInvalid(SESSION_INVALID)
    conversation_id = claims["sub"]
    clean = (text or "").strip()
    if not clean:
        raise Invalid("El mensaje está vacío.", "message_empty", [{"path": "text", "message": "El mensaje está vacío"}])
    if len(clean) > MAX_MESSAGE_CHARS:
        raise Invalid(f"El mensaje puede tener hasta {MAX_MESSAGE_CHARS} caracteres.", "message_too_long",
                      [{"path": "text", "message": f"Hasta {MAX_MESSAGE_CHARS} caracteres"}])
    limiter.consume(f"chat-message:{client_key(ip)}", [Limit(settings.web_chat_ip_messages_per_minute, MINUTE)],
                    "Mandaste muchos mensajes seguidos. Esperá un momento.")
    lock = _lock_for(conversation_id)
    if lock.locked():
        raise TurnInProgress(TURN_IN_PROGRESS)
    await lock.acquire()
    try:
        reason = await asyncio.to_thread(_prepare_turn, conversation_id, info, engine.definitions)
    except QuotaExceeded as e:
        lock.release()
        logger.info("chat web %s (cliente %s): mensaje rechazado (%s)", info.id, info.client_slug, e.code)
        raise ChatUnavailable(UNAVAILABLE) from None
    except Exception:
        lock.release()
        raise
    if reason is not None:
        lock.release()
        _spawn(_finish(engine, conversation_id))
        raise ChatUnavailable(UNAVAILABLE)
    queue: asyncio.Queue = asyncio.Queue()
    _spawn(_turn(engine, conversation_id, clean, queue, lock, info, token, claims["exp"]))
    return _stream(queue)


# ---------- transcripcion, cierre y barrido ----------

def _transcript(conversation_id: str, widget_id: str, token: str, exp: int) -> dict:
    sessions = get_sessionmaker()
    with sessions() as s:
        chat = s.get(WebChat, conversation_id)
        if chat is None or chat.widget_id != widget_id:
            raise SessionInvalid(SESSION_INVALID)
        row = s.get(ConversationRow, conversation_id)
        raw = [m for m in (row.messages if row else []) if m.get("role") in ("assistant", "user")]
        all_ids = [i for m in raw for i in (m.get("media") or [])]
        rows = media_serve.load_rows(s, chat.client_id, conversation_id, all_ids)
        messages = [
            {
                "role": m.get("role"), "text": m.get("text") or "", "at": m.get("at"),
                "media": media_serve.transcript_media(
                    s, chat.client_id, conversation_id, m.get("media") or [],
                    widget_id=widget_id, token=token, exp=exp, rows=rows),
            }
            for m in raw
        ]
        return {"messages": messages, "closed": chat.closed_at is not None,
                "busy": _lock_for(conversation_id).locked()}


async def transcript(token: str, session_token: str) -> dict:
    """La conversacion para retomarla al recargar: solo role, text, at y media (nunca llm, tools ni fields)."""
    claims = security.decode_widget_session(session_token)
    if claims is None:
        raise SessionInvalid(SESSION_INVALID)
    info = await asyncio.to_thread(_widget_info, token)
    if claims.get("wid") != info.id:
        raise SessionInvalid(SESSION_INVALID)
    return await asyncio.to_thread(_transcript, claims["sub"], info.id, token, claims["exp"])


def _arm_text_end(s: Session, conversation_id: str, definitions) -> None:
    if definitions is None:
        from ..agents.definitions import DbDefinitions
        definitions = DbDefinitions(get_sessionmaker())
    row = s.get(ConversationRow, conversation_id)
    if row is None or not row.agent_id or not row.agent_version:
        return
    try:
        workflow = definitions.get(row.agent_id, row.agent_version, session=s)
    except KeyError:
        return
    workflows.arm_text_end(s, conversation_id, workflow)


def close_chat(s: Session, chat: WebChat, reason: str, definitions=None) -> bool:
    """Cierra el chat si sigue abierto (`UPDATE ... WHERE closed_at IS NULL`: la base decide con el mensaje) y
    arma el post-call `always`. Sin commit: despues, `_finish(engine, id)` en una tarea."""
    result = s.execute(update(WebChat).where(
        WebChat.conversation_id == chat.conversation_id, WebChat.closed_at.is_(None)
    ).values(closed_at=utcnow(), close_reason=reason))
    if not result.rowcount:
        return False
    _arm_text_end(s, chat.conversation_id, definitions)
    return True


def close_widget_chats(s: Session, widget: WebWidget, definitions=None) -> list[str]:
    """Cierra con `widget_off` los chats abiertos del widget (pausado, regenerado o borrado). Toma el lock de la fila
    del cliente sin su chequeo de `active` (un admin tiene que poder pausar el widget de un cliente inactivo) para
    serializar con la admision. Sin commit: despues, `end_chats` agenda el fin de cada uno."""
    s.scalar(select(Client.id).where(Client.id == widget.client_id).with_for_update(key_share=True, of=Client))
    chats = s.scalars(select(WebChat).where(WebChat.widget_id == widget.id, WebChat.closed_at.is_(None))).all()
    ended = [chat.conversation_id for chat in chats if close_chat(s, chat, "widget_off", definitions)]
    if ended:
        logger.info("chat web %s: %d chats cerrados (widget_off)", widget.id, len(ended))
    return ended


async def _finish(engine: ConversationEngine, conversation_id: str, sessions=None) -> None:
    """Despues del cierre: espera a que termine un turno en curso (asi la extraccion final ve la ultima respuesta)
    y corre la extraccion; el post-call armado queda para el loop."""
    sessions = sessions or get_sessionmaker()
    # Sin retener el lock durante la extraccion: un mensaje en ese momento ve 410 (chat cerrado), no 409.
    async with _lock_for(conversation_id):
        pass
    try:
        await engine.finish(conversation_id)
    finally:
        workflows.mark_ended(sessions, conversation_id)


async def end_chats(engine: ConversationEngine, conversation_ids: list[str]) -> None:
    """Agenda el fin de cada chat cerrado (no espera): la extraccion final y el post-call corren en tareas."""
    for conversation_id in conversation_ids:
        _spawn(_finish(engine, conversation_id))


def _close_idle(s: Session, cutoff: datetime.datetime, definitions) -> list[str]:
    chats = s.scalars(select(WebChat).where(WebChat.closed_at.is_(None),
                                            WebChat.last_user_at < cutoff)).all()
    ended = []
    for chat in chats:
        result = s.execute(update(WebChat).where(
            WebChat.conversation_id == chat.conversation_id, WebChat.closed_at.is_(None),
            WebChat.last_user_at < cutoff).values(closed_at=utcnow(), close_reason="idle"))
        if result.rowcount:
            _arm_text_end(s, chat.conversation_id, definitions)
            ended.append(chat.conversation_id)
    return ended


async def sweep(engine: ConversationEngine | None = None, sessions=None) -> int:
    """Cierra los chats sin mensajes del visitante en `IDLE` y les hace el fin. Devuelve cuantos cerro."""
    if engine is None:
        from ..runtime import get_conversation_engine
        engine = get_conversation_engine()
    sessions = sessions or get_sessionmaker()
    cutoff = utcnow() - IDLE
    with sessions() as s:
        ended = _close_idle(s, cutoff, engine.definitions)
        s.commit()
    for conversation_id in ended:
        _spawn(_finish(engine, conversation_id, sessions))
    _prune_locks()
    return len(ended)


async def web_chat_loop(interval: float = SWEEP_SECONDS) -> None:
    """Corre en la app (lifespan): cierra los chats vencidos, como el corte de una llamada."""
    while True:
        await asyncio.sleep(interval)
        try:
            if n := await sweep():
                logger.info("chat web: %d chats vencidos terminados", n)
        except Exception:
            logger.exception("chat web: fallo el barrido de chats vencidos")
