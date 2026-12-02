"""Catalogo de modelos de Atentina (app/llm/catalog.py) y el resolver sobre el."""
from app.agents.templates import reference_data
from app.config import settings
from app.conversation.models import Workflow
from app.llm.catalog import DEFAULT_SLUG, EnvCatalog, ModelCatalog
from app.llm.client import LLMClient
from app.llm.resolver import LLMResolver
from app.llm.spec import LOCAL, ModelSpec, Server


class TwoModels(ModelCatalog):
    """Dos modelos falsos; `swap` cambia el default y el stamp."""

    def __init__(self):
        server = Server("http://srv:8000/v1", "k")
        self.models = {"a": ModelSpec(server, "org/a", LOCAL, defaults={"temperature": 0.3}),
                       "b": ModelSpec(server, "org/b", LOCAL, defaults={"temperature": 0.9})}
        self.current, self.version = "a", 1

    def default(self):
        return self.models[self.current]

    def get(self, slug):
        return self.models.get(slug)

    @property
    def stamp(self):
        return self.version

    def swap(self, slug):
        self.current, self.version = slug, self.version + 1


def workflow(**kw) -> Workflow:
    return Workflow.model_validate({**reference_data("sales_discovery"), **kw})


def test_resolver_uses_the_catalog_default_and_invalidates_by_stamp():
    catalog = TwoModels()
    resolver = LLMResolver(sessions=None, catalog=catalog)
    wf = workflow(generation={"params": {"top_p": 0.5}})
    first = resolver.for_turn(wf, 1, None)
    assert isinstance(first, LLMClient) and first.model == "org/a"
    assert first.options["temperature"] == 0.3 and first.options["top_p"] == 0.5
    assert resolver.for_turn(wf, 1, None) is first             # cacheado mientras el stamp no cambie
    catalog.swap("b")
    second = resolver.for_turn(wf, 1, None)
    assert second is not first and second.model == "org/b" and second.options["temperature"] == 0.9


def test_env_catalog_follows_the_settings(monkeypatch):
    monkeypatch.setattr(settings, "vllm_llm_model", "org/uno")
    catalog = EnvCatalog()
    stamp = catalog.stamp
    assert catalog.default().model == "org/uno" and catalog.get(DEFAULT_SLUG) == catalog.default()
    assert catalog.get("otro") is None
    assert catalog.stamp == stamp                               # sin cambios, mismo stamp
    monkeypatch.setattr(settings, "vllm_llm_model", "org/dos")
    assert catalog.stamp != stamp and catalog.default().model == "org/dos"


def test_test_llm_overrides_the_catalog():
    """local (tests): un LLM falso se devuelve tal cual, sin mirar el catalogo."""
    fake = object()
    resolver = LLMResolver(fake, None, TwoModels())
    assert resolver.for_turn(workflow(), 1, None) is fake


def test_derive_and_of_build_the_same_request():
    spec = ModelSpec(Server("http://srv:8000/v1", "k"), "org/a", LOCAL, defaults={"enable_thinking": False},
                     thinking_defaults={"thinking_token_budget": 10})
    a = LLMClient(spec).derive(thinking=True, thinking_budget=20)
    b = LLMClient.of(spec, thinking=True, thinking_budget=20)
    assert a.options == b.options == {"extra_body": {"chat_template_kwargs": {"enable_thinking": True},
                                                     "thinking_token_budget": 20}}
