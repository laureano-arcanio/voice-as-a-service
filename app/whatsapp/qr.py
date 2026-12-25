"""WhatsApp por QR (no oficial, PoC): cliente del sidecar wa-qr y alta de la cuenta (docs/features/WHATSAPP_QR.md).

El sidecar (Baileys, `wa-qr/`) habla con la app por HTTP con Bearer WA_QR_TOKEN y emite eventos a
/internal/wa-qr/events. Las cuentas `source='qr'` usan phone_number_id `qr` + 30 hex (también id de sesión en el
sidecar), waba_id y display_phone_number vacíos hasta conectar. El servicio de mensajes las trata igual que las de
Meta: se traducen los eventos al formato del webhook y los wamid llevan el prefijo `<phone_number_id>:` porque los
ids de Baileys no son únicos entre cuentas. El token, el QR, el código y los teléfonos no van a los logs.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import time
from urllib.parse import quote

import httpx
from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Client, Role, User, WaAccount
from ..services import legal as legal_service
from ..services import limits
from ..services.errors import Conflict, Forbidden, Invalid, NotFound, QuotaExceeded, ServiceError
from . import store
from .graph import GraphError, MediaTooLarge

logger = logging.getLogger(__name__)

SOURCE = "qr"
DEFAULT_BASE_URL = "http://wa-qr-gw:8090"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
# Envio de imagenes y videos: el gateway y el sidecar tardan mas (hasta 60 s de lectura).
MEDIA_TIMEOUT = httpx.Timeout(60.0, connect=5.0)
SID_RE = re.compile(r"^qr[0-9a-f]{30}$")
SID_PREFIX = "qr"
DB_STATUS = {"starting": "pending", "qr": "pending", "connected": "connected", "disconnected": "disconnected"}
OUT_STATUSES = {"sent", "delivered", "read"}
EVENT_KINDS = {"connection", "message", "echo", "status"}
AUDIO_MIME = "audio/ogg; codecs=opus"
AUDIO_UPLOAD_MIME = "audio/ogg"
CAPTION_MAX_UNITS = 1024
CAPTION_HEADER = "x-wa-caption"


class QrUnavailable(ServiceError):
    status_code = 502
    default_code = "wa_qr_unavailable"


def clip_caption(caption: str) -> str:
    """Recorta el pie de foto a 1024 unidades UTF-16 (lo que cuenta JS en el sidecar y el tope de
    WhatsApp), sin partir un par surogado."""
    if not caption:
        return ""
    units = 0
    out: list[str] = []
    for ch in caption:
        width = 2 if ord(ch) > 0xFFFF else 1
        if units + width > CAPTION_MAX_UNITS:
            break
        out.append(ch)
        units += width
    return "".join(out)


def enabled() -> bool:
    """Si la API de WhatsApp por QR atiende pedidos (WA_QR_ENABLED)."""
    return bool(settings.wa_qr_enabled)


def calls_enabled() -> bool:
    """Si las llamadas de voz por QR estan habilitadas (WA_QR_ENABLED y WA_QR_CALLS_ENABLED)."""
    return bool(settings.wa_qr_enabled and settings.wa_qr_calls_enabled)


def new_session_id() -> str:
    """Id de sesión y phone_number_id de la cuenta: `qr` + 30 hex (String(32))."""
    return SID_PREFIX + secrets.token_hex(15)


# --- Cliente del sidecar ---

def _response_error(resp: httpx.Response, data) -> GraphError:
    message = f"el sidecar respondio {resp.status_code}"
    if isinstance(data, dict):
        err = data.get("error") if "error" in data else data.get("detail")
        if isinstance(err, dict):
            message = str(err.get("message") or err.get("code") or message)
        elif err:
            message = str(err)
        elif data.get("code"):
            message = str(data["code"])
    return GraphError(message, status=resp.status_code)


class QrClient:
    """Cliente HTTP del sidecar wa-qr: sesion, envio de texto y de audio (bytes directos), bajada de media
    con tope (`download`) y marcar leido. El wamid lo arma `QrChannel` (channel.py)."""

    def __init__(self, session_id: str, *, base_url: str | None = None, token: str | None = None,
                 http: httpx.AsyncClient | None = None):
        self.session_id = session_id
        self.base_url = (base_url or settings.wa_qr_url or DEFAULT_BASE_URL).rstrip("/")
        self._token = settings.wa_qr_token if token is None else token
        self._http = http
        self._owns_http = http is None

    def __repr__(self) -> str:
        return f"QrClient(base_url={self.base_url!r})"

    async def aclose(self) -> None:
        if self._http is not None and self._owns_http:
            await self._http.aclose()
            self._http = None

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=TIMEOUT)
            self._owns_http = True
        return self._http

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    @property
    def _path(self) -> str:
        return f"/sessions/{self.session_id}"

    async def _request(self, method: str, path: str, *, json: dict | None = None, content: bytes | None = None,
                       params: dict | None = None, headers: dict | None = None,
                       timeout: httpx.Timeout | None = None) -> dict:
        return (await self._request_status(method, path, json=json, content=content, params=params,
                                            headers=headers, timeout=timeout))[0]

    async def _request_status(self, method: str, path: str, *, json: dict | None = None,
                              content: bytes | None = None, params: dict | None = None,
                              headers: dict | None = None,
                              timeout: httpx.Timeout | None = None) -> tuple[dict, int]:
        """El cuerpo JSON y el status HTTP de la respuesta del sidecar."""
        request_headers = {**self._auth(), **(headers or {})}
        extra = {"timeout": timeout} if timeout is not None else {}
        try:
            resp = await self._client().request(method, f"{self.base_url}{path}", json=json, content=content,
                                                params=params, headers=request_headers, **extra)
        except httpx.HTTPError as e:
            raise GraphError(f"fallo de red en {path}: {type(e).__name__}", status=0) from None
        if resp.status_code == 204:
            return {}, resp.status_code
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.status_code >= 400:
            raise _response_error(resp, data)
        if not isinstance(data, dict):
            raise GraphError("respuesta inesperada del sidecar", status=resp.status_code)
        return data, resp.status_code

    async def create(self) -> dict:
        """Crea o reanuda la sesión (idempotente). 202 {status}."""
        return await self._request("POST", self._path)

    async def state(self) -> dict:
        """{status, qr_png, pairing_code, phone, reason}. Un 404 es una sesión inexistente: estado conocido
        disconnected/session_not_found (p. ej. el evento del logout se perdió); no es servicio no disponible."""
        try:
            data = await self._request("GET", self._path)
        except GraphError as e:
            if e.status == 404:
                return {"status": "disconnected", "reason": "session_not_found", "qr_png": None,
                        "pairing_code": None, "phone": None}
            raise
        return {"status": data.get("status"), "qr_png": data.get("qr_png"),
                "pairing_code": data.get("pairing_code"), "phone": data.get("phone"),
                "reason": data.get("reason")}

    async def delete(self) -> None:
        """Cierra la sesión en WhatsApp (logout) y borra la carpeta."""
        await self._request("DELETE", self._path)

    async def pairing_code(self, phone: str) -> str:
        data = await self._request("POST", f"{self._path}/pairing-code", json={"phone": phone})
        code = data.get("code")
        if not isinstance(code, str) or not code:
            raise GraphError("respuesta del sidecar sin codigo")
        return code

    async def send_text(self, to: str, body: str) -> str:
        """Manda un texto y devuelve el id del sidecar (el wamid lo arma QrChannel)."""
        data, status = await self._request_status("POST", f"{self._path}/messages",
                                                   json={"to": to, "text": body})
        raw = data.get("id")
        if not isinstance(raw, str) or not raw:
            raise GraphError("envio por QR sin id", status=status)
        return raw

    async def send_audio(self, to: str, data: bytes, voice: bool = True) -> str:
        """Manda los bytes OGG/Opus como nota de voz (`POST /audio`) y devuelve el id del sidecar."""
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise GraphError("nota de voz vacia")
        extra, status = await self._request_status(
            "POST", f"{self._path}/audio", params={"to": to, "voice": "1" if voice else "0"},
            content=bytes(data), headers={"content-type": AUDIO_UPLOAD_MIME})
        raw = extra.get("id")
        if not isinstance(raw, str) or not raw:
            raise GraphError("envio por QR sin id", status=status)
        return raw

    async def send_media(self, to: str, data: bytes, kind: str, mime: str, caption: str = "") -> str:
        """Manda una imagen o un video (`POST /media` con el cuerpo crudo) y devuelve el id del sidecar.
        El pie va en `X-Wa-Caption` (base64url UTF-8) y tambien en la query `caption` durante una version
        (transicion de despliegue: el sidecar viejo solo lee la query y el nuevo prioriza el header);
        recortado a 1024 unidades UTF-16. La subida y la demora de presencia del lado de Baileys pueden
        tardar: timeout propio de 60 s."""
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise GraphError("medio vacio")
        headers = {"content-type": mime}
        params = {"to": to, "type": kind}
        text = clip_caption(caption or "")
        if text:
            headers[CAPTION_HEADER] = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")
            params["caption"] = text
        extra, status = await self._request_status(
            "POST", f"{self._path}/media", params=params,
            content=bytes(data), headers=headers, timeout=MEDIA_TIMEOUT)
        raw = extra.get("id")
        if not isinstance(raw, str) or not raw:
            raise GraphError("envio por QR sin id", status=status)
        return raw

    async def mark_read(self, raw_id: str) -> None:
        await self._request("POST", f"{self._path}/read", json={"id": raw_id})

    async def download(self, media_id: str, max_bytes: int) -> bytes:
        """Bytes del audio entrante (GET /media/{id} del sidecar), cortando en max_bytes."""
        if not isinstance(media_id, str) or not media_id:
            raise GraphError("media sin id")
        url = f"{self.base_url}{self._path}/media/{quote(media_id, safe='')}"
        try:
            async with self._client().stream("GET", url, headers=self._auth(), timeout=TIMEOUT) as resp:
                if resp.status_code >= 400:
                    raw = await resp.aread()
                    try:
                        data = json.loads(raw)
                    except ValueError:
                        data = None
                    if resp.status_code == 413 or (isinstance(data, dict) and data.get("error") == "media_too_large"):
                        raise MediaTooLarge(f"media de mas de {max_bytes} bytes", status=resp.status_code)
                    raise _response_error(resp, data)
                size = resp.headers.get("content-length")
                if size and size.isdigit() and int(size) > max_bytes:
                    raise MediaTooLarge(f"media de {size} bytes, tope {max_bytes}", status=resp.status_code)
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf += chunk
                    if len(buf) > max_bytes:
                        raise MediaTooLarge(f"media de mas de {max_bytes} bytes", status=resp.status_code)
                return bytes(buf)
        except httpx.HTTPError as e:
            raise GraphError(f"fallo de red en /media: {type(e).__name__}", status=0) from None


def make_client(session_id: str, http: httpx.AsyncClient | None = None) -> QrClient:
    """Cliente del sidecar con la configuración actual (los tests lo reemplazan)."""
    return QrClient(session_id, base_url=settings.wa_qr_url or DEFAULT_BASE_URL, token=settings.wa_qr_token, http=http)


async def close_session(session_id: str) -> None:
    client = make_client(session_id)
    try:
        await client.delete()
    finally:
        await client.aclose()


async def close_session_quiet(session_id: str) -> None:
    """Pide el DELETE al sidecar y, si no responde, solo lo loguea."""
    try:
        await close_session(session_id)
    except GraphError as e:
        logger.warning("wa qr: no se pudo cerrar la sesion pnid=%s status=%s", session_id, e.status)


_closing: set[str] = set()


async def _close_later_task(session_id: str) -> None:
    """Cierra la sesion en el sidecar; si ya hay un cierre en curso para esa sesion, no hace nada."""
    if session_id in _closing:
        return
    _closing.add(session_id)
    try:
        await close_session_quiet(session_id)
    finally:
        _closing.discard(session_id)


def close_later(background: BackgroundTasks, session_id: str) -> None:
    """Programa el DELETE al sidecar despues de responder. No repite el sid en la misma respuesta ni corre dos
    cierres en curso de la misma sesion a la vez; el sid se marca recien cuando la tarea corre (asi una request
    que falla antes de responder no lo deja trabado)."""
    if any(getattr(task, "func", None) is _close_later_task
           and getattr(task, "args", ())[:1] == (session_id,) for task in background.tasks):
        return
    background.add_task(_close_later_task, session_id)


# --- Alta y sincronizacion de la cuenta ---

async def create_account(s: Session, *, client_id: str, agent_id: str, name: str = "",
                         user_id: str | None = None, accept_risk: bool = False, ip: str = "",
                         user_agent: str = "") -> WaAccount:
    """Alta de una cuenta QR: queda pending; si el sidecar no responde, igual se crea con status_reason
    wa_qr_unavailable (se reintenta con renew). Pide aceptar el aviso de riesgo y registra la aceptacion
    (services/legal.py). Hace commit."""
    if not accept_risk:
        raise Invalid("Aceptá el aviso de riesgo de WhatsApp por QR (no oficial) para crear la cuenta.",
                      "wa_qr_risk_required")
    client = s.get(Client, client_id)
    if client is None or not client.active:
        raise NotFound("Cliente inexistente o inactivo")
    limits.check_wa_qr(s, client_id)
    store.check_agent(s, client_id, agent_id)
    user = s.get(User, user_id) if user_id else None
    if user is None:
        raise Invalid("Falta el usuario que acepta el aviso de riesgo de WhatsApp por QR.", "wa_qr_risk_required")
    if user.role != Role.client or user.client_id != client_id:
        raise Forbidden("La aceptación del riesgo la hace un Admin del cliente", "wa_qr_client_user_required")
    sid = new_session_id()
    while store.account_by_pnid(s, sid) is not None:
        sid = new_session_id()
    account = store.create_account(s, client_id=client_id, agent_id=agent_id, phone_number_id=sid, waba_id="",
                                   display_phone_number="", name=name[:128], source=SOURCE, status="pending",
                                   connected_by=user_id)
    legal_service.record_whatsapp_qr(s, user, client, ip, user_agent)
    reason = None
    try:
        session_client = make_client(sid)
        try:
            await session_client.create()
        finally:
            await session_client.aclose()
    except GraphError as e:
        logger.warning("wa qr: no se pudo crear la sesion pnid=%s status=%s", sid, e.status)
        reason = "wa_qr_unavailable"
    store.mark_status(s, account, "pending", reason)
    s.commit()
    logger.info("wa qr: cuenta %s pnid=%s client=%s status=pending", account.id, sid, client_id)
    return account


async def deactivate(db: Session, account: WaAccount) -> None:
    """Desactiva una cuenta QR: queda inactiva, disconnected/account_deactivated, commit, y pide el DELETE al
    sidecar (si no responde, solo se loguea)."""
    store.update_account(db, account, active=False)
    store.mark_status(db, account, "disconnected", "account_deactivated")
    db.commit()
    await close_session_quiet(account.phone_number_id)


def ensure_linkable(db: Session, account: WaAccount, *, reactivating: bool = False) -> None:
    """Rechaza renovar, pedir codigo o reactivar una cuenta QR si no se puede: 409 account_inactive (salvo
    reactivating), client_inactive; 429 whatsapp_not_in_plan/whatsapp_qr_not_in_plan."""
    if not reactivating and not account.active:
        raise Conflict("La cuenta de WhatsApp está inactiva: activala antes de vincularla", code="account_inactive")
    # Aca y no arriba: service.py usa este modulo.
    from .service import block_reason
    reason = block_reason(db, account)
    if reason == "cliente inactivo":
        raise Conflict("El cliente está inactivo", code="client_inactive")
    if reason == "plan sin WhatsApp":
        raise QuotaExceeded("Tu plan no incluye WhatsApp.", code="whatsapp_not_in_plan")
    if reason == "plan sin WhatsApp por QR":
        raise QuotaExceeded("Tu plan no incluye WhatsApp por QR.", code="whatsapp_qr_not_in_plan")


def _phone(value) -> str:
    """Digitos del telefono con + (acepta jid de Baileys o un numero con espacios)."""
    if not value:
        return ""
    raw = str(value).split("@", 1)[0].split(":", 1)[0]
    digits = store.digits(raw)
    return f"+{digits}" if digits else ""


def apply_connection(s: Session, account: WaAccount, *, status: str, phone: str | None = None,
                     reason: str | None = None) -> bool:
    """Aplica el estado del sidecar a la cuenta. True: hay que pedir el DELETE de la sesión (cuenta inactiva con
    sesión viva o número que ya tiene otra cuenta activa). Sin commit."""
    mapped = DB_STATUS.get(status)
    if mapped is None:
        return False
    if mapped == "connected":
        if not account.active:
            return True
        pretty = _phone(phone)
        digits = store.digits(pretty)
        if digits and store.number_in_use(s, digits, exclude_id=account.id) is not None:
            store.mark_status(s, account, "disconnected", "numero_ya_conectado")
            logger.warning("wa qr: numero ya conectado en otra cuenta pnid=%s", account.phone_number_id)
            return True
        if pretty:
            account.display_phone_number = pretty[:32]
        store.mark_status(s, account, "connected", None)
        logger.info("wa qr: cuenta %s pnid=%s status=connected", account.id, account.phone_number_id)
        return False
    if mapped == "disconnected":
        if account.status == "disconnected" and account.status_reason == "numero_ya_conectado" \
                and reason != "numero_ya_conectado":
            return False
        store.mark_status(s, account, "disconnected", reason)
        logger.info("wa qr: cuenta %s pnid=%s status=disconnected reason=%s", account.id,
                    account.phone_number_id, reason)
        return False
    store.mark_status(s, account, "pending", reason)
    return False


def sync_connection(s: Session, account: WaAccount, *, status: str, phone: str | None = None,
                    reason: str | None = None) -> bool:
    """Aplica el estado y commitea. True si hay que pedir el DELETE al sidecar (lo programa quien llama con
    close_later)."""
    need_delete = apply_connection(s, account, status=status, phone=phone, reason=reason)
    s.commit()
    return need_delete


# --- Eventos del sidecar -> payload del webhook de Meta ---

def _event_ts(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(time.time())


def _messages_payload(session_id: str, event: dict) -> dict | None:
    raw_id, sender = event.get("id"), event.get("from")
    if not raw_id or not sender:
        return None
    kind = str(event.get("message_type") or "text")
    msg: dict = {"id": f"{session_id}:{raw_id}", "from": str(sender), "timestamp": _event_ts(event.get("timestamp")),
                 "type": kind}
    text = event.get("text")
    if kind == "text":
        msg["text"] = {"body": str(text or "")}
    elif kind == "audio":
        # El id del audio es el id del mensaje en Baileys: el sidecar lo tiene guardado en memoria.
        msg["audio"] = {"id": str(raw_id), "mime_type": AUDIO_MIME}
    elif text is not None:
        msg[kind] = {"caption": str(text)}
    value: dict = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": session_id}, "messages": [msg]}
    name = event.get("name")
    if isinstance(name, str) and name:
        value["contacts"] = [{"wa_id": str(sender), "profile": {"name": name}}]
    return {"object": "whatsapp_business_account", "entry": [
        {"id": session_id, "changes": [{"field": "messages", "value": value}]}]}


def _echo_payload(session_id: str, event: dict) -> dict | None:
    raw_id, to = event.get("id"), event.get("to")
    if not raw_id or not to:
        return None
    kind = str(event.get("message_type") or "text")
    echo: dict = {"id": f"{session_id}:{raw_id}", "to": str(to), "timestamp": _event_ts(event.get("timestamp")),
                  "type": kind}
    text = event.get("text")
    if kind == "text":
        echo["text"] = {"body": str(text or "")}
    elif text is not None:
        echo[kind] = {"caption": str(text)}
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": session_id}, "message_echoes": [echo]}
    return {"object": "whatsapp_business_account", "entry": [
        {"id": session_id, "changes": [{"field": "smb_message_echoes", "value": value}]}]}


def _status_payload(session_id: str, event: dict) -> dict | None:
    raw_id, status = event.get("id"), event.get("status")
    if not raw_id or status not in OUT_STATUSES:
        return None
    st = {"id": f"{session_id}:{raw_id}", "status": str(status), "recipient_id": str(event.get("to") or ""),
          "timestamp": _event_ts(event.get("timestamp"))}
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": session_id}, "statuses": [st]}
    return {"object": "whatsapp_business_account", "entry": [
        {"id": session_id, "changes": [{"field": "messages", "value": value}]}]}


def event_view(event: dict) -> tuple[str | None, dict]:
    """Tipo del evento del sidecar (`connection`, `message`, `echo` o `status`) y sus datos. Contrato
    documentado: `type` en el evento y `message_type` en el contenido de `message`/`echo`.
    Devuelve (tipo, datos) o (None, datos) si no se reconoce."""
    kind = event.get("type")
    if not isinstance(kind, str) or kind not in EVENT_KINDS:
        return None, dict(event)
    return kind, dict(event)


def translate_event(event: dict) -> dict | None:
    """Payload de Meta para handle_payload, o None si el evento no es de mensaje/eco/status."""
    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not SID_RE.fullmatch(session_id):
        return None
    kind, data = event_view(event)
    if kind == "message":
        return _messages_payload(session_id, data)
    if kind == "echo":
        return _echo_payload(session_id, data)
    if kind == "status":
        return _status_payload(session_id, data)
    return None
