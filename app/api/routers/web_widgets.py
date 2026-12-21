"""Chat web embebible (docs/features/CHAT_WEB.md): el widget de un agente.

- `/agents/{agent_id}/web-widget`: lo gestiona el cliente (o un admin), uno activo por agente.
- `/public/web-widgets/{token}`: la API publica del visitante (sin cookie; la sesion es un JWT en
  `Authorization: Bearer`). Los pedidos con stream no usan `DB`: las consultas van en hilos
  (`app/services/web_chats.py`, ARQUITECTURA "por una sola conexion").
"""
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, File, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ...models import Client, WebWidget
from ...services import limits as limits_service
from ...services import media_serve
from ...services import web_chat_usage, web_chats
from ...services import web_widgets as service
from ...services.errors import Forbidden, NotFound
from ...services.images import IMAGE_MAX_BYTES, IMAGE_TYPES
from .. import http as http_module
from ..deps import DB, CurrentPrincipal, Definitions, Engine, client_ip
from ..schemas import (
    PublicWebWidgetOut,
    WebChatMessageIn,
    WebChatSessionIn,
    WebChatSessionOut,
    WebChatTranscriptOut,
    WebChatUsageItem,
    WebChatUsageOut,
    WebWidgetIn,
    WebWidgetOut,
    WebWidgetPatch,
    WebWidgetStateOut,
)
from .agents import get_agent

router = APIRouter(tags=["web-widgets"])

_bearer = HTTPBearer(auto_error=False, description="Sesión del visitante del chat web")
ChatSession = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]

PUBLIC_ERRORS = {404: {"description": "widget_not_found, image_not_found o media_not_found"},
                 401: {"description": "session_invalid"},
                 403: {"description": "captcha_failed u origin_not_allowed"},
                 409: {"description": "turn_in_progress: ya se está respondiendo el mensaje anterior"},
                 410: {"description": "chat_closed: la conversación terminó"},
                 422: {"description": "message_empty o message_too_long"},
                 429: {"description": "busy (chats a la vez) o rate_limited (sesiones o mensajes por IP)"},
                 503: {"description": "unavailable (pausado, plan sin chat, sin cupo o sin configurar)"}}


def _check_origin(request: Request) -> None:
    """El iframe llama desde su propio origen: Origin o, sin el, el origen del Referer."""
    origin = request.headers.get("origin")
    if not origin:
        referer = request.headers.get("referer") or ""
        parsed = urlparse(referer)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    if not http_module._origin_ok(request, origin):
        raise Forbidden("Origen no permitido", "origin_not_allowed")

COMPUTED = {"script_url", "snippet", "page_url", "test_url", "image_url"}


def _usage(db, client: Client) -> WebChatUsageOut:
    usage = web_chat_usage.usage(db, client)
    return WebChatUsageOut(**{k: WebChatUsageItem(used=getattr(usage, k).used, limit=getattr(usage, k).limit)
                              for k in WebChatUsageOut.model_fields})


def _out(widget: WebWidget) -> WebWidgetOut:
    return WebWidgetOut.model_validate({
        **{k: getattr(widget, k) for k in WebWidgetOut.model_fields if k not in COMPUTED},
        "script_url": service.script_url(),
        "snippet": service.snippet(widget),
        "page_url": service.page_url(widget.token),
        "test_url": service.test_url(widget.token),
        "image_url": service.image_url(widget),
    })


def _user_id(p) -> str | None:
    return p.id if p.kind == "user" else None


def _widget(db, agent_id: str) -> WebWidget:
    widget = service.for_agent(db, agent_id)
    if widget is None:
        raise NotFound("El agente no tiene chat web", "web_widget_not_found")
    return widget


@router.get("/agents/{agent_id}/web-widget", response_model=WebWidgetStateOut)
def read_widget(agent_id: str, p: CurrentPrincipal, db: DB):
    """El chat web del agente (o null), lo que permite el plan y el uso del mes."""
    agent = get_agent(db, p, agent_id)
    client = db.get(Client, agent.client_id)
    widget = service.for_agent(db, agent.id)
    return WebWidgetStateOut(
        widget=_out(widget) if widget else None,
        plan_max=limits_service.effective_limits(db, client).max_web_widgets,
        plan_used=service.active_count(db, client.id),
        enabled=service.enabled(),
        default_title=(agent.definition.get("agent") or {}).get("name") or agent.name,
        usage=_usage(db, client))


@router.post("/agents/{agent_id}/web-widget", response_model=WebWidgetOut, status_code=201,
             responses={409: {"description": "El agente ya tiene chat web"},
                        429: {"description": "web_chat_not_in_plan o web_widgets_limit"}})
def create_widget(agent_id: str, body: WebWidgetIn, p: CurrentPrincipal, db: DB):
    agent = get_agent(db, p, agent_id)
    widget = service.create(db, agent, _user_id(p), **body.model_dump())
    db.commit()
    return _out(widget)


@router.patch("/agents/{agent_id}/web-widget", response_model=WebWidgetOut,
              responses={422: {"description": "invalid_origin, invalid_color o invalid_privacy_url"}})
def update_widget(agent_id: str, body: WebWidgetPatch, p: CurrentPrincipal, db: DB, engine: Engine,
                  background: BackgroundTasks):
    """Apariencia, dominios permitidos y pausa; pausar cierra las conversaciones abiertas (`widget_off`)."""
    agent = get_agent(db, p, agent_id)
    widget = _widget(db, agent.id)
    fields = body.model_dump(exclude_unset=True)
    closed = web_chats.close_widget_chats(db, widget, engine.definitions) if fields.get("paused") is True else []
    widget = service.update(db, widget, fields)
    db.commit()
    if closed:
        background.add_task(web_chats.end_chats, engine, closed)
    return _out(widget)


@router.post("/agents/{agent_id}/web-widget/rotate", response_model=WebWidgetOut)
def rotate_widget(agent_id: str, p: CurrentPrincipal, db: DB, engine: Engine, background: BackgroundTasks):
    """Crea un widget nuevo con la misma configuracion; el token actual deja de funcionar y sus conversaciones
    abiertas se cierran (`widget_off`)."""
    agent = get_agent(db, p, agent_id)
    widget = _widget(db, agent.id)
    closed = web_chats.close_widget_chats(db, widget, engine.definitions)
    widget = service.rotate(db, widget, _user_id(p))
    db.commit()
    if closed:
        background.add_task(web_chats.end_chats, engine, closed)
    return _out(widget)


@router.put("/agents/{agent_id}/web-widget/image", response_model=WebWidgetOut,
            responses={422: {"description": "image_format, image_too_large o image_invalid"}})
def put_image(agent_id: str, file: Annotated[UploadFile, File(description="PNG, JPG o WebP, hasta 5 MB")],
              p: CurrentPrincipal, db: DB):
    """Imagen redonda del encabezado: se recorta al cuadrado y se achica a 512 px."""
    agent = get_agent(db, p, agent_id)
    widget = service.set_image(db, _widget(db, agent.id), file.file.read(IMAGE_MAX_BYTES + 1))
    db.commit()
    return _out(widget)


@router.delete("/agents/{agent_id}/web-widget/image", response_model=WebWidgetOut)
def delete_image(agent_id: str, p: CurrentPrincipal, db: DB):
    """Vuelve al titulo sin imagen."""
    agent = get_agent(db, p, agent_id)
    widget = service.remove_image(db, _widget(db, agent.id))
    db.commit()
    return _out(widget)


@router.delete("/agents/{agent_id}/web-widget", status_code=204, response_class=Response)
def delete_widget(agent_id: str, p: CurrentPrincipal, db: DB, engine: Engine, background: BackgroundTasks):
    """Revoca el widget; sus conversaciones abiertas se cierran (`widget_off`)."""
    agent = get_agent(db, p, agent_id)
    widget = _widget(db, agent.id)
    closed = web_chats.close_widget_chats(db, widget, engine.definitions)
    service.revoke(db, widget)
    db.commit()
    if closed:
        background.add_task(web_chats.end_chats, engine, closed)
    return Response(status_code=204)


# ---------- publico: el visitante ----------

@router.get("/public/web-widgets/{token}", response_model=PublicWebWidgetOut, responses={404: PUBLIC_ERRORS[404]})
def public_widget(token: str, definitions: Definitions, db: DB):
    """Lo que muestra la pagina publica del chat."""
    view = service.public_view(db, token, definitions)
    return PublicWebWidgetOut(**{k: v for k, v in view.__dict__.items() if k != "token"})


@router.get("/public/web-widgets/{token}/image", response_class=FileResponse,
            responses={404: PUBLIC_ERRORS[404]})
def public_widget_image(token: str, db: DB):
    path = service.public_image(db, token)
    return FileResponse(path, media_type=IMAGE_TYPES.get(path.suffix, "application/octet-stream"),
                        headers={"Cache-Control": "public, max-age=86400"})


@router.get("/public/web-widgets/{token}/media/{media_id}", response_class=FileResponse,
            responses={404: PUBLIC_ERRORS[404]})
def public_widget_media(token: str, media_id: str, db: DB, e: str | None = None, s: str | None = None):
    """Imagen o video que devolvio una herramienta en este chat, con URL firmada (`e` y `s`)."""
    path, mime, max_age = media_serve.public_file(db, token, media_id, e, s)
    return FileResponse(path, media_type=mime, headers={
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": f"private, max-age={max_age}",
    })


@router.post("/public/web-widgets/{token}/sessions", response_model=WebChatSessionOut, status_code=201,
             responses={k: v for k, v in PUBLIC_ERRORS.items() if k != 401})
async def public_session(token: str, body: WebChatSessionIn, request: Request, engine: Engine):
    """Turnstile -> sesion corta del visitante. El sitio del pedido tiene que ser uno permitido por el widget."""
    _check_origin(request)
    session_token, expires_in, opening = await web_chats.start_session(
        engine, token, body.turnstile_token, body.site, body.page_url, client_ip(request))
    return WebChatSessionOut(session_token=session_token, expires_in=expires_in, opening=opening)


@router.post("/public/web-widgets/{token}/messages", response_class=StreamingResponse,
             responses={k: v for k, v in PUBLIC_ERRORS.items() if k != 404})
async def public_message(token: str, body: WebChatMessageIn, request: Request, engine: Engine,
                         creds: ChatSession):
    """Manda un mensaje y devuelve el turno por SSE (`delta`, `done`, `error` y `: ping`)."""
    _check_origin(request)
    stream = await web_chats.send_message(engine, token, creds.credentials if creds else "", body.text,
                                          client_ip(request))
    return StreamingResponse(stream, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/public/web-widgets/{token}/messages", response_model=WebChatTranscriptOut,
            responses={k: v for k, v in PUBLIC_ERRORS.items() if k not in (403, 404, 409, 410, 422, 429, 503)})
async def public_transcript(token: str, creds: ChatSession):
    """La conversacion para retomarla al recargar: role, text y at, sin trazas ni datos extraidos."""
    return WebChatTranscriptOut(**await web_chats.transcript(token, creds.credentials if creds else ""))
