"""Archivar una cuenta de WhatsApp (POST /whatsapp/accounts/{id}/archive, docs/features/WHATSAPP.md).

Baja logica: la fila queda con `archived_at` y su historial (conversaciones, mensajes, campañas, reportes); para la
operacion deja de existir (store la ignora), libera el numero y el cupo QR. No hay desarchivar.
"""
import logging
from dataclasses import dataclass, field

from fastapi import BackgroundTasks
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..db import utcnow
from ..models import Campaign, HandoffArea, WaAccount, WaRoute, WaThread
from ..services.errors import Conflict, NotFound
from . import campaigns, qr, signup, store
from .crypto import TokenKeyMissing

logger = logging.getLogger(__name__)

# Estados de una derivacion en curso por la cuenta (rotacion o reenvio al operador).
HANDOFF_OPEN = ("sending", "waiting", "delivering", "accepted")
KIND_LABEL = {"campaign": "campaña", "followup": "seguimiento de la campaña", "area": "área", "platform": ""}


def usages(s: Session, account: WaAccount) -> list[dict]:
    """Lo que envia por la cuenta en cualquier momento: [{kind, id, name}]. Campañas vivas de la cuenta, campañas de
    voz vivas con seguimiento por ella, areas que avisan por ella y los codigos de Primera vez (plataforma)."""
    out: list[dict] = []
    live = Campaign.status.in_(campaigns.LIVE_STATUSES)
    for c in s.scalars(select(Campaign).where(Campaign.account_id == account.id, live).order_by(Campaign.created_at)):
        out.append({"kind": "campaign", "id": c.id, "name": c.name})
    for c in s.scalars(select(Campaign).where(Campaign.client_id == account.client_id, Campaign.channel == "voice",
                                              live).order_by(Campaign.created_at)):
        if (c.followup or {}).get("account_id") == account.id:
            out.append({"kind": "followup", "id": c.id, "name": c.name})
    for area in s.scalars(select(HandoffArea).where(HandoffArea.client_id == account.client_id)
                          .order_by(HandoffArea.name)):
        if (area.whatsapp or {}).get("account_id") == account.id:
            out.append({"kind": "area", "id": area.id, "name": area.name})
    if settings.phone_verify_wa_number_id and settings.phone_verify_wa_number_id == account.phone_number_id:
        out.append({"kind": "platform", "id": account.id, "name": "códigos de verificación de Primera vez"})
    return out


@dataclass
class Archived:
    """Lo que queda por hacer despues del commit."""
    conversation_ids: list[str] = field(default_factory=list)   # hilos cerrados: service.end
    unsubscribe: tuple[str, str] | None = None                    # (waba_id, token) para desuscribir la app


def archive(s: Session, account_id: str, close_thread) -> Archived:
    """Archiva la cuenta (ya validada para quien pide) con la fila bloqueada. Sin commit. `close_thread`:
    service.close_thread (cierra el hilo y arma el post-call). 404 si otra request la archivo antes; 409
    account_in_use con los usos."""
    account = s.scalar(select(WaAccount).where(WaAccount.id == account_id).with_for_update()
                       .execution_options(populate_existing=True))
    if account is None or account.archived_at is not None:
        raise NotFound("Cuenta de WhatsApp inexistente")
    found = usages(s, account)
    if found:
        raise Conflict("Antes de archivar, cancelá o cambiá lo que envía por este número: " + ", ".join(
            f"{KIND_LABEL[u['kind']]} {u['name']}".strip() for u in found), code="account_in_use", details=found)
    now = utcnow()
    done = Archived()
    for thread in list(s.scalars(select(WaThread).where(WaThread.account_id == account.id,
                                                        WaThread.closed_at.is_(None)))):
        close_thread(s, thread)
        done.conversation_ids.append(thread.conversation_id)
    # Rotaciones y reenvios: cerrados ya (sin ventana para tomarlos tarde), o el barrido seguiria mandando.
    s.execute(update(WaThread).where(WaThread.account_id == account.id, WaThread.handoff_status.in_(HANDOFF_OPEN))
              .values(handoff_status="closed", handoff_deadline=now,
                      handoff_closed_at=func.coalesce(WaThread.handoff_closed_at, now)))
    if account.source in ("embedded_signup", "coexistence") and store.has_own_token(account):
        try:
            done.unsubscribe = (account.waba_id, store.token_for(account))
        except TokenKeyMissing:
            logger.error("wa archive: no se puede descifrar el token de la cuenta %s: no se desuscribe", account.id)
    account.archived_at, account.active = now, False
    account.access_token = account.app_secret = account.verify_token = account.webhook_key = None
    store.mark_status(s, account, "disconnected", "account_archived")
    # Las reglas son configuracion, no historial; si quedaran, frenarian borrar su agente.
    s.execute(delete(WaRoute).where(WaRoute.account_id == account.id))
    s.flush()
    # La suscripcion es por WABA: si otro numero vivo la comparte, se queda.
    if done.unsubscribe and store.accounts_by_waba(s, account.waba_id):
        done.unsubscribe = None
    return done


def after_commit(background: BackgroundTasks, account: WaAccount, done: Archived) -> None:
    """Lo que habla con afuera, despues de responder y sin cortar la respuesta si falla: el DELETE de la sesion al
    sidecar (QR) o la desuscripcion de la app en Meta (Embedded Signup y coexistencia con token propio)."""
    if account.source == qr.SOURCE:
        qr.close_later(background, account.phone_number_id)
    elif done.unsubscribe:
        background.add_task(signup.unsubscribe_quiet, *done.unsubscribe)
    logger.info("wa archive: cuenta %s pnid=%s source=%s client=%s hilos=%d", account.id, account.phone_number_id,
                account.source, account.client_id, len(done.conversation_ids))
