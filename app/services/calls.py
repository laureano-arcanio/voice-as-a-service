"""Inicio de llamadas (salientes, de prueba, de loadtest y entrantes) con los limites del tier,
y borrado de conversaciones (admin)."""
import asyncio
import datetime
import logging
import random
import re
import shutil
import uuid
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..conversation import variables
from ..conversation.engine import ConversationEngine
from ..conversation.models import ConversationState
from ..db import utcnow
from ..models import (
    ACTIVE_CALL_STATUSES,
    Agent,
    AgentTestCase,
    CallMode,
    CallRing,
    CallRow,
    CallStatus,
    CampaignContact,
    Client,
    Contact,
    ConversationRow,
    PhoneNumber,
    PhoneNumberMember,
    TeamMember,
    WaAccount,
    WaMessage,
    WaThread,
    WebChat,
)
from . import (
    blocked_numbers,
    events,
    legal_gate,
    limits,
    line_spool,
    livekit,
    quota,
    voices,
    wa_routing,
    web_chat_usage,
)
from .campaigns import contact_vars
from .contacts import is_opted_out
from .errors import Conflict, Forbidden, Invalid, NotFound, QuotaExceeded, Upstream
from .handoff import destination, rotate
from .security import Principal

logger = logging.getLogger(__name__)

# ended_reason de una llamada cortada desde la UI o la API (hang_up).
HANGUP_REASON = "hangup_by_user"
E164_RE = re.compile(r"\+\d{8,15}")
# Generador del sorteo del reparto (SystemRandom: no sembrable) ; los tests inyectan uno fijo.
_RNG = random.SystemRandom()


def split_draw(percent: int, rng) -> bool:
    """Sorteo del reparto agente/equipo: uniforme por llamada, sin mirar al que llama (ni hora ni día).
    True = la entrante va al agente del número."""
    return rng.random() * 100 < percent


def normalize_e164(raw: str) -> str:
    phone = re.sub(r"[\s()\-.]", "", raw)
    if not E164_RE.fullmatch(phone):
        raise Invalid("Número inválido: usar formato internacional, ej. +5491155551234", "invalid_phone")
    return phone


def panel_test(principal: Principal, caller_phone: str | None, workflows: bool) -> str | None:
    """Numero simulado y herramientas automaticas de una prueba (docs/features/HERRAMIENTAS.md): solo con la
    sesion del panel, ni API key ni OAuth (el MCP). Devuelve el numero normalizado; vacio = sin numero."""
    phone = caller_phone.strip() if caller_phone else None
    if (phone or workflows) and (principal.kind != "user" or principal.oauth):
        raise Forbidden("Solo para pruebas desde el panel", "panel_test_only")
    return normalize_e164(phone) if phone else None


@dataclass
class CallRequest:
    agent_id: str
    phone: str | None = None
    # Numero del cliente para el caller ID; sin el, el primero del cliente.
    from_number_id: str | None = None
    # Voz del TTS para esta llamada; sin voz, la del agente (agent.voice).
    voice: str | None = None
    # Llamada del loadtest (scripts/loadtest, scripts/capacity): como la de prueba, pero
    # el agente no corta al completar el workflow, asi dura los turnos que pide el caller.
    loadtest: bool = False
    # Llamada de prueba al celular verificado del usuario (services/onboarding.py): modo celular, sin minutos.
    trial: bool = False
    max_duration_seconds: int | None = None
    join_timeout_seconds: int | None = None
    # Tope de llamadas activas entre estos agentes, ademas del tier (la demo de la landing:
    # sus agentes comparten cliente con el resto de Atentina, que no tiene limites).
    group_agent_ids: tuple[str, ...] = ()
    group_max_concurrent: int | None = None
    # La demo de la landing: queda marcada en la llamada para separarla de las pruebas del panel.
    from_landing: bool = False
    # Derivacion a personas (app/voice/handoff.py) si el agente tiene areas. La demo la apaga salvo con
    # DEMO_HANDOFF; el loadtest y las campañas no derivan nunca.
    handoff: bool = True
    # Intento de una campaña de voz (app/campaigns/dialer.py): el contacto de la campaña, con los datos
    # (`vars`), que son variables de la conversacion (app/conversation/variables.py).
    campaign_contact_id: str | None = None
    vars: dict | None = None
    # Llamada por el link publico de un agente (app/services/call_links.py): modo web, consume minutos
    # entrantes. Tope de llamadas activas del link, ademas del tier y del global (CALL_LINK_MAX_CONCURRENT).
    call_link_id: str | None = None
    link_max_concurrent: int | None = None
    # Llamada suelta desde la pantalla Llamadas: un contacto de la agenda (su telefono y sus datos, como en una
    # campaña, fuente contact) y las variables del pedido (fuente request; app/conversation/variables.py).
    contact_id: str | None = None
    variables: dict | None = None
    # Prueba desde el panel (panel_test): el numero de quien llama, simulado. Va a la llamada y a las
    # herramientas ({{call.phone}}), nunca a la metadata del worker: no se marca.
    caller_phone: str | None = None
    # Prueba desde el panel que corre el pre-call y el post-call del agente (progress.test_workflows).
    workflows: bool = False


@dataclass
class CallStarted:
    conversation_id: str
    room: str
    mode: str
    join_url: str | None = None


def _caller_id(s: Session, client_id: str, from_number_id: str | None) -> PhoneNumber | None:
    if from_number_id:
        number = s.get(PhoneNumber, from_number_id)
        if number is None or number.client_id != client_id:
            raise NotFound("Número de origen inexistente")
        return number
    return s.scalar(select(PhoneNumber).where(PhoneNumber.client_id == client_id)
                    .order_by(PhoneNumber.created_at).limit(1))


def prepare_call(s: Session, engine: ConversationEngine, principal: Principal,
                 req: CallRequest) -> tuple[CallStarted, dict]:
    """Valida, admite con los limites del tier y guarda conversacion + llamada en una
    sola transaccion. Devuelve la llamada y la metadata para el worker de voz."""
    agent = s.get(Agent, req.agent_id)
    if agent is None or not principal.can_access(agent.client_id):
        raise NotFound("Agente inexistente")
    if agent.archived_at is not None:
        raise Conflict("El agente está archivado")
    simulated = panel_test(principal, req.caller_phone, req.workflows)
    if (simulated or req.workflows) and (req.phone or req.contact_id or req.trial or req.loadtest or req.call_link_id
                                         or req.campaign_contact_id):
        raise Invalid("caller_phone y workflows son solo para llamadas de prueba (sin teléfono)")
    request_vars, errors = variables.check_request(req.variables)
    if errors:
        raise Invalid(f"{errors[0]['path']}: {errors[0]['message']}", "invalid_variables", details=errors)
    vars = req.vars
    if req.contact_id:
        contact = s.get(Contact, req.contact_id)
        if contact is None or contact.client_id != agent.client_id:
            raise NotFound("Contacto inexistente para el cliente del agente")
        if contact.archived_at is not None:
            raise Conflict("El contacto está archivado")
        if req.campaign_contact_id or req.loadtest or req.call_link_id:
            raise Invalid("contact_id es solo para llamadas sueltas")
        vars = contact_vars(contact)
        req.phone = req.phone or contact.phone
    phone = normalize_e164(req.phone) if req.phone else None
    if phone and not req.campaign_contact_id and is_opted_out(s, agent.client_id, phone, "voice"):
        raise Conflict("El número pidió no recibir llamadas de este cliente (Contactos, Bajas)", "opted_out")
    if phone and req.loadtest:
        raise Invalid("El loadtest no marca teléfonos")
    if req.campaign_contact_id and not phone:
        raise Invalid("Un intento de campaña necesita teléfono")
    if req.loadtest and not principal.is_admin:
        # El loadtest no corta al completar el workflow: solo admins y el cliente del loadtest.
        client = s.get(Client, agent.client_id)
        if client is None or client.slug != settings.loadtest_client:
            raise Forbidden("Llamadas de loadtest solo para el cliente interno", "loadtest_forbidden")
    voice = req.voice.strip().lower() if req.voice else None
    if voice and voice not in voices.catalog():
        raise Invalid(f"Voz inexistente: {voice}", "invalid_voice")
    if req.call_link_id and (phone or req.loadtest):
        raise Invalid("Una llamada por link no marca teléfonos ni es de loadtest")
    if req.trial and (not phone or req.loadtest or req.call_link_id or req.campaign_contact_id):
        raise Invalid("La llamada de prueba al celular es solo a un teléfono")
    mode = (CallMode.celular if req.trial else CallMode.saliente if phone else CallMode.loadtest if req.loadtest
            else CallMode.web if req.call_link_id else CallMode.prueba)
    caller_id = _caller_id(s, agent.client_id, req.from_number_id) if phone else None
    # {{call.*}}: una saliente va de nuestro numero al de la persona; el resto la atiende el agente (la prueba,
    # con el numero simulado de quien llama).
    call = ({"from": caller_id.e164 if caller_id else None, "to": phone, "phone": phone, "direction": "outbound"}
            if phone else {"from": simulated, "phone": simulated, "direction": "inbound"})
    try:
        state, _ = engine.new_conversation(agent.id, client_id=agent.client_id, session=s,
                                           variables={"contact": vars, "request": request_vars},
                                           call={**call, "mode": str(mode)})
    except KeyError:
        raise NotFound("Agente inexistente") from None
    state.progress.test_workflows = req.workflows

    # Con el lock del cliente tomado (quota.admit) no se pide otra conexion: todo va
    # en `s`. Asi, con muchas llamadas a la vez, no se agota el pool.
    remaining = quota.admit(s, agent.client_id, mode)
    if req.group_max_concurrent is not None and quota.active_calls(
            s, agent.client_id, agent_ids=req.group_agent_ids) >= req.group_max_concurrent:
        raise QuotaExceeded("Los agentes de la demo están ocupados. Probá en unos minutos.", "concurrency_limit")
    if req.call_link_id:
        if req.link_max_concurrent is not None and quota.active_link_calls(
                s, req.call_link_id) >= req.link_max_concurrent:
            raise QuotaExceeded("El link llegó a su tope de llamadas simultáneas", "link_concurrency_limit")
        if quota.active_link_calls(s) >= settings.call_link_max_concurrent:
            raise QuotaExceeded("Hay demasiadas llamadas por link en curso", "link_global_limit")
    engine.store.add(s, state)
    s.flush()   # la conversacion antes que la llamada (foreign key)
    s.add(CallRow(conversation_id=state.conversation_id, client_id=agent.client_id, mode=mode,
                  phone=phone or simulated, phone_number_id=caller_id.id if caller_id else None, campaign_contact_id=req.campaign_contact_id,
                  call_link_id=req.call_link_id, from_landing=req.from_landing))
    if req.campaign_contact_id:     # el ultimo intento del contacto, en la misma transaccion que su llamada
        s.execute(update(CampaignContact).where(CampaignContact.id == req.campaign_contact_id)
                  .values(conversation_id=state.conversation_id))
    s.commit()

    room = f"call-{state.conversation_id}"
    max_duration = min(v for v in (settings.call_max_duration_seconds, remaining, req.max_duration_seconds)
                       if v is not None)
    metadata = {"conversation_id": state.conversation_id, "phone": phone, "voice": voice, "loadtest": req.loadtest,
                "max_duration_seconds": max_duration, "from_number": caller_id.e164 if caller_id else None,
                "join_timeout_seconds": req.join_timeout_seconds, "campaign_contact_id": req.campaign_contact_id,
                "call_link_id": req.call_link_id, "trial": req.trial,
                # Derivacion a personas (app/voice/handoff.py): no en el loadtest ni las campañas, y en la demo de
                # la landing solo con DEMO_HANDOFF (docs/features/EQUIPO_TELEFONIA.md).
                "handoff": req.handoff and not (req.loadtest or req.campaign_contact_id),
                # Grabacion completa en Asterisk (header X-Atentina-Rec): si el numero de origen la tiene.
                "record_full_call": bool(caller_id and line_spool.wanted(caller_id))}
    # Progreso de la derivacion en pantalla (tema handoff_status): con nombres en la prueba del panel, sin nombres
    # en el link publico. Nunca en la demo de la landing (tambien es prueba, por eso lo decide esto y no el modo).
    progress = ("names" if mode == CallMode.prueba and not req.from_landing and not req.campaign_contact_id
                else "anonymous" if mode == CallMode.web else None)
    if progress:
        metadata["handoff_progress"] = progress
    return CallStarted(conversation_id=state.conversation_id, room=room, mode=mode), metadata


def _mark_failed(s: Session, conversation_id: str, error: str, reason: str) -> None:
    update_call(s, conversation_id, status=CallStatus.fallida, error=error[:2000], ended_reason=reason,
                ended_at=utcnow())


async def start_call(s: Session, engine: ConversationEngine, principal: Principal, req: CallRequest) -> CallStarted:
    """prepare_call (en un thread: es I/O de base bloqueante) y despacho al worker."""
    started, metadata = await asyncio.to_thread(prepare_call, s, engine, principal, req)
    try:
        await livekit.dispatch_call(started.room, metadata)
    except Exception as e:
        logger.exception("despacho de la llamada %s", started.conversation_id)
        await asyncio.to_thread(_mark_failed, s, started.conversation_id, str(e), "dispatch_failed")
        raise Upstream("No se pudo iniciar la llamada") from e
    if started.mode not in (CallMode.saliente, CallMode.celular):
        started.join_url = livekit.build_test_join_url(started.room)
    return started


# ---------- entrantes (worker de voz) ----------

@dataclass
class TeamPerson:
    """Una persona del numero: suena en su telefono (`phone` celular o `ip_phone_user`, docs/features/TELEFONOS_IP.md)
    y/o en el panel (`user_id`)."""
    member_id: str
    name: str
    phone: str | None
    user_id: str | None
    ip_phone_user: str | None = None


@dataclass
class TeamRoute:
    """Entrante al equipo (answer_mode=team, docs/features/EQUIPO_TELEFONIA.md): a quien hacer sonar, en orden,
    donde primero (phone/panel), timbre, horario y que hacer si nadie atiende o esta fuera de horario
    (fallback: agent, member, voicemail o hangup; agent_id es el agente del numero y fallback_member la persona, si
    esta activa y con telefono o telefono IP, para el respaldo)."""
    members: list[TeamPerson]
    ring_first: str
    ring_seconds: int
    schedule: dict | None
    fallback: str
    fallback_message: str
    agent_id: str | None
    number_e164: str = ""
    number_label: str = ""
    # El numero, para anotar quien atendio en el celular (round robin, phone_numbers.last_member_id).
    number_id: str = ""
    # Conectar al atender: en los telefonos, sin whisper ni "marca 1" (team_connect_on_answer).
    connect_on_answer: bool = False
    # Musica mientras suena (team_hold_music); en falso, silencio.
    hold_music: bool = True
    fallback_member: TeamPerson | None = None
    # Reintentos antes del respaldo (team_retry_*): hasta retry_seconds (0, sin reintentos), uno cada
    # retry_interval_seconds de musica; retry_message vacio usa el aviso por defecto (app/voice/direct.py).
    retry_seconds: int = 0
    retry_interval_seconds: int = 30
    retry_message: str = ""
    # Avisos apenas una persona da ocupado o no atiende, antes de seguir con la siguiente (vacio: app/voice/direct.py).
    busy_message: str = ""
    no_answer_message: str = ""


@dataclass
class InboundCall:
    conversation_id: str
    client_id: str
    opening: str
    # Con answer_mode=team: la conversacion va sin agente y el worker toma la rama directa (app/voice/direct.py).
    team: TeamRoute | None = field(default=None)


def number_people(s: Session, number_id: str, *, usable: bool = False) -> list[TeamMember]:
    """Las personas del numero, en orden. usable: solo las activas con telefono (celular o telefono IP) o usuario
    del panel."""
    rows = s.scalars(select(TeamMember).join(PhoneNumberMember, PhoneNumberMember.member_id == TeamMember.id)
                     .where(PhoneNumberMember.phone_number_id == number_id)
                     .order_by(PhoneNumberMember.position)).all()
    if usable:
        rows = [m for m in rows if m.active and (m.phone or m.user_id or m.ip_phone_user)]
    return list(rows)


def team_route(s: Session, number: PhoneNumber) -> TeamRoute:
    people = number_people(s, number.id, usable=True)
    if number.strategy == "round_robin":
        # Ordena solo los telefonos (el panel suena a todos a la vez): la ultima anotada siempre tiene telefono.
        people = rotate(people, number.last_member_id)
    backup = s.get(TeamMember, number.team_fallback_member_id) \
        if number.team_fallback == "member" and number.team_fallback_member_id else None
    if backup is not None and not (backup.active and destination(backup) and backup.client_id == number.client_id):
        backup = None   # inactiva o sin telefono ni telefono IP: el worker toma el mensaje
    return TeamRoute(
        members=[TeamPerson(member_id=m.id, name=m.name, phone=m.phone, user_id=m.user_id,
                            ip_phone_user=m.ip_phone_user) for m in people],
        ring_first=number.ring_first, ring_seconds=number.ring_seconds, schedule=number.schedule,
        fallback=number.team_fallback, fallback_message=number.team_fallback_message, agent_id=number.agent_id,
        number_e164=number.e164, number_label=number.label, number_id=number.id,
        connect_on_answer=number.team_connect_on_answer, hold_music=number.team_hold_music,
        retry_seconds=number.team_retry_seconds, retry_interval_seconds=number.team_retry_interval_seconds,
        retry_message=number.team_retry_message,
        busy_message=number.team_busy_message, no_answer_message=number.team_no_answer_message,
        fallback_member=TeamPerson(member_id=backup.id, name=backup.name, phone=backup.phone, user_id=backup.user_id,
                                   ip_phone_user=backup.ip_phone_user)
        if backup else None)


def dialed_e164(raw: str | None) -> str | None:
    """Numero marcado tal como llega de LiveKit (sip.trunkPhoneNumber) -> E.164."""
    digits = re.sub(r"\D", "", raw or "")
    return f"+{digits}" if digits else None


def _own_number(s: Session, client_id: str, caller: str | None) -> bool:
    """El que llama es un numero del cliente. Por los ultimos 10 digitos: un fijo llega como +54 y se guarda +549."""
    digits = re.sub(r"\D", "", caller or "")[-10:]
    if len(digits) < 10:
        return False
    return any(re.sub(r"\D", "", e164)[-10:] == digits for e164 in s.scalars(
        select(PhoneNumber.e164).where(PhoneNumber.client_id == client_id)))


def _answerable_agent(s: Session, agent_id: str | None) -> bool:
    """El agente existe y no esta archivado (el que puede abrir una conversacion)."""
    if agent_id is None:
        return False
    agent = s.get(Agent, agent_id)
    return agent is not None and agent.archived_at is None


def _active_split_agent_calls(s: Session, number: PhoneNumber) -> int:
    """Entrantes activas del brazo agente de este numero, para el tope del reparto. En Postgres, cuenta e
    insercion de la llamada van bajo advisory lock por numero (hasta el commit): dos entrantes a la vez no
    pasan las dos el tope. En SQLite (tests) no hay advisory locks y se cuenta sin lock."""
    if s.get_bind().dialect.name == "postgresql":
        s.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"split_cap:{number.id}"))))
    return s.scalar(select(func.count()).select_from(CallRow).where(
        CallRow.client_id == number.client_id, CallRow.phone_number_id == number.id,
        CallRow.split_arm == "agent", CallRow.status.in_(ACTIVE_CALL_STATUSES))) or 0


def start_inbound(s: Session, engine: ConversationEngine, dialed: str | None, caller: str | None,
                  wa_id: str | None = None, line_id: str | None = None) -> InboundCall:
    """Rutea la entrante por el numero marcado y la admite con los limites del cliente. Con
    answer_mode=team va al equipo (conversacion sin agente, `team` con el ruteo); con agent, o un numero
    del equipo sin personas, sin la funcion en el plan o con las condiciones vigentes sin aceptar, al agente
    del numero. Con answer_mode=team y agent_percent > 0, cada entrante sin regla de WhatsApp se sortea
    entre el agente y el equipo (docs/features/EQUIPO_TELEFONIA.md); el brazo queda en call_logs
    (split_arm/split_reason/split_percent/split_experiment), tambien en las rechazadas. En una llamada de
    WhatsApp (wa_id del llamante), manda la regla de ruteo por contacto de la cuenta, si hay (tambien sobre
    el equipo, y nunca se sortea). line_id: el canal de Asterisk,
    para vincular la grabacion completa (app/services/line_recordings.py). Si el tier no la deja,
    queda registrada como rechazada y se levanta QuotaExceeded (el worker avisa y corta). Si el que
    llama esta bloqueado por el cliente, igual pero con Forbidden (el worker corta sin atender)."""
    number = s.scalar(select(PhoneNumber).where(PhoneNumber.e164 == dialed_e164(dialed)))
    if number is None or number.client_id is None:
        raise NotFound(f"El número {dialed!r} no tiene cliente o agente asignado", "number_without_agent")
    agent_id, by_rule, route = number.agent_id, False, None
    if wa_id:
        # WhatsApp: la regla por contacto de la cuenta pisa al agente por defecto del numero.
        account = wa_routing.account_for_number(s, number.e164)
        if account is not None:
            agent_id = wa_routing.resolve_agent_id(s, account, wa_id) or number.agent_id
            route = wa_routing.route_of(s, account.id, wa_id)
            by_rule = route is not None and agent_id == route.agent_id
    team = team_route(s, number) if number.answer_mode == "team" and not by_rule else None
    split_arm = split_reason = split_percent = split_experiment = None
    if team is not None and not (team.members and
                                  limits.effective_limits(s, s.get(Client, number.client_id)).direct_calls and
                                  legal_gate.client_accepted_direct_calls(s, number.client_id)):
        # Sin personas, el plan ya no tiene llamadas directas o el cliente no acepto las condiciones que las
        # cubren (graban siempre): al agente del numero, si tiene, como si no tuviera la funcion.
        team = None
        if number.agent_percent > 0 and route is None:
            # Con reparto: el brazo agente por el equipo no usable (la llamada no se sortea).
            split_arm, split_reason = "agent", "team_unavailable"
            split_percent, split_experiment = number.agent_percent, number.split_experiment
    # El chequeo de bucle corre antes del sorteo del reparto: la vuelta de la central del cliente no puede
    # caer en el brazo agente (la llamada se corta igual, team_loop, como sin reparto).
    own = _own_number(s, number.client_id, caller) if team is not None and not wa_id else False
    if team is not None and number.agent_percent > 0 and route is None and not own:
        # Reparto agente/equipo (docs/features/EQUIPO_TELEFONIA.md): sorteo independiente por llamada. Con regla
        # de WhatsApp (route) no se sortea: el camino de hoy.
        split_percent, split_experiment = number.agent_percent, number.split_experiment
        if split_draw(number.agent_percent, _RNG):
            if not _answerable_agent(s, agent_id):
                split_arm, split_reason = "team", "agent_unavailable"
            elif number.split_max_agent_calls is not None and \
                    _active_split_agent_calls(s, number) >= number.split_max_agent_calls:
                split_arm, split_reason = "team", "cap"
            else:
                split_arm, split_reason, team = "agent", "random", None
        else:
            split_arm, split_reason = "team", "random"
    if team is None and agent_id is None:
        raise NotFound(f"El número {dialed!r} no tiene cliente o agente asignado", "number_without_agent")
    if team is not None:
        state, opening = ConversationState(conversation_id=str(uuid.uuid4()), agent_id="",
                                           client_id=number.client_id, channel="voice", fields={}), ""
    else:
        try:
            state, opening = engine.new_conversation(
                agent_id, client_id=number.client_id, session=s,
                call={"from": caller, "to": number.e164, "phone": caller, "direction": "inbound",
                      "mode": str(CallMode.entrante)})
        except KeyError:
            raise NotFound(f"El agente del número {dialed!r} está archivado", "number_without_agent") from None
    call = CallRow(conversation_id=state.conversation_id, client_id=number.client_id, mode=CallMode.entrante,
                    phone=caller, phone_number_id=number.id, answered_by="team" if team else "agent",
                    line_id=(line_id or None) and line_id[:64], split_arm=split_arm, split_reason=split_reason,
                    split_percent=split_percent, split_experiment=split_experiment)
    try:
        if blocked_numbers.is_blocked(s, number.client_id, caller, wa_id):
            raise Forbidden("El número que llama está bloqueado", "blocked_number")
        if own:
            # Bucle: un telefono del equipo (una central) desviado a un numero del cliente. Cada vuelta abriria una
            # entrante que vuelve a marcar hasta agotar los canales de toda la plataforma.
            raise Forbidden("La llamada vuelve del mismo número: se corta", "team_loop")
        if number.suspended_at is not None:
            # El plan del cliente bajo y este numero no entra (app/billing/service.py): no atiende.
            raise QuotaExceeded("El número está suspendido: el plan del cliente no lo incluye", "number_suspended")
        if wa_id:
            limits.check_whatsapp(s, number.client_id)
        quota.admit(s, number.client_id, CallMode.entrante)
    except (QuotaExceeded, Forbidden) as e:
        s.rollback()
        state.messages = []     # la apertura no llego a sonar
        call.status, call.ended_reason, call.ended_at = CallStatus.rechazada, e.code, utcnow()
        engine.store.add(s, state)
        s.flush()
        s.add(call)
        s.commit()
        raise
    engine.store.add(s, state)
    s.flush()
    s.add(call)
    s.commit()
    return InboundCall(conversation_id=state.conversation_id, client_id=number.client_id, opening=opening, team=team)


# ---------- llamadas de WhatsApp por QR (docs/features/WHATSAPP_QR.md, "Llamadas") ----------

# Motivos con los que el sidecar avisa que la llamada termino sin llegar a conectar (evento call_end).
WA_QR_END_REASONS = frozenset({"missed", "ended_elsewhere", "accept_failed", "not_active", "bridge_failed", "shutdown"})
# Clave del advisory lock del tope global de llamadas QR (el lock del cliente no ordena clientes distintos).
_WA_QR_LOCK = "wa_qr_calls"


@dataclass
class WaQrOffer:
    """Respuesta a la oferta del sidecar: `ignore` (suena en el celular) o `accept` con lo que necesita el puente."""
    action: str
    reason: str | None = None
    conversation_id: str | None = None
    room: str | None = None
    token: str | None = None
    livekit_url: str | None = None
    max_seconds: int | None = None
    metadata: dict | None = None


def _wa_qr_ignore_reason(s: Session, account, caller: str, is_video: bool, is_group: bool) -> str | None:
    """Por que la cuenta no atiende esta oferta (sin dejar registro: suena en el celular), o None."""
    # Import tardio: whatsapp.service importa estos servicios.
    from ..whatsapp.service import block_reason

    if account is None or account.source != "qr":
        return "no_account"
    if is_group:
        return "group"
    if is_video:
        return "video"
    if not account.active:
        return "account_inactive"
    if account.status == "disconnected":
        return "disconnected"
    if account.attendance == "owner":
        return "attendance_owner"
    if not account.answer_calls:
        return "answer_calls_off"
    if block_reason(s, account):
        return "blocked_by_plan"
    return None


def _wa_qr_active_counts(s: Session, account_id: str) -> tuple[int, int]:
    """Llamadas QR activas de la cuenta y en total, bajo el advisory lock global (en Postgres, hasta el commit)."""
    if s.get_bind().dialect.name == "postgresql":
        s.execute(select(func.pg_advisory_xact_lock(func.hashtext(_WA_QR_LOCK))))
    stale = utcnow() - datetime.timedelta(seconds=settings.call_max_duration_seconds + quota.STALE_MARGIN_SECONDS)
    active = (CallRow.wa_account_id.is_not(None), CallRow.status.in_(ACTIVE_CALL_STATUSES),
              CallRow.created_at >= stale)
    total = s.scalar(select(func.count()).select_from(CallRow).where(*active)) or 0
    mine = s.scalar(select(func.count()).select_from(CallRow).where(*active, CallRow.wa_account_id == account_id)) or 0
    return mine, total


def decide_wa_qr(s: Session, engine: ConversationEngine, session_id: str, caller_digits: str, is_video: bool,
                 is_group: bool) -> WaQrOffer:
    """Decide la oferta de una llamada de WhatsApp por QR. La cuenta sale de `session_id` en la base. Atiende solo si
    la cuenta tiene `answer_calls`, no es de grupo ni video, el agente sirve, el numero no esta bloqueado y hay
    minutos, concurrencia y lugar (1 por cuenta y WA_QR_MAX_CALLS en total). Sin lugar, queda `rechazada` con el
    motivo. En todo `ignore` la llamada sigue sonando en el celular."""
    from ..whatsapp import store
    account = store.account_by_pnid(s, session_id)
    reason = _wa_qr_ignore_reason(s, account, caller_digits, is_video, is_group)
    if reason:
        return WaQrOffer("ignore", reason)
    agent_id = wa_routing.resolve_agent_id(s, account, caller_digits)
    if not _answerable_agent(s, agent_id):
        return WaQrOffer("ignore", "agent_unavailable")
    phone = f"+{caller_digits}"
    try:
        state, _ = engine.new_conversation(
            agent_id, client_id=account.client_id, session=s,
            call={"from": phone, "to": account.display_phone_number, "phone": phone, "direction": "inbound",
                  "mode": str(CallMode.entrante)})
    except KeyError:
        return WaQrOffer("ignore", "agent_unavailable")
    call = CallRow(conversation_id=state.conversation_id, client_id=account.client_id, mode=CallMode.entrante,
                   phone=phone, wa_account_id=account.id, answered_by="agent")
    try:
        if blocked_numbers.is_blocked(s, account.client_id, caller_digits):
            raise Forbidden("El número que llama está bloqueado", "blocked_number")
        remaining = quota.admit(s, account.client_id, CallMode.entrante)
        mine, total = _wa_qr_active_counts(s, account.id)
        if mine >= 1:
            raise QuotaExceeded("La cuenta ya tiene una llamada de WhatsApp en curso", "wa_qr_busy")
        if total >= settings.wa_qr_max_calls:
            raise QuotaExceeded("No hay lugar para otra llamada de WhatsApp por QR", "wa_qr_capacity")
    except (QuotaExceeded, Forbidden) as e:
        s.rollback()
        state.messages = []     # la apertura no llego a sonar
        call.status, call.ended_reason, call.ended_at = CallStatus.rechazada, e.code, utcnow()
        engine.store.add(s, state)
        s.flush()
        s.add(call)
        s.commit()
        return WaQrOffer("ignore", e.code, conversation_id=state.conversation_id)
    engine.store.add(s, state)
    s.flush()
    s.add(call)
    s.commit()
    room = f"call-{state.conversation_id}"
    max_seconds = min(v for v in (settings.call_max_duration_seconds, remaining) if v is not None)
    join = settings.wa_qr_call_join_seconds
    # Sin `phone`: con `phone` el worker marcaria por SIP; el que llama va en `caller`.
    metadata = {"conversation_id": state.conversation_id, "wa_qr": True, "caller": phone,
                "join_timeout_seconds": join, "max_duration_seconds": max_seconds, "handoff": True}
    token = livekit.participant_token(room, f"wa-{state.conversation_id[:8]}", phone,
                                      ttl=datetime.timedelta(seconds=join + max_seconds + 60))
    return WaQrOffer("accept", conversation_id=state.conversation_id, room=room, token=token,
                     livekit_url=settings.livekit_url, max_seconds=max_seconds, metadata=metadata)


async def start_wa_qr(s: Session, engine: ConversationEngine, session_id: str, caller_digits: str,
                      is_video: bool, is_group: bool) -> WaQrOffer:
    """decide_wa_qr (en un thread: I/O de base) y despacho al worker. Si el despacho falla, la llamada queda
    fallida (dispatch_failed) y el sidecar la deja sonar en el celular."""
    offer = await asyncio.to_thread(decide_wa_qr, s, engine, session_id, caller_digits, is_video, is_group)
    if offer.action != "accept":
        return offer
    try:
        await livekit.dispatch_call(offer.room, offer.metadata)
    except Exception as e:
        logger.exception("despacho de la llamada %s", offer.conversation_id)
        await asyncio.to_thread(_mark_failed, s, offer.conversation_id, str(e), "dispatch_failed")
        return WaQrOffer("ignore", "dispatch_failed", conversation_id=offer.conversation_id)
    return offer


async def end_wa_qr(s: Session, session_id: str, conversation_id: str, reason: str) -> bool:
    """Fin de una llamada QR que no llego a conectar (evento call_end del sidecar, idempotente). Si es de una cuenta
    de esa sesion y sigue pendiente o sonando, queda `fallida` con `wa_<reason>` y se cierra la room. En curso, o de
    otra sesion, no toca nada (el worker cierra por la salida del participante). True si la cerro."""
    if reason not in WA_QR_END_REASONS:
        return False

    def mark() -> bool:
        call = s.scalar(select(CallRow).join(WaAccount, WaAccount.id == CallRow.wa_account_id).where(
            CallRow.conversation_id == conversation_id, WaAccount.phone_number_id == session_id)
            .with_for_update(of=CallRow))
        if call is None or call.status not in (CallStatus.pendiente, CallStatus.sonando):
            s.rollback()
            return False
        update_call(s, conversation_id, status=CallStatus.fallida, ended_reason=f"wa_{reason}", ended_at=utcnow())
        return True

    if not await asyncio.to_thread(mark):
        return False
    try:
        await livekit.delete_room(f"call-{conversation_id}")
    except Exception:
        logger.exception("no se pudo cerrar la room de la llamada QR %s", conversation_id)
    return True


def update_call(s: Session, conversation_id: str, **values) -> None:
    row = s.get(CallRow, conversation_id)
    if row is None:
        return
    status = values.get("status")
    if status is not None and status != row.status:
        events.record_call_status(s, row, values)
    for k, v in values.items():
        setattr(row, k, v)
    s.commit()


@dataclass
class TestJoin:
    livekit_url: str
    token: str


def join_test_call(s: Session, principal: Principal, conversation_id: str) -> TestJoin:
    """Para conectarse desde el navegador a una llamada de prueba en curso (la creada por la API con join_url)."""
    call = s.get(CallRow, conversation_id)
    if call is None or not principal.can_access(call.client_id):
        raise NotFound("Llamada inexistente")
    if call.mode != CallMode.prueba:
        raise Conflict("Solo las llamadas de prueba se atienden desde el panel", "not_a_test_call")
    if call.status not in ACTIVE_CALL_STATUSES:
        raise Conflict("La llamada no está en curso", "call_not_active")
    room = call.room or f"call-{conversation_id}"
    return TestJoin(livekit_url=livekit.public_url(), token=livekit.test_participant_token(room))


async def hang_up(s: Session, principal: Principal, conversation_id: str) -> CallRow:
    """Corta una llamada en curso desde la API: cierra su room de LiveKit y el worker la cierra
    como cualquier otra, con ended_reason HANGUP_REASON. Si la room ya no existe (llamada
    colgada), la da por finalizada."""
    call = s.get(CallRow, conversation_id)
    if call is None or not principal.can_access(call.client_id):
        raise NotFound("Llamada inexistente")
    if call.status not in ACTIVE_CALL_STATUSES:
        raise Conflict("La llamada no está en curso", "call_not_active")
    # Antes de cerrar la room: el worker (finalize) respeta un ended_reason ya puesto.
    call.ended_reason = HANGUP_REASON
    s.commit()
    room = call.room or f"call-{conversation_id}"
    try:
        found = await livekit.delete_room(room)
    except Exception as e:
        logger.exception("no se pudo cortar la llamada %s (room %s)", conversation_id, room)
        call.ended_reason = ""
        s.commit()
        raise Upstream("No se pudo cortar la llamada") from e
    if not found:
        logger.warning("llamada %s: la room %s ya no existe, se da por finalizada", conversation_id, room)
        s.refresh(call)
        if call.status in ACTIVE_CALL_STATUSES:
            call.status, call.ended_at = CallStatus.finalizada, utcnow()
            s.commit()
    return call


def call_remaining_seconds(s: Session, conversation_id: str) -> int | None:
    """Segundos que le quedan al cliente de la llamada en su modalidad (None: sin tope).
    0 si el cliente se desactivo durante la llamada."""
    call = s.get(CallRow, conversation_id)
    client = s.get(Client, call.client_id) if call and call.client_id else None
    if client is None:
        return None
    if not client.active:
        return 0
    return quota.remaining_seconds(s, client, call.mode, running_exact=True)


# ---------- borrado (solo admin: lo exige el router) ----------

def delete_conversations(s: Session, ids: list[str]) -> int:
    """Borra conversaciones enteras: la llamada y su consumo del mes, el hilo y los
    mensajes de WhatsApp, el chat web con sus mensajes, el registro de campana y los WAV de las grabaciones.

    No borra las que tienen una llamada activa (el worker las recrearia) ni un chat web en curso
    (el visitante perderia su conversacion). Devuelve cuantas borro; los ids que no existen se
    ignoran (el que borra desde la UI puede tener una lista vieja)."""
    ids = list(dict.fromkeys(ids))
    found = list(s.scalars(select(ConversationRow.id).where(ConversationRow.id.in_(ids)))) if ids else []
    if not found:
        return 0
    active = s.scalar(select(func.count()).select_from(CallRow).where(
        CallRow.conversation_id.in_(found), CallRow.status.in_(ACTIVE_CALL_STATUSES))) or 0
    if active:
        raise Conflict("Hay conversaciones con una llamada en curso: esperá a que terminen y volvé a intentar",
                       "call_in_progress")
    # Un chat web en curso se sigue usando: el visitante perderia su conversacion a mitad de turno.
    active_chats = s.scalar(select(func.count()).select_from(WebChat).where(
        WebChat.conversation_id.in_(found), *web_chat_usage.active_where())) or 0
    if active_chats:
        raise Conflict("Hay chats web en curso: esperá a que terminen y volvé a intentar", "chat_in_progress")
    # Explicitos y en orden: en SQLite de tests las foreign keys no aplican y el
    # ondelete=CASCADE de PostgreSQL no se ve desde el ORM (no hay relationships).
    s.execute(update(CampaignContact).where(CampaignContact.conversation_id.in_(found))
              .values(conversation_id=None))
    # Los casos de prueba conservan su copia de la conversacion: el origen queda en null.
    s.execute(update(AgentTestCase).where(AgentTestCase.source_conversation_id.in_(found))
              .values(source_conversation_id=None))
    s.execute(delete(WaMessage).where(WaMessage.conversation_id.in_(found)))
    s.execute(delete(WaThread).where(WaThread.conversation_id.in_(found)))
    s.execute(delete(WebChat).where(WebChat.conversation_id.in_(found)))
    s.execute(delete(CallRing).where(CallRing.conversation_id.in_(found)))
    s.execute(delete(CallRow).where(CallRow.conversation_id.in_(found)))
    s.execute(delete(ConversationRow).where(ConversationRow.id.in_(found)))
    s.commit()
    for conversation_id in found:
        shutil.rmtree(settings.call_recordings_dir / conversation_id, ignore_errors=True)
    return len(found)


def delete_conversation(s: Session, conversation_id: str) -> None:
    if not delete_conversations(s, [conversation_id]):
        raise NotFound("Conversación inexistente")
