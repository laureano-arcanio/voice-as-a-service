"""Limites del tier de cada cliente: llamadas simultaneas, cantidad de llamadas por hora, dia y mes,
y minutos por mes. Son los efectivos (tier mas los ajustes del cliente, services/limits.py).

- Concurrencia: llamadas del cliente en pendiente, sonando o en curso (todas las
  modalidades; la de prueba y el loadtest tambien ocupan agente e inferencia).
- Cantidad: entrantes y salientes juntas que se crearon en la hora, el dia o el mes calendario en
  settings.billing_timezone (se renuevan al empezar la hora, a las 00:00 y el dia 1). Cuentan
  las atendidas o falladas; no las rechazadas por el tier ni las de prueba o loadtest.
- Minutos: por plan, de una bolsa unificada (tiers.call_minutes, entrantes y salientes juntas) o de dos
  (tiers.inbound_minutes y outbound_minutes), por mes calendario en
  settings.billing_timezone. Cada llamada se descuenta por minuto iniciado, sin fracciones (12 s = 1 min,
  61 s = 2 min), igual que Anura; call_logs guarda los segundos reales redondeados hacia arriba
  (elapsed_seconds). Una llamada cuenta en el mes en que empezo; la que esta en curso cuenta los minutos
  iniciados, salvo para cortarla (running_exact: puede usar el minuto ya descontado hasta el final). Las
  entrantes a un 0800 o 0810 cuentan como cualquier otra. Las de prueba y loadtest no consumen minutos. El
  tramo a la persona de una derivacion (handoff_legs) es saliente, desde que atiende, acepte o no (como Anura).
  La saliente directa (una persona del equipo, sin agente) cuenta como saliente. El Estudio y las pruebas de voz
  no gastan minutos de llamadas: descuentan de los cupos de inferencia (api_usage.studio_seconds).
- Canales de Anura (globales, no por cliente): llamadas por Anura en curso mas tramos de
  derivacion por celular abiertos, contra settings.anura_channels (busy_channels, channels_full); un tramo
  a un telefono IP del equipo no ocupa canal.

Corte duro: admit() rechaza la llamada nueva si no hay lugar o minutos, y devuelve
cuantos segundos le quedan (tope de duracion). Durante la llamada el worker vuelve a
mirar remaining_seconds() y corta al agotarse (app/voice/worker.py).
"""
import datetime
import math
from collections.abc import Collection
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import utcnow
from ..models import (
    ACTIVE_CALL_STATUSES,
    CallMode,
    CallRow,
    CallStatus,
    Client,
    ConversationRow,
    HandoffLeg,
)
from . import limits as limits_service
from .errors import QuotaExceeded
from .limits import Limits

# La llamada por el link publico de un agente (web) es una entrante mas: consume esos minutos. La saliente
# directa de una persona del equipo (docs/features/EQUIPO_TELEFONIA.md), una saliente mas.
MINUTE_MODES = {CallMode.entrante: "inbound", CallMode.web: "inbound", CallMode.saliente: "outbound",
                CallMode.directa: "outbound"}
# Una llamada "activa" mas vieja que esto quedo colgada (se cayo el worker sin
# cerrarla): no ocupa lugar. Cubre la espera de la de prueba (5 min) + la duracion maxima.
STALE_MARGIN_SECONDS = 600
# Topes de cantidad de llamadas: (periodo, campo del tier, como se dice, cuando se renueva).
CALL_COUNT_LIMITS = (
    ("hour", "max_calls_per_hour", "por hora", "al empezar la proxima hora"),
    ("day", "max_calls_per_day", "por dia", "a las 00:00"),
    ("month", "max_calls_per_month", "por mes", "el dia 1"),
)


def month_bounds(now: datetime.datetime | None = None, month: str | None = None) -> tuple[datetime.datetime, datetime.datetime]:
    """[inicio, fin) del mes en UTC naive. month: 'YYYY-MM'; sin el, el mes en curso."""
    tz = ZoneInfo(settings.billing_timezone)
    if month:
        year, mon = (int(p) for p in month.split("-"))
    else:
        local = (now or datetime.datetime.now(datetime.UTC)).astimezone(tz)
        year, mon = local.year, local.month
    start = datetime.datetime(year, mon, 1, tzinfo=tz)
    end = datetime.datetime(year + (mon == 12), mon % 12 + 1, 1, tzinfo=tz)
    to_utc = lambda d: d.astimezone(datetime.UTC).replace(tzinfo=None)
    return to_utc(start), to_utc(end)


def period_start(period: str, now: datetime.datetime) -> datetime.datetime:
    """Inicio (UTC naive) de la hora, el dia o el mes calendario en curso, en billing_timezone.
    `now` en UTC naive."""
    aware = now.replace(tzinfo=datetime.UTC)
    if period == "month":
        return month_bounds(aware)[0]
    local = aware.astimezone(ZoneInfo(settings.billing_timezone)).replace(minute=0, second=0, microsecond=0)
    if period == "day":
        local = local.replace(hour=0)
    return local.astimezone(datetime.UTC).replace(tzinfo=None)


def calls_started(s: Session, client_id: str, since: datetime.datetime,
                  until: datetime.datetime | None = None) -> int:
    """Entrantes y salientes creadas en [since, until) que no rechazo el tier."""
    where = [CallRow.client_id == client_id, CallRow.mode.in_(list(MINUTE_MODES)),
             CallRow.status != CallStatus.rechazada, CallRow.created_at >= since]
    if until is not None:
        where.append(CallRow.created_at < until)
    return s.scalar(select(func.count()).select_from(CallRow).where(*where)) or 0


def _active_filter(client_id: str, now: datetime.datetime):
    stale = now - datetime.timedelta(seconds=settings.call_max_duration_seconds + STALE_MARGIN_SECONDS)
    return (CallRow.client_id == client_id, CallRow.status.in_(ACTIVE_CALL_STATUSES), CallRow.created_at >= stale)


def _agents_filter(agent_ids: Collection[str] | None):
    """Solo las llamadas de esos agentes (la demo de la landing, que comparte cliente)."""
    if agent_ids is None:
        return ()
    return (CallRow.conversation_id.in_(select(ConversationRow.id).where(ConversationRow.agent_id.in_(agent_ids))),)


def active_calls(s: Session, client_id: str, now: datetime.datetime | None = None,
                 agent_ids: Collection[str] | None = None) -> int:
    return s.scalar(select(func.count()).select_from(CallRow)
                    .where(*_active_filter(client_id, now or utcnow()), *_agents_filter(agent_ids))) or 0


def active_link_calls(s: Session, call_link_id: str | None = None, now: datetime.datetime | None = None) -> int:
    """Llamadas activas por el link `call_link_id`, o por cualquier link (de todos los clientes)."""
    now = now or utcnow()
    stale = now - datetime.timedelta(seconds=settings.call_max_duration_seconds + STALE_MARGIN_SECONDS)
    where = [CallRow.mode == CallMode.web, CallRow.status.in_(ACTIVE_CALL_STATUSES), CallRow.created_at >= stale]
    if call_link_id is not None:
        where.append(CallRow.call_link_id == call_link_id)
    return s.scalar(select(func.count()).select_from(CallRow).where(*where)) or 0


def elapsed_seconds(seconds: float) -> int:
    """Segundos reales de una llamada o un tramo, redondeados hacia arriba (60,02 s = 61 s = 2 min iniciados),
    como los cuenta Anura."""
    return max(math.ceil(seconds), 0)


def minutes_started(seconds):
    """Columna SQL de segundos -> minutos iniciados: 0 s = 0, 1 a 60 s = 1, 61 s = 2. Se aplica por llamada."""
    return (seconds + 59) // 60


def _started_seconds(seconds: float) -> int:
    """Los minutos iniciados de una llamada en curso, en segundos."""
    return math.ceil(seconds / 60) * 60


def used_seconds(s: Session, client_id: str, mode: str, start: datetime.datetime, end: datetime.datetime,
                 now: datetime.datetime | None = None, agent_ids: Collection[str] | None = None,
                 running_exact: bool = False) -> int:
    """Segundos descontados de `mode` (y de las que gastan sus mismos minutos: entrante y web) que empezaron en
    [start, end): minutos iniciados de las terminadas y de las en curso, o lo que llevan las en curso con
    `running_exact`. Lo que no gasta minutos del plan (el presupuesto de la demo) va por segundos reales."""
    now = now or utcnow()
    billed = mode in MINUTE_MODES
    seconds = minutes_started(CallRow.duration_seconds) * 60 if billed else CallRow.duration_seconds
    running_seconds = _started_seconds if billed and not running_exact else float
    in_period = (CallRow.client_id == client_id, CallRow.mode.in_(same_minutes(mode)),
                 CallRow.started_at >= start, CallRow.started_at < end, *_agents_filter(agent_ids))
    done = s.scalar(select(func.coalesce(func.sum(seconds), 0))
                    .where(*in_period, CallRow.status.notin_(ACTIVE_CALL_STATUSES))) or 0
    running = s.scalars(select(CallRow.started_at).where(*in_period, *_active_filter(client_id, now))).all()
    total = int(done) + int(sum(running_seconds(max((now - t).total_seconds(), 0)) for t in running))
    if MINUTE_MODES.get(mode) == "outbound" and agent_ids is None:
        total += handoff_seconds(s, client_id, start, end, now, running_exact)
    return total


def handoff_seconds(s: Session, client_id: str, start: datetime.datetime, end: datetime.datetime,
                    now: datetime.datetime, running_exact: bool = False) -> int:
    """Salientes de los tramos a personas (derivaciones) que empezaron en [start, end), cada tramo por minuto
    iniciado: los cerrados por billed_seconds, los en curso desde que atendieron (acepten o no)."""
    in_period = (HandoffLeg.client_id == client_id, HandoffLeg.created_at >= start, HandoffLeg.created_at < end)
    done = s.scalar(select(func.coalesce(func.sum(minutes_started(HandoffLeg.billed_seconds) * 60), 0))
                    .where(*in_period, HandoffLeg.ended_at.is_not(None))) or 0
    stale = now - datetime.timedelta(seconds=settings.call_max_duration_seconds + STALE_MARGIN_SECONDS)
    running = s.scalars(select(HandoffLeg.answered_at).where(
        *in_period, HandoffLeg.ended_at.is_(None), HandoffLeg.answered_at.is_not(None),
        HandoffLeg.created_at >= stale)).all()
    seconds = int if running_exact else _started_seconds
    return int(done) + sum(seconds(max((now - t).total_seconds(), 0)) for t in running if t)


# Las que van por Anura. Las llamadas de WhatsApp por QR (wa_account_id) entran como entrante pero no ocupan canal.
ANURA_MODES = (CallMode.entrante, CallMode.saliente, CallMode.directa, CallMode.celular)


def busy_channels(s: Session, now: datetime.datetime | None = None) -> int:
    """Canales de Anura ocupados ahora, de todos los clientes: llamadas activas por Anura y tramos de
    derivacion por celular sin cerrar (sonando o conectados). Un tramo a un telefono IP del equipo no ocupa
    canal (handoff_legs.ip_phone)."""
    now = now or utcnow()
    stale = now - datetime.timedelta(seconds=settings.call_max_duration_seconds + STALE_MARGIN_SECONDS)
    calls = s.scalar(select(func.count()).select_from(CallRow).where(
        CallRow.mode.in_(ANURA_MODES), CallRow.status.in_(ACTIVE_CALL_STATUSES), CallRow.created_at >= stale,
        CallRow.wa_account_id.is_(None))) or 0
    legs = s.scalar(select(func.count()).select_from(HandoffLeg).where(
        HandoffLeg.ended_at.is_(None), HandoffLeg.created_at >= stale, HandoffLeg.ip_phone.is_(False))) or 0
    return calls + legs


def channels_full(s: Session, now: datetime.datetime | None = None) -> bool:
    """No queda canal de Anura libre. Un tramo a un telefono IP se puede intentar igual."""
    return busy_channels(s, now) >= settings.anura_channels


def handoff_check(s: Session, client_id: str, running_exact: bool = False) -> str | None:
    """Si se puede intentar una derivacion por minutos: None, o el motivo por el que no (sin minutos en el
    plan o cliente inactivo). El tramo es saliente: con 0 minutos en el plan no se deriva, tampoco a un telefono
    IP; en unificado controla la bolsa compartida. Los canales se miran aparte (`channels_full`). `running_exact`:
    el corte del tramo conectado, que no puede contar redondeada la entrante en curso de la misma llamada."""
    client = s.get(Client, client_id)
    if client is None or not client.active:
        return "client_inactive"
    remaining = remaining_seconds(s, client, CallMode.saliente, running_exact=running_exact)
    if remaining is not None and remaining <= 0:
        return "outbound_minutes"
    return None


def same_minutes(mode: str) -> list[str]:
    """Las modalidades que gastan los mismos minutos que `mode` (entrante y web), o solo `mode`."""
    kind = MINUTE_MODES.get(mode)
    return [m for m, k in MINUTE_MODES.items() if k == kind] if kind else [mode]


def limit_seconds(limits: Limits, mode: str) -> int | None:
    """Tope de minutos del cliente (tier y ajustes) para esa modalidad, en segundos. None: sin tope.
    En unificado es la bolsa compartida; en separado, el campo del sentido."""
    kind = MINUTE_MODES.get(mode)
    if kind is None:
        return None
    if limits.unified_minutes:
        return None if limits.call_minutes is None else limits.call_minutes * 60
    minutes = getattr(limits, f"{kind}_minutes")
    return None if minutes is None else minutes * 60


def used_for_limit(s: Session, client_id: str, mode: str, start: datetime.datetime, end: datetime.datetime,
                   now: datetime.datetime | None = None, limits: Limits | None = None,
                   running_exact: bool = False) -> int:
    """Lo consumido contra el tope de `mode`: en unificado, entrantes mas salientes (incluye web, directas
    y tramos) de la misma bolsa; en separado, el sentido."""
    if limits is None:
        client = s.get(Client, client_id)
        if client is None:
            return used_seconds(s, client_id, mode, start, end, now, running_exact=running_exact)
        limits = limits_service.effective_limits(s, client, now)
    if limits.unified_minutes:
        return (used_seconds(s, client_id, CallMode.entrante, start, end, now, running_exact=running_exact)
                + used_seconds(s, client_id, CallMode.saliente, start, end, now, running_exact=running_exact))
    return used_seconds(s, client_id, mode, start, end, now, running_exact=running_exact)


def remaining_seconds(s: Session, client: Client, mode: str, now: datetime.datetime | None = None,
                      limits: Limits | None = None, running_exact: bool = False) -> int | None:
    """Lo que queda del tope. Para admitir, las en curso cuentan los minutos iniciados; el corte de una llamada
    usa `running_exact`, o la ultima se cortaria al empezar el minuto que ya se le desconto."""
    now = now or utcnow()
    limits = limits or limits_service.effective_limits(s, client, now)
    limit = limit_seconds(limits, mode)
    if limit is None:
        return None
    start, end = month_bounds(now.replace(tzinfo=datetime.UTC))
    return limit - used_for_limit(s, client.id, mode, start, end, now, limits, running_exact)


def lock_client(s: Session, client_id: str) -> Client:
    """Toma el lock de la fila del cliente (FOR NO KEY UPDATE) y lo devuelve; QuotaExceeded client_inactive si no
    existe o esta inactivo. Serializa las admisiones del mismo cliente hasta el commit: quien llama tiene que crear
    lo suyo (la CallRow activa, la conversacion y su fila de chat web) en la misma sesion y hacer commit."""
    # key_share: serializa las admisiones del cliente pero no bloquea los FOR KEY SHARE de
    # las foreign keys (insertar la conversacion en otra sesion mientras se tiene el lock,
    # services/calls.py). Con FOR UPDATE se trababa.
    client = s.scalar(select(Client).where(Client.id == client_id).with_for_update(key_share=True, of=Client))
    if client is None or not client.active:
        raise QuotaExceeded("El cliente esta inactivo", "client_inactive")
    return client


def admit(s: Session, client_id: str, mode: str) -> int | None:
    """Toma el lock del cliente y verifica que pueda empezar una llamada de `mode`.
    Devuelve los segundos que le quedan (None: sin tope) o levanta QuotaExceeded.

    El lock (sobre la fila del cliente) serializa las admisiones del
    mismo cliente hasta el commit: quien llama tiene que crear la CallRow activa en
    la misma sesion y hacer commit, asi la siguiente admision la cuenta."""
    client = lock_client(s, client_id)
    now = utcnow()
    limits = limits_service.effective_limits(s, client, now)
    if limits.max_concurrent_calls is not None and active_calls(s, client.id, now) >= limits.max_concurrent_calls:
        raise QuotaExceeded(f"Llegaste al limite de {limits.max_concurrent_calls} llamadas simultaneas de tu plan",
                            "concurrency_limit")
    if mode in MINUTE_MODES:
        for period, attr, label, renews in CALL_COUNT_LIMITS:
            limit = getattr(limits, attr)
            if limit is not None and calls_started(s, client.id, period_start(period, now)) >= limit:
                raise QuotaExceeded(f"Llegaste al limite de {limit} llamadas {label} de tu plan. "
                                    f"Se renueva {renews}", f"calls_per_{period}")
    remaining = remaining_seconds(s, client, mode, now, limits)
    if remaining is not None and remaining <= 0:
        kind = MINUTE_MODES[mode]
        if limits.unified_minutes:
            raise QuotaExceeded("No quedan minutos del plan este mes", f"{kind}_minutes")
        label = "entrantes" if kind == "inbound" else "salientes"
        raise QuotaExceeded(f"No quedan minutos {label} en el plan este mes", f"{kind}_minutes")
    return remaining


@dataclass
class MinutesUsage:
    used_seconds: int
    limit_minutes: int | None
    # A fin de mes, al ritmo del mes en curso; None en un mes pasado o futuro.
    projected_seconds: float | None = None
    # En unificado, el usado de la bolsa compartida (el desglose por sentido lo usa para el restante);
    # None en separado.
    pool_used_seconds: int | None = None


@dataclass
class CallsUsage:
    used: int
    limit: int | None


@dataclass
class Usage:
    month: str
    period_start: datetime.datetime
    period_end: datetime.datetime
    active_calls: int
    max_concurrent_calls: int | None
    inbound: MinutesUsage
    outbound: MinutesUsage
    # Una bolsa unificada (None en modo separado) y el modo del tier.
    minutes: MinutesUsage | None
    unified_minutes: bool
    # La hora y el dia son los en curso; el mes, el pedido.
    calls_hour: CallsUsage
    calls_day: CallsUsage
    calls_month: CallsUsage


def projected_seconds(used: int, start: datetime.datetime, end: datetime.datetime,
                      now: datetime.datetime) -> float | None:
    """Lo consumido hasta ahora llevado al fin del periodo, al mismo ritmo (solo para el periodo en curso)."""
    if not start <= now < end:
        return None
    return used * (end - start) / (now - start) if now > start else None


def _minutes_usage(used: int, limit: int | None, start: datetime.datetime, end: datetime.datetime,
                   now: datetime.datetime) -> MinutesUsage:
    return MinutesUsage(used, limit, projected_seconds(used, start, end, now))


def usage(s: Session, client: Client, month: str | None = None) -> Usage:
    now = utcnow()
    limits = limits_service.effective_limits(s, client, now)
    start, end = month_bounds(now.replace(tzinfo=datetime.UTC), month)
    local = start.replace(tzinfo=datetime.UTC).astimezone(ZoneInfo(settings.billing_timezone))
    inbound_used = used_seconds(s, client.id, CallMode.entrante, start, end, now)
    outbound_used = used_seconds(s, client.id, CallMode.saliente, start, end, now)
    if limits.unified_minutes:
        pool = inbound_used + outbound_used
        minutes = _minutes_usage(pool, limits.call_minutes, start, end, now)
        # El desglose no tiene tope propio: su restante es el de la bolsa (pool_used_seconds).
        inbound = MinutesUsage(inbound_used, limits.call_minutes, None, pool)
        outbound = MinutesUsage(outbound_used, limits.call_minutes, None, pool)
    else:
        minutes = None
        inbound = _minutes_usage(inbound_used, limits.inbound_minutes, start, end, now)
        outbound = _minutes_usage(outbound_used, limits.outbound_minutes, start, end, now)
    return Usage(
        month=f"{local.year:04d}-{local.month:02d}", period_start=start, period_end=end,
        active_calls=active_calls(s, client.id, now), max_concurrent_calls=limits.max_concurrent_calls,
        inbound=inbound, outbound=outbound, minutes=minutes, unified_minutes=limits.unified_minutes,
        calls_hour=CallsUsage(calls_started(s, client.id, period_start("hour", now)), limits.max_calls_per_hour),
        calls_day=CallsUsage(calls_started(s, client.id, period_start("day", now)), limits.max_calls_per_day),
        calls_month=CallsUsage(calls_started(s, client.id, start, end), limits.max_calls_per_month),
    )

