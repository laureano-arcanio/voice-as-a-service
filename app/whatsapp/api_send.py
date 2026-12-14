"""Envío transaccional por API (POST /whatsapp/accounts/{id}/messages, docs/features/WHATSAPP.md): una plantilla
UTILITY aprobada de la cuenta del cliente a un número, fuera de una conversación.

Comprobaciones en orden, lo barato y local primero: cuenta propia del cliente (fuente de alta y token suyo: nunca la
WABA ni el token de Atentina), cuenta conectada, cliente activo, plan, número, idempotencia, baja, plantilla y envío.
Cada envío queda en wa_messages con detail.purpose "api" (en Mensajes, sin conversación).

Idempotencia: bajo un lock por (cliente, clave) en memoria (la app corre un solo worker de uvicorn, Dockerfile), un
envío con la misma clave en las últimas 24 h que Meta aceptó (con wamid) se devuelve sin volver a mandar. Al menos una
vez: sin respuesta de Meta (meta_timeout) no queda fila y el reintento vuelve a mandar; tampoco si `app` se reinicia entre
la respuesta de Meta y el registro.

Sin teléfonos ni parámetros en los logs.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Client, WaAccount, WaMessage
from ..services import limits, phones
from ..services.errors import Conflict, Forbidden, Invalid, ServiceError, Upstream
from . import campaigns, signup, store
from .crypto import TokenKeyMissing
from .graph import GraphError
from .service import recipient
from .team_notify import SEND_DEADLINE

logger = logging.getLogger(__name__)

PURPOSE = "api"
# Altas en las que el token es del cliente (Embedded Signup, coexistencia o su app de Meta).
OWN_SOURCES = ("embedded_signup", "coexistence", "own_app")
IDEMPOTENCY_WINDOW = datetime.timedelta(hours=24)


class MetaRejected(ServiceError):
    status_code = 502
    default_code = "meta_rejected"


@dataclass(frozen=True)
class Sent:
    message: WaMessage
    replayed: bool = False


# --- Lock por clave ---

_locks: dict[tuple[str, str], tuple[asyncio.Lock, int]] = {}


@asynccontextmanager
async def _key_lock(client_id: str, key: str | None) -> AsyncIterator[None]:
    """Serializa los pedidos con la misma clave del mismo cliente. Sin clave, no espera. La entrada se borra cuando
    nadie la usa (no crece sin tope)."""
    if not key:
        yield
        return
    k = (client_id, key)
    lock, users = _locks.get(k) or (asyncio.Lock(), 0)
    _locks[k] = (lock, users + 1)
    try:
        async with lock:
            yield
    finally:
        lock, users = _locks[k]
        if users <= 1:
            del _locks[k]
        else:
            _locks[k] = (lock, users - 1)


# --- Comprobaciones ---

def check_account(s: Session, account: WaAccount) -> None:
    if account.source not in OWN_SOURCES or not store.has_own_token(account):
        raise Forbidden("Este número usa la cuenta de WhatsApp de la plataforma: solo se envía por API desde un "
                        "número conectado con la cuenta de Meta del cliente", code="account_not_own")
    if not account.active or account.status != "connected":
        raise Conflict("El número de WhatsApp no está activo o no está conectado", code="account_unavailable")
    client = s.get(Client, account.client_id)
    if client is None or not client.active:
        raise Forbidden("El cliente está inactivo", code="client_inactive")
    limits.check_whatsapp(s, account.client_id)


def normalize_to(raw: str) -> str:
    """El E.164 del destino, o 422 invalid_phone con el motivo."""
    try:
        return phones.normalize_strict(raw)
    except ValueError as e:
        raise Invalid(f"Teléfono inválido: {e}", code="invalid_phone") from None


def _detail(template: str, language: str, params: list[str], key: str | None) -> dict:
    out: dict = {"purpose": PURPOSE, "template": {"name": template, "language": language,
                                                  "params": [{"name": None, "value": v} for v in params]}}
    if key:
        out["idempotency_key"] = key
    return out


def _previous(s: Session, account: WaAccount, key: str) -> WaMessage | None:
    """El envío por API con esta clave que Meta aceptó, en las últimas 24 h."""
    return s.scalar(
        select(WaMessage)
        .where(WaMessage.client_id == account.client_id, WaMessage.created_at >= utcnow() - IDEMPOTENCY_WINDOW,
               WaMessage.direction == "out", WaMessage.wamid.is_not(None),
               WaMessage.detail["purpose"].as_string() == PURPOSE,
               WaMessage.detail["idempotency_key"].as_string() == key)
        .order_by(WaMessage.created_at.desc()).limit(1))


def _same(msg: WaMessage, account: WaAccount, wa_id: str, template: str, language: str, params: list[str]) -> bool:
    tpl = (msg.detail or {}).get("template") or {}
    return (msg.account_id == account.id and msg.wa_id == wa_id and tpl.get("name") == template
            and tpl.get("language") == language
            and [p.get("value") for p in tpl.get("params") or []] == params)


def _template(templates: list[dict], name: str, language: str, params: list[str]) -> None:
    info = campaigns.template_info(templates, name, language)
    if info.category != "UTILITY":
        raise Invalid(f"La plantilla {name} es {info.category or 'sin categoría'}: por API solo se envían "
                      "plantillas UTILITY", code="template_not_utility")
    if len(params) != info.params:
        raise Invalid(f"La plantilla {name} tiene {info.params} variables y llegaron {len(params)} parámetros",
                      code="template_params")


# --- Envío ---

def _ambiguous() -> Upstream:
    return Upstream("Meta no respondió: el mensaje puede haber salido o no", code="meta_timeout")


async def _close(graph) -> None:
    close = getattr(graph, "aclose", None)
    if close is not None:
        try:
            await close()
        except Exception:
            logger.warning("wa api: no se pudo cerrar el cliente de Meta", exc_info=True)


async def send(s: Session, account: WaAccount, *, to: str, template: str, language: str = "es_AR",
               params: list[str] | None = None, idempotency_key: str | None = None) -> Sent:
    """Manda la plantilla y registra el envío (hace commit). Errores: ServiceError (403, 409, 422, 429, 502, 503)."""
    check_account(s, account)
    phone = normalize_to(to)
    wa_id = phones.wa_id(phone)
    values = [campaigns.clean_param(p) for p in params or []]
    if any(not v for v in values):
        raise Invalid("Los parámetros no pueden estar vacíos", code="template_params")
    client_id, account_id, pnid = account.client_id, account.id, account.phone_number_id
    detail = _detail(template, language, values, idempotency_key)

    async with _key_lock(client_id, idempotency_key):
        if idempotency_key:
            # Cierra la transacción de lectura: la consulta ve lo que registró el pedido anterior con la clave.
            s.commit()
            prev = _previous(s, account, idempotency_key)
            if prev is not None:
                if not _same(prev, account, wa_id, template, language, values):
                    raise Conflict("Ese Idempotency-Key ya se usó con otro número, cuenta, plantilla o parámetros",
                                   code="idempotency_conflict", details=[{"message_id": prev.id}])
                return Sent(prev, replayed=True)

        if campaigns.is_opted_out(s, client_id, wa_id):
            msg = store.record_not_sent(s, client_id=client_id, account_id=account_id, wa_id=wa_id, type="template",
                                        conversation_id=None, reason="optout", detail=detail)
            s.commit()
            raise Conflict("El número se dio de baja de los mensajes de WhatsApp de este cliente",
                           code="recipient_opted_out", details=[{"message_id": msg.id}])

        try:
            token = store.token_for(account)
        except TokenKeyMissing:
            logger.error("wa api: no se puede descifrar el token de la cuenta %s (WA_TOKEN_KEY)", account_id)
            msg = store.record_not_sent(s, client_id=client_id, account_id=account_id, wa_id=wa_id, type="template",
                                        conversation_id=None, reason="token_key_missing", detail=detail)
            s.commit()
            raise TokenKeyMissing("No se pudo leer la credencial del número de WhatsApp: falta configurar "
                                  "WA_TOKEN_KEY en el servidor") from None

        graph = None
        try:
            try:
                async with asyncio.timeout(SEND_DEADLINE):
                    _template(await signup.list_templates(s, account), template, language, values)
                    graph = signup.graph_for(token)
                    data = await graph.send_template(pnid, recipient(wa_id), template, language, values)
            except TimeoutError:
                logger.warning("wa api: Meta no respondió a tiempo account=%s template=%s", account_id, template)
                raise _ambiguous() from None
            except GraphError as e:
                # Solo el envío: los errores al listar o validar la plantilla (MetaError, Invalid) salen sin fila.
                if e.no_response or 200 <= e.status < 300:
                    # Sin respuesta (red, timeout de httpx) o un 2xx ilegible: pudo haber salido. Sin fila failed;
                    # un reintento con la misma clave vuelve a enviar (mejor un duplicado que una confirmación perdida).
                    logger.warning("wa api: envío sin respuesta clara de Meta account=%s template=%s status=%s",
                                   account_id, template, e.status)
                    raise _ambiguous() from None
                logger.warning("wa api: plantilla no enviada account=%s template=%s code=%s subcode=%s", account_id,
                               template, e.code, e.subcode)
                msg = store.record_outbound(s, wamid=None, account_id=account_id, conversation_id=None, wa_id=wa_id,
                                            type="template", status="failed", client_id=client_id, detail=detail,
                                            error={"code": e.code, "subcode": e.subcode, "message": e.message})
                if e.is_auth_error:
                    store.mark_status(s, account, "disconnected", f"token_invalid code={e.code}")
                s.commit()
                raise MetaRejected(e.message or f"Meta rechazó el envío (código {e.code})",
                                   details=[{"message_id": msg.id, "meta_code": e.code,
                                             "meta_subcode": e.subcode}]) from None
            messages = data.get("messages") if isinstance(data, dict) else None
            wamid = messages[0].get("id") if isinstance(messages, list) and messages else None
            # Ya salio: se registra sin otro await en el medio (cerrar el cliente de Meta va despues).
            msg = store.record_outbound(s, wamid=wamid, account_id=account_id, conversation_id=None, wa_id=wa_id,
                                        type="template", status="sent", client_id=client_id, detail=detail)
            s.commit()
            logger.info("wa api: plantilla enviada account=%s template=%s", account_id, template)
            return Sent(msg)
        finally:
            if graph is not None:
                await _close(graph)
