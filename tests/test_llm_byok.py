"""BYOK de LLM (docs/features/LLM_CONEXIONES.md): conexiones del cliente, etapas por turno, fallback al
servidor propio y aislamiento entre clientes."""
import asyncio

import httpx
import openai
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.agents.templates import reference_data
from app.config import settings
from app.conversation.models import AgentTurn, Generation, LlmPlan, LlmStage
from app.llm import checks
from app.llm.client import LLMClient
from app.llm.spec import byok_spec, env_spec
from app.llm.resolver import BREAKER_FAILS, LLMResolver
from app.services import llm_connections as svc

from .helpers import FakeLLM
from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401


@pytest.fixture(autouse=True)
def token_key(monkeypatch):
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())


def turn(text: str) -> AgentTurn:
    return AgentTurn(assistant_message=text, status="active")


class External(FakeLLM):
    """El proveedor externo: como FakeLLM, con modelo y, opcionalmente, un error."""
    label = "openrouter:vendor/model"
    model = "vendor/model"

    def __init__(self, *turns, error: Exception | None = None, **kw):
        super().__init__(*turns, **kw)
        self.error = error

    async def converse(self, workflow, state, user_message, on_message=None):
        if self.error:
            raise self.error
        return await super().converse(workflow, state, user_message, on_message)

    async def extract(self, workflow, state):
        if self.error:
            raise self.error
        return await super().extract(workflow, state)


def new_connection(admin, client, name="Mi OpenRouter", **extra):
    body = {"name": name, "kind": "openrouter", "api_key": "sk-or-v1-abcdef1234", "default_model": "vendor/model",
            **extra}
    r = admin.post(f"{V1}/clients/{client['id']}/llm-connections", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def agent_with_plan(admin, client, plan):
    definition = {**reference_data("sales_discovery"), "llm": plan}
    return admin.post(f"{V1}/agents", json={"client_id": client["id"], "name": "Ventas", "definition": definition})


def agent_with_connection(admin, client, conn, model, *, providers=None, name="Ventas", slug=None):
    """Un agente cuyo turno 1 usa la conexion con ese modelo (y los proveedores fijados, si hay)."""
    stage = {"from_turn": 1, "connection": conn["id"], "model": model}
    if providers:
        stage["provider"] = {"only": providers}
    body = {"client_id": client["id"], "name": name,
            "definition": {**reference_data("sales_discovery"),
                           "llm": {"stages": [stage], "fallback_local": True}}}
    if slug:
        body["slug"] = slug
    r = admin.post(f"{V1}/agents", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def provider_error(cls, status: int, text="error del proveedor"):
    """Un error del SDK con su codigo HTTP (openai.APIStatusError y anthropic.APIStatusError)."""
    request = httpx.Request("POST", "https://x.example/v1/chat/completions")
    return cls(text, response=httpx.Response(status, request=request), body=None)


def count_calls(external):
    calls = []
    original = external.converse

    async def counting(*a, **kw):
        calls.append(1)
        return await original(*a, **kw)
    external.converse = counting
    return calls


# --- Definicion -----------------------------------------------------------------------------

def test_plan_validation():
    ok = LlmPlan(stages=[LlmStage(from_turn=1), LlmStage(from_turn=4, connection="c1", model="m")])
    assert ok.stage_for(1).connection is None and ok.stage_for(3).connection is None
    assert ok.stage_for(4).connection == "c1" and ok.stage_for(30).model == "m"
    with pytest.raises(ValidationError, match="turno 1"):
        LlmPlan(stages=[LlmStage(from_turn=2)])
    with pytest.raises(ValidationError, match="crecer"):
        LlmPlan(stages=[LlmStage(from_turn=1), LlmStage(from_turn=1, connection="c", model="m")])
    with pytest.raises(ValidationError, match="necesita el modelo"):
        LlmStage(from_turn=1, connection="c1")
    # Sin conexion, model es un modelo de Atentina por slug (se valida contra el catalogo al guardar).
    assert LlmStage(from_turn=1, model="m").model == "m"
    with pytest.raises(ValidationError):
        LlmPlan(stages=[LlmStage(from_turn=n) for n in (1, 2, 3, 4)])


# --- Conexiones -----------------------------------------------------------------------------

def test_client_and_admin_manage_connections_and_key_is_never_returned(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    user = client_user(api, admin, acme)
    mine = new_connection(user, acme)
    assert mine["last4"] == "1234" and "api_key" not in mine and mine["base_url"] == "https://openrouter.ai/api/v1"
    assert mine["json_mode"] == "json_schema" and mine["used_by"] == 0

    # La key va cifrada en la base.
    from app.models import LlmConnection
    with api.sessions() as s:
        row = s.get(LlmConnection, mine["id"])
        assert "sk-or-v1" not in row.api_key_enc and row.created_by is not None

    # El admin carga y ve las de cualquier cliente; el cliente, solo las suyas.
    theirs = new_connection(admin, other, name="De otro")
    assert [c["name"] for c in user.get(f"{V1}/clients/{acme['id']}/llm-connections").json()] == ["Mi OpenRouter"]
    assert user.get(f"{V1}/clients/{other['id']}/llm-connections").status_code == 404
    assert user.patch(f"{V1}/clients/{other['id']}/llm-connections/{theirs['id']}", json={"name": "x"}).status_code == 404
    assert user.delete(f"{V1}/clients/{acme['id']}/llm-connections/{theirs['id']}").status_code == 404

    # Rotar la key y renombrar; nombre repetido: 409.
    r = user.patch(f"{V1}/clients/{acme['id']}/llm-connections/{mine['id']}",
                   json={"name": "Principal", "api_key": "sk-or-v1-nueva9999"})
    assert r.status_code == 200 and r.json()["last4"] == "9999" and r.json()["last_test_ok"] is None
    new_connection(user, acme, name="Segunda")
    dup = user.post(f"{V1}/clients/{acme['id']}/llm-connections",
                    json={"name": "segunda", "kind": "openrouter", "api_key": "k"})
    assert dup.status_code == 409

    assert user.delete(f"{V1}/clients/{acme['id']}/llm-connections/{mine['id']}").status_code == 204
    assert [c["name"] for c in user.get(f"{V1}/clients/{acme['id']}/llm-connections").json()] == ["Segunda"]


def test_base_url_blocks_private_networks_for_everyone(api, admin):
    acme = make_client(admin, "acme")
    user = client_user(api, admin, acme)
    url = f"{V1}/clients/{acme['id']}/llm-connections"
    body = {"name": "propio", "kind": "openai_compatible", "api_key": "k", "default_model": "m"}
    for bad in ("http://api.example.com/v1", "https://10.0.0.5/v1", "https://127.0.0.1:8000/v1",
                "https://user:pw@8.8.8.8/v1", "ftp://8.8.8.8/v1"):
        r = user.post(url, json={**body, "base_url": bad})
        assert r.status_code == 422 and r.json()["code"] == "invalid_base_url", bad
    assert user.post(url, json=body).status_code == 422          # falta base_url
    # Tampoco el admin (sin excepcion desde el 27-oct-2026, docs/ARQUITECTURA.md).
    r = admin.post(url, json={**body, "base_url": "http://vllm-llm:8000/v1"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_base_url"
    assert user.post(url, json={**body, "name": "publico", "base_url": "https://8.8.8.8/v1"}).status_code == 201


def test_test_endpoint_stores_result_and_json_mode(api, admin, monkeypatch):
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)

    async def probe(client):
        assert client.model == "vendor/model"
        return True, "json_schema · 312 ms"
    monkeypatch.setattr(checks, "probe", probe)
    r = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={})
    assert r.status_code == 200
    out = r.json()
    assert out["last_test_ok"] is True and out["json_mode"] == "json_schema" and "312" in out["last_test_detail"]

    async def failing(client):
        return False, "clave inválida o sin permiso"
    monkeypatch.setattr(checks, "probe", failing)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={"model": "x"}).json()
    assert out["last_test_ok"] is False and out["json_mode"] == "json_schema"      # no pisa el modo anterior


def test_agent_can_only_use_connections_of_its_client(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    foreign = new_connection(admin, other)
    plan = {"stages": [{"from_turn": 1}, {"from_turn": 3, "connection": foreign["id"], "model": "m"}]}
    r = agent_with_plan(admin, acme, plan)
    assert r.status_code == 422
    assert r.json()["errors"][0]["path"] == "llm.stages.1.connection"

    mine = new_connection(admin, acme)
    plan["stages"][1]["connection"] = mine["id"]
    r = agent_with_plan(admin, acme, plan)
    assert r.status_code == 201, r.text
    assert r.json()["definition"]["llm"]["stages"][1]["from_turn"] == 3
    # Con el agente usandola, la lista lo informa.
    listed = admin.get(f"{V1}/clients/{acme['id']}/llm-connections").json()
    assert listed[0]["used_by"] == 1


# --- Motor: etapas, fallback y breaker ------------------------------------------------------

def setup_agent(api, admin, monkeypatch, external: External, *, fallback=True, from_turn=3):
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)
    external_stage = {"from_turn": from_turn, "connection": conn["id"], "model": "vendor/model"}
    plan = {"stages": ([{"from_turn": 1}] if from_turn > 1 else []) + [external_stage], "fallback_local": fallback}
    agent = agent_with_plan(admin, acme, plan).json()
    monkeypatch.setattr(LLMResolver, "_client", lambda self, data, stage, generation, defaults: external)
    state, _ = api.engine.start_conversation(agent["id"], acme["id"])
    return state.conversation_id, acme


def test_stage_switches_at_the_configured_turn(api, admin, monkeypatch):
    external = External(turn("desde el externo 3"), turn("desde el externo 4"))
    api.llm.turns = [turn("local 1"), turn("local 2")]
    cid, _ = setup_agent(api, admin, monkeypatch, external)

    async def run():
        out = []
        for text in ("uno", "dos", "tres", "cuatro"):
            _, result = await api.engine.process_turn(cid, text)
            out.append(result.assistant_message)
            await api.engine.wait_extraction(cid)
        return out

    assert asyncio.run(run()) == ["local 1", "local 2", "desde el externo 3", "desde el externo 4"]
    state = api.engine.store.get(cid)
    replies = [m for m in state.messages if m.role == "assistant"][1:]
    assert [m.llm[0].get("provider") for m in replies] == [None, None, "openrouter", "openrouter"]
    assert replies[2].llm[0]["model"] == "vendor/model"
    # La extraccion (al terminar) usa la etapa del ultimo turno.
    asyncio.run(api.engine.finish(cid))
    assert len(api.llm.extract_calls) == 0 and len(external.extract_calls) == 1


def test_provider_error_falls_back_to_local(api, admin, monkeypatch):
    external = External(error=RuntimeError("503 del proveedor"))
    api.llm.turns = [turn("respaldo")]
    cid, _ = setup_agent(api, admin, monkeypatch, external, from_turn=1)

    _, result = asyncio.run(api.engine.process_turn(cid, "hola"))
    assert result.assistant_message == "respaldo"
    trace = api.engine.store.get(cid).messages[-1].llm[0]
    assert trace["provider"] == "local" and trace["fallback_from"] == "openrouter:vendor/model"
    assert trace["fallback_reason"] == "RuntimeError"


def test_without_fallback_the_error_surfaces_and_after_speaking_too(api, admin, monkeypatch):
    external = External(error=RuntimeError("boom"))
    cid, _ = setup_agent(api, admin, monkeypatch, external, fallback=False, from_turn=1)
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(api.engine.process_turn(cid, "hola"))

    # Con fallback, pero el proveedor ya habia empezado a hablar: no se repite la frase con el otro.
    class Spoke(External):
        async def converse(self, workflow, state, user_message, on_message=None):
            on_message("Hola, ")
            raise RuntimeError("cortado")

    api.llm.turns = [turn("no deberia sonar")]
    cid2, _ = setup_agent_again(api, admin, monkeypatch, Spoke())
    heard = []
    with pytest.raises(RuntimeError, match="cortado"):
        asyncio.run(api.engine.process_turn(cid2, "hola", on_message=heard.append))
    assert heard == ["Hola, "]


def setup_agent_again(api, admin, monkeypatch, external):
    other = make_client(admin, "segundo")
    conn = new_connection(admin, other)
    plan = {"stages": [{"from_turn": 1, "connection": conn["id"], "model": "m"}], "fallback_local": True}
    agent = agent_with_plan(admin, other, plan).json()
    monkeypatch.setattr(LLMResolver, "_client", lambda self, data, stage, generation, defaults: external)
    state, _ = api.engine.start_conversation(agent["id"], other["id"])
    return state.conversation_id, other


def test_breaker_skips_a_failing_provider(api, admin, monkeypatch):
    external = External(error=RuntimeError("caido"))
    api.llm.turns = [turn(f"local {i}") for i in range(BREAKER_FAILS + 2)]
    cid, _ = setup_agent(api, admin, monkeypatch, external, from_turn=1)
    calls = []
    original = external.converse

    async def counting(*a, **kw):
        calls.append(1)
        return await original(*a, **kw)
    external.converse = counting

    async def run():
        for i in range(BREAKER_FAILS + 2):
            await api.engine.process_turn(cid, f"m{i}")
            await api.engine.wait_extraction(cid)
    asyncio.run(run())
    # Los errores de turno y de extraccion suman al mismo circuito: abierto, va directo al propio.
    assert 0 < len(calls) < BREAKER_FAILS + 2
    trace = api.engine.store.get(cid).messages[-1].llm[0]
    assert trace["fallback_reason"] == "circuito abierto"


def test_un_error_del_pedido_no_abre_el_circuito(api, admin, monkeypatch):
    """Un 400 (modelo invalido, parametros) es de un agente y es rapido: el externo recibe todos los turnos."""
    external = External(error=provider_error(openai.BadRequestError, 400, "modelo invalido"))
    api.llm.turns = [turn(f"respaldo {i}") for i in range(BREAKER_FAILS + 2)]
    cid, _ = setup_agent(api, admin, monkeypatch, external, from_turn=1)
    calls = count_calls(external)

    async def run():
        for i in range(BREAKER_FAILS + 2):
            await api.engine.process_turn(cid, f"m{i}")
    asyncio.run(run())
    assert len(calls) == BREAKER_FAILS + 2
    trace = api.engine.store.get(cid).messages[-1].llm[0]
    assert trace["provider"] == "local" and trace["fallback_reason"] == "BadRequestError 400"


@pytest.mark.parametrize("error", [
    pytest.param(provider_error(openai.InternalServerError, 503), id="503"),
    pytest.param(provider_error(openai.RateLimitError, 429), id="429"),
    pytest.param(RuntimeError("sin codigo"), id="sin-codigo"),
])
def test_los_errores_del_servicio_abren_el_circuito(api, admin, monkeypatch, error):
    external = External(error=error)
    api.llm.turns = [turn(f"local {i}") for i in range(BREAKER_FAILS + 2)]
    cid, _ = setup_agent(api, admin, monkeypatch, external, from_turn=1)
    calls = count_calls(external)

    async def run():
        for i in range(BREAKER_FAILS + 2):
            await api.engine.process_turn(cid, f"m{i}")
    asyncio.run(run())
    assert 0 < len(calls) < BREAKER_FAILS + 2
    trace = api.engine.store.get(cid).messages[-1].llm[0]
    assert trace["fallback_reason"] == "circuito abierto"


def test_el_circuito_de_un_modelo_no_saltea_a_otro_agente(api, admin, monkeypatch):
    """Mismo cliente y conexion, otro modelo: es otra llave y sigue yendo al externo."""
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)
    a = agent_with_connection(admin, acme, conn, "vendor/a", slug="agente_a")
    b = agent_with_connection(admin, acme, conn, "vendor/b", name="Ventas B", slug="agente_b")
    externals = {"vendor/a": External(error=RuntimeError("caido")),
                 "vendor/b": External(turn("desde el otro modelo"))}
    monkeypatch.setattr(LLMResolver, "_client",
                        lambda self, data, stage, generation, defaults: externals[stage.model])
    api.llm.turns = [turn(f"respaldo {i}") for i in range(BREAKER_FAILS + 1)]
    cid_a = api.engine.start_conversation(a["id"], acme["id"])[0].conversation_id
    cid_b = api.engine.start_conversation(b["id"], acme["id"])[0].conversation_id

    async def run():
        for i in range(BREAKER_FAILS):
            await api.engine.process_turn(cid_a, f"m{i}")
        _, other = await api.engine.process_turn(cid_b, "hola")
        _, again = await api.engine.process_turn(cid_a, "otra")
        return other, again

    other, again = asyncio.run(run())
    assert other.assistant_message == "desde el otro modelo"
    assert again.assistant_message == f"respaldo {BREAKER_FAILS}"
    trace = api.engine.store.get(cid_a).messages[-1].llm[0]
    assert trace["fallback_reason"] == "circuito abierto"


def test_el_circuito_de_unos_proveedores_no_saltea_al_mismo_modelo(api, admin, monkeypatch):
    """Mismo modelo con otro provider.only: es otra llave y sigue yendo al externo."""
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)
    a = agent_with_connection(admin, acme, conn, "vendor/model", providers=["nebius/fp4"], slug="agente_a")
    b = agent_with_connection(admin, acme, conn, "vendor/model", providers=["deepinfra/fp8"], name="Ventas B",
                              slug="agente_b")
    externals = {"nebius/fp4": External(error=RuntimeError("caido")),
                 "deepinfra/fp8": External(turn("desde el otro proveedor"))}
    monkeypatch.setattr(LLMResolver, "_client",
                        lambda self, data, stage, generation, defaults: externals[stage.provider.only[0]])
    api.llm.turns = [turn(f"respaldo {i}") for i in range(BREAKER_FAILS + 1)]
    cid_a = api.engine.start_conversation(a["id"], acme["id"])[0].conversation_id
    cid_b = api.engine.start_conversation(b["id"], acme["id"])[0].conversation_id

    async def run():
        for i in range(BREAKER_FAILS):
            await api.engine.process_turn(cid_a, f"m{i}")
        _, other = await api.engine.process_turn(cid_b, "hola")
        _, again = await api.engine.process_turn(cid_a, "otra")
        return other, again

    other, again = asyncio.run(run())
    assert other.assistant_message == "desde el otro proveedor"
    assert again.assistant_message == f"respaldo {BREAKER_FAILS}"
    trace = api.engine.store.get(cid_a).messages[-1].llm[0]
    assert trace["fallback_reason"] == "circuito abierto"


def test_revoked_connection_falls_back_instead_of_breaking(api, admin, monkeypatch):
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)
    plan = {"stages": [{"from_turn": 1, "connection": conn["id"], "model": "m"}]}
    agent = agent_with_plan(admin, acme, plan).json()
    assert admin.delete(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}").status_code == 204
    state, _ = api.engine.start_conversation(agent["id"], acme["id"])
    api.llm.turns = [turn("local")]
    _, result = asyncio.run(api.engine.process_turn(state.conversation_id, "hola"))
    assert result.assistant_message == "local"
    # Y no se puede guardar una version nueva que la use.
    r = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": agent["definition"]})
    assert r.status_code == 422


def test_connection_of_another_client_is_not_used_at_runtime(api, admin, monkeypatch):
    """Defensa en profundidad: una definicion guardada con el id de otro cliente no lo usa."""
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    foreign = new_connection(admin, other)
    agent = make_agent(admin, acme)
    from app.models import Agent, AgentVersion
    with api.sessions() as s:
        row = s.get(Agent, agent["id"])
        row.definition = {**row.definition, "llm": {"stages": [{"from_turn": 1, "connection": foreign["id"],
                                                                 "model": "m"}], "fallback_local": True}}
        v = s.get(AgentVersion, (agent["id"], row.version))
        v.definition = row.definition
        s.commit()
    api.engine.definitions._cache.clear()
    called = []
    monkeypatch.setattr(LLMResolver, "_client", lambda self, data, stage, generation, defaults: called.append(1))
    state, _ = api.engine.start_conversation(agent["id"], acme["id"])
    api.llm.turns = [turn("local")]
    _, result = asyncio.run(api.engine.process_turn(state.conversation_id, "hola"))
    assert result.assistant_message == "local" and called == []


# --- Cliente OpenAI compatible ---------------------------------------------------------------

def test_generic_profile_sends_no_vllm_extras_and_always_guides_with_json_schema():
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    strict = LLMClient(byok_spec("openai_compatible", "https://api.openai.com/v1", "k", "gpt", timeout=20),
                       generation=Generation(params={"temperature": 0.3}))
    assert strict.options == {"temperature": 0.3} and strict.spec.dialect.tokens_field == "max_completion_tokens"
    extra = strict._guided("x", schema)
    assert extra["response_format"]["type"] == "json_schema"
    assert extra["response_format"]["json_schema"]["strict"] is True
    other = LLMClient(byok_spec("openrouter", "https://x.example/v1", "k", "m", timeout=20))
    assert other.options == {} and other.spec.dialect.tokens_field == "max_tokens"

    local = LLMClient(env_spec())
    assert "extra_body" in local.options and local.label == "local"
    assert "extra_body" not in strict.options


def test_connection_without_guided_json_is_rejected(api, admin, monkeypatch):
    """La prueba de la conexion solo acepta json_schema: un 400 del proveedor la deja en error."""
    import httpx
    import openai

    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)

    async def structured(self, *a, **kw):
        request = httpx.Request("POST", "https://x.example/v1/chat/completions")
        raise openai.BadRequestError("response_format json_schema not supported",
                                     response=httpx.Response(400, request=request), body=None)
    monkeypatch.setattr(LLMClient, "structured", structured)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={}).json()
    assert out["last_test_ok"] is False and "json_schema" in out["last_test_detail"]
    assert "el proveedor no soporta" in out["last_test_detail"]


def test_connection_probe_ceiling_leaves_room_for_reasoning(api, admin, monkeypatch):
    """Tope 2048: un tope chico lo agotaba un razonador sin llegar al content (falso 'no soporta json_schema')."""
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)
    seen = []

    async def structured(self, messages, schema, name, max_tokens=None, **kw):
        seen.append(max_tokens)
        return '{"ok": true}', None
    monkeypatch.setattr(LLMClient, "structured", structured)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={}).json()
    assert seen == [2048] and out["last_test_ok"] is True


def test_connection_probe_empty_answer_blames_the_ceiling_not_json_schema(api, admin, monkeypatch):
    """Sin content (tope agotado razonando): 'respuesta vacía', no un falso 'no soporta json_schema'."""
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)

    async def structured(self, *a, **kw):
        return "", None
    monkeypatch.setattr(LLMClient, "structured", structured)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={}).json()
    assert out["last_test_ok"] is False
    assert "respuesta vacía" in out["last_test_detail"]
    assert "json_schema" not in out["last_test_detail"]


def test_connection_probe_non_json_answer_is_reported_as_such(api, admin, monkeypatch):
    """Texto que no es JSON: detalle propio, distinto del 400 del proveedor."""
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)

    async def structured(self, *a, **kw):
        return "Claro que sí, ¿en qué te ayudo?", None
    monkeypatch.setattr(LLMClient, "structured", structured)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={}).json()
    assert out["last_test_ok"] is False
    assert "la respuesta no fue JSON" in out["last_test_detail"]
    assert "no soporta" not in out["last_test_detail"]


def test_connection_probe_json_without_ok_fails_cleanly(api, admin, monkeypatch):
    """JSON valido que no es objeto o sin ok=true: falla limpio, sin excepción."""
    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)

    async def structured(self, *a, **kw):
        return "[]", None
    monkeypatch.setattr(LLMClient, "structured", structured)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={}).json()
    assert out["last_test_ok"] is False and "no cumplió el esquema" in out["last_test_detail"]


def test_connection_probe_missing_model_shows_provider_detail(api, admin, monkeypatch):
    """404: el detalle incluye la causa del proveedor, no solo 'modelo inexistente'."""
    import httpx
    import openai

    acme = make_client(admin, "acme")
    conn = new_connection(admin, acme)

    async def structured(self, *a, **kw):
        request = httpx.Request("POST", "https://x.example/v1/chat/completions")
        raise openai.NotFoundError("Model not found: vendor/model",
                                   response=httpx.Response(404, request=request), body=None)
    monkeypatch.setattr(LLMClient, "structured", structured)
    out = admin.post(f"{V1}/clients/{acme['id']}/llm-connections/{conn['id']}/test", json={}).json()
    assert out["last_test_ok"] is False
    assert "inexistente" in out["last_test_detail"]
    assert "Model not found" in out["last_test_detail"]
