"""WhatsApp por QR (no oficial): alta de la cuenta, QR, código de vinculación y renovación
(docs/features/WHATSAPP_QR.md). Bajo /api/v1/whatsapp, Admin del cliente con la sesión del panel: ni API key ni
token OAuth; cuenta de otro cliente 404; Usuario 403; alta en modo soporte 403 support_read_only y la aceptación
del riesgo la hace un usuario del cliente (403 wa_qr_client_user_required; D1). Todo 404 con WA_QR_ENABLED=false.
El QR y el código no se guardan en la base ni se loguean.
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Request

from ...config import settings
from ...models import WaAccount
from ...services.errors import Conflict, Forbidden, Invalid, NotFound, ServiceError
from ...services.ratelimit import Limit
from ...whatsapp import qr, store
from ...whatsapp.graph import GraphError
from ...whatsapp.service import block_reason
from ..deps import (
    DB,
    ClientAdminSessionPrincipal,
    client_ip,
    rate_limit,
    scoped_client_id,
)
from ..schemas import WaAccountOut, WaQrAccountIn, WaQrOut, WaQrPairingCodeIn, WaQrPairingCodeOut
from .whatsapp import _get, _out

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])

SIDECAR_STATUSES = ("starting", "qr", "connected", "disconnected")

# Altas, renovaciones y codigos de vinculacion por cliente y por hora (sin medir).
wa_qr_link_limit = rate_limit("wa_qr_link", lambda: Limit(settings.wa_qr_links_per_hour, 3600), per="client",
                              message="Demasiadas operaciones de vinculación de WhatsApp por QR. Probá en una hora.")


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


@router.post("/accounts/qr", response_model=WaAccountOut, status_code=201,
             dependencies=[Depends(wa_qr_link_limit)])
async def create_qr_account(body: WaQrAccountIn, request: Request, p: ClientAdminSessionPrincipal, db: DB):
    """Alta de una cuenta por QR: queda pending (vinculación desde la UI). 201 también si el sidecar no responde
    (status_reason wa_qr_unavailable, se reintenta con renew). 403 en modo soporte o si el usuario no es del
    cliente (support_read_only / wa_qr_client_user_required; la aceptación la hace un Admin del cliente, D1);
    422 wa_qr_risk_required sin la casilla; 404 si el agente o el cliente no son; 429 por plan, cupo o tope
    global; 429 rate_limited por el tope por hora."""
    _ensure_enabled()
    if p.support:
        raise Forbidden("Entrando como el cliente, el alta de WhatsApp por QR es de solo lectura: la aceptación del "
                        "riesgo es tuya", "support_read_only")
    if not body.accept_risk:
        raise Invalid("Aceptá el aviso de riesgo de WhatsApp por QR (no oficial) para crear la cuenta.",
                      "wa_qr_risk_required")
    client_id = scoped_client_id(p, body.client_id)
    if not client_id:
        raise Invalid("Falta client_id")
    a = await qr.create_account(db, client_id=client_id, agent_id=body.agent_id, name=body.name, user_id=p.id,
                                accept_risk=True, ip=client_ip(request),
                                user_agent=request.headers.get("user-agent", ""))
    return _out(db, a)


@router.get("/accounts/{account_id}/qr", response_model=WaQrOut)
async def get_qr(account_id: str, background: BackgroundTasks, p: ClientAdminSessionPrincipal, db: DB):
    """Estado de la sesión en el sidecar (QR en PNG data URL o código) y sincroniza el estado de la cuenta. Una
    cuenta inactiva devuelve disconnected (su motivo o account_deactivated) sin QR ni código y sin consultar el
    sidecar; una bloqueada por cliente o plan queda disconnected con el motivo, se programa el cierre y no se
    devuelve QR."""
    _ensure_enabled()
    a = _get_qr(db, account_id, p)
    if not a.active:
        qr.close_later(background, a.phone_number_id)
        return WaQrOut(status="disconnected", reason=a.status_reason or "account_deactivated")
    blocked = block_reason(db, a)
    if blocked:
        store.mark_status(db, a, "disconnected", blocked)
        db.commit()
        qr.close_later(background, a.phone_number_id)
        return WaQrOut(status="disconnected", reason=blocked)
    client = qr.make_client(a.phone_number_id)
    try:
        state = _state_out(await client.state())
    except GraphError as e:
        raise _unavailable(e) from None
    finally:
        await client.aclose()
    data = state.model_dump()
    need_delete = qr.sync_connection(db, a, status=data["status"], phone=data["phone"], reason=data["reason"])
    if need_delete:
        qr.close_later(background, a.phone_number_id)
    if a.status_reason == "numero_ya_conectado":
        data.update(status="disconnected", reason="numero_ya_conectado", qr_png=None, pairing_code=None)
    return WaQrOut(**data)


@router.post("/accounts/{account_id}/qr/renew", response_model=WaQrOut,
             dependencies=[Depends(wa_qr_link_limit)])
async def renew_qr(account_id: str, p: ClientAdminSessionPrincipal, db: DB):
    """Borra la sesión en el sidecar y crea una nueva: la cuenta vuelve a pending y la UI espera otro QR.
    409 account_inactive/client_inactive; 429 whatsapp_not_in_plan/whatsapp_qr_not_in_plan."""
    _ensure_enabled()
    a = _get_qr(db, account_id, p)
    qr.ensure_linkable(db, a)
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


@router.post("/accounts/{account_id}/qr/pairing-code", response_model=WaQrPairingCodeOut,
             dependencies=[Depends(wa_qr_link_limit)])
async def pairing_code(account_id: str, body: WaQrPairingCodeIn, p: ClientAdminSessionPrincipal, db: DB):
    """Código de 8 caracteres para vincular con el teléfono (en vez de escanear el QR). 409 si la sesión no está
    esperando el QR o si la cuenta está desactivada/bloqueada; 429 si el plan no incluye WhatsApp o QR."""
    _ensure_enabled()
    a = _get_qr(db, account_id, p)
    qr.ensure_linkable(db, a)
    client = qr.make_client(a.phone_number_id)
    try:
        code = await client.pairing_code(body.phone.strip())
    except GraphError as e:
        raise _unavailable(e) from None
    finally:
        await client.aclose()
    return WaQrPairingCodeOut(code=code)
