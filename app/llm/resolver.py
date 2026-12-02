"""Que LLM atiende cada turno y la extraccion (docs/features/LLM_CONEXIONES.md).

`Workflow.llm` (LlmPlan) define etapas por turno del usuario; cada una usa el modelo de la plataforma (el
default del catalogo, app/llm/catalog.py), un modelo de Atentina por slug (GET /api/v1/llm/models) o una
conexion del cliente (llm_connections: proveedor externo, su key cifrada y el modelo). La extraccion usa la
etapa del turno o, con `Analysis.llm`, su propio modelo (`for_analysis`). El resolver devuelve, por tramo, un
objeto con los cuatro metodos de LLMClient:

- sin connection ni model, o etapa sin nada: el LLMClient del modelo de la plataforma, tal cual;
- un modelo de Atentina por slug: su LLMClient (cacheado por slug, stamp, generacion y key), con la key del
  cliente si tiene una propia en ese servidor (`catalog.access`) y la traza
  `provider: "atentina", model: <slug>`. Inexistente, deshabilitado, no disponible para el cliente o con la key
  ilegible, lo contesta el default siempre (lo rompio Atentina, no el cliente), con el motivo en la traza;
- etapa externa: `TurnLLM`, que ante un error del proveedor contesta con el de la plataforma
  (fallback_local) salvo que ya haya empezado a hablar (en voz, repetir la frase sonaria doble).
  Despues de BREAKER_FAILS errores del servicio seguidos de una conexion, modelo y proveedores
  fijados (breaker_key), los saltea BREAKER_SECONDS; los errores del pedido no cuentan.
"""
import asyncio
import logging
import threading
import time
from dataclasses import dataclass, replace

from sqlalchemy.orm import Session, sessionmaker

from ..conversation.models import Generation, LlmStage, LlmTarget, Workflow
from ..models import LlmConnection
from ..whatsapp import crypto
from . import params as llm_params
from .anthropic_client import AnthropicClient
from .catalog import ModelCatalog, get_catalog
from .client import LLMClient
from .openrouter import provider_body
from .spec import byok_spec

logger = logging.getLogger(__name__)

CACHE_SECONDS = 30          # una conexion revocada o editada deja de usarse en a lo sumo esto
BREAKER_FAILS = 3
BREAKER_SECONDS = 30
EXTERNAL_TIMEOUT = 20       # un turno de voz no espera mas a un proveedor
ATENTINA = "atentina"       # provider de la traza cuando contesta un modelo del catalogo por slug


class LlmUnavailable(Exception):
    """La conexion del turno no se puede usar y el agente no tiene fallback al servidor propio."""


@dataclass(frozen=True)
class ConnectionData:
    id: str
    client_id: str
    kind: str
    base_url: str
    api_key: str
    json_mode: str
    stamp: float            # updated_at: invalida el cliente cacheado al editar la conexion


def breaker_key(connection_id: str, stage: LlmTarget) -> str:
    """La llave del circuito: quien atiende (conexion, modelo y proveedores fijados en la etapa)."""
    tags = ",".join(sorted(stage.provider.only)) if stage.provider else ""
    return f"{connection_id}|{stage.model or ''}|{tags}"


def atentina_key(slug: str, client_id: str | None, own_key: bool = False) -> str:
    """La llave del circuito de un modelo de Atentina: la key que llega a su limite no corta el modelo a los
    demas clientes. Con key propia es la del cliente; con la global del servidor, `global` (es la misma key para
    todos los que la usan)."""
    who = f"client:{client_id}" if own_key else "global"
    return f"{ATENTINA}:{slug}|{who}"


def counts_for_breaker(e: Exception) -> bool:
    """Si el error cuenta para abrir el circuito: los del servicio, no los del pedido.
    Un 400/404/409/413/422 es de un agente (modelo invalido, parametros, herramientas, contexto) y es rapido;
    sin codigo (timeout, conexion, RuntimeError, refusal de Anthropic) o 401/403/408/429/>=500 es del servicio."""
    status = getattr(e, "status_code", None)
    return status is None or status in (401, 403, 408, 429) or status >= 500


class Breaker:
    """Corta un (conexion, modelo, proveedores fijados) que falla seguido: la llave es `breaker_key`.
    Solo cuentan los errores del servicio (`counts_for_breaker`): un 400 de un agente no saltea al resto."""

    def __init__(self) -> None:
        self._fails: dict[str, int] = {}
        self._open_until: dict[str, float] = {}

    def is_open(self, key: str) -> bool:
        until = self._open_until.get(key)
        if until is None:
            return False
        if time.monotonic() >= until:
            self._open_until.pop(key, None)
            self._fails.pop(key, None)
            return False
        return True

    def failed(self, key: str) -> None:
        self._fails[key] = self._fails.get(key, 0) + 1
        if self._fails[key] >= BREAKER_FAILS:
            self._open_until[key] = time.monotonic() + BREAKER_SECONDS

    def ok(self, key: str) -> None:
        self._fails.pop(key, None)


class TurnLLM:
    """El LLM externo de un turno, con el propio de respaldo. Uno por turno: fell_back es de este turno."""

    def __init__(self, primary: LLMClient | None, local, fallback: bool, breaker: Breaker, key: str,
                 provider: str, model: str, reason: str = ""):
        self.primary, self.local, self.fallback, self.breaker, self.key = primary, local, fallback, breaker, key
        self.provider, self.model = provider, model
        self.label = f"{provider}:{model}"
        self.reason = reason
        self.fell_back = primary is None

    def info(self) -> dict:
        """Para la traza del turno (Message.llm): quien contesto de verdad."""
        if self.fell_back:
            return {"provider": "local", "model": getattr(self.local, "model", None),
                    "fallback_from": self.label, "fallback_reason": self.reason or None}
        return {"provider": self.provider, "model": self.model}

    async def _run(self, method: str, *args, **kwargs):
        fallback = getattr(self.local, method)
        if self.primary is None or (self.fallback and self.breaker.is_open(self.key)):
            self.fell_back = True
            self.reason = self.reason or "circuito abierto"
            return await fallback(*args, **kwargs)
        spoke = False
        primary_kwargs = dict(kwargs)
        if (on_message := kwargs.get("on_message")) is not None:
            def spoken(text: str) -> None:
                nonlocal spoke
                spoke = True
                on_message(text)
            primary_kwargs["on_message"] = spoken
        try:
            result = await getattr(self.primary, method)(*args, **primary_kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if counts_for_breaker(e):
                self.breaker.failed(self.key)
            logger.warning("llm %s fallo (%s): %s", self.label, method, e)
            # Si ya hablo o ya ejecuto una herramienta del cliente, el respaldo la repetiria.
            tools = kwargs.get("tools")
            if not self.fallback or spoke or (tools is not None and tools.calls):
                raise
            self.fell_back = True
            status = getattr(e, "status_code", None)
            self.reason = f"{type(e).__name__} {status}" if status is not None else type(e).__name__
            return await fallback(*args, **kwargs)
        self.breaker.ok(self.key)
        return result

    async def converse(self, *args, **kwargs):
        return await self._run("converse", *args, **kwargs)

    async def extract(self, *args, **kwargs):
        return await self._run("extract", *args, **kwargs)

    async def structured(self, *args, **kwargs):
        return await self._run("structured", *args, **kwargs)


def platform_defaults() -> dict:
    """Lo que la plataforma pisa del modelo cuando el agente no lo hace: nada. El razonamiento, su tope y el
    muestreo son los defaults de cada modelo del catalogo (ModelSpec.defaults y thinking_defaults)."""
    return {"thinking": None, "thinking_budget": None, "max_tokens": None}


def effective_generation(workflow: Workflow, stage: LlmStage | None) -> dict:
    """Los parametros del turno: agente (Workflow.generation) y etapa (LlmStage.generation)."""
    agent = workflow.generation.params if workflow.generation else {}
    over = stage.generation.params if stage and stage.generation else {}
    return llm_params.merge(agent, over)


class LLMResolver:
    def __init__(self, local=None, sessions: sessionmaker[Session] | None = None,
                 catalog: ModelCatalog | None = None):
        """catalog: los modelos de Atentina (por defecto el del proceso); su default contesta sin conexion y es
        el respaldo. local: solo tests, en lugar del default: un LLM falso (FakeLLM) se devuelve tal cual; un
        LLMClient, con la generacion del agente/etapa."""
        self.local = local
        self.sessions = sessions
        self.catalog = catalog or get_catalog()
        self.breaker = Breaker()
        self._lock = threading.Lock()
        self._connections: dict[str, tuple[float, ConnectionData | None]] = {}
        self._clients: dict[tuple, LLMClient | AnthropicClient] = {}
        self._locals: dict[tuple, LLMClient] = {}
        self._models: dict[tuple, LLMClient] = {}

    def for_turn(self, workflow: Workflow, turn: int, client_id: str | None):
        """El LLM del turno `turn` (1 = el primer mensaje del usuario) del agente."""
        plan = workflow.llm
        if plan is None:
            return self._local(effective_generation(workflow, None), platform_defaults())
        stage = plan.stage_for(turn)
        return self._resolve(stage, effective_generation(workflow, stage), client_id, plan.fallback_local)

    def for_analysis(self, workflow: Workflow, turn: int, client_id: str | None):
        """El LLM de la extraccion: `Analysis.llm` si esta (su modelo y su generacion, no la del agente) o, sin
        el, la etapa del turno que la lanza, como siempre."""
        target = workflow.analysis.llm if workflow.analysis is not None else None
        if target is None:
            return self.for_turn(workflow, turn, client_id)
        generation = target.generation.params if target.generation else {}
        return self._resolve(target, generation, client_id, True)

    def _resolve(self, target: LlmTarget, generation: dict, client_id: str | None, fallback: bool):
        """El cliente de un tramo (etapa o extraccion): modelo de Atentina o conexion del cliente."""
        defaults = platform_defaults()
        if target.connection is not None:
            return self._external(target, generation, defaults, client_id, fallback)
        if target.model is not None:
            return self._atentina(target.model, generation, defaults, client_id, fallback)
        return self._local(generation, defaults)

    def _external(self, stage: LlmTarget, generation: dict, defaults: dict, client_id: str | None,
                  fallback: bool):
        """La conexion del cliente del tramo, con el modelo de su proveedor."""
        data = self._connection(stage.connection)
        # El agente solo usa conexiones de su cliente: una definicion con el id de otro no sirve.
        if data is None or data.client_id != client_id:
            return self._unavailable(fallback, stage, generation, defaults,
                                     "conexion inexistente, revocada o de otro cliente")
        try:
            primary = self._client(data, stage, generation, defaults)
        except crypto.TokenKeyMissing as e:
            return self._unavailable(fallback, stage, generation, defaults, e.message)
        return TurnLLM(primary, self._local(generation, defaults), fallback, self.breaker,
                       breaker_key(data.id, stage), data.kind, stage.model or "")

    def _atentina(self, slug: str, generation: dict, defaults: dict, client_id: str | None, fallback: bool):
        """Un modelo del catalogo por slug. Si no existe, esta deshabilitado o no esta disponible para el
        cliente, contesta el default siempre: lo rompio Atentina, no el cliente."""
        spec = self.catalog.get(slug)
        if spec is None:
            reason = "modelo inexistente o deshabilitado"
        else:
            access = self.catalog.access(slug, client_id)
            if not access.allowed:
                reason = access.reason or "modelo no disponible para el cliente"
            else:
                own_key = access.key is not None
                if own_key:     # el cliente tiene su key en ese servidor
                    spec = replace(spec, server=replace(spec.server, api_key=access.key))
                primary = (self.local if self.local is not None and not hasattr(self.local, "derive")
                           else self._model_client(slug, spec, generation, defaults,
                                                   atentina_key(slug, client_id, own_key)))
                return TurnLLM(primary, self._local(generation, defaults), fallback, self.breaker,
                               atentina_key(slug, client_id, own_key), ATENTINA, slug)
        logger.error("modelo de Atentina %s no disponible: %s", slug, reason)
        return TurnLLM(None, self._local(generation, defaults), True, self.breaker,
                       atentina_key(slug, client_id, False), ATENTINA, slug, reason=reason)

    def _model_client(self, slug: str, spec, generation: dict, defaults: dict, circuit: str) -> LLMClient:
        """El LLMClient de un modelo del catalogo con los parametros del tramo y la key que le toca al cliente
        (cacheado por slug, stamp, generacion y llave del circuito: las opciones se hornean al construirlo)."""
        key = (slug, self.catalog.stamp, tuple(sorted(generation.items())), defaults["thinking"],
               defaults["thinking_budget"], defaults["max_tokens"], circuit)
        with self._lock:
            client = self._models.get(key)
            if client is None:
                if len(self._models) >= 64:
                    self._models.clear()
                client = LLMClient.of(spec, generation=Generation(params=generation),
                                      thinking=defaults["thinking"], thinking_budget=defaults["thinking_budget"],
                                      max_tokens=defaults["max_tokens"])
                self._models[key] = client
        return client

    def _local(self, generation: dict, defaults: dict) -> LLMClient:
        """El cliente del modelo de la plataforma con los parametros del agente/etapa, cacheado (el LLMClient
        hornea sus options al construirse: armar y cachear es lo unico seguro con varias conversaciones a la vez).
        La cache se invalida por el stamp del catalogo."""
        if self.local is not None and not hasattr(self.local, "derive"):    # FakeLLM: no aplica parametros
            return self.local
        stamp = None if self.local is not None else self.catalog.stamp
        key = (stamp, tuple(sorted(generation.items())), defaults["thinking"], defaults["thinking_budget"],
               defaults["max_tokens"])
        with self._lock:
            client = self._locals.get(key)
            if client is not None:
                return client
        options = {"generation": Generation(params=generation), "thinking": defaults["thinking"],
                   "thinking_budget": defaults["thinking_budget"], "max_tokens": defaults["max_tokens"]}
        if self.local is not None:
            client = self.local.derive(**options)
        else:
            client = LLMClient.of(self.catalog.default(), **options)
        with self._lock:
            if len(self._locals) >= 64:
                self._locals.clear()
            self._locals[key] = client
        return client

    def _unavailable(self, fallback: bool, stage: LlmTarget, generation: dict, defaults: dict, reason: str):
        logger.error("conexion %s no disponible: %s", stage.connection, reason)
        if not fallback:
            raise LlmUnavailable(reason)
        return TurnLLM(None, self._local(generation, defaults), True, self.breaker,
                       breaker_key(stage.connection or "", stage), "external", stage.model or "", reason=reason)

    def _connection(self, connection_id: str) -> ConnectionData | None:
        now = time.monotonic()
        with self._lock:
            cached = self._connections.get(connection_id)
            if cached and now - cached[0] < CACHE_SECONDS:
                return cached[1]
        with self.sessions() as s:
            row = s.get(LlmConnection, connection_id)
            data = None
            if row is not None and row.revoked_at is None:
                try:
                    key = crypto.decrypt(row.api_key_enc) or ""
                except crypto.TokenKeyMissing:
                    key = ""
                data = ConnectionData(row.id, row.client_id, row.kind, row.base_url, key, row.json_mode,
                                      row.updated_at.timestamp() if row.updated_at else 0.0)
        with self._lock:
            self._connections[connection_id] = (now, data)
        return data

    def _client(self, data: ConnectionData, stage: LlmTarget, generation: dict,
                defaults: dict) -> LLMClient | AnthropicClient:
        if not data.api_key:
            raise crypto.TokenKeyMissing("No se puede descifrar la API key de la conexion (WA_TOKEN_KEY)")
        # El enrutado a proveedores solo vale en OpenRouter (el guardado ya lo rechaza en otro kind);
        # openai_compatible y anthropic no lo mandan.
        provider = provider_body(stage.provider) if data.kind == "openrouter" else None
        provider_key = None if provider is None else (tuple(provider["only"]), provider["allow_fallbacks"],
                                                      provider["require_parameters"])
        cache_key = (data.id, data.stamp, stage.model, tuple(sorted(generation.items())), defaults["max_tokens"],
                     provider_key)
        with self._lock:
            client = self._clients.get(cache_key)
            if client is None:
                if len(self._clients) >= 64:
                    self._clients.clear()
                gen = Generation(params=generation)
                if data.kind == "anthropic":
                    client = AnthropicClient(data.api_key, stage.model or "",
                                             timeout=EXTERNAL_TIMEOUT, base_url=data.base_url, generation=gen,
                                             max_tokens=defaults["max_tokens"])
                else:
                    # Un externo solo usa los parametros de generation (los LLM_* son del propio).
                    spec = byok_spec(data.kind, data.base_url, data.api_key, stage.model or "",
                                     timeout=EXTERNAL_TIMEOUT, provider=provider)
                    client = LLMClient(spec, generation=gen, max_tokens=defaults["max_tokens"])
                self._clients[cache_key] = client
        return client
