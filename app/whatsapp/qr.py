"""WhatsApp por QR (no oficial, PoC): cliente del sidecar wa-qr y alta de la cuenta (docs/features/WHATSAPP_QR.md).

El sidecar (Baileys, `wa-qr/`) habla con la app por HTTP con Bearer WA_QR_TOKEN y emite eventos a
/internal/wa-qr/events. Las cuentas `source='qr'` usan phone_number_id `qr` + 30 hex (también id de sesión en el
sidecar), waba_id y display_phone_number vacíos hasta conectar. El servicio de mensajes las trata igual que las de
Meta: se traducen los eventos al formato del webhook y los wamid llevan el prefijo `<phone_number_id>:` porque los
ids de Baileys no son únicos entre cuentas. El token, el QR, el código y los teléfonos no van a los logs.
"""
from __future__ import annotations

import logging
import re
import secrets
import time

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Client, WaAccount
from ..services import limits
from ..services.errors import NotFound, ServiceError
from . import store
from .graph import GraphError

logger = logging.getLogger(__name__)

SOURCE = "qr"
DEFAULT_BASE_URL = "http://wa-qr:8090"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
SID_RE = re.compile(r"^qr[0-9a-f]{30}$")
SID_PREFIX = "qr"
DB_STATUS = {"starting": "pending", "qr": "pending", "connected": "connected", "disconnected": "disconnected"}
OUT_STATUSES = {"sent", "delivered", "read"}
EVENT_KINDS = {"connection", "message", "echo", "status"}


class QrUnavailable(ServiceError):
    status_code = 502
    default_code = "wa_qr_unavailable"


def enabled() -> bool:
    """Si la API de WhatsApp por QR atiende pedidos (WA_QR_ENABLED)."""
    return bool(settings.wa_qr_enabled)


def new_session_id() -> str:
    """Id de sesión y phone_number_id de la cuenta: `qr` + 30 hex (String(32))."""
    return SID_PREFIX + secrets.token_hex(15)


# --- Cliente del sidecar ---

class QrClient:
    """Cliente HTTP del sidecar wa-qr. Firma de GraphClient en send_text y mark_read; media y plantillas dan 501
    (el audio entrante cae en la respuesta fija y la nota de voz saliente en texto)."""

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

    async def _request(self, method: str, path: str, *, json: dict | None = None) -> dict:
        try:
            resp = await self._client().request(method, f"{self.base_url}{path}", json=json, headers=self._auth())
        except httpx.HTTPError as e:
            raise GraphError(f"fallo de red en {path}: {type(e).__name__}", status=0) from None
        if resp.status_code == 204:
            return {}
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.status_code >= 400:
            message = f"el sidecar respondio {resp.status_code}"
            if isinstance(data, dict):
                err = data.get("error") if "error" in data else data.get("detail")
                if isinstance(err, dict):
                    message = str(err.get("message") or err.get("code") or message)
                elif err:
                    message = str(err)
                elif data.get("code"):
                    message = str(data["code"])
            raise GraphError(message, status=resp.status_code)
        if not isinstance(data, dict):
            raise GraphError("respuesta inesperada del sidecar", status=resp.status_code)
        return data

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

    async def send_text(self, phone_number_id: str, to: str, body: str) -> dict:
        data = await self._request("POST", f"{self._path}/messages", json={"to": to, "text": body})
        raw = data.get("id")
        if not isinstance(raw, str) or not raw:
            raise GraphError("envio por QR sin id")
        wamid = f"{self.session_id}:{raw}"
        return {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to}],
                "messages": [{"id": wamid}]}

    async def mark_read(self, phone_number_id: str, wamid: str) -> dict:
        raw = wamid
        prefix = f"{self.session_id}:"
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
        await self._request("POST", f"{self._path}/read", json={"id": raw})
        return {"success": True}

    # Lo que el canal no soporta en la PoC: error 501 como GraphError (la cuenta QR no usa media ni plantillas).
    async def get_media(self, media_id: str, phone_number_id: str | None = None) -> dict:
        raise GraphError("WhatsApp por QR no admite media entrante", status=501)

    async def download_media(self, url: str, max_bytes: int) -> bytes:
        raise GraphError("WhatsApp por QR no admite media entrante", status=501)

    async def upload_media(self, phone_number_id: str, data: bytes, mime_type: str = "audio/ogg",
                           filename: str = "respuesta.ogg") -> str:
        raise GraphError("WhatsApp por QR no admite notas de voz salientes", status=501)

    async def send_audio(self, phone_number_id: str, to: str, media_id: str, voice: bool = True) -> dict:
        raise GraphError("WhatsApp por QR no admite notas de voz salientes", status=501)

    async def send_template(self, phone_number_id: str, to: str, name: str,
                            language: str, params: list[str] | None = None) -> dict:
        raise GraphError("WhatsApp por QR no admite plantillas", status=501)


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


# --- Alta y sincronizacion de la cuenta ---

async def create_account(s: Session, *, client_id: str, agent_id: str, name: str = "",
                         user_id: str | None = None) -> WaAccount:
    """Alta de una cuenta QR: queda pending; si el sidecar no responde, igual se crea con status_reason
    wa_qr_unavailable (se reintenta con renew). Hace commit."""
    client = s.get(Client, client_id)
    if client is None or not client.active:
        raise NotFound("Cliente inexistente o inactivo")
    limits.check_whatsapp(s, client_id)
    store.check_agent(s, client_id, agent_id)
    sid = new_session_id()
    while store.account_by_pnid(s, sid) is not None:
        sid = new_session_id()
    account = store.create_account(s, client_id=client_id, agent_id=agent_id, phone_number_id=sid, waba_id="",
                                   display_phone_number="", name=name[:128], source=SOURCE, status="pending",
                                   connected_by=user_id)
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
        if digits:
            for other in s.scalars(select(WaAccount).where(WaAccount.id != account.id,
                                                            WaAccount.active.is_(True))):
                if store.digits(other.display_phone_number) == digits:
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


async def sync_connection(s: Session, account: WaAccount, *, status: str, phone: str | None = None,
                          reason: str | None = None) -> bool:
    """Aplica el estado, commitea y pide el DELETE al sidecar si corresponde. True si pidió el DELETE."""
    need_delete = apply_connection(s, account, status=status, phone=phone, reason=reason)
    s.commit()
    if need_delete:
        await close_session_quiet(account.phone_number_id)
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
    kind = str(event.get("_content_type") or event.get("type") or "text")
    msg: dict = {"id": f"{session_id}:{raw_id}", "from": str(sender), "timestamp": _event_ts(event.get("timestamp")),
                 "type": kind}
    text = event.get("text")
    if kind == "text":
        msg["text"] = {"body": str(text or "")}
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
    kind = str(event.get("_content_type") or event.get("type") or "text")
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
    """Normaliza el evento del sidecar: `type` es el tipo de evento (connection/message/echo/status) y el tipo de
    contenido del mensaje puede venir en message_type/msg_type/content_type/kind, anidado en `message`/`data` o,
    sin envelope, en `type` (text/audio/...). Devuelve (tipo, datos) o (None, datos) si no se reconoce."""
    outer = event.get("type") if isinstance(event.get("type"), str) else ""
    if outer in EVENT_KINDS:
        kind = outer
        data = dict(event)
        nested = event.get(kind) if isinstance(event.get(kind), dict) else event.get("data")
        if isinstance(nested, dict):
            data.update(nested)
        if kind in ("message", "echo"):
            ctype = None
            for key in ("message_type", "msg_type", "content_type", "kind"):
                if data.get(key):
                    ctype = data[key]
                    break
            if ctype is None and isinstance(nested, dict) and nested.get("type"):
                ctype = nested["type"]
            if ctype is None and data.get("text") is not None:
                ctype = "text"
            data["_content_type"] = str(ctype or "text")
        return kind, data
    if event.get("from") and event.get("id"):
        return "message", {**event, "_content_type": outer or "text"}
    if event.get("to") and event.get("status"):
        return "status", dict(event)
    if event.get("to") and event.get("id"):
        return "echo", {**event, "_content_type": outer or "text"}
    if event.get("status"):
        return "connection", dict(event)
    return None, dict(event)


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
