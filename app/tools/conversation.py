"""Las herramientas del cliente en una conversacion (docs/features/HERRAMIENTAS.md): que herramientas tiene el
agente, el contexto de la llamada (numeros, modo, secretos del agente, variables) y la ejecucion de lo que pide el
modelo en un turno, con las frases de voz de cada herramienta. El modelo decide que llamar y cuando; la
plataforma ejecuta y le devuelve el resultado, sin interpretar lo que dijo la persona."""
import asyncio
import datetime
import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from ..config import settings
from ..conversation.models import ConversationState, ToolSettings, Workflow
from ..db import utcnow
from ..llm import platform_tools
from . import schema as S
from .runtime import ToolContext, ToolResult, ToolSpec, clip, run

logger = logging.getLogger(__name__)

SECRETS_TTL = 30.0          # segundos: rotar un secreto rige en el proximo turno pasado este tiempo
MESSAGES_MAX_CHARS = 50_000  # tope del json.dumps(ensure_ascii=False) de {{call.messages}}


def _message_at(at: datetime.datetime | None) -> str | None:
    """ISO 8601 en UTC; null en los mensajes anteriores al 23-oct-2026 (sin hora)."""
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=datetime.UTC)
    return at.astimezone(datetime.UTC).isoformat()


def public_messages(state: ConversationState, max_chars: int = MESSAGES_MAX_CHARS) -> list[dict]:
    """Los mensajes de la conversacion para {{call.messages}}: solo {role, text, at, person} (nunca llm, tools,
    recording ni datos del analisis). Si pasa el tope, saca mensajes enteros del principio y deja la marca
    `omitted`; si ni el ultimo solo entra, lo recorta con clip."""
    messages = [{"role": m.role, "text": m.text, "at": _message_at(m.at), "person": m.person}
                for m in state.messages]
    if not messages:
        return []
    if len(json.dumps(messages, ensure_ascii=False)) <= max_chars:
        return messages
    if len(messages) == 1:
        return _fit_message(messages[0], max_chars, [])

    def marker(n: int) -> dict:
        return {"role": "omitted", "text": f"Se omitieron los {n} mensajes anteriores", "at": None, "person": None}

    sizes = [len(json.dumps(m, ensure_ascii=False)) for m in messages]
    suffix = [0] * (len(messages) + 1)
    for i in range(len(messages) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + sizes[i]
    for omitted in range(1, len(messages)):
        head = marker(omitted)
        rest = len(messages) - omitted
        # json.dumps de la lista: items + ", " entre ellos + corchetes.
        size = len(json.dumps(head, ensure_ascii=False)) + suffix[omitted] + 2 * rest + 2
        if size <= max_chars:
            return [head, *messages[omitted:]]
    return _fit_message(messages[-1], max_chars, [marker(len(messages) - 1)])


def _fit_message(message: dict, max_chars: int, prefix: list[dict]) -> list[dict]:
    """Recorta el texto con clip para que el json.dumps de la lista entre en el tope."""
    if len(json.dumps([*prefix, message], ensure_ascii=False)) <= max_chars:
        return [*prefix, message]
    text = message["text"]
    lo, hi, best = 0, len(text), ""
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = {**message, "text": text if mid >= len(text) else clip(text, mid)}
        if len(json.dumps([*prefix, candidate], ensure_ascii=False)) <= max_chars:
            best = candidate["text"]
            lo = mid + 1
        else:
            hi = mid - 1
    return [*prefix, {**message, "text": best}]


NOT_EXECUTABLE = "not_executable"


def not_found(name: str) -> str:
    """Lo que recibe el modelo si pide una herramienta del cliente que el turno no tiene (protocolo)."""
    return json.dumps({"ok": False, "error": f"No existe la herramienta {name}"}, ensure_ascii=False)


def workflow_event_data(slug: str, result: ToolResult) -> dict:
    """Lo que sale de un workflow en events. Nunca la respuesta ni su error, que pueden traer datos de la persona."""
    return {"ok": bool(result.ok), "status": result.status, "ms": result.ms, "slug": slug,
            **({"reason": NOT_EXECUTABLE} if result.error == NOT_EXECUTABLE else {})}


def is_transport(result: ToolResult) -> bool:
    """Sin respuesta, o una que pide volver a intentar. Una falla sin pedido hecho no entra: no hay nada que repetir."""
    return result.transport or result.status == 429 or (result.status is not None and result.status >= 500)


def workflow_error(result: ToolResult) -> str:
    """El diagnostico de un workflow que fallo: tipo, HTTP y si fue de transporte. Sin texto: un no-2xx o una funcion
    que falla traen lo que dijo la API del cliente, que puede tener datos de la persona."""
    http = f" | HTTP {result.status}" if result.status is not None else ""
    return (f"herramienta automática: {result.code or 'error'}{http} | falla de conexión: "
            f"{'sí' if is_transport(result) else 'no'}")


def record_run(sessions, spec: ToolSpec, result: ToolResult, ms: int, *, client_id: str | None,
               agent_id: str | None, conversation_id: str | None) -> None:
    """Una fila en tool_runs. Si falla (la base, una FK), se loguea y la llamada sigue."""
    if sessions is None or not client_id:
        return
    from ..models import ToolRun
    try:
        with sessions() as s:
            s.add(ToolRun(client_id=client_id, tool_id=spec.tool_id, conversation_id=conversation_id or None,
                          agent_id=agent_id, slug=spec.slug[:64], type=spec.type[:8], ok=bool(result.ok),
                          status_code=result.status if spec.type == "http" else None, ms=result.ms or ms,
                          error=("" if result.ok else str(result.error or ""))[:255], created_at=utcnow()))
            s.commit()
    except Exception:
        logger.exception("tools: no se pudo registrar la ejecucion de %s", spec.slug)


class ConversationTools:
    """Una por motor. Lee la base en cada turno (las herramientas cambian sin version del agente)."""

    def __init__(self, sessions):
        self.sessions = sessions
        self._lock = threading.Lock()
        self._secrets: dict[str, tuple[float, dict[str, str]]] = {}

    def specs(self, workflow: Workflow, state: ConversationState) -> list[ToolSpec]:
        if not workflow.tools or self.sessions is None:
            return []
        from ..services import tools as tools_service
        with self.sessions() as s:
            return tools_service.agent_tool_specs(s, state.client_id, workflow)

    def _secret_values(self, agent_id: str) -> dict[str, str]:
        now = time.monotonic()
        with self._lock:
            cached = self._secrets.get(agent_id)
            if cached and now - cached[0] < SECRETS_TTL:
                return cached[1]
        from ..services import tools as tools_service
        with self.sessions() as s:
            values = tools_service.secret_values(s, agent_id)
        with self._lock:
            self._secrets[agent_id] = (now, values)
        return values

    def context(self, workflow: Workflow, state: ConversationState, actor: str | None) -> ToolContext:
        """Lo que leen los templates y el codigo: los datos de la llamada (progress.call, los fija quien crea la
        conversacion), las variables (ocultas incluidas), los datos del analisis, el resumen y los secretos."""
        call = state.progress.call or {}
        # Sin numero en progress.call: el simulado de una prueba por texto, o el WhatsApp de quien escribe.
        caller = state.progress.caller_phone or (
            "+" + actor[3:].lstrip("+") if state.channel == "whatsapp" and actor and actor.startswith("wa:") else None)
        mode = call.get("mode") or ("whatsapp" if state.channel == "whatsapp" else "")
        return ToolContext(conversation_id=state.conversation_id, channel=state.channel, mode=mode,
                           from_=call.get("from") or caller, to=call.get("to"), phone=call.get("phone") or caller,
                           direction=call.get("direction"), summary=state.progress.summary,
                           agent_slug=workflow.id, agent_version=workflow.version,
                           fields={k: v for k, v in state.fields.items() if v is not None},
                           vars=dict(state.progress.variables), hidden=set(state.progress.hidden_variables),
                           secrets=self._secret_values(state.agent_id), timezone=settings.agent_timezone)

    def turn(self, workflow: Workflow, state: ConversationState, actor: str | None) -> "TurnTools | None":
        specs = self.specs(workflow, state)
        if not specs:
            return None
        tools = TurnTools(specs=specs, ctx=self.context(workflow, state, actor),
                          settings=workflow.tool_settings or ToolSettings(), voice=state.channel == "voice",
                          sessions=self.sessions, client_id=state.client_id, agent_id=state.agent_id,
                          _media_reserved=len(state.progress.carry_media))
        # Sumidero solo en los canales que muestran imagenes y videos (voz y workflows: None, no descargan).
        if S.channel_shows_media(state.channel) and state.client_id:
            from ..services.media_store import StoreSink, carried_shas
            carried: dict[str, str] = {}
            if state.progress.carry_media and self.sessions is not None:
                try:
                    with self.sessions() as s:
                        carried = carried_shas(s, state.client_id, state.progress.carry_media)
                except Exception:
                    logger.exception("media: no se pudieron leer los medios llevados del turno")
            tools.ctx.media = StoreSink(
                sessions=self.sessions, client_id=state.client_id, conversation_id=state.conversation_id,
                turn=1 + sum(m.role == "user" for m in state.messages),
                reserve=tools.reserve_media, media_ids=tools.media, carried=carried)
        return tools

    def workflow_spec(self, state: ConversationState, slug: str, key: str) -> ToolSpec | None:
        """La herramienta de un workflow, siempre del cliente de la conversacion. None si no se puede ejecutar:
        borrada, invalida o, en el post-call, editada despues a algo sin Idempotency-Key (code o GET)."""
        if self.sessions is None or not state.client_id:
            return None
        from ..models import ClientTool
        from ..services import tools as tools_service
        with self.sessions() as s:
            row = s.scalar(select(ClientTool).where(ClientTool.client_id == state.client_id, ClientTool.slug == slug))
            if row is None:
                return None
            try:
                spec = tools_service.spec_of(row, tools_service.credentials_map(s, state.client_id))
            except ValueError:      # ValidationError de pydantic es un ValueError
                logger.warning("tools: definicion invalida de %s (cliente %s)", slug, state.client_id)
                return None
        if key == "post_call" and (spec.type != "http" or spec.tool.http.method == "GET"):
            return None
        return spec

    async def run_workflow(self, workflow: Workflow, state: ConversationState, slug: str, actor: str | None,
                           key: str, *, emit: bool = True) -> ToolResult:
        """Una herramienta de workflow (`key`: pre_call o post_call), sin parametros del modelo. Idempotency-Key
        fija: <conversacion>:<key>. Deja la fila en tool_runs y el evento workflow.<key> (`emit`), con metadatos:
        la respuesta no va a mensajes, traza ni eventos, y su error se reemplaza por workflow_error. error
        "not_executable": no se llamo a nada."""
        spec = self.workflow_spec(state, slug, key)
        if spec is None:
            result = ToolResult(ok=False, error=NOT_EXECUTABLE)
        else:
            ctx = self.context(workflow, state, actor)
            # Solo el post-call trae los mensajes; el resto (pre-call y turnos) ve la lista vacia.
            if key == "post_call":
                ctx.messages = public_messages(state)
            result = await run(spec, {}, ctx, key)
            if not result.ok:
                result.error = workflow_error(result)
            record_run(self.sessions, spec, result, result.ms, client_id=state.client_id,
                       agent_id=state.agent_id, conversation_id=state.conversation_id)
        if emit:
            self._workflow_event(state, slug, key, result)
        return result

    def _workflow_event(self, state: ConversationState, slug: str, key: str, result: ToolResult) -> None:
        if self.sessions is None or not state.client_id:
            return
        from ..services import events
        try:
            with self.sessions() as s:
                events.record(s, state.client_id, f"workflow.{key}", conversation_id=state.conversation_id,
                              **workflow_event_data(slug, result))
                s.commit()
        except Exception:
            logger.exception("tools: no se pudo registrar el evento de %s", slug)


@dataclass
class TurnTools:
    """Las herramientas de un turno: las define para el LLM y ejecuta lo que pide."""
    specs: list[ToolSpec]
    ctx: ToolContext
    settings: ToolSettings
    voice: bool = True
    trace: list[dict] = field(default_factory=list)
    calls: int = 0              # herramientas ejecutadas en el turno (el respaldo de BYOK no repite el turno)
    # Lo que guardo cada una con assign, en orden: (slug, valores, ocultas), para las variables de la conversacion.
    assigned: list[tuple[str, dict, set[str]]] = field(default_factory=list)
    # Ids de los medios guardados en el turno, en orden (fila de conversation_media); el motor los pone en la
    # respuesta. El tope de 5 es del turno entre todas las llamadas, reservado sin await entre chequeo y suma.
    media: list[str] = field(default_factory=list)
    _media_reserved: int = 0
    _media_lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)
    # Para registrar cada ejecucion en tool_runs (reportes del admin, docs/features/REPORTES.md).
    sessions: object = None
    client_id: str | None = None
    agent_id: str | None = None

    @property
    def by_name(self) -> dict[str, ToolSpec]:
        return {s.slug: s for s in self.specs}

    @property
    def shows_media(self) -> bool:
        return S.channel_shows_media(self.ctx.channel)

    def openai_tools(self) -> list[dict]:
        return [S.openai_tool(s.slug, s.tool, shows_media=self.shows_media) for s in self.specs]

    @property
    def max_rounds(self) -> int:
        return self.settings.max_calls_per_turn

    def reserve_media(self, n: int) -> int:
        """Reserva lugares del tope de 5 medios por turno, entre todas las llamadas (las corren en paralelo)."""
        from ..services.media_store import MAX_MEDIA_PER_TURN
        with self._media_lock:
            take = max(0, min(int(n), MAX_MEDIA_PER_TURN - self._media_reserved))
            self._media_reserved += take
            return take

    async def _one(self, call_id: str, name: str, raw_args: str, on_message: Callable[[str], None] | None) -> str:
        spec = self.by_name.get(name)
        started = time.perf_counter()
        if spec is None:
            # No se ejecuta nada: el modelo recibe el error y la vuelta cuenta contra max_rounds.
            self.trace.append(platform_tools.unavailable([name]))
            return not_found(name)
        try:
            args = json.loads(raw_args or "{}")
        except ValueError:
            args = raw_args
        result: ToolResult = await run(spec, args, self.ctx, call_id)
        ms = round((time.perf_counter() - started) * 1000)
        if not result.ok and spec.messages.failed and on_message is not None and self.voice:
            on_message(spec.messages.failed)
        self.trace.append({"kind": "herramienta", "input": f"{spec.slug} {json.dumps(args, ensure_ascii=False)}",
                           "ms": ms, "output": result.llm,
                           "tool": {"slug": spec.slug, "type": spec.type, "revision": spec.revision,
                                    **result.trace()}})
        self._record(spec, result, ms)
        if result.assigned:
            self.assigned.append((spec.slug, dict(result.assigned), set(result.hidden)))
        return result.llm

    def _record(self, spec: ToolSpec, result: ToolResult, ms: int) -> None:
        record_run(self.sessions, spec, result, ms, client_id=self.client_id, agent_id=self.agent_id,
                   conversation_id=self.ctx.conversation_id)

    async def execute(self, calls: list[dict], on_message: Callable[[str], None] | None,
                      spoke: bool) -> list[tuple[str, str]]:
        """calls: [{id, name, arguments}]. Corre en paralelo; dice la frase de inicio de la primera que la tenga
        (si el modelo no hablo en esta vuelta) y la de demora. Devuelve [(id, resultado para el modelo)]."""
        self.calls += len(calls)
        specs = [self.by_name.get(c["name"]) for c in calls]
        if on_message is not None and self.voice and not spoke:
            if starts := [s.messages.start for s in specs if s is not None and s.messages.start]:
                on_message(starts[0])
        tasks = [asyncio.ensure_future(self._one(c["id"], c["name"], c["arguments"], on_message)) for c in calls]
        delays = [s.messages.delayed for s in specs if s is not None and s.messages.delayed]
        if delays and on_message is not None and self.voice:
            delayed = min(delays, key=lambda d: d.after_ms)
            done, _ = await asyncio.wait(tasks, timeout=delayed.after_ms / 1000)
            if len(done) < len(tasks):
                on_message(delayed.text)
        results = await asyncio.gather(*tasks)
        return [(c["id"], r) for c, r in zip(calls, results)]
