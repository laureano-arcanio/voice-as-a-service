"""Lo que muestra el dashboard: llamadas (conversacion + llamada), detalle,
indicadores y la serie diaria. Filtrable por cliente, agente y fechas.

Las conversaciones de WhatsApp (channel="whatsapp") no tienen CallRow: su origen es
"whatsapp", el telefono es el wa_id del hilo y no cuentan como llamadas. Las del chat web
(channel="webchat") quedan fuera de Conversaciones y Reportes hasta su pestaña propia."""
import datetime
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..agents.definitions import DefinitionSource
from ..agents.templates import load_reference
from ..config import settings
from ..conversation import variables
from ..conversation.models import WEB_CHAT_CHANNEL, ConversationState, Progress, Workflow
from ..conversation.recordings import full_recording_path
from ..conversation.workflow import PLATFORM_OUTCOMES
from ..models import (
    ACTIVE_CALL_STATUSES,
    Agent,
    CallMode,
    CallRow,
    CampaignContact,
    Client,
    Contact,
    ConversationRow,
    Event,
    PhoneNumber,
    User,
    WaAccount,
    WaMessage,
    WaThread,
)
from . import field_filters, media_serve, phones
from .field_filters import FieldCondition


def iso(dt: datetime.datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def phone_variants(e164: str) -> list[str]:
    """Como puede estar guardado un E.164 en call_logs.phone: las salientes lo guardan normalizado, pero la entrante
    guarda el caller como llega de Anura (con o sin +, y un celular argentino quizas sin el 9 o sin el 54)."""
    out = {e164, e164.removeprefix("+")}
    if e164.startswith(phones.ARGENTINA_MOBILE):
        national = e164.removeprefix(phones.ARGENTINA_MOBILE)
        out |= {phones.ARGENTINA + national, "54" + national, "549" + national, national, "0" + national}
    return sorted(out)


def _normalize(raw: str | None) -> str | None:
    try:
        return phones.normalize_phone(raw or "")
    except ValueError:
        return None


def _utc(day: datetime.date, tz: ZoneInfo) -> datetime.datetime:
    """Medianoche de `day` en `tz`, en UTC naive (como created_at)."""
    return datetime.datetime.combine(day, datetime.time(), tz).astimezone(datetime.UTC).replace(tzinfo=None)


@dataclass
class CallFilter:
    client_id: str | None = None
    agent_id: str | None = None
    date_from: datetime.date | None = None
    date_to: datetime.date | None = None     # inclusive
    status: list[str] = field(default_factory=list)
    mode: list[str] = field(default_factory=list)
    # True: solo las llamadas de la demo de la landing; False: sin ellas.
    landing: bool | None = None
    # Solo lo de una campaña: los intentos de voz (call_logs.campaign_contact_id) y las conversaciones
    # que abrio la respuesta de un contacto de WhatsApp (campaign_contacts.conversation_id).
    campaign_id: str | None = None
    # Llamadas directas (docs/features/EQUIPO_TELEFONIA.md): las de un usuario (llamo o atendio) y las entrantes
    # que atendio el agente o el equipo.
    user_id: str | None = None
    answered_by: str | None = None
    # Las de esos telefonos (E.164; todos a la vez): la llamada con ese numero o el hilo de WhatsApp con su wa_id.
    # El filtro `phone` y el `contact_id` de GET /calls (el telefono del contacto).
    phones: list[str] = field(default_factory=list)
    # Datos del analisis (docs/features/FILTRO_ANALISIS.md), en AND; requieren agent_id.
    fields: list[FieldCondition] = field(default_factory=list)
    # Zona de las fechas: date_from/date_to son dias locales.
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))

    def where(self) -> list:
        conds = []
        # El chat web tiene su propia pestaña (no aparece en Conversaciones ni en Reportes todavía).
        conds.append(ConversationRow.channel != WEB_CHAT_CHANNEL)
        if self.client_id:
            conds.append(ConversationRow.client_id == self.client_id)
        if self.agent_id:
            conds.append(ConversationRow.agent_id == self.agent_id)
        if self.date_from:
            conds.append(ConversationRow.created_at >= _utc(self.date_from, self.tz))
        if self.date_to:
            conds.append(ConversationRow.created_at < _utc(self.date_to + datetime.timedelta(days=1), self.tz))
        if self.campaign_id:
            members = select(CampaignContact.id).where(CampaignContact.campaign_id == self.campaign_id)
            replies = select(CampaignContact.conversation_id).where(
                CampaignContact.campaign_id == self.campaign_id, CampaignContact.conversation_id.is_not(None))
            followups = select(CampaignContact.followup_conversation_id).where(
                CampaignContact.campaign_id == self.campaign_id, CampaignContact.followup_conversation_id.is_not(None))
            conds.append(or_(CallRow.campaign_contact_id.in_(members), ConversationRow.id.in_(replies),
                             ConversationRow.id.in_(followups)))
        if self.status:
            conds.append(CallRow.status.in_(self.status))
        if self.mode:
            conds.append(or_(*(_mode_cond(m) for m in self.mode)))
        if self.landing is not None:
            conds.append(CallRow.from_landing.is_(self.landing))
        if self.user_id:
            conds.append(CallRow.user_id == self.user_id)
        if self.answered_by:
            conds.append(CallRow.answered_by == self.answered_by)
        for e164 in self.phones:
            threads = select(WaThread.conversation_id).where(WaThread.wa_id == phones.wa_id(e164))
            conds.append(or_(CallRow.phone.in_(phone_variants(e164)), ConversationRow.id.in_(threads)))
        conds += field_filters.conditions(self.fields)
        return conds


def _mode_cond(mode: str):
    if mode == "whatsapp":
        return ConversationRow.channel == "whatsapp"
    if mode == "api":
        # Conversacion por texto desde la API o la UI: sin llamada y no de WhatsApp.
        return CallRow.mode.is_(None) & (ConversationRow.channel == "voice")
    return CallRow.mode == mode


def _base_query():
    return (select(ConversationRow, CallRow, Agent.name, Client.name, WaThread, WaAccount.display_phone_number)
            .outerjoin(CallRow, CallRow.conversation_id == ConversationRow.id)
            .outerjoin(Agent, Agent.id == ConversationRow.agent_id)
            .outerjoin(Client, Client.id == ConversationRow.client_id)
            .outerjoin(WaThread, WaThread.conversation_id == ConversationRow.id)
            .outerjoin(WaAccount, WaAccount.id == WaThread.account_id))


def state_of(conv: ConversationRow) -> ConversationState:
    """El estado del motor de una conversacion guardada: lo que leen el detalle, el email y el webhook."""
    return ConversationState(
        conversation_id=conv.id, agent_id=conv.agent_id or conv.legacy_workflow_id or "",
        agent_version=conv.agent_version or 1, client_id=conv.client_id,
        channel="whatsapp" if conv.channel == "whatsapp" else "voice",
        status="completed" if conv.status == "completed" else "active",
        fields=conv.fields or {}, progress=Progress.model_validate(conv.progress or {}))


class Reports:
    def __init__(self, s: Session, definitions: DefinitionSource):
        self.s = s
        self.definitions = definitions

    def workflow(self, conv: ConversationRow) -> Workflow | None:
        """La version del agente con que corrio; si es anterior a los agentes, la de referencia."""
        try:
            if conv.agent_id:
                return self.definitions.get(conv.agent_id, conv.agent_version or 1, self.s)
            if conv.legacy_workflow_id:
                return load_reference(conv.legacy_workflow_id)
        except KeyError:
            pass
        return None

    def analysis_workflow(self, conv: ConversationRow) -> Workflow | None:
        """La version del agente que produjo el ultimo analisis (progress.analysis_version; un re-analisis con la
        ultima la cambia), si existe; si no, la de la conversacion."""
        version = Progress.model_validate(conv.progress or {}).analysis_version
        if version and conv.agent_id:
            try:
                return self.definitions.get(conv.agent_id, version, self.s)
            except KeyError:
                pass
        return self.workflow(conv)

    def outcome(self, conv: ConversationRow) -> str | None:
        """Etiqueta del resultado de una conversación completada: solo plataforma ("Fuera de tema", "Incompleta");
        un id viejo de agente (definiciones anteriores a quitar los resultados) se muestra tal cual. None si no
        completó o no tiene."""
        if conv.status != "completed":
            return None
        progress = Progress.model_validate(conv.progress or {})
        if progress.outcome is None:
            return None
        return PLATFORM_OUTCOMES.get(progress.outcome, progress.outcome)

    def summary(self, conv: ConversationRow, call: CallRow | None, agent_name: str | None,
                client_name: str | None, thread: WaThread | None = None, business_number: str | None = None) -> dict:
        workflow = self.workflow(conv)
        f = conv.fields
        # Todos los datos del analisis: cuantos se capturaron (los de la version que lo corrio).
        analysis = self.analysis_workflow(conv)
        names = list(analysis.analysis_fields) if analysis else list(f)
        lat = (call.latency or {}).get("stats", {}).get("total") if call else None
        if conv.channel == "whatsapp":
            mode, phone = "whatsapp", thread.wa_id if thread else None
        else:
            mode, phone = (call.mode, call.phone) if call else ("api", None)
        return {
            "id": conv.id, "client_id": conv.client_id, "client_name": client_name,
            "agent_id": conv.agent_id, "agent_name": agent_name or conv.legacy_workflow_id,
            "agent_version": conv.agent_version, "workflow_status": conv.status,
            "created_at": iso(conv.created_at),
            "contact_name": f.get("contact_name"),
            "company": f.get("company_name") or f.get("company_context"),
            "outcome": self.outcome(conv),
            "captured": sum(f.get(n) is not None for n in names), "total": len(names),
            "mode": mode, "phone": phone,
            "via": "whatsapp_qr" if call and call.wa_account_id else None,
            "status": call.status if call else None,
            "duration_seconds": call.duration_seconds if call else 0,
            "ended_reason": call.ended_reason if call else "",
            "latency_avg": lat["avg"] if lat else None,
            "user_id": call.user_id if call else None,
            "answered_by": call.answered_by if call else None,
            "opted_out_confirmed": bool(call.opted_out_confirmed) if call else False,
            # Si se puede volver a correr su analisis (POST /calls/{id}/analyze).
            "has_analysis": workflow is not None and workflow.analysis is not None and workflow.external is None,
            # La extraccion final de una llamada de voz en la cola de la app (NULL: no corresponde).
            "analysis_status": conv.analysis_status,
        }

    def page(self, flt: CallFilter, limit: int = 100, offset: int = 0) -> tuple[list[dict], int]:
        conds = flt.where()
        total = self.s.scalar(select(func.count()).select_from(ConversationRow)
                              .outerjoin(CallRow, CallRow.conversation_id == ConversationRow.id).where(*conds)) or 0
        rows = self.s.execute(_base_query().where(*conds).order_by(ConversationRow.created_at.desc())
                              .limit(limit).offset(offset)).all()
        items = [self.summary(*r) for r in rows]
        # Quien llamo o atendio (llamadas directas), con una sola consulta.
        user_ids = {i["user_id"] for i in items if i["user_id"]}
        users = self.s.scalars(select(User).where(User.id.in_(user_ids))) if user_ids else []
        names = {u.id: u.name or u.email for u in users}
        for i in items:
            i["user_name"] = names.get(i["user_id"])
        # El contacto de la agenda por el telefono, tambien con una sola consulta: el nombre, si el agente no lo
        # tomo (las directas y las entrantes del equipo no tienen campos).
        keys = {i["id"]: (i["client_id"], _normalize(i["phone"])) for i in items if i["client_id"] and i["phone"]}
        found = self._contacts(set(keys.values()))
        for i in items:
            contact = found.get(keys.get(i["id"]))
            i["contact_id"] = contact.id if contact else None
            if contact and not i["contact_name"]:
                i["contact_name"] = contact.name
        return items, total

    def _contacts(self, pairs: set[tuple[str, str | None]]) -> dict[tuple[str, str], Contact]:
        """Los contactos de la agenda (no archivados) por (cliente, E.164)."""
        pairs = {(c, p) for c, p in pairs if p}
        if not pairs:
            return {}
        rows = self.s.scalars(select(Contact).where(Contact.client_id.in_({c for c, _ in pairs}),
                                                    Contact.phone.in_({p for _, p in pairs}),
                                                    Contact.archived_at.is_(None)))
        return {(c.client_id, c.phone): c for c in rows if (c.client_id, c.phone) in pairs}

    def detail(self, conversation_id: str) -> dict | None:
        # El chat web no se ve por /calls, ni siquiera por id: su detalle es el de la pestaña Chat web (T8).
        row = self.s.execute(_base_query().where(ConversationRow.id == conversation_id,
                                                 ConversationRow.channel != WEB_CHAT_CHANNEL)).first()
        if row is None:
            return None
        conv, call, agent_name, client_name, thread, business_number = row
        workflow = self.workflow(conv)
        state = state_of(conv)
        progress = state.progress
        # Los datos y su orden, de la version que produjo el ultimo analisis.
        analysis = self.analysis_workflow(conv)
        if analysis:
            fields = [{"name": n, "label": spec.label or n, "description": spec.description.strip(),
                       "value": conv.fields.get(n)} for n, spec in analysis.analysis_fields.items()]
        else:
            fields = [{"name": n, "label": n, "description": n, "value": v} for n, v in conv.fields.items()]
        for f in fields:
            f["rejected"] = progress.rejected.get(f["name"])
        number = self.s.get(PhoneNumber, call.phone_number_id) if call and call.phone_number_id else None
        key = (conv.client_id, _normalize(call.phone if call else None))
        contact = self._contacts({key}).get(key) if conv.client_id else None
        rec_dir = settings.call_recordings_dir / conv.id
        recordings = sorted(int(p.stem) for p in rec_dir.glob("*.wav")) if rec_dir.is_dir() else []
        return {
            "id": conv.id, "client_id": conv.client_id, "client_name": client_name,
            "agent_id": conv.agent_id, "agent_name": agent_name or conv.legacy_workflow_id,
            "agent_version": conv.agent_version, "created_at": iso(conv.created_at),
            "workflow_status": conv.status, "fields": fields,
            "outcome": self.outcome(conv),
            "messages": conv.messages,
            "media": media_serve.panel_media(self.s, conv.id),
            "summary": progress.summary,
            "variables": variables.detail(state, workflow),
            "system_prompt": progress.system_prompt,
            "model_tools": progress.model_tools,
            "recordings": recordings,
            # Grabacion completa (Asterisk, app/services/line_recordings.py): GET /calls/{id}/recording.
            "full_recording": full_recording_path(conv.id).is_file(),
            # Si se puede volver a correr su analisis (POST /calls/{id}/analyze).
            "has_analysis": workflow is not None and workflow.analysis is not None and workflow.external is None,
            # La extraccion final de una llamada de voz en la cola de la app (NULL: no corresponde).
            "analysis_status": conv.analysis_status,
            "call": None if call is None else {
                "mode": call.mode, "phone": call.phone, "status": call.status,
                "via": "whatsapp_qr" if call.wa_account_id else None,
                "client_number": number.e164 if number else None,
                "ended_reason": call.ended_reason, "error": call.error,
                "duration_seconds": call.duration_seconds, "latency": call.latency,
                "created_at": iso(call.created_at), "started_at": iso(call.started_at),
                "ended_at": iso(call.ended_at),
                # Llamadas directas: quien llamo o atendio, quien atendio la entrante y la baja confirmada.
                "user_id": call.user_id, "user_name": self._user_name(call.user_id),
                "answered_by": call.answered_by, "opted_out_confirmed": bool(call.opted_out_confirmed),
                # El contacto de la agenda con ese telefono, si hay.
                "contact_id": contact.id if contact else None, "contact_name": contact.name if contact else None,
                "team": self._team(call),
            },
            "whatsapp": self._whatsapp(conv, thread, business_number),
        }

    def _team(self, call: CallRow) -> dict | None:
        """Entrante al equipo (llamadas directas): si atendio alguien (por el panel, user_id, o por el celular, el
        evento handoff.connected) y, si nadie, el respaldo usado (evento team.fallback; con `agent` la llamada
        queda answered_by=agent). None si no es una entrante al equipo."""
        if call.mode != CallMode.entrante:
            return None
        rows = self.s.execute(select(Event.type, Event.data).where(
            Event.conversation_id == call.conversation_id, Event.type.in_(("team.fallback", "handoff.connected")))
            .order_by(Event.at)).all()
        fallback = next(((data or {}).get("fallback") for type, data in reversed(rows) if type == "team.fallback"),
                        None)
        if call.answered_by != "team" and fallback is None:
            return None
        person = next(((data or {}).get("person") for type, data in rows if type == "handoff.connected"), None)
        answered = bool(call.user_id or person)
        if not answered and fallback is None and call.status in ACTIVE_CALL_STATUSES:
            return {"answered": None, "person": None, "fallback": None}     # sonando: todavia no se sabe
        return {"answered": answered, "person": person, "fallback": None if answered else fallback}

    def _user_name(self, user_id: str | None) -> str | None:
        user = self.s.get(User, user_id) if user_id else None
        return (user.name or user.email) if user else None

    def _whatsapp(self, conv: ConversationRow, thread: WaThread | None, business_number: str | None) -> dict | None:
        if conv.channel != "whatsapp" or thread is None:
            return None
        failed = list(self.s.scalars(select(WaMessage).where(
            WaMessage.conversation_id == conv.id, WaMessage.status == "failed").order_by(WaMessage.updated_at)))
        return {
            "wa_id": thread.wa_id, "contact_name": thread.contact_name, "business_number": business_number,
            "account_id": thread.account_id, "last_user_at": iso(thread.last_user_at),
            "closed_at": iso(thread.closed_at),
            "failed_messages": len(failed), "last_error": failed[-1].error if failed else None,
        }
