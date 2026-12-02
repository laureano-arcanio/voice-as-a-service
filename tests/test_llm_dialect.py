"""Dorados del pedido al LLM: los kwargs exactos que recibe `chat.completions.create` y con que se arma el SDK
(reintentos, timeout, headers), para el servidor propio y cada conexion BYOK, por los caminos de produccion
(resolver, prueba de conexion). Un cambio en estos valores cambia lo que le llega al proveedor."""
import asyncio
from types import SimpleNamespace

import pytest

from app.agents.templates import load_reference
from app.config import settings
from app.conversation.models import ConversationState, LlmStage, Message
from app.llm import client as client_module
from app.llm.resolver import ConnectionData, LLMResolver, platform_defaults
from app.services import llm_connections
from tests.golden_llm import local_client

AFFINITY = {"X-Atentina-Conversation-Id": "c1"}
OR_HEADERS = {"HTTP-Referer": "https://atentina.com.ar", "X-Title": "Atentina"}


class FakeSDK:
    """AsyncOpenAI simulado: guarda con que se construyo y cada pedido (sin messages ni tools)."""
    instances: list = []

    def __init__(self, **kwargs):
        self.init = kwargs
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        FakeSDK.instances.append(self)

    async def _create(self, **kwargs):
        assert kwargs.pop("messages")
        tools = kwargs.pop("tools", None)
        if tools is not None:
            kwargs["tools"] = sorted(t["function"]["name"] for t in tools)
        if "response_format" in kwargs:
            kwargs["response_format"] = kwargs["response_format"]["json_schema"]["name"]
        self.requests.append(kwargs)
        content = '{"fields": {}}' if kwargs.get("response_format") == "extraction" else '{"ok": true}'
        if kwargs.get("stream"):
            return self._chunks()
        message = SimpleNamespace(content=content, tool_calls=None, reasoning_content=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)

    @staticmethod
    async def _chunks():
        delta = SimpleNamespace(content="Hola", tool_calls=None, reasoning_content=None)
        yield SimpleNamespace(choices=[SimpleNamespace(delta=delta)], usage=None)


@pytest.fixture(autouse=True)
def sdk(monkeypatch):
    FakeSDK.instances = []
    monkeypatch.setattr(client_module, "AsyncOpenAI", FakeSDK)
    for name, value in (("llm_temperature", 0.7), ("llm_top_p", 0.8), ("llm_top_k", 20), ("llm_min_p", None),
                        ("llm_thinking", False), ("llm_thinking_budget", 128),
                        ("vllm_llm_base_url", "http://vllm-llm:8000/v1"), ("vllm_api_key", "kv"),
                        ("vllm_llm_model", "org/modelo")):
        monkeypatch.setattr(settings, name, value)


WORKFLOW = load_reference("sales_discovery")


def state():
    return ConversationState(conversation_id="c1", agent_id="a", fields={},
                             messages=[Message(role="assistant", text="Hola")])


def run(llm, *, stream=False):
    """converse, extract y structured como los usan el motor y el resumen de derivacion. Devuelve los pedidos."""
    on_message = (lambda _t: None) if stream else None
    asyncio.run(llm.converse(WORKFLOW, state(), "hola", on_message=on_message))
    asyncio.run(llm.extract(WORKFLOW, state()))
    asyncio.run(llm.structured([{"role": "user", "content": "x"}], {"type": "object"}, "resumen",
                               thinking=False, max_tokens=200))
    return llm.client.requests


def tool_names(llm):
    return llm.client.requests[0]["tools"]


# --- Servidor propio ------------------------------------------------------------------------

LOCAL_SAMPLING = {"temperature": 0.7, "top_p": 0.8}
LOCAL_EXTRA_OFF = {"top_k": 20, "chat_template_kwargs": {"enable_thinking": False}}


def test_local_base_client():
    llm = local_client()
    reqs = run(llm)
    assert llm.client.init == {"base_url": "http://vllm-llm:8000/v1", "api_key": "kv", "timeout": 30,
                               "default_headers": None, "max_retries": 2}
    assert reqs == [
        {"model": "org/modelo", "tools": tool_names(llm), "tool_choice": "auto", **LOCAL_SAMPLING,
         "extra_body": LOCAL_EXTRA_OFF, "extra_headers": AFFINITY},
        {"model": "org/modelo", "response_format": "extraction", **LOCAL_SAMPLING,
         "extra_body": LOCAL_EXTRA_OFF, "extra_headers": AFFINITY},
        {"model": "org/modelo", "response_format": "resumen", "max_tokens": 200, **LOCAL_SAMPLING,
         "extra_body": LOCAL_EXTRA_OFF},
    ]
    assert llm.label == "local" and llm.model == "org/modelo"


def test_local_stream_asks_for_usage():
    llm = LLMResolver(local_client(), sessions=None)._local({}, platform_defaults())
    asyncio.run(llm.converse(WORKFLOW, state(), "hola", on_message=lambda _t: None))
    assert llm.client.requests == [
        {"model": "org/modelo", "tools": tool_names(llm), "tool_choice": "auto", **LOCAL_SAMPLING,
         "extra_body": LOCAL_EXTRA_OFF, "extra_headers": AFFINITY, "stream": True,
         "stream_options": {"include_usage": True}}]


def test_local_with_agent_generation():
    """La generacion del agente pisa el muestreo del .env; enable_thinking del agente gana sobre el thinking=False
    del pedido; reasoning_effort no es del servidor propio y se descarta."""
    gen = {"temperature": 0.2, "top_p": 0.5, "top_k": 5, "min_p": 0.1, "enable_thinking": True,
           "thinking_token_budget": 300, "max_tokens": 123, "reasoning_effort": "high"}
    llm = LLMResolver(local_client(), sessions=None)._local(gen, platform_defaults())
    reqs = run(llm)
    extra = {"top_k": 5, "min_p": 0.1, "chat_template_kwargs": {"enable_thinking": True},
             "thinking_token_budget": 300}
    assert reqs == [
        {"model": "org/modelo", "tools": tool_names(llm), "tool_choice": "auto", "max_tokens": 123,
         "temperature": 0.2, "top_p": 0.5, "extra_body": extra, "extra_headers": AFFINITY},
        {"model": "org/modelo", "response_format": "extraction", "max_tokens": 123, "temperature": 0.2,
         "top_p": 0.5, "extra_body": extra, "extra_headers": AFFINITY},
        {"model": "org/modelo", "response_format": "resumen", "max_tokens": 123, "temperature": 0.2,
         "top_p": 0.5, "extra_body": extra},
    ]
    assert llm.client.init["max_retries"] == 2


def test_local_platform_thinking_and_request_override():
    """Razonamiento de la plataforma (LLM_THINKING): con su tope; structured(thinking=False) lo apaga."""
    llm = local_client().derive(thinking=True, thinking_budget=50)
    reqs = run(llm)
    on = {"top_k": 20, "chat_template_kwargs": {"enable_thinking": True}, "thinking_token_budget": 50}
    assert reqs[0]["extra_body"] == on and reqs[1]["extra_body"] == on
    assert reqs[2]["extra_body"] == LOCAL_EXTRA_OFF


def test_local_without_configured_sampling(monkeypatch):
    for name in ("llm_temperature", "llm_top_p", "llm_top_k"):
        monkeypatch.setattr(settings, name, None)
    llm = local_client()
    reqs = run(llm)
    assert reqs[0] == {"model": "org/modelo", "tools": tool_names(llm), "tool_choice": "auto",
                       "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
                       "extra_headers": AFFINITY}


# --- Conexiones BYOK (resolver) --------------------------------------------------------------

def byok(kind: str, base_url: str, gen: dict, provider: dict | None = None, model: str = "vendor/m"):
    data = ConnectionData(id=f"c-{kind}", client_id="acme", kind=kind, base_url=base_url, api_key="sk",
                          json_mode="json_schema", stamp=0.0)
    stage = LlmStage(from_turn=1, connection="c1", model=model, provider=provider)
    return LLMResolver(local=object(), sessions=None)._client(data, stage, gen, {"max_tokens": None})


EXTERNAL_GEN = {"temperature": 0.2, "top_p": 0.5, "top_k": 5, "min_p": 0.1, "enable_thinking": True,
                "thinking_token_budget": 300, "reasoning_effort": "high", "max_tokens": 100}
EXTERNAL_OPTS = {"temperature": 0.2, "top_p": 0.5, "reasoning_effort": "high"}


def test_openai_compatible():
    llm = byok("openai_compatible", "https://x.example/v1", EXTERNAL_GEN)
    reqs = run(llm)
    assert llm.client.init == {"base_url": "https://x.example/v1", "api_key": "sk", "timeout": 20,
                               "default_headers": None, "max_retries": 0}
    assert reqs == [
        {"model": "vendor/m", "tools": tool_names(llm), "tool_choice": "auto", "max_tokens": 100, **EXTERNAL_OPTS},
        {"model": "vendor/m", "response_format": "extraction", "max_tokens": 100, **EXTERNAL_OPTS},
        {"model": "vendor/m", "response_format": "resumen", "max_tokens": 100, **EXTERNAL_OPTS},
    ]
    assert llm.label == "openai_compatible:vendor/m"


def test_api_openai_com_uses_max_completion_tokens():
    llm = byok("openai_compatible", "https://api.openai.com/v1", {}, model="gpt-x")
    reqs = run(llm)
    assert reqs == [
        {"model": "gpt-x", "tools": tool_names(llm), "tool_choice": "auto"},
        {"model": "gpt-x", "response_format": "extraction"},
        {"model": "gpt-x", "response_format": "resumen", "max_completion_tokens": 200},
    ]


def test_openrouter_with_provider():
    provider = {"only": ["nebius/fp4"], "allow_fallbacks": False}
    llm = byok("openrouter", "https://openrouter.ai/api/v1", EXTERNAL_GEN, provider=provider)
    reqs = run(llm)
    assert llm.client.init == {"base_url": "https://openrouter.ai/api/v1", "api_key": "sk", "timeout": 20,
                               "default_headers": OR_HEADERS, "max_retries": 0}
    body = {"provider": {"only": ["nebius/fp4"], "allow_fallbacks": False, "require_parameters": True}}
    assert reqs == [
        {"model": "vendor/m", "tools": tool_names(llm), "tool_choice": "auto", "max_tokens": 100, **EXTERNAL_OPTS,
         "extra_body": body},
        {"model": "vendor/m", "response_format": "extraction", "max_tokens": 100, **EXTERNAL_OPTS,
         "extra_body": body},
        {"model": "vendor/m", "response_format": "resumen", "max_tokens": 100, **EXTERNAL_OPTS, "extra_body": body},
    ]


def test_openrouter_without_provider():
    llm = byok("openrouter", "https://openrouter.ai/api/v1", {"temperature": 0.3})
    reqs = run(llm)
    assert reqs == [
        {"model": "vendor/m", "tools": tool_names(llm), "tool_choice": "auto", "temperature": 0.3},
        {"model": "vendor/m", "response_format": "extraction", "temperature": 0.3},
        {"model": "vendor/m", "response_format": "resumen", "max_tokens": 200, "temperature": 0.3},
    ]


# --- Prueba de una conexion ------------------------------------------------------------------

@pytest.mark.parametrize("kind,base_url,headers,tokens", [
    ("openai_compatible", "https://x.example/v1", None, "max_tokens"),
    ("openai_compatible", "https://api.openai.com/v1", None, "max_completion_tokens"),
    ("openrouter", "https://openrouter.ai/api/v1", OR_HEADERS, "max_tokens"),
])
def test_connection_probe_request(monkeypatch, kind, base_url, headers, tokens):
    monkeypatch.setattr(llm_connections.crypto, "decrypt", lambda _enc: "sk")
    row = SimpleNamespace(kind=kind, base_url=base_url, api_key_enc="enc", default_model="m", json_mode="json_schema")
    llm = llm_connections._client(row, "m")
    asyncio.run(llm.structured([{"role": "user", "content": "x"}], {"type": "object"}, "test", max_tokens=2048))
    assert llm.client.init == {"base_url": base_url, "api_key": "sk", "timeout": 20, "default_headers": headers,
                               "max_retries": 0}
    assert llm.client.requests == [{"model": "m", "response_format": "test", tokens: 2048}]
