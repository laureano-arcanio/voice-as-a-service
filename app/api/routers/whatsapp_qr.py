"""WhatsApp por QR (no oficial, PoC): alta de la cuenta, QR, código de vinculación y renovación
(docs/features/WHATSAPP_QR.md). Bajo /api/v1/whatsapp, Admin del cliente; cuenta de otro cliente 404; Usuario 403.
Todo 404 con WA_QR_ENABLED=false. El QR y el código no se guardan en la base ni se loguean.
"""
from __future__ import annotations

from fastapi import APIRouter

from ...config import settings
from ...models import WaAccount
from ...services.errors import Conflict, Invalid, NotFound, ServiceError
from ...whatsapp import qr, store
from ...whatsapp.graph import GraphError
from ..deps import DB, ClientAdminPrincipal, scoped_client_id
from ..schemas import WaAccountOut, WaQrAccountIn, WaQrOut, WaQrPairingCodeIn, WaQrPairingCodeOut
from .whatsapp import _get, _out

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

SIDECAR_STATUSES = ("starting", "qr", "connected", "disconnected")


def _ensure_enabled() -> None:
    if not qr.enabled():
        raise NotFound("Cuenta de WhatsApp por QR inexistente")


def _get_qr(db, account_id: str, p) -> WaAccount:
    a = _get(db, account_id, p)
    if a.source != qr.SOURCE:
        raise NotFound("Cuenta de WhatsApp por QR inexistente")
    return a


def _unavailable(e: GraphError) -> ServiceError:
    if e.status == 409:
        return Conflict("La sesión no está esperando el código: se pide cuando aparece el QR", code="qr_not_ready")
    if e.status == 400:
        detail = "Teléfono inválido: tiene que tener entre 8 y 15 dígitos" if "phone" in e.message else \
            "El pedido a WhatsApp por QR no es válido"
        return Invalid(detail, code="invalid_phone" if "phone" in e.message else "qr_invalid_request")
    return qr.QrUnavailable("El servicio de WhatsApp por QR no está disponible")


def _state_out(state: dict) -> WaQrOut:
    status = state.get("status") if state.get("status") in SIDECAR_STATUSES else "starting"
    return WaQrOut(status=status, qr_png=state.get("qr_png"), pairing_code=state.get("pairing_code"),
                   phone=state.get("phone"), reason=state.get("reason"))


@router.post("/accounts/qr", response_model=WaAccountOut, status_code=201)
async def create_qr_account(body: WaQrAccountIn, p: ClientAdminPrincipal, db: DB):
    """Alta de una cuenta por QR: queda pending (vinculación desde la UI). 201 también si el sidecar no responde
    (status_reason wa_qr_unavailable, se reintenta con renew). 404 si el agente o el cliente no son; 429 si el plan
    no incluye WhatsApp."""
    _ensure_enabled()
    client_id = scoped_client_id(p, body.client_id)
    if not client_id:
        raise Invalid("Falta client_id")
    a = await qr.create_account(db, client_id=client_id, agent_id=body.agent_id, name=body.name, user_id=p.id)
    return _out(db, a)


@router.get("/accounts/{account_id}/qr", response_model=WaQrOut)
async def get_qr(account_id: str, p: ClientAdminPrincipal, db: DB):
    """Estado de la sesión en el sidecar (QR en PNG data URL o código) y sincroniza el estado de la cuenta."""
    _ensure_enabled()
    a = _get_qr(db, account_id, p)
    client = qr.make_client(a.phone_number_id)
    try:
        state = _state_out(await client.state())
    except GraphError as e:
        raise _unavailable(e) from None
    finally:
        await client.aclose()
    data = state.model_dump()
    if a.active:
        await qr.sync_connection(db, a, status=data["status"], phone=data["phone"], reason=data["reason"])
        if a.status_reason == "numero_ya_conectado":
            data.update(status="disconnected", reason="numero_ya_conectado", qr_png=None, pairing_code=None)
    elif data["status"] == "connected":
        await qr.close_session_quiet(a.phone_number_id)
    return WaQrOut(**data)


@router.post("/accounts/{account_id}/qr/renew", response_model=WaQrOut)
async def renew_qr(account_id: str, p: ClientAdminPrincipal, db: DB):
    """Borra la sesión en el sidecar y crea una nueva: la cuenta vuelve a pending y la UI espera otro QR."""
    _ensure_enabled()
    a = _get_qr(db, account_id, p)
    client = qr.make_client(a.phone_number_id)
    try:
        try:
            await client.delete()
        except GraphError as e:
            if e.status != 404:
                raise _unavailable(e) from None
        data = await client.create()
    except GraphError as e:
        raise _unavailable(e) from None
    finally:
        await client.aclose()
    store.mark_status(db, a, "pending", None)
    db.commit()
    return _state_out(data)


@router.post("/accounts/{account_id}/qr/pairing-code", response_model=WaQrPairingCodeOut)
async def pairing_code(account_id: str, body: WaQrPairingCodeIn, p: ClientAdminPrincipal, db: DB):
    """Código de 8 caracteres para vincular con el teléfono (en vez de escanear el QR). 409 si la sesión no está
    esperando el QR."""
    _ensure_enabled()
    a = _get_qr(db, account_id, p)
    client = qr.make_client(a.phone_number_id)
    try:
        code = await client.pairing_code(body.phone.strip())
    except GraphError as e:
        raise _unavailable(e) from None
    finally:
        await client.aclose()
    return WaQrPairingCodeOut(code=code)
