"""Envio de las campañas salientes de WhatsApp (campaigns.py): el loop de la app
(app/campaigns/loop.py) llama a tick() cada WA_CAMPAIGN_TICK_SECONDS y manda, por cada campaña
en curso y dentro de su horario, lo que le toca segun su ritmo (rate_per_minute, sin rafagas de mas de
un minuto).

Cada envio: el contacto pasa a `in_progress` (commit) antes de llamar a Meta, asi un reinicio
en el medio no lo vuelve a mandar: al arrancar, los `in_progress` quedan `failed` con aviso.
Cuando Meta lo acepta queda `done` con result `sent`. Solo las campañas de channel 'whatsapp'.
Cada vuelta activa las programadas cuyo starts_at llego y termina las que pasaron ends_at
(services/campaigns.py, roll_schedule). Un contacto archivado despues de cargarlo se saltea
(`contact_archived`).
Errores de Meta:
- token rechazado, cuenta bloqueada, plantilla pausada o deshabilitada, limite de spam:
  la campaña se pausa con el motivo y el contacto vuelve a pendiente;
- limite de envio momentaneo: el contacto vuelve a pendiente y la campaña espera un minuto;
- el resto (numero invalido, etc.): ese contacto queda `failed`.
Lo que Meta informa despues (entregado, leido, fallido) llega por el webhook a wa_messages.

Seguimiento por WhatsApp de las campañas de voz (plan, seccion 6): el contacto que cerro su ultimo
intento con un resultado de `followup.after` queda con followup_status `pending` (services/
campaign_calls.py) y lo manda este sender con el ritmo y el horario de la campaña de voz, mientras
esta en curso o terminada (no pausada ni cancelada). Se saltea, con el motivo en followup_error, a los
fijos, a quien pidio la baja de WhatsApp, a los archivados y a los que no completan las variables de la
plantilla. Un problema de la cuenta o de Meta frena los seguimientos un rato, pero no pausa la campaña
de voz (la pausa de las de WhatsApp es de la plantilla propia). Lo mismo si el plan del cliente ya no
incluye el seguimiento (`campaign_followup`): los pendientes esperan hasta que lo vuelva a incluir.

Supone un solo worker de uvicorn, como service.py.
"""
from __future__ import annotations

import datetime
import logging
import time
from collections.abc import Callable

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..db import utcnow
from ..models import Campaign, CampaignContact, Contact, WaAccount, WaMessage
from ..services import campaign_callbacks as callbacks
from ..services import phones
from ..services.campaigns import effective, local_hour, local_weekday, roll_schedule
from . import campaigns, qr, store
from .channel import Channel, QrFactory, capabilities, for_account
from .crypto import TokenKeyMissing
from .graph import GraphClient, GraphError
from .qr import QrClient

logger = logging.getLogger(__name__)

# Motivo de pausa o espera de la cuenta segun service.block_reason.
BLOCK_REASONS = {
    "cliente inactivo": "El cliente está inactivo",
    "plan sin WhatsApp": "Tu plan no incluye WhatsApp",
    "plan sin WhatsApp por QR": "Tu plan no incluye WhatsApp por QR",
}

# Meta: limite momentaneo (de la app, del numero o de pares); se reintenta despues.
RETRY_CODES = {4, 80007, 130429, 131056}
# Meta: no tiene sentido seguir mandando hasta que alguien mire. 131031 cuenta bloqueada,
# 131042 problema de pago, 131048 limite por spam, 132001 la plantilla no existe, 132015 y
# 132016 plantilla pausada o deshabilitada (calidad), 368 bloqueo por politicas.
PAUSE_CODES = {131031, 131042, 131048, 132001, 132015, 132016, 368}
BACKOFF_SECONDS = 60.0
HOLD_SECONDS = 600.0        # seguimiento: con un problema de la cuenta o de Meta, espera antes de volver a probar
FOLLOWUP_KEY = "followup:"  # prefijo de las claves de ritmo y espera del seguimiento de una campaña de voz
# Motivo de la pausa, para quien mira la campaña (el codigo va al final).
PAUSE_REASONS = {
    131031: "Meta bloqueó la cuenta de WhatsApp Business",
    131042: "Meta rechazó el cobro: revisá el medio de pago en WhatsApp Manager",
    131048: "Meta frenó los envíos por posible spam (muchos bloqueos o denuncias)",
    132001: "La plantilla ya no existe en Meta",
    132015: "Meta pausó la plantilla por baja calidad (bloqueos o denuncias)",
    132016: "Meta deshabilitó la plantilla",
    368: "Meta bloqueó temporalmente la cuenta por sus políticas",
}


def _detail(purpose: str, info: dict, recipient_id: str, params: list | None,
            body: str | None = None) -> dict:
    """El `detail` de un envio de campaña: la plantilla con sus valores por nombre, o el `body` renderizado de
    una campaña de texto por QR, y el contacto de la campaña."""
    out = {"purpose": purpose, "campaign_id": info["campaign_id"], "campaign_contact_id": recipient_id}
    if body is not None:
        out["body"] = body
        return out
    names = info.get("param_names") or []
    values = list(params or [])
    out["template"] = {"name": info["template"], "language": info["language"],
                       "params": [{"name": names[i] if i < len(names) else None, "value": str(v)}
                                  for i, v in enumerate(values)]}
    return out


def _qr_sends(s: Session, account_id: str, now: datetime.datetime) -> tuple[int, int]:
    """Cuantos envios de campana y de seguimiento salieron por la cuenta QR en la ultima hora y en el ultimo
    dia (una consulta, para la reserva de WA_QR_CAMPAIGN_PER_*)."""
    hour_ago = now - datetime.timedelta(hours=1)
    day_ago = now - datetime.timedelta(days=1)
    purpose = WaMessage.detail["purpose"].as_string()
    where = (WaMessage.account_id == account_id, WaMessage.direction == "out",
             WaMessage.status.in_(("sent", "delivered", "read")),
             WaMessage.created_at >= day_ago, purpose.in_(("campana", "seguimiento")))
    hour, day = s.execute(select(
        func.coalesce(func.sum(case((WaMessage.created_at >= hour_ago, 1), else_=0)), 0),
        func.count()).where(*where)).one()
    return int(hour or 0), int(day or 0)


class CampaignSender:
    def __init__(self, sessions: sessionmaker[Session],
                 graph_factory: Callable[[str], GraphClient] | None = None,
                 hour: Callable[[], int] = local_hour, clock: Callable[[], float] = time.monotonic,
                 weekday: Callable[[], int] = local_weekday, qr_factory: QrFactory | None = None):
        self.sessions = sessions
        self._graph_factory = graph_factory or (lambda token: GraphClient(token, version=settings.wa_graph_version))
        self._graphs: dict[str, GraphClient] = {}
        self._qr_factory = qr_factory or (lambda session_id: qr.make_client(session_id))
        self._qrs: dict[str, QrClient] = {}
        self.hour = hour
        self.weekday = weekday
        self.clock = clock
        self._credit: dict[str, float] = {}
        self._last: dict[str, float] = {}
        self._wait_until: dict[str, float] = {}

    def recover(self) -> int:
        """Al arrancar: los que quedaron `in_progress` (reinicio en medio de un envio) pasan a
        `failed`. No se reenvian: Meta puede haberlos entregado."""
        with self.sessions() as s:
            rows = list(s.scalars(select(CampaignContact).join(Campaign, Campaign.id == CampaignContact.campaign_id)
                                  .where(Campaign.channel == "whatsapp", CampaignContact.status == "in_progress")))
            for r in rows:
                r.status = "failed"
                r.error = {"message": "Envío interrumpido por un reinicio: puede haber llegado"}
            sending = list(s.scalars(select(CampaignContact).where(CampaignContact.followup_status == "in_progress")))
            for r in sending:
                r.followup_status = "failed"
                r.followup_error = {"message": "Envío interrumpido por un reinicio: puede haber llegado"}
            s.commit()
        return len(rows) + len(sending)

    async def aclose(self) -> None:
        for graph in self._graphs.values():
            await graph.aclose()
        self._graphs.clear()
        for client in self._qrs.values():
            await client.aclose()
        self._qrs.clear()

    def _graph(self, token: str) -> GraphClient:
        if token not in self._graphs:
            self._graphs[token] = self._graph_factory(token)
        return self._graphs[token]

    def _qr(self, session_id: str) -> QrClient:
        if session_id not in self._qrs:
            self._qrs[session_id] = self._qr_factory(session_id)
        return self._qrs[session_id]

    def _channel(self, info: dict, token: str) -> Channel:
        return for_account(info["source"], info["pnid"], token, self._graph, self._qr)

    def _qr_reserve(self, s: Session, account_id: str, key: str) -> int:
        """Cuantos envios deja hacer esta tanda la reserva de campanas y seguimientos por QR: 0 y espera si
        la ultima hora o el ultimo dia ya la llenaron."""
        hour, day = _qr_sends(s, account_id, utcnow())
        remaining = min(settings.wa_qr_campaign_per_hour - hour, settings.wa_qr_campaign_per_day - day)
        if remaining <= 0:
            self._wait_until[key] = self.clock() + BACKOFF_SECONDS
            logger.warning("wa: envio por QR en espera: reserva alcanzada account=%s hour=%d day=%d",
                           account_id, hour, day)
            return 0
        return remaining

    @staticmethod
    def _block_reason(s: Session, account: WaAccount) -> str | None:
        """Motivo para no enviar por la cuenta (cliente o plan), con el texto de pausa."""
        # Aca y no arriba: service.py importa campaigns.
        from .service import block_reason

        reason = block_reason(s, account)
        return BLOCK_REASONS.get(reason, reason) if reason else None

    async def tick(self) -> int:
        """Una vuelta: manda lo que toca de cada campaña en curso. Devuelve cuantos envio."""
        with self.sessions() as s:
            if roll_schedule(s, ("whatsapp",)):     # programadas que arrancan, vencidas que terminan
                s.commit()
            running = [c.id for c in s.scalars(select(Campaign).where(Campaign.channel == "whatsapp",
                                                                      Campaign.status == "running"))]
            followups = self._followup_campaigns(s)
        for gone in set(self._last) - set(running) - {FOLLOWUP_KEY + c for c in followups}:
            self._forget(gone)
        sent = 0
        for campaign_id in running:
            try:
                sent += await self._run(campaign_id)
            except Exception:
                logger.exception("wa: fallo el envio de la campaña %s", campaign_id)
        for campaign_id in followups:
            try:
                sent += await self._run_followup(campaign_id)
            except Exception:
                logger.exception("wa: fallo el seguimiento de la campaña %s", campaign_id)
        return sent

    def _forget(self, campaign_id: str) -> None:
        for d in (self._credit, self._last, self._wait_until):
            d.pop(campaign_id, None)

    def _allowance(self, c: Campaign, key: str | None = None) -> int:
        """Cuantos le tocan ahora: credito que crece a rate_per_minute, con tope de un minuto.
        `key`: el seguimiento de una campaña de voz lleva su propio credito."""
        key = key or c.id
        now = self.clock()
        last = self._last.get(key)
        elapsed = settings.wa_campaign_tick_seconds if last is None else now - last
        self._last[key] = now
        credit = min(float(c.rate_per_minute), self._credit.get(key, 0.0) + c.rate_per_minute * elapsed / 60)
        self._credit[key] = credit
        return int(credit)

    async def _run(self, campaign_id: str) -> int:
        with self.sessions() as s:
            c = s.get(Campaign, campaign_id)
            if c is None or c.status != "running":
                return 0
            if (not c.window_start <= self.hour() < c.window_end
                    or (c.weekdays is not None and self.weekday() not in c.weekdays)):
                self._forget(c.id)      # fuera de horario o de los dias permitidos no acumula credito
                return 0
            if self._wait_until.get(c.id, 0) > self.clock():
                return 0
            account = s.get(WaAccount, c.account_id)
            problem = (None if account and account.active and account.status == "connected"
                       else "El número de WhatsApp está inactivo o desconectado")
            if problem is None:
                problem = self._block_reason(s, account)
            token = None
            if problem is None:
                try:
                    token = store.token_for(account)
                except TokenKeyMissing:
                    problem = "No se puede descifrar el token de la cuenta (WA_TOKEN_KEY)"
            if problem:
                campaigns.pause(s, c, problem)
                s.commit()
                logger.warning("wa: campaña %s pausada: %s", c.id, problem)
                return 0
            reserve = (self._qr_reserve(s, account.id, c.id)
                       if not capabilities(account.source).templates else None)
            if reserve == 0:
                return 0
            n = self._allowance(c)
            if reserve is not None:
                n = min(n, reserve)
            if n == 0:
                return 0
            batch = list(s.scalars(select(CampaignContact).where(
                CampaignContact.campaign_id == c.id, CampaignContact.status == "pending")
                .order_by(CampaignContact.created_at, CampaignContact.id).limit(n)))
            if not batch:
                if campaigns.pending_count(s, c.id) == 0 and not s.scalar(select(CampaignContact.id).where(
                        CampaignContact.campaign_id == c.id, CampaignContact.status == "in_progress").limit(1)):
                    c.status, c.finished_at = "done", utcnow()
                    callbacks.enqueue(s, c, "campaign.finished", now=c.finished_at)
                    s.commit()
                    logger.info("wa: campaña %s terminada", c.id)
                return 0
            info = {"campaign_id": c.id, "client_id": c.client_id, "account_id": account.id,
                    "pnid": account.phone_number_id, "own_token": store.has_own_token(account),
                    "source": account.source, "template": c.template_name, "language": c.template_language,
                    "category": c.template_category or "", "body": c.template_body or "",
                    "param_names": c.template_param_names or []}
            ids = [r.id for r in batch]
        sent = 0
        for recipient_id in ids:
            outcome = await self._send(info, token, recipient_id)
            self._credit[campaign_id] = self._credit.get(campaign_id, 1.0) - 1
            if outcome == "sent":
                sent += 1
            elif outcome == "stop":
                break
        return sent

    async def _send(self, info: dict, token: str, recipient_id: str) -> str:
        """sent, failed, skipped o stop (la campaña no sigue en esta vuelta)."""
        with self.sessions() as s:
            c = s.get(Campaign, info["campaign_id"])
            if c is None or c.status != "running":     # la pausaron o cancelaron en medio de la tanda
                return "stop"
            r = s.get(CampaignContact, recipient_id)
            if r is None or r.status != "pending":
                return "skipped"
            contact = s.get(Contact, r.contact_id)
            wa_id = contact.phone.removeprefix("+")
            if contact.archived_at is not None:     # lo archivaron despues de cargarlo
                r.status, r.error = "skipped", {"message": "El contacto fue archivado", "reason": "contact_archived"}
                callbacks.enqueue(s, c, "contact.finished", r)
                s.commit()
                return "skipped"
            if campaigns.is_opted_out(s, info["client_id"], wa_id):
                r.status, r.error = "skipped", {"message": "El contacto pidió la baja"}
                callbacks.enqueue(s, c, "contact.finished", r)
                s.commit()
                return "skipped"
            r.status = "in_progress"
            params = r.params
            s.commit()
        text_form = campaigns.is_text(info.get("category"))
        body = campaigns.render(info["body"], params) if text_form else None
        if not campaigns.form_ok(info["source"], info.get("category")):
            return self._refused(info, recipient_id, wa_id, params, body=body)
        caps = capabilities(info["source"])
        channel = self._channel(info, token)
        try:
            if caps.templates:
                wamid = await channel.send_template(wa_id, info["template"], info["language"], params)
            else:
                wamid = await channel.send_text(wa_id, body)
        except GraphError as e:
            if caps.templates:
                return self._failed(info, recipient_id, wa_id, e, params)
            return self._qr_failed(info, recipient_id, wa_id, e, params, body, channel)
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            r.status, r.result, r.wamid, r.sent_at, r.error = "done", "sent", wamid, utcnow(), None
            callbacks.enqueue(s, s.get(Campaign, info["campaign_id"]), "contact.finished", r)
            store.record_outbound(s, wamid=wamid, account_id=info["account_id"], conversation_id=None, wa_id=wa_id,
                                  type="template", status="sent", client_id=info["client_id"],
                                  detail=_detail("campana", info, recipient_id, params, body=body))
            s.commit()
        return "sent"

    def _refused(self, info: dict, recipient_id: str, wa_id: str, params: list | None = None,
                 *, followup: bool = False, body: str | None = None) -> str:
        """La forma de la campana (plantilla de Meta o texto) no corresponde a la cuenta: no se llama al canal;
        fila not_sent y el contacto queda fallido."""
        logger.warning("wa: campana no enviada: forma no soportada por la cuenta campaign=%s pnid=%s",
                       info["campaign_id"], info["pnid"])
        error = {"message": "La forma de la campaña no corresponde a la cuenta de WhatsApp",
                 "reason": "template_unsupported"}
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            c = s.get(Campaign, info["campaign_id"])
            if followup:
                self._close_followup(s, c, r, "failed", error)
            else:
                r.status, r.error = "failed", error
                callbacks.enqueue(s, c, "contact.finished", r)
            store.record_not_sent(s, client_id=info["client_id"], account_id=info["account_id"], wa_id=wa_id,
                                  type="template", conversation_id=None, reason="template_unsupported",
                                  detail=_detail("seguimiento" if followup else "campana", info, recipient_id, params,
                                                 body=body))
            s.commit()
        return "failed"

    def _qr_failed(self, info: dict, recipient_id: str, wa_id: str, e: GraphError, params: list | None,
                   body: str, channel: Channel) -> str:
        """Error del sidecar en un texto de campana: la cuenta espera o se pausa; un 400 o una respuesta
        ambigua (sin respuesta) falla ese contacto sin reintento."""
        reason = None if e.no_response else channel.account_reason(e)
        logger.warning("wa: texto de campana no enviado por QR campaign=%s pnid=%s status=%s reason=%s",
                       info["campaign_id"], info["pnid"], e.status, reason)
        if reason in ("send_limit", "channel_unavailable"):
            with self.sessions() as s:
                r = s.get(CampaignContact, recipient_id)
                if r is not None:
                    r.status = "pending"
                s.commit()
            self._wait_until[info["campaign_id"]] = self.clock() + BACKOFF_SECONDS
            return "stop"
        if reason == "not_connected":
            with self.sessions() as s:
                r = s.get(CampaignContact, recipient_id)
                if r is not None:
                    r.status = "pending"
                c = s.get(Campaign, info["campaign_id"])
                if c is not None and c.status == "running":
                    campaigns.pause(s, c, "El número de WhatsApp por QR no está vinculado")
                s.commit()
            return "stop"
        error = {"code": e.code, "subcode": e.subcode, "message": e.message}
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            if r is not None:
                r.status, r.error = "failed", error
                callbacks.enqueue(s, s.get(Campaign, info["campaign_id"]), "contact.finished", r)
            store.record_outbound(s, wamid=None, account_id=info["account_id"], conversation_id=None, wa_id=wa_id,
                                  type="template", status="failed", error=error, client_id=info["client_id"],
                                  detail=_detail("campana", info, recipient_id, params, body=body))
            s.commit()
        return "failed"

    def _failed(self, info: dict, recipient_id: str, wa_id: str, e: GraphError, params: list | None = None) -> str:
        error = {"code": e.code, "subcode": e.subcode, "message": e.message}
        logger.warning("wa: plantilla de campaña no enviada campaign=%s pnid=%s code=%s subcode=%s",
                       info["campaign_id"], info["pnid"], e.code, e.subcode)
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            if e.is_auth_error or e.code in PAUSE_CODES or e.code in RETRY_CODES:
                r.status = "pending"
                if e.code in RETRY_CODES:
                    self._wait_until[info["campaign_id"]] = self.clock() + BACKOFF_SECONDS
                else:
                    c = s.get(Campaign, info["campaign_id"])
                    if c is not None and c.status == "running":
                        reason = ("Meta rechazó el token de la cuenta: hay que volver a conectarla" if e.is_auth_error
                                  else PAUSE_REASONS.get(e.code, f"Meta: {e.message}"))
                        campaigns.pause(s, c, f"{reason} (código {e.code})")
                    if e.is_auth_error and info["own_token"]:
                        account = s.get(WaAccount, info["account_id"])
                        store.mark_status(s, account, "disconnected", f"token_invalid code={e.code}")
                s.commit()
                return "stop"
            r.status, r.error = "failed", error
            callbacks.enqueue(s, s.get(Campaign, info["campaign_id"]), "contact.finished", r)
            store.record_outbound(s, wamid=None, account_id=info["account_id"], conversation_id=None, wa_id=wa_id,
                                  type="template", status="failed", error=error, client_id=info["client_id"],
                                  detail=_detail("campana", info, recipient_id, params))
            s.commit()
        return "failed"

    # --- Seguimiento de las campañas de voz ---

    @staticmethod
    def _followup_campaigns(s: Session) -> list[str]:
        """Campañas de voz en curso o terminadas con seguimientos por mandar."""
        return list(s.scalars(
            select(Campaign.id).join(CampaignContact, CampaignContact.campaign_id == Campaign.id)
            .where(Campaign.channel == "voice", Campaign.status.in_(("running", "done")),
                   CampaignContact.followup_status == "pending").distinct()))

    async def _run_followup(self, campaign_id: str) -> int:
        key = FOLLOWUP_KEY + campaign_id
        with self.sessions() as s:
            c = s.get(Campaign, campaign_id)
            f = (c.followup if c is not None else None) or {}
            if c is None or not f or c.status not in ("running", "done"):
                return 0
            if (not c.window_start <= self.hour() < c.window_end
                    or (c.weekdays is not None and self.weekday() not in c.weekdays)):
                self._forget(key)      # fuera de horario o de los dias permitidos no acumula credito
                return 0
            if self._wait_until.get(key, 0) > self.clock():
                return 0
            account = s.get(WaAccount, f.get("account_id") or "")
            problem = (None if account and account.active and account.status == "connected"
                       else "El número de WhatsApp del seguimiento está inactivo o desconectado")
            if problem is None:
                problem = self._block_reason(s, account)
            if problem is None and not effective(s, c.client_id).campaign_followup:
                problem = "El plan del cliente ya no incluye el seguimiento por WhatsApp"      # los pendientes esperan
            token = None
            if problem is None:
                try:
                    token = store.token_for(account)
                except TokenKeyMissing:
                    problem = "No se puede descifrar el token de la cuenta (WA_TOKEN_KEY)"
            if problem:
                self._wait_until[key] = self.clock() + HOLD_SECONDS
                logger.warning("wa: seguimiento de la campaña %s en espera: %s", c.id, problem)
                return 0
            reserve = (self._qr_reserve(s, account.id, key)
                       if not capabilities(account.source).templates else None)
            if reserve == 0:
                return 0
            n = self._allowance(c, key)
            if reserve is not None:
                n = min(n, reserve)
            if n == 0:
                return 0
            ids = list(s.scalars(select(CampaignContact.id).where(
                CampaignContact.campaign_id == c.id, CampaignContact.followup_status == "pending")
                .order_by(func.coalesce(CampaignContact.last_attempt_at, CampaignContact.created_at),
                          CampaignContact.id).limit(n)))
            info = {"campaign_id": c.id, "key": key, "client_id": c.client_id, "account_id": account.id,
                    "pnid": account.phone_number_id, "own_token": store.has_own_token(account),
                    "source": account.source,
                    "template": f.get("template_name"), "language": f.get("template_language"),
                    "category": f.get("template_category") or "", "body": f.get("template_body") or "",
                    "template_params": int(f.get("template_params") or 0),
                    "param_names": list(f.get("params") or [])}
        sent = 0
        for recipient_id in ids:
            outcome = await self._send_followup(info, token, recipient_id)
            self._credit[key] = self._credit.get(key, 1.0) - 1
            if outcome == "sent":
                sent += 1
            elif outcome == "stop":
                break
        return sent

    @staticmethod
    def _close_followup(s: Session, c: Campaign, r: CampaignContact, status: str, error: dict | None = None) -> None:
        """El seguimiento del contacto termina (sent, failed o skipped) y se avisa al webhook."""
        r.followup_status, r.followup_error = status, error
        callbacks.enqueue(s, c, "contact.followup", r)

    async def _send_followup(self, info: dict, token: str, recipient_id: str) -> str:
        """sent, failed, skipped o stop (los seguimientos no siguen en esta vuelta)."""
        with self.sessions() as s:
            c = s.get(Campaign, info["campaign_id"])
            if c is None or c.status not in ("running", "done"):     # la pausaron o cancelaron en medio de la tanda
                return "stop"
            r = s.get(CampaignContact, recipient_id)
            if r is None or r.followup_status != "pending":
                return "skipped"
            contact = s.get(Contact, r.contact_id)
            wa_id = contact.phone.removeprefix("+")
            params = campaigns.followup_values(c, r)
            reason = None
            if contact.archived_at is not None:
                reason = "contact_archived", "El contacto fue archivado"
            elif not phones.has_whatsapp(contact.phone):
                reason = "no_whatsapp", "Es un teléfono fijo: no tiene WhatsApp"
            elif campaigns.is_opted_out(s, info["client_id"], wa_id):
                reason = "optout", "El contacto pidió la baja de WhatsApp"
            elif info["template_params"] and not all(params):
                reason = "missing_params", f"La plantilla tiene {info['template_params']} variables: faltan valores"
            if reason:
                self._close_followup(s, c, r, "skipped", {"reason": reason[0], "message": reason[1]})
                s.commit()
                return "skipped"
            r.followup_status = "in_progress"
            s.commit()
        text_form = campaigns.is_text(info.get("category"))
        body = campaigns.render(info["body"], params) if text_form else None
        if not campaigns.form_ok(info["source"], info.get("category")):
            return self._refused(info, recipient_id, wa_id, params, followup=True, body=body)
        caps = capabilities(info["source"])
        channel = self._channel(info, token)
        try:
            if caps.templates:
                wamid = await channel.send_template(wa_id, info["template"], info["language"], params)
            else:
                wamid = await channel.send_text(wa_id, body)
        except GraphError as e:
            if caps.templates:
                return self._followup_failed(info, recipient_id, wa_id, e, params)
            return self._qr_followup_failed(info, recipient_id, wa_id, e, params, body, channel)
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            r.followup_wamid, r.followup_sent_at = wamid, utcnow()
            self._close_followup(s, s.get(Campaign, info["campaign_id"]), r, "sent")
            store.record_outbound(s, wamid=wamid, account_id=info["account_id"], conversation_id=None, wa_id=wa_id,
                                  type="template", status="sent", client_id=info["client_id"],
                                  detail=_detail("seguimiento", info, recipient_id, params, body=body))
            s.commit()
        return "sent"

    def _qr_followup_failed(self, info: dict, recipient_id: str, wa_id: str, e: GraphError, params: list | None,
                            body: str, channel: Channel) -> str:
        """Error del sidecar en un seguimiento por QR: la cuenta espera HOLD_SECONDS; un 400 o una respuesta
        ambigua (sin respuesta) lo deja failed sin reintento."""
        reason = None if e.no_response else channel.account_reason(e)
        logger.warning("wa: seguimiento no enviado por QR campaign=%s pnid=%s status=%s reason=%s",
                       info["campaign_id"], info["pnid"], e.status, reason)
        if reason in ("send_limit", "channel_unavailable", "not_connected"):
            with self.sessions() as s:
                r = s.get(CampaignContact, recipient_id)
                if r is not None:
                    r.followup_status = "pending"
                s.commit()
            self._wait_until[info["key"]] = self.clock() + HOLD_SECONDS
            return "stop"
        error = {"code": e.code, "subcode": e.subcode, "message": e.message}
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            self._close_followup(s, s.get(Campaign, info["campaign_id"]), r, "failed", error)
            store.record_outbound(s, wamid=None, account_id=info["account_id"], conversation_id=None, wa_id=wa_id,
                                  type="template", status="failed", error=error, client_id=info["client_id"],
                                  detail=_detail("seguimiento", info, recipient_id, params, body=body))
            s.commit()
        return "failed"

    def _followup_failed(self, info: dict, recipient_id: str, wa_id: str, e: GraphError,
                         params: list | None = None) -> str:
        error = {"code": e.code, "subcode": e.subcode, "message": e.message}
        logger.warning("wa: plantilla de seguimiento no enviada campaign=%s pnid=%s code=%s subcode=%s",
                       info["campaign_id"], info["pnid"], e.code, e.subcode)
        with self.sessions() as s:
            r = s.get(CampaignContact, recipient_id)
            if e.is_auth_error or e.code in PAUSE_CODES or e.code in RETRY_CODES:
                r.followup_status = "pending"
                self._wait_until[info["key"]] = self.clock() + (BACKOFF_SECONDS if e.code in RETRY_CODES
                                                                else HOLD_SECONDS)
                if e.is_auth_error and info["own_token"]:
                    store.mark_status(s, s.get(WaAccount, info["account_id"]), "disconnected", f"token_invalid code={e.code}")
                s.commit()
                return "stop"
            self._close_followup(s, s.get(Campaign, info["campaign_id"]), r, "failed", error)
            store.record_outbound(s, wamid=None, account_id=info["account_id"], conversation_id=None, wa_id=wa_id,
                                  type="template", status="failed", error=error, client_id=info["client_id"],
                                  detail=_detail("seguimiento", info, recipient_id, params))
            s.commit()
        return "failed"


_sender: CampaignSender | None = None


def get_sender() -> CampaignSender:
    global _sender
    if _sender is None:
        from ..db import get_sessionmaker
        _sender = CampaignSender(get_sessionmaker())
    return _sender

