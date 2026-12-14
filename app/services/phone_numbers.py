"""Inventario de numeros: se cargan libres (los provee Anura), se asignan a un
cliente hasta el tope de su tier y el cliente elige quien atiende cada uno: un agente o
el equipo (personas en orden, donde suena primero, timbre, horario y respaldo;
docs/features/EQUIPO_TELEFONIA.md)."""
import secrets
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, object_session

from ..db import utcnow
from ..models import Agent, Client, PhoneNumber, PhoneNumberMember, TeamMember, Tier
from . import legal_gate
from .calls import normalize_e164
from .errors import Conflict, Invalid, NotFound
from .handoff import STRATEGIES, validate_schedule
from .limits import check_direct_calls, effective_limits

ANSWER_MODES = ("team", "agent")
RING_FIRST = ("phone", "panel")
TEAM_FALLBACKS = ("agent", "member", "voicemail", "hangup")
FALLBACK_MESSAGE_MAX = 500
RETRY_MAX_SECONDS = 300      # y de a 15
RETRY_STEP_SECONDS = 15
RETRY_INTERVAL_RANGE = (15, 120)


@dataclass
class LoadResult:
    created: list[PhoneNumber]
    skipped: list[dict]     # [{"number": lo que vino, "reason": por que no se cargo}]


def load(s: Session, numbers: list[str], label: str = "", provider: str = "anura") -> LoadResult:
    """Carga numeros libres. Los repetidos o invalidos se saltean (no cortan la carga)."""
    created, skipped, seen = [], [], set()
    existing = set(s.scalars(select(PhoneNumber.e164)))
    for raw in numbers:
        raw = raw.strip()
        if not raw:
            continue
        try:
            e164 = normalize_e164(raw)
        except Invalid as e:
            skipped.append({"number": raw, "reason": e.message})
            continue
        if e164 in existing or e164 in seen:
            skipped.append({"number": raw, "reason": "Ya está cargado"})
            continue
        seen.add(e164)
        number = PhoneNumber(e164=e164, label=label, provider=provider)
        s.add(number)
        created.append(number)
    s.flush()
    return LoadResult(created, skipped)


def numbers_count(s: Session, client_id: str) -> int:
    return s.scalar(select(func.count()).select_from(PhoneNumber).where(PhoneNumber.client_id == client_id)) or 0


def assign(s: Session, number: PhoneNumber, client_id: str) -> None:
    """Asigna un numero libre a un cliente, si su tier tiene lugar."""
    # Lock del cliente (como la admision de llamadas): dos asignaciones a la vez no
    # pueden pasarse del tope. Y del numero: no puede ir a dos clientes.
    client = s.scalar(select(Client).where(Client.id == client_id).with_for_update(key_share=True, of=Client))
    if client is None:
        raise NotFound("Cliente inexistente")
    s.refresh(number, with_for_update=True)
    if number.client_id == client.id:
        return
    if number.client_id is not None:
        raise Conflict(f"El número {number.e164} ya está asignado a otro cliente: liberalo primero", "number_assigned")
    limits = effective_limits(s, client)
    limit = limits.max_phone_numbers
    if limit is not None and numbers_count(s, client.id) >= limit:
        raise Conflict(f"El plan {limits.tier_name} permite {limit} número{'s' if limit != 1 else ''} y "
                       f"{client.name} ya los tiene", "phone_numbers_limit")
    number.client_id, number.agent_id, number.assigned_at = client.id, None, utcnow()
    _reset_answering(s, number)


def _reset_answering(s: Session | None, number: PhoneNumber) -> None:
    """Quien atiende vuelve al default (el agente del numero, sin personas): las del cliente anterior no siguen."""
    if s is not None and number.id:
        s.execute(delete(PhoneNumberMember).where(PhoneNumberMember.phone_number_id == number.id))
    number.answer_mode, number.ring_first, number.ring_seconds = "agent", "phone", 20
    number.schedule, number.team_fallback, number.team_fallback_message = None, "voicemail", ""
    number.team_fallback_member_id = None
    number.strategy, number.last_member_id = "sequential", None
    number.team_connect_on_answer, number.team_hold_music = False, True
    number.team_retry_seconds, number.team_retry_interval_seconds, number.team_retry_message = 0, 30, ""
    number.team_busy_message, number.team_no_answer_message = "", ""
    number.record_full_call = False
    # El reparto agente/equipo no sigue al cliente anterior ni a un numero liberado (las call_logs quedan).
    number.agent_percent, number.split_max_agent_calls = 0, None
    number.split_experiment, number.split_started_at = None, None


def release(number: PhoneNumber) -> None:
    """Vuelve al inventario: sin cliente ni agente (las entrantes dejan de atenderse) ni personas."""
    number.client_id, number.agent_id, number.assigned_at, number.suspended_at = None, None, None, None
    _reset_answering(object_session(number), number)


def set_agent(s: Session, number: PhoneNumber, agent_id: str | None) -> None:
    if agent_id is None:
        number.agent_id = None
        return
    if number.client_id is None:
        raise Invalid("Asigná el número a un cliente antes de elegir el agente", "number_unassigned")
    agent = s.get(Agent, agent_id)
    if agent is None or agent.client_id != number.client_id:
        raise Invalid("El agente no es del cliente del número", "invalid_agent")
    if agent.archived_at is not None:
        raise Invalid("El agente está archivado", "invalid_agent")
    number.agent_id = agent.id


def member_ids(s: Session, number_id: str) -> list[str]:
    return list(s.scalars(select(PhoneNumberMember.member_id).where(PhoneNumberMember.phone_number_id == number_id)
                          .order_by(PhoneNumberMember.position)))


def members(s: Session, number_id: str) -> list[TeamMember]:
    """Las personas del numero, en orden."""
    ids = member_ids(s, number_id)
    by_id = {m.id: m for m in s.scalars(select(TeamMember).where(TeamMember.id.in_(ids)))} if ids else {}
    return [by_id[i] for i in ids if i in by_id]


def _set_members(s: Session, number: PhoneNumber, ids: list[str]) -> None:
    if len(set(ids)) != len(ids):
        raise Invalid("Una persona aparece dos veces en el número", "invalid_members")
    found = {m.id: m for m in s.scalars(select(TeamMember).where(
        TeamMember.id.in_(ids), TeamMember.client_id == number.client_id))} if ids else {}
    if any(i not in found for i in ids):
        raise Invalid("Hay personas que no son del equipo de este cliente", "invalid_members")
    without = [found[i].name for i in ids if not (found[i].phone or found[i].user_id or found[i].ip_phone_user)]
    if without:
        raise Invalid(f"Sin teléfono, teléfono IP ni usuario del panel no le puede sonar: {', '.join(without)}",
                      "invalid_members")
    s.execute(delete(PhoneNumberMember).where(PhoneNumberMember.phone_number_id == number.id))
    s.flush()
    for i, member_id in enumerate(ids):
        s.add(PhoneNumberMember(phone_number_id=number.id, member_id=member_id, position=i))
    s.flush()


def set_answering(s: Session, number: PhoneNumber, changes: dict) -> None:
    """Quien atiende las entrantes (PATCH del numero): answer_mode, member_ids (en orden), strategy, ring_first,
    ring_seconds, schedule, team_fallback, team_fallback_member_id, team_fallback_message, team_connect_on_answer,
    team_hold_music, team_retry_seconds, team_retry_interval_seconds, team_retry_message, team_busy_message,
    team_no_answer_message, record_full_call (grabar la llamada completa; el marcador del spool lo escribe el router,
    services/line_spool.py) y el reparto agente/equipo: agent_percent (0-100, solo con team),
    split_max_agent_calls (tope de llamadas activas del brazo agente; null = sin tope) y new_experiment
    (etiqueta nueva). Valida el resultado entero: con team, al menos una persona; con respaldo agent, un agente en el
    numero; con member, la persona. El agente se cambia antes (set_agent)."""
    keys = ("answer_mode", "member_ids", "ring_first", "ring_seconds", "schedule", "team_fallback",
            "team_fallback_member_id", "team_fallback_message", "strategy", "team_connect_on_answer", "team_hold_music",
            "team_retry_seconds", "team_retry_interval_seconds", "team_retry_message", "team_busy_message",
            "team_no_answer_message", "record_full_call", "agent_percent", "split_max_agent_calls", "new_experiment")
    if not any(k in changes for k in keys):
        if "agent_id" in changes:   # sacarle el agente a un numero cuyo respaldo es el agente, o con reparto
            _check_split(number)
            _check_fallback(number)
        return
    if number.client_id is None:
        raise Invalid("Asigná el número a un cliente antes de elegir quién atiende", "number_unassigned")
    nulls = sorted(k for k in keys if k in changes and changes[k] is None
                    and k not in ("schedule", "team_fallback_member_id", "split_max_agent_calls"))
    if nulls:
        raise Invalid(f"No pueden ir vacíos: {', '.join(nulls)}")
    if "answer_mode" in changes:
        if changes["answer_mode"] not in ANSWER_MODES:
            raise Invalid("answer_mode: team o agent")
        number.answer_mode = changes["answer_mode"]
        if number.answer_mode == "agent":
            number.agent_percent = 0    # el reparto solo vive con team
    if "strategy" in changes:
        if changes["strategy"] not in STRATEGIES:
            raise Invalid("strategy: sequential o round_robin")
        number.strategy = changes["strategy"]
    if "ring_first" in changes:
        if changes["ring_first"] not in RING_FIRST:
            raise Invalid("ring_first: phone o panel")
        number.ring_first = changes["ring_first"]
    if "ring_seconds" in changes:
        if not 5 <= int(changes["ring_seconds"]) <= 60:
            raise Invalid("El timbre por persona va de 5 a 60 segundos")
        number.ring_seconds = int(changes["ring_seconds"])
    if "schedule" in changes:
        number.schedule = validate_schedule(changes["schedule"])
    if "team_fallback" in changes:
        if changes["team_fallback"] not in TEAM_FALLBACKS:
            raise Invalid("team_fallback: agent, member, voicemail o hangup")
        number.team_fallback = changes["team_fallback"]
        if number.team_fallback != "member" and "team_fallback_member_id" not in changes:
            number.team_fallback_member_id = None    # otro respaldo: la persona deja de serlo
    if "team_fallback_member_id" in changes:
        member_id = changes["team_fallback_member_id"] or None
        if member_id and member_id != number.team_fallback_member_id:
            # Antes de asignar: una persona inexistente romperia la FK en el proximo autoflush (500, no 422).
            member = s.get(TeamMember, member_id)
            if member is None or member.client_id != number.client_id:
                raise _fallback_member_error("La persona no existe o es de otro cliente")
            if not member.active:
                raise _fallback_member_error(f"{member.name} está inactiva: activala o elegí otra persona")
        number.team_fallback_member_id = member_id
    if "team_fallback_message" in changes:
        text = changes["team_fallback_message"].strip()
        if len(text) > FALLBACK_MESSAGE_MAX:
            raise Invalid(f"El mensaje va hasta {FALLBACK_MESSAGE_MAX} caracteres")
        number.team_fallback_message = text
    if "team_retry_seconds" in changes:
        seconds = int(changes["team_retry_seconds"])
        if not 0 <= seconds <= RETRY_MAX_SECONDS or seconds % RETRY_STEP_SECONDS:
            raise Invalid("team_retry_seconds: de 0 a 300, de a 15")
        number.team_retry_seconds = seconds
    if "team_retry_interval_seconds" in changes:
        interval = int(changes["team_retry_interval_seconds"])
        if not RETRY_INTERVAL_RANGE[0] <= interval <= RETRY_INTERVAL_RANGE[1]:
            raise Invalid("team_retry_interval_seconds: de 15 a 120")
        number.team_retry_interval_seconds = interval
    if "team_retry_message" in changes:
        text = changes["team_retry_message"].strip()
        if len(text) > FALLBACK_MESSAGE_MAX:
            raise Invalid(f"El mensaje de espera va hasta {FALLBACK_MESSAGE_MAX} caracteres")
        number.team_retry_message = text
    for key, label in (("team_busy_message", "El aviso de ocupado"),
                       ("team_no_answer_message", "El aviso si no atiende")):
        if key in changes:
            text = changes[key].strip()
            if len(text) > FALLBACK_MESSAGE_MAX:
                raise Invalid(f"{label} va hasta {FALLBACK_MESSAGE_MAX} caracteres")
            setattr(number, key, text)
    for flag in ("team_connect_on_answer", "team_hold_music", "record_full_call"):
        if flag in changes:
            setattr(number, flag, bool(changes[flag]))
    if "agent_percent" in changes:
        percent = int(changes["agent_percent"])
        if not 0 <= percent <= 100:
            raise Invalid("agent_percent: de 0 a 100")
        # Solo vale con team (con agent no hay reparto que hacer).
        if number.answer_mode != "team":
            percent = 0
        if number.agent_percent == 0 < percent or changes.get("new_experiment"):
            # Pasar de 0 a >0 o "experimento nuevo" arranca una etiqueta; cambiar el porcentaje, no.
            number.split_experiment, number.split_started_at = secrets.token_hex(4), utcnow()
        number.agent_percent = percent
    elif changes.get("new_experiment"):
        number.split_experiment, number.split_started_at = secrets.token_hex(4), utcnow()
    if "split_max_agent_calls" in changes:
        cap = changes["split_max_agent_calls"]
        if cap is not None and not 1 <= int(cap) <= 50:
            raise Invalid("split_max_agent_calls: de 1 a 50, o null para sin tope")
        number.split_max_agent_calls = None if cap is None else int(cap)
    if "member_ids" in changes:
        _set_members(s, number, list(changes["member_ids"]))
    if number.answer_mode == "team":
        check_direct_calls(s, number.client_id)     # que atienda el equipo es parte de las llamadas directas
        legal_gate.check_client_accepted(s, number.client_id)    # y graba siempre: condiciones 2026-10-28+ aceptadas
    if number.answer_mode == "team" and not member_ids(s, number.id):
        raise Invalid("Para que atienda el equipo, elegí al menos una persona", "members_required")
    _check_split(number)
    _check_fallback(number)
    _check_fallback_member(s, number)


def _check_split(number: PhoneNumber) -> None:
    """Estado final del reparto: porcentaje > 0 solo con agente en el numero (el brazo agente lo atiende)."""
    if number.agent_percent > 0 and number.agent_id is None:
        raise Invalid("Para repartir la entrante entre el agente y el equipo, elegí el agente del número",
                      "agent_required")


def _check_fallback(number: PhoneNumber) -> None:
    if number.answer_mode == "team" and number.team_fallback == "agent" and number.agent_id is None:
        raise Invalid("Para pasar al agente si nadie atiende, elegí el agente del número", "agent_required")


def _fallback_member_error(message: str) -> Invalid:
    return Invalid(message, "invalid_fallback_member", [{"path": "team_fallback_member_id", "message": message}])


def _check_fallback_member(s: Session, number: PhoneNumber) -> None:
    """Estado final del respaldo member: hay persona si y solo si el respaldo es member; es del cliente del numero,
    tiene telefono (celular o telefono IP: se la llama por telefono) y no es una de las personas del numero."""
    member_id = number.team_fallback_member_id
    if number.team_fallback != "member":
        if member_id:
            raise _fallback_member_error("team_fallback_member_id va solo con team_fallback member")
        return
    if not member_id:
        raise _fallback_member_error("Para llamar a una persona si nadie atiende, elegí la persona")
    member = s.get(TeamMember, member_id)
    if member is None or member.client_id != number.client_id:
        raise _fallback_member_error("La persona no existe o es de otro cliente")
    if not member.phone and not member.ip_phone_user:
        raise _fallback_member_error(f"{member.name} no tiene teléfono ni teléfono IP")
    if member_id in member_ids(s, number.id):
        raise _fallback_member_error(f"{member.name} ya es una de las personas del número: sacala de una de las dos")


def check_tier_fits(s: Session, client: Client, tier: Tier) -> None:
    """Un cliente no puede quedar con mas numeros que los que permite su tier (con sus ajustes)."""
    count = numbers_count(s, client.id)
    limit = effective_limits(s, client, tier=tier).max_phone_numbers
    if limit is not None and count > limit:
        raise Conflict(f"{client.name} tiene {count} números y el plan {tier.name} permite "
                       f"{limit}: liberá números primero", "phone_numbers_limit")
