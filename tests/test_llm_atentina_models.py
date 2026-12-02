"""Modelos de Atentina en el agente y modelo de la extraccion (docs/features/LLM_CONEXIONES.md).

El contrato del agente: una etapa sin `connection` y con `model` es un slug del catalogo; `analysis.llm` elige
el modelo de la extraccion. El resolver y el guardado lo validan, y un modelo que no esta lo contesta el default.
"""
import asyncio

from app.agents.templates import reference_data
from app.conversation.engine import ConversationEngine
from app.conversation.models import AgentTurn, Workflow
from app.llm.catalog import CatalogEntry, ModelCatalog, set_catalog
from app.llm.client import LLMClient
from app.llm.resolver import LLMResolver
from app.llm.spec import TEMPLATE, Dialect, ModelSpec, Server
from app.models import AgentTestCase

from .helpers import FakeLLM
from .test_api import V1, admin, client_user, make_client  # noqa: F401


def spec(model: str, *, label: str | None = None, defaults: dict | None = None) -> ModelSpec:
    return ModelSpec(Server("http://vllm-llm:8000/v1", "k"), model,
                     Dialect(params=frozenset({"temperature", "max_tokens"}), reasoning=TEMPLATE, affinity=True),
                     defaults=defaults or {"temperature": 0.2}, label=label or model)


class Catalog(ModelCatalog):
    """Catalogo falso por slug: default, modelos apagados y modelos no disponibles para el cliente."""

    def __init__(self, specs: dict[str, ModelSpec], *, default: str,
                 disabled: tuple[str, ...] = (), unavailable: tuple[str, ...] = ()):
        self.specs, self.default_slug = specs, default
        self.disabled, self.unavailable = set(disabled), set(unavailable)

    def default(self) -> ModelSpec:
        return self.specs[self.default_slug]

    def get(self, slug: str) -> ModelSpec | None:
        return None if slug in self.disabled else self.specs.get(slug)

    @property
    def stamp(self):
        return ("fake", self.default_slug, tuple(sorted(self.disabled)), tuple(sorted(self.unavailable)))

    def entries(self):
        return {slug: CatalogEntry(slug, s.label, f"{slug} de prueba", slug not in self.disabled,
                                   slug == self.default_slug) for slug, s in self.specs.items()}

    def available(self, slug: str, client_id: str | None = None) -> bool:
        return self.get(slug) is not None and slug not in self.unavailable


def definition(*, stage_model: str | None = None, analysis_model: str | None = None) -> dict:
    base = reference_data("sales_discovery")
    out = {**base}
    if stage_model:
        out["llm"] = {"stages": [{"from_turn": 1, "model": stage_model}]}
    if analysis_model:
        out["analysis"] = {**base["analysis"], "llm": {"model": analysis_model}}
    return out


def create(admin, client, definition_, name="Modelos"):
    return admin.post(f"{V1}/agents", json={"client_id": client["id"], "name": name, "definition": definition_})


# --- Contrato y guardado ----------------------------------------------------------------------

def test_definicion_vieja_sin_cambios_resuelve_al_default():
    """Una definicion sin `llm` ni `analysis.llm` (las guardadas) sigue con el modelo de la plataforma."""
    workflow = Workflow.model_validate(reference_data("sales_discovery"))
    assert workflow.llm is None and workflow.analysis.llm is None
    fake = FakeLLM()
    resolver = LLMResolver(fake)
    assert resolver.for_turn(workflow, 1, None) is fake
    assert resolver.for_analysis(workflow, 1, None) is fake


def test_slug_inexistente_o_no_disponible_da_422_al_guardar(api, admin):  # noqa: F811
    set_catalog(Catalog({"conversacion": spec("org/conv"), "extraccion": spec("org/ext")},
                        default="conversacion", unavailable=("extraccion",)))
    acme = make_client(admin, "modelos")

    r = create(admin, acme, definition(stage_model="extraccion"))
    assert r.status_code == 422 and r.json()["code"] == "invalid_definition", r.text
    assert r.json()["errors"] == [{"path": "llm.stages.0.model",
                                   "message": "El modelo no existe, esta deshabilitado o no esta disponible "
                                              "para el cliente"}]

    r = create(admin, acme, definition(analysis_model="no-existe"))
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "analysis.llm.model", r.text

    # El disponible se guarda tal cual, sin agregar nada a la definicion.
    r = create(admin, acme, definition(stage_model="conversacion", analysis_model="conversacion"))
    assert r.status_code == 201, r.text
    saved = r.json()["definition"]
    assert saved["llm"] == {"stages": [{"from_turn": 1, "model": "conversacion"}], "fallback_local": True}
    assert saved["analysis"]["llm"] == {"model": "conversacion"}


def test_un_modelo_apagado_lo_contesta_el_default_en_runtime(api, admin):  # noqa: F811
    catalog = Catalog({"conversacion": spec("org/conv")}, default="conversacion")
    set_catalog(catalog)
    acme = make_client(admin, "apagado")
    agent = create(admin, acme, definition(stage_model="conversacion")).json()
    # Se deshabilita en el catalogo: la definicion guardada no cambia y el turno siguiente va al default.
    catalog.disabled.add("conversacion")
    local = FakeLLM(AgentTurn(assistant_message="del default"))
    engine = ConversationEngine(local, api.engine.store, api.engine.definitions, catalog=catalog)
    state, _ = engine.start_conversation(agent["id"], client_id=acme["id"])
    conversation_id = state.conversation_id
    state, turn = asyncio.run(engine.process_turn(conversation_id, "Hola"))
    assert turn.assistant_message == "del default"
    trace = state.messages[-1].llm[0]
    assert trace["provider"] == "local" and trace["fallback_from"] == "atentina:conversacion"
    assert trace["fallback_reason"] == "modelo inexistente o deshabilitado"


def test_la_extraccion_usa_su_modelo_y_no_el_del_turno(api, admin, monkeypatch):  # noqa: F811
    catalog = Catalog({"conversacion": spec("org/conv"), "extraccion": spec("org/ext")}, default="conversacion")
    set_catalog(catalog)
    fakes = {"org/conv": FakeLLM(AgentTurn(assistant_message="Hola, soy Sofía.", status="completed")),
             "org/ext": FakeLLM(extractions=[{"contact_name": "Ana"}])}
    monkeypatch.setattr(LLMClient, "of", staticmethod(lambda s, **kw: fakes[s.model]))
    acme = make_client(admin, "extraccion")
    agent = create(admin, acme, definition(stage_model="conversacion", analysis_model="extraccion")).json()

    engine = ConversationEngine(None, api.engine.store, api.engine.definitions, catalog=catalog)
    state, _ = engine.start_conversation(agent["id"], client_id=acme["id"])
    conversation_id = state.conversation_id

    async def run():
        await engine.process_turn(conversation_id, "¿Hay una demo?")
        await engine.wait_extraction(conversation_id)

    asyncio.run(run())
    state = engine.store.get(conversation_id)
    traces = {t["kind"]: t for t in state.messages[-1].llm}
    assert traces["turno"]["provider"] == "atentina" and traces["turno"]["model"] == "conversacion"
    assert traces["extraccion"]["provider"] == "atentina" and traces["extraccion"]["model"] == "extraccion"
    assert fakes["org/conv"].calls and fakes["org/ext"].extract_calls
    assert state.fields.get("contact_name") == "Ana"


def test_el_resolver_cachea_por_slug_y_generacion(monkeypatch):
    catalog = Catalog({"conversacion": spec("org/conv")}, default="conversacion")
    built = []

    def fake_of(s, **kwargs):
        built.append((s.model, kwargs.get("generation")))
        return FakeLLM()

    monkeypatch.setattr(LLMClient, "of", staticmethod(fake_of))
    workflow = Workflow.model_validate(definition(stage_model="conversacion"))
    resolver = LLMResolver(catalog=catalog)
    # Un cliente para el modelo primario y otro para el respaldo (el default), cada uno una vez.
    first = resolver.for_turn(workflow, 1, None)
    second = resolver.for_turn(workflow, 1, None)
    assert first.primary is second.primary and len(built) == 2
    assert {model for model, _ in built} == {"org/conv"}


# --- API y pruebas del agente -----------------------------------------------------------------

def test_get_llm_models_lista_solo_lo_disponible_y_sin_servidor(api, admin):  # noqa: F811
    set_catalog(Catalog({"conversacion": spec("org/conv", label="Conversación"),
                         "extraccion": spec("org/ext", label="Extracción")},
                        default="conversacion", unavailable=("extraccion",)))
    acme = make_client(admin, "modelos")
    user = client_user(api, admin, acme)

    r = user.get(f"{V1}/llm/models")
    assert r.status_code == 200, r.text
    models = r.json()
    assert [m["slug"] for m in models] == ["conversacion"]
    assert models[0] == {"slug": "conversacion", "label": "Conversación", "description": "conversacion de prueba",
                         "is_default": True, "params": ["max_tokens", "temperature"],
                         "defaults": {"temperature": 0.2}, "thinking_defaults": {}}
    # Nunca el servidor, la key ni el id del modelo en el proveedor.
    assert "vllm-llm" not in r.text and "org/conv" not in r.text and "http" not in r.text

    assert [m["slug"] for m in user.get(f"{V1}/llm/params").json()["models"]] == ["conversacion"]


def test_la_variante_por_slug_lleva_el_label_del_catalogo(api, admin):  # noqa: F811
    set_catalog(Catalog({"conversacion": spec("org/conv", label="Conversación")}, default="conversacion"))
    acme = make_client(admin, "variante")
    agent = create(admin, acme, definition(stage_model="conversacion")).json()
    with api.sessions() as s:
        case = AgentTestCase(client_id=acme["id"], agent_id=agent["id"], name="Caso", channel="voice",
                             snapshot={"messages": [{"role": "assistant", "text": "Hola"}],
                                       "user_message": "Hola"}, tool_results=[], checks=[])
        s.add(case)
        s.commit()
        case_id = case.id
    r = admin.post(f"{V1}/agents/{agent['id']}/test-runs",
                   json={"repetitions": 1, "case_ids": [case_id],
                         "models": [{"connection_id": None, "model": "conversacion"}]})
    assert r.status_code == 202, r.text
    assert r.json()["variants"][1]["label"] == "LLM de Atentina · Conversación"

    bad = admin.post(f"{V1}/agents/{agent['id']}/test-runs",
                     json={"repetitions": 1, "case_ids": [case_id],
                           "models": [{"connection_id": None, "model": "no-existe"}]})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_models"
