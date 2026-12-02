"""Que modelo atiende y como se le habla (docs/features/LLM_CONEXIONES.md, "Hiperparametros").

`ModelSpec` es un modelo servido por un servidor compatible con la API de OpenAI: el servidor (URL, key,
headers, timeout), el id del modelo en ese servidor, su `Dialect` y la generacion por defecto sin y con
razonamiento. `Dialect` declara lo que acepta el servidor; `LLMClient` (app/llm/client.py) arma el pedido
solo con eso, sin saber de que proveedor o familia de modelo se trata.

`env_spec()` es el modelo propio del .env (VLLM_LLM_*, VLLM_API_KEY, LLM_*); `byok_spec()`, el de una conexion
de un cliente (openai_compatible u openrouter).
"""
from dataclasses import dataclass, field

from ..config import settings
from . import params as llm_params

# Como se pide el razonamiento.
TEMPLATE = "template"   # chat_template_kwargs.enable_thinking (+ thinking_token_budget) en extra_body
EFFORT = "effort"       # reasoning_effort en el body
NONE = "none"           # no se pide: enable_thinking no cambia nada

OPENROUTER_URL = "https://openrouter.ai/api/v1"
OPENROUTER_HEADERS = {"HTTP-Referer": "https://atentina.com.ar", "X-Title": "Atentina"}


def accepted(kind: str) -> frozenset[str]:
    """Los parametros del catalogo (app/llm/params.py) que acepta ese tipo de servidor."""
    return frozenset(p.name for p in llm_params.for_provider(kind))


@dataclass(frozen=True)
class Dialect:
    """Lo que acepta el servidor. Un parametro que no esta en `params` se descarta del pedido."""
    params: frozenset[str]
    reasoning: str = NONE
    # Header X-Atentina-Conversation-Id: el balanceador del servidor propio (deploy/llm-lb/haproxy.cfg) manda
    # todos los turnos de una conversacion a la misma replica, que tiene el historial en su prefix cache.
    affinity: bool = False
    # Reintentos del SDK. Un externo con respaldo no reintenta: el turno lo contesta el propio.
    retries: int = 0
    # Acepta el enrutado a proveedores (OpenRouter, app/llm/openrouter.py) en extra_body.
    provider: bool = False
    # El nombre del tope de salida: OpenAI pide max_completion_tokens (sus razonadores rechazan max_tokens).
    tokens_field: str = "max_tokens"


@dataclass(frozen=True)
class Server:
    base_url: str
    api_key: str
    headers: dict | None = None
    timeout: float = 30


@dataclass(frozen=True)
class ModelSpec:
    server: Server
    model: str              # el id del modelo en el servidor
    dialect: Dialect
    # Generacion por defecto sin razonamiento y con razonamiento (si enable_thinking queda prendido); el agente y
    # la etapa la pisan (app/llm/params.py, merge).
    defaults: dict = field(default_factory=dict)
    thinking_defaults: dict = field(default_factory=dict)
    provider: dict | None = None    # enrutado fijo a proveedores de OpenRouter (solo si dialect.provider)
    label: str = ""


LOCAL = Dialect(params=accepted(llm_params.VLLM), reasoning=TEMPLATE, affinity=True, retries=2)


def env_spec() -> ModelSpec:
    """El LLM propio del .env. El muestreo es el de la configuracion del modelo (LLM_TEMPERATURE, LLM_TOP_P,
    LLM_TOP_K, LLM_MIN_P); lo no definido no se manda y rige el del servidor (vLLM toma el generation_config del
    modelo). El razonamiento, LLM_THINKING con tope LLM_THINKING_BUDGET."""
    sampling = {k: v for k, v in (("temperature", settings.llm_temperature), ("top_p", settings.llm_top_p),
                                  ("top_k", settings.llm_top_k), ("min_p", settings.llm_min_p)) if v is not None}
    return ModelSpec(Server(settings.vllm_llm_base_url, settings.vllm_api_key), settings.vllm_llm_model, LOCAL,
                     defaults={**sampling, "enable_thinking": settings.llm_thinking},
                     thinking_defaults={**sampling, "thinking_token_budget": settings.llm_thinking_budget},
                     label="local")


def byok_dialect(kind: str, base_url: str) -> Dialect:
    """Una conexion de un cliente (openai_compatible u openrouter): solo los parametros de la API OpenAI, sin
    afinidad ni reintentos."""
    return Dialect(params=accepted(kind), reasoning=EFFORT, provider=kind == llm_params.OPENROUTER,
                   tokens_field="max_completion_tokens" if "api.openai.com" in base_url else "max_tokens")


def byok_spec(kind: str, base_url: str, api_key: str, model: str, *, timeout: float,
              provider: dict | None = None) -> ModelSpec:
    headers = OPENROUTER_HEADERS if kind == llm_params.OPENROUTER else None
    return ModelSpec(Server(base_url, api_key, headers, timeout), model, byok_dialect(kind, base_url),
                     provider=provider, label=f"{kind}:{model}")
