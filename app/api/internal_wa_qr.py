"""/internal/wa-qr/events: eventos del sidecar wa-qr (docs/features/WHATSAPP_QR.md).

POST con `Authorization: Bearer $WA_QR_TOKEN`; sin WA_QR_ENABLED o sin token, 404. No se sirve a lo que llega por
Cloudflare (el túnel trae CF-Connecting-IP): solo al sidecar, por la red de compose. Los mensajes, ecos y status se
traducen al payload de Meta y van directo a handle_payload (sin base ni red); `connection` actualiza el estado de la
cuenta. Sin textos, teléfonos, QR, códigos ni tokens en los logs.
"""
from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ..config import settings
from ..whatsapp import qr, store
from ..whatsapp.service import WhatsAppService, get_service
from .deps import DB

router = APIRouter(include_in_schema=False)


@router.post("/internal/wa-qr/events")
async def wa_qr_events(request: Request, db: DB,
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
    kind, data = qr.event_view(event)
    if kind == "connection":
        status = data.get("status")
        if not isinstance(status, str):
            return Response(status_code=400)
        account = store.account_by_pnid(db, session_id)
        if account is None or account.source != qr.SOURCE or not account.active:
            # Sesión sin cuenta activa: si igual quedó conectada, se cierra en el sidecar.
            if status == "connected":
                await qr.close_session_quiet(session_id)
            return Response(status_code=204)
        await qr.sync_connection(db, account, status=status, phone=data.get("phone"),
                                 reason=data.get("reason"))
        return Response(status_code=204)
    payload = qr.translate_event(event)
    if payload is not None:
        service.handle_payload(payload)
    return Response(status_code=204)
