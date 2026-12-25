"""/internal/wa-qr/events: eventos del sidecar wa-qr (docs/features/WHATSAPP_QR.md).

POST con `Authorization: Bearer $WA_QR_TOKEN`; sin WA_QR_ENABLED o sin token, 404. No se sirve a lo que llega por
Cloudflare (el túnel trae CF-Connecting-IP): solo al sidecar, por la red de compose. Los mensajes, ecos y status se
traducen al payload de Meta y van directo a handle_payload (sin base ni red); `connection` actualiza el estado de la
cuenta. Si la cuenta QR está inactiva o su cliente o plan ya no la admiten, la sesión se cierra en el sidecar y la
cuenta queda `disconnected` con ese motivo. Sin textos, teléfonos, QR, códigos ni tokens en los logs.
"""
from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError

from ..config import settings
from ..services import calls as calls_service
from ..whatsapp import qr, store
from ..whatsapp.service import WhatsAppService, block_reason, get_service
from .deps import DB, Engine

router = APIRouter(include_in_schema=False)


def _authorized(request: Request) -> bool:
    token = settings.wa_qr_token
    auth = request.headers.get("authorization", "")
    return bool(settings.wa_qr_enabled and token and "cf-connecting-ip" not in request.headers
                and hmac.compare_digest(auth.encode(), f"Bearer {token}".encode()))


class OfferIn(BaseModel):
    """Oferta de llamada del sidecar (docs/features/WHATSAPP_QR.md, "Llamadas", contrato A)."""
    session_id: str = Field(pattern=qr.SID_RE.pattern)
    call_id: str = Field(min_length=1, max_length=128)
    from_: str = Field(alias="from", pattern=r"^\d{8,15}$")
    is_video: bool = False
    is_group: bool = False


@router.post("/internal/wa-qr/calls/offer")
async def wa_qr_call_offer(request: Request, db: DB, engine: Engine):
    """Oferta de una llamada de voz: 200 `accept` (con la room y el token del puente) o `ignore` (suena en el celular).
    Sin WA_QR_CALLS_ENABLED, 404 como si la ruta no existiera."""
    if not _authorized(request) or not settings.wa_qr_calls_enabled:
        return Response(status_code=404)
    try:
        offer = OfferIn.model_validate(await request.json())
    except (ValueError, ValidationError):
        return Response(status_code=400)
    result = await calls_service.start_wa_qr(db, engine, offer.session_id, offer.from_, offer.is_video,
                                             offer.is_group)
    if result.action != "accept":
        return JSONResponse({"action": "ignore", "reason": result.reason})
    return JSONResponse({"action": "accept", "conversation_id": result.conversation_id, "room": result.room,
                         "token": result.token, "livekit_url": result.livekit_url,
                         "max_seconds": result.max_seconds})


@router.post("/internal/wa-qr/events")
async def wa_qr_events(request: Request, background: BackgroundTasks, db: DB,
                       service: Annotated[WhatsAppService, Depends(get_service)]):
    token = settings.wa_qr_token
    auth = request.headers.get("authorization", "")
    if (not settings.wa_qr_enabled or not token or "cf-connecting-ip" in request.headers
            or not hmac.compare_digest(auth.encode(), f"Bearer {token}".encode())):
        return Response(status_code=404)
    try:
        event = await request.json()
    except ValueError:
        return Response(status_code=400)
    if not isinstance(event, dict):
        return Response(status_code=400)
    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not qr.SID_RE.fullmatch(session_id):
        return Response(status_code=400)
    if event.get("type") == "call_end":
        # Fin de una llamada sin conexion: con las llamadas apagadas se descarta sin tocar la base.
        conversation_id = event.get("conversation_id")
        reason = event.get("reason")
        if qr.calls_enabled() and isinstance(conversation_id, str) and isinstance(reason, str):
            await calls_service.end_wa_qr(db, session_id, conversation_id, reason)
        return Response(status_code=204)
    kind, data = qr.event_view(event)
    if kind == "connection":
        status = data.get("status")
        if not isinstance(status, str):
            return Response(status_code=400)
        account = store.account_by_pnid(db, session_id)
        if account is None or account.source != qr.SOURCE:
            # Sesión sin cuenta QR: si igual quedó viva, se cierra en el sidecar.
            if status != "disconnected":
                qr.close_later(background, session_id)
            return Response(status_code=204)
        if not account.active:
            # Cuenta desactivada: no se pisa account_deactivated con el motivo de bloqueo; solo se cierra si hace falta.
            if status != "disconnected":
                qr.close_later(background, session_id)
            return Response(status_code=204)
        blocked = block_reason(db, account)
        if blocked:
            store.mark_status(db, account, "disconnected", blocked)
            db.commit()
            if status != "disconnected":
                qr.close_later(background, session_id)
            return Response(status_code=204)
        need_delete = qr.sync_connection(db, account, status=status, phone=data.get("phone"),
                                         reason=data.get("reason"))
        if need_delete:
            qr.close_later(background, session_id)
        return Response(status_code=204)
    if kind != "connection":
        account = store.account_by_pnid(db, session_id)
        if account is not None and account.source == qr.SOURCE:
            if not account.active:
                qr.close_later(background, session_id)
            else:
                blocked = block_reason(db, account)
                if blocked:
                    store.mark_status(db, account, "disconnected", blocked)
                    db.commit()
                    qr.close_later(background, session_id)
    payload = qr.translate_event(event)
    if payload is not None:
        service.handle_payload(payload)
    return Response(status_code=204)
