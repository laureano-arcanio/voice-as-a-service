"""ModelSpec y Dialect (app/llm/spec.py): el pedido sale de las capacidades declaradas, no del proveedor."""
from app.config import settings
from app.conversation.models import Generation
from app.llm.client import LLMClient
from app.llm.spec import EFFORT, LOCAL, NONE, Dialect, ModelSpec, Server, byok_dialect, env_spec


def spec(dialect: Dialect, **kw) -> ModelSpec:
    return ModelSpec(Server("http://srv:8000/v1", "k"), "org/m", dialect, **kw)


def test_env_spec_from_settings(monkeypatch):
    for name, value in (("llm_temperature", 0.6), ("llm_top_p", None), ("llm_top_k", 40), ("llm_min_p", 0.05),
                        ("llm_thinking", True), ("llm_thinking_budget", 64)):
        monkeypatch.setattr(settings, name, value)
    s = env_spec()
    assert s.dialect is LOCAL and s.label == "local" and s.server.base_url == settings.vllm_llm_base_url
    assert s.defaults == {"temperature": 0.6, "top_k": 40, "min_p": 0.05, "enable_thinking": True}
    assert s.thinking_defaults == {"temperature": 0.6, "top_k": 40, "min_p": 0.05, "thinking_token_budget": 64}


def test_thinking_defaults_apply_only_when_reasoning_is_on():
    """Cada modo trae su juego de generacion; el agente lo pisa."""
    s = spec(LOCAL, defaults={"temperature": 0.7, "enable_thinking": False},
             thinking_defaults={"temperature": 1.0, "top_k": 20, "thinking_token_budget": 512})
    off = LLMClient(s)
    assert off.options == {"temperature": 0.7, "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    on = LLMClient(s, generation=Generation(params={"enable_thinking": True, "top_k": 5}))
    assert on.options == {"temperature": 1.0, "extra_body": {
        "top_k": 5, "chat_template_kwargs": {"enable_thinking": True}, "thinking_token_budget": 512}}


def test_effort_dialect_sends_reasoning_effort_in_the_body():
    s = spec(Dialect(params=frozenset({"temperature", "reasoning_effort", "enable_thinking"}), reasoning=EFFORT),
             defaults={"temperature": 0.3}, thinking_defaults={"temperature": 0.3, "reasoning_effort": "low"})
    assert LLMClient(s).options == {"temperature": 0.3}
    on = LLMClient(s, generation=Generation(params={"enable_thinking": True}))
    assert on.options == {"temperature": 0.3, "reasoning_effort": "low"}


def test_without_reasoning_enable_thinking_changes_nothing():
    s = spec(Dialect(params=frozenset({"temperature", "enable_thinking"}), reasoning=NONE),
             defaults={"temperature": 0.3}, thinking_defaults={"temperature": 1.5})
    assert LLMClient(s, generation=Generation(params={"enable_thinking": True})).options == {"temperature": 0.3}


def test_model_max_tokens_is_the_last_layer():
    s = spec(Dialect(params=frozenset({"max_tokens"})), defaults={"max_tokens": 900})
    assert LLMClient(s)._limit() == {"max_tokens": 900}
    assert LLMClient(s)._limit(200) == {"max_tokens": 200}
    assert LLMClient(s, generation=Generation(params={"max_tokens": 50}))._limit(200) == {"max_tokens": 50}


def test_provider_only_if_the_dialect_accepts_it():
    provider = {"only": ["x"], "allow_fallbacks": False, "require_parameters": True}
    assert "extra_body" not in LLMClient(spec(byok_dialect("openai_compatible", "https://x"),
                                              provider=provider)).options
    routed = LLMClient(spec(byok_dialect("openrouter", "https://x"), provider=provider))
    assert routed.options == {"extra_body": {"provider": provider}}
