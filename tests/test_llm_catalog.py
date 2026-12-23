"""Catalogo de modelos de Atentina (app/llm/catalog.py) y el resolver sobre el."""
from app.agents.templates import reference_data
from app.config import settings
from app.conversation.models import Workflow
from app.llm.catalog import (
    DEFAULT_EMBEDDING_SLUG,
    DEFAULT_SLUG,
    EmbeddingSpec,
    EnvCatalog,
    ModelCatalog,
    env_embedding_spec,
)
from app.llm.client import LLMClient
from app.llm.resolver import LLMResolver
from app.llm.spec import LOCAL, OPENROUTER_HEADERS, ModelSpec, Server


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


def test_env_catalog_embeddings_default(monkeypatch):
    monkeypatch.setattr(settings, "embeddings_url", "https://openrouter.ai/api/v1")
    monkeypatch.setattr(settings, "embeddings_api_key", "sk-or-v1-emb-1234")
    monkeypatch.setattr(settings, "embeddings_model", "qwen/qwen3-embedding-8b")
    monkeypatch.setattr(settings, "embeddings_query_prefix", "Instruct: x\nQuery: ")
    catalog = EnvCatalog()
    spec = catalog.embedding_default()
    assert isinstance(spec, EmbeddingSpec)
    assert (spec.slug, spec.model, spec.url, spec.query_prefix, spec.key) == (
        DEFAULT_EMBEDDING_SLUG, "qwen/qwen3-embedding-8b", "https://openrouter.ai/api/v1",
        "Instruct: x\nQuery: ", "sk-or-v1-emb-1234")
    assert spec.headers == OPENROUTER_HEADERS and "sk-or-v1-emb-1234" not in repr(spec)
    assert DEFAULT_EMBEDDING_SLUG in catalog.embedding_entries()
    assert catalog.embedding_access("cualquiera").allowed is True
    assert catalog.embedding_access("cualquiera").key is None          # la global
    # El chat no lo ve: default/entries/get son solo chat.
    assert DEFAULT_EMBEDDING_SLUG not in catalog.entries() and catalog.get(DEFAULT_EMBEDDING_SLUG) is None
    stamp = catalog.embedding_stamp
    monkeypatch.setattr(settings, "embeddings_model", "otro/modelo")
    assert catalog.embedding_stamp != stamp and catalog.embedding_default().model == "otro/modelo"
    # Sin key no hay default de embeddings.
    monkeypatch.setattr(settings, "embeddings_api_key", "")
    assert env_embedding_spec() is None and catalog.embedding_default() is None
    assert catalog.embedding_access("cualquiera").allowed is False
    assert catalog.embedding_entries() == {}
