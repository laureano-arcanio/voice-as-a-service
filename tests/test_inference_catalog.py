"""Catalogo de inferencia de Atentina (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina"): tabla,
seed, catalogo de la base, API del admin y sus reglas (SSRF, keys, default unico), clientes habilitados en
un servidor restringido y su key propia."""
import asyncio
import json

import httpx
import numpy as np
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.agents.templates import reference_data
from app.cli import seed_embeddings, seed_inference
from app.config import settings
from app.conversation.engine import ConversationEngine
from app.conversation.models import AgentTurn, Workflow
from app.db import utcnow
from app.llm import checks
from app.llm import client as client_module
from app.llm import embeddings as inference_embeddings
from app.llm import openrouter
from app.llm.catalog import (
    DEFAULT_EMBEDDING_SLUG,
    DEFAULT_SLUG,
    DbCatalog,
    EnvCatalog,
    env_embedding_spec,
    set_catalog,
)
from app.llm.resolver import BREAKER_FAILS, LLMResolver
from app.llm.spec import OPENROUTER_HEADERS, OPENROUTER_URL, env_spec
from app.models import (
    Agent,
    InferenceModel,
    InferenceServer,
    InferenceServerClient,
    KnowledgeBase,
    KnowledgeEntry,
    KnowledgeGap,
)
from app.services import inference_catalog as inference_catalog_service
from app.services import knowledge

from .helpers import FakeLLM
from .test_api import V1, admin, client_user, make_client  # noqa: F401


@pytest.fixture(autouse=True)
def token_key(monkeypatch):
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())


@pytest.fixture(autouse=True)
def internal_hosts(monkeypatch):
    """Hosts internos deterministas: el del .env y el balanceador."""
    monkeypatch.setattr(settings, "inference_internal_hosts", "vllm-llm,llm-lb")
    monkeypatch.setattr(settings, "vllm_llm_base_url", "http://vllm-llm:8000/v1")


def new_server(admin, name="vLLM propio", **extra):
    body = {"name": name, "kind": "openai_compatible", "base_url": "http://vllm-llm:8000/v1", **extra}
    r = admin.post(f"{V1}/admin/llm-servers", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def new_model(admin, server, slug="mi-modelo", **extra):
    body = {"slug": slug, "label": slug, "server_id": server["id"], "model": "org/model",
            "reasoning": "template", "params": ["temperature", "max_tokens", "enable_thinking"],
            "defaults": {"temperature": 0.5, "max_tokens": 128}, "thinking_defaults": {"temperature": 0.5},
            **extra}
    r = admin.post(f"{V1}/admin/llm-models", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def new_embedding(admin, server, slug="embeddings", **extra):
    body = {"slug": slug, "label": slug, "server_id": server["id"], "model": "qwen/qwen3-embedding-8b",
            "task": "embedding", "query_prefix": "Instruct: x\nQuery: ", **extra}
    r = admin.post(f"{V1}/admin/llm-models", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# --- SSRF y keys ------------------------------------------------------------------------------

def test_private_url_without_internal_host_is_rejected(admin):
    body = {"name": "privado", "kind": "openai_compatible", "base_url": "https://10.0.0.5/v1"}
    r = admin.post(f"{V1}/admin/llm-servers", json=body)
    assert r.status_code == 422 and r.json()["code"] == "invalid_base_url"

    # Un host de la lista interna no pasa por la regla publica (http y host de compose).
    assert new_server(admin)["base_url"] == "http://vllm-llm:8000/v1"


def test_internal_host_can_come_from_the_settings(admin, monkeypatch):
    monkeypatch.setattr(settings, "inference_internal_hosts", "10.0.0.5")
    server = new_server(admin, base_url="http://10.0.0.5:8000/v1", name="gpu alquilada interna")
    assert server["base_url"] == "http://10.0.0.5:8000/v1"


def test_key_is_never_returned(admin):
    server = new_server(admin, name="externo", base_url="https://8.8.8.8/v1",
                        api_key="sk-secreta-1234")
    text = admin.get(f"{V1}/admin/llm-servers").text
    assert server["last4"] == "1234" and server["has_key"] is True
    assert "sk-secreta-1234" not in str(server) and "sk-secreta-1234" not in text
    assert "fernet:" not in text

    rotated = admin.patch(f"{V1}/admin/llm-servers/{server['id']}",
                          json={"api_key": "otra-clave-9999"}).json()
    assert rotated["last4"] == "9999" and "otra-clave-9999" not in str(rotated)
    assert not new_server(admin, name="interno")["has_key"]


def test_403_for_client_and_admin_in_support(api, admin):
    acme = make_client(admin, "acme")
    user = client_user(api, admin, acme)
    assert user.get(f"{V1}/admin/llm-servers").status_code == 403
    assert user.post(f"{V1}/admin/llm-servers", json={"name": "x", "kind": "openai_compatible",
                                                      "base_url": "http://vllm-llm:8000/v1"}).status_code == 403
    # Un admin en "ver como cliente" tambien da 403.
    assert admin.get(f"{V1}/admin/llm-models", headers={"X-Atentina-Client": acme["id"]}).status_code == 403


# --- defaults y slug --------------------------------------------------------------------------

def test_one_default_and_the_previous_stops_being_it(api, admin):
    server = new_server(admin)
    first = new_model(admin, server, slug="primero", is_default=True)
    second = new_model(admin, server, slug="segundo", is_default=True)
    with api.sessions() as s:
        rows = {row.slug: row.is_default for row in s.scalars(select(InferenceModel))}
    assert rows == {"primero": False, "segundo": True}
    listed = {row["slug"]: row["is_default"] for row in admin.get(f"{V1}/admin/llm-models").json()}
    assert listed == {"primero": False, "segundo": True}
    assert first["is_default"] is True and second["is_default"] is True   # el alta decia default


def test_default_cannot_be_disabled_or_unset(admin):
    server = new_server(admin)
    model = new_model(admin, server, is_default=True)
    r = admin.patch(f"{V1}/admin/llm-models/{model['id']}", json={"enabled": False})
    assert r.status_code == 422 and r.json()["code"] == "default_disabled"
    r = admin.patch(f"{V1}/admin/llm-models/{model['id']}", json={"is_default": False})
    assert r.status_code == 422 and r.json()["code"] == "default_unset"


def test_default_must_be_in_a_non_restricted_compatible_server(admin):
    openrouter = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    body = {"slug": "externo", "label": "Externo", "server_id": openrouter["id"], "model": "vendor/m",
            "is_default": True}
    r = admin.post(f"{V1}/admin/llm-models", json=body)
    assert r.status_code == 422 and r.json()["code"] == "default_restricted"

    public = new_server(admin, name="publico", base_url="https://8.8.8.8/v1")
    body["server_id"], body["slug"] = public["id"], "publico"
    r = admin.post(f"{V1}/admin/llm-models", json=body)
    assert r.status_code == 422 and r.json()["code"] == "default_restricted"

    internal = new_server(admin)
    model = new_model(admin, internal, is_default=True)
    assert model["is_default"] is True
    r = admin.patch(f"{V1}/admin/llm-servers/{internal['id']}", json={"base_url": "https://8.8.8.8/v1"})
    assert r.status_code == 422 and r.json()["code"] == "default_restricted"
    r = admin.patch(f"{V1}/admin/llm-servers/{internal['id']}", json={"enabled": False})
    assert r.status_code == 422 and r.json()["code"] == "default_server_disabled"


def test_slug_is_validated_and_immutable(admin):
    server = new_server(admin)
    assert admin.post(f"{V1}/admin/llm-models", json={
        "slug": "Con-Mayusculas", "label": "x", "server_id": server["id"], "model": "m"}).status_code == 422
    model = new_model(admin, server)
    r = admin.post(f"{V1}/admin/llm-models", json={
        "slug": model["slug"], "label": "otro", "server_id": server["id"], "model": "m"})
    assert r.status_code == 409 and r.json()["code"] == "slug_taken"
    r = admin.patch(f"{V1}/admin/llm-models/{model['id']}", json={"slug": "otro"})
    assert r.status_code == 422 and r.json()["code"] == "slug_immutable"


def test_provider_is_only_for_openrouter(admin):
    internal = new_server(admin)
    body = {"slug": "con-provider", "label": "x", "server_id": internal["id"], "model": "m",
            "provider": {"only": ["nebius/fp4"]}}
    r = admin.post(f"{V1}/admin/llm-models", json=body)
    assert r.status_code == 422 and r.json()["code"] == "provider_not_supported"

    openrouter = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    body["server_id"] = openrouter["id"]
    model = new_model(admin, openrouter, slug="con-provider", provider={"only": ["nebius/fp4"]},
                      reasoning="effort", params=["temperature", "max_tokens", "reasoning_effort"],
                      defaults={"temperature": 0.5}, thinking_defaults={})
    assert model["provider"]["only"] == ["nebius/fp4"]


def test_params_and_defaults_are_validated(admin):
    server = new_server(admin)
    bad = {"slug": "malo", "label": "x", "server_id": server["id"], "model": "m",
           "params": ["top_k"], "defaults": {"temperature": 0.3}}
    r = admin.post(f"{V1}/admin/llm-models", json=bad)
    assert r.status_code == 422                         # temperature no esta en params
    bad["defaults"] = {"top_k": 5, "temperatura": 1}
    r = admin.post(f"{V1}/admin/llm-models", json=bad)
    assert r.status_code == 422                         # parametro desconocido


# --- pruebas (reutilizadas de las BYOK) -------------------------------------------------------

def test_server_test_lists_models(admin, monkeypatch):
    server = new_server(admin)

    async def models(client):
        return ["m1", "m2"]
    monkeypatch.setattr(checks, "list_models", models)
    out = admin.post(f"{V1}/admin/llm-servers/{server['id']}/test").json()
    assert out == {"ok": True, "detail": "2 modelos", "models": ["m1", "m2"]}


def test_model_test_stores_the_probe_result(admin, monkeypatch):
    server = new_server(admin)
    model = new_model(admin, server)

    async def ok(client):
        return True, "json_schema · 12 ms"
    monkeypatch.setattr(checks, "probe", ok)
    out = admin.post(f"{V1}/admin/llm-models/{model['id']}/test").json()
    assert out["last_test_ok"] is True and "12 ms" in out["last_test_detail"]

    async def wrong(client):
        return False, "la respuesta no fue JSON"
    monkeypatch.setattr(checks, "probe", wrong)
    out = admin.post(f"{V1}/admin/llm-models/{model['id']}/test").json()
    assert out["last_test_ok"] is False and out["last_test_detail"] == "la respuesta no fue JSON"


# --- seed y catalogo de la base ---------------------------------------------------------------

def test_seed_is_idempotent_and_gives_env_spec(sessions):
    with sessions() as s:
        seed_inference(s)
        seed_inference(s)
        s.commit()
        assert s.query(InferenceServer).count() == 1
        assert s.query(InferenceModel).count() == 1
        row = s.scalar(select(InferenceModel))
        assert row.slug == DEFAULT_SLUG and row.is_default is True and row.enabled is True

    catalog = DbCatalog(sessions, start=False)
    assert catalog.refresh() is True
    assert catalog.default() == env_spec()
    entry = catalog.entries()[DEFAULT_SLUG]
    assert entry.is_default and entry.enabled and entry.server_id


def test_catalog_serves_the_last_load_when_the_db_fails(sessions):
    with sessions() as s:
        seed_inference(s)
        s.commit()
    catalog = DbCatalog(sessions, start=False)
    assert catalog.refresh() is True
    before = catalog.stamp
    assert catalog.default().model == env_spec().model

    def down():
        raise RuntimeError("base caida")
    catalog._sessions = down
    assert catalog.refresh() is False
    assert catalog.stamp == before and catalog.default().model == env_spec().model


def test_el_modelo_de_un_servidor_interno_no_se_restringe(sessions):
    """Sin filas de clientes: el modelo del servidor interno lo ve cualquiera; el cliente de la plataforma
    (`client_id=None`) no se restringe."""
    with sessions() as s:
        seed_inference(s)
        s.commit()
    catalog = DbCatalog(sessions, start=False)
    catalog.refresh()
    assert catalog.available(DEFAULT_SLUG, "cualquier-cliente") is True
    assert catalog.available(DEFAULT_SLUG, None) is True
    assert catalog.available("no-existe", "cualquier-cliente") is False
    assert EnvCatalog().available(DEFAULT_SLUG) is True


def test_editing_the_default_is_visible_in_llm_params(api, admin):
    """El catalogo en memoria (el que usa GET /llm/params) se actualiza con cada refresco, como el hilo
    cada 30 s: aca se refresca a mano despues de editar los defaults."""
    with api.sessions() as s:
        seed_inference(s)
        s.commit()
    catalog = DbCatalog(api.sessions, start=False)
    catalog.refresh()
    set_catalog(catalog)

    out = admin.get(f"{V1}/llm/params").json()
    assert out["local_model"] == env_spec().model

    model = next(row for row in admin.get(f"{V1}/admin/llm-models").json() if row["is_default"])
    r = admin.patch(f"{V1}/admin/llm-models/{model['id']}", json={"defaults": {"temperature": 0.11}})
    assert r.status_code == 200, r.text
    catalog.refresh()
    assert admin.get(f"{V1}/llm/params").json()["local_defaults"]["temperature"] == 0.11


def test_used_by_counts_stages_and_analysis(api, admin):
    acme = make_client(admin, "acme")
    server = new_server(admin)
    new_model(admin, server, slug="conversacion")
    new_model(admin, server, slug="extraccion")
    with api.sessions() as s:
        base = reference_data("sales_discovery")
        s.add(Agent(client_id=acme["id"], name="Uno", slug="uno", definition={
            **base, "llm": {"stages": [{"from_turn": 1, "model": "conversacion"}]}}))
        s.add(Agent(client_id=acme["id"], name="Dos", slug="dos", definition={
            **base, "llm": {"stages": [{"from_turn": 1}]},
            "analysis": {**base["analysis"], "llm": {"model": "extraccion"}}}))
        archived = Agent(client_id=acme["id"], name="Archivado", slug="archivado", definition={
            **base, "llm": {"stages": [{"from_turn": 1, "model": "conversacion"}]}})
        s.add(archived)
        s.flush()
        from app.db import utcnow
        archived.archived_at = utcnow()
        s.commit()
    used = {row["slug"]: row["used_by"] for row in admin.get(f"{V1}/admin/llm-models").json()}
    assert used == {"conversacion": 1, "extraccion": 1}


# --- clientes habilitados y keys por cliente (servidores restringidos) -------------------------

def seed_default(api):
    """El seed deja el servidor interno y el modelo default: el DbCatalog queda cargado."""
    with api.sessions() as s:
        seed_inference(s)
        s.commit()


def catalog_of(api) -> DbCatalog:
    catalog = DbCatalog(api.sessions, start=False)
    assert catalog.refresh() is True
    set_catalog(catalog)
    return catalog


def definition(stage_model: str) -> dict:
    return {**reference_data("sales_discovery"),
            "llm": {"stages": [{"from_turn": 1, "model": stage_model}], "fallback_local": True}}


def restricted_server(admin, *, api_key="sk-global-1111", slug="externo") -> tuple[dict, dict]:
    """Un servidor restringido (host publico de prueba) con su key global y un modelo."""
    server = new_server(admin, name="Externo", base_url="https://8.8.8.8/v1", api_key=api_key)
    assert server["restricted"] is True
    return server, new_model(admin, server, slug=slug)


def enable(admin, server, client, **body) -> dict:
    r = admin.put(f"{V1}/admin/llm-servers/{server['id']}/clients/{client['id']}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def agents_of(admin, client, stage_model: str):
    return admin.post(f"{V1}/agents", json={"client_id": client["id"], "name": "Modelos",
                                            "definition": definition(stage_model)})


@pytest.fixture
def authorizations(monkeypatch) -> list[str]:
    """El SDK simulado: cada pedido del LLMClient deja su `Authorization` en la lista."""
    real = client_module.AsyncOpenAI
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(200, json={
            "id": "chatcmpl-1", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps({"ok": True})},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    monkeypatch.setattr(client_module, "AsyncOpenAI", lambda **kw: real(
        **kw, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))))
    return seen


def test_cliente_sin_fila_no_lo_ve_ni_lo_guarda_y_en_runtime_va_al_default(api, admin):  # noqa: F811
    seed_default(api)
    server, _ = restricted_server(admin)
    acme, otro = make_client(admin, "acme"), make_client(admin, "otro")
    enable(admin, server, acme)
    catalog = catalog_of(api)

    user_acme = client_user(api, admin, acme, email="acme@example.com")
    user_otro = client_user(api, admin, otro, email="otro@example.com")
    assert "externo" in [m["slug"] for m in user_acme.get(f"{V1}/llm/models").json()]
    assert "externo" not in [m["slug"] for m in user_otro.get(f"{V1}/llm/models").json()]
    assert catalog.available("externo", acme["id"]) and not catalog.available("externo", otro["id"])

    # El guardado del otro cliente da 422 en el tramo.
    r = agents_of(admin, otro, "externo")
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "llm.stages.0.model", r.text

    # Un agente que ya tenia el modelo guardado (se habilito, se guardo y se le quito el cliente) contesta el
    # default en el turno siguiente, con el motivo en la traza.
    enable(admin, server, otro)
    catalog.refresh()
    agent = agents_of(admin, otro, "externo").json()
    assert admin.delete(f"{V1}/admin/llm-servers/{server['id']}/clients/{otro['id']}").status_code == 204
    catalog.refresh()
    assert catalog.available("externo", otro["id"]) is False

    local = FakeLLM(AgentTurn(assistant_message="del default"))
    engine = ConversationEngine(local, api.engine.store, api.engine.definitions, catalog=catalog)
    state, _ = engine.start_conversation(agent["id"], client_id=otro["id"])
    state, _turn = asyncio.run(engine.process_turn(state.conversation_id, "Hola"))
    trace = state.messages[-1].llm[0]
    assert trace["provider"] == "local" and trace["fallback_from"] == "atentina:externo"
    assert trace["fallback_reason"] == "modelo no disponible para el cliente"


def test_con_fila_sin_key_usa_la_global_y_con_su_key_la_suya(api, admin, authorizations):  # noqa: F811
    seed_default(api)
    server, _ = restricted_server(admin, api_key="sk-global-1111")
    acme, otro = make_client(admin, "acme"), make_client(admin, "otro")
    global_row = enable(admin, server, acme)
    assert global_row["has_own_key"] is False and global_row["last4"] == ""
    own_row = enable(admin, server, otro, api_key="sk-cliente-2222")
    assert own_row["has_own_key"] is True and own_row["last4"] == "2222"
    catalog = catalog_of(api)

    workflow = Workflow.model_validate(definition("externo"))
    for client, expected in ((acme, "Bearer sk-global-1111"), (otro, "Bearer sk-cliente-2222")):
        turn = LLMResolver(catalog=catalog).for_turn(workflow, 1, client["id"])
        asyncio.run(turn.primary.structured([{"role": "user", "content": "x"}],
                                            {"type": "object", "properties": {}}, "paso"))
        assert authorizations[-1] == expected


def test_circuito_abierto_de_una_key_no_corta_a_otro_cliente(api, admin):  # noqa: F811
    seed_default(api)
    server, _ = restricted_server(admin)
    acme, otro = make_client(admin, "acme"), make_client(admin, "otro")
    enable(admin, server, acme, api_key="sk-acme-1111")
    enable(admin, server, otro, api_key="sk-otro-2222")
    catalog = catalog_of(api)

    class Local:
        """El respaldo: contesta siempre, sin red."""
        def derive(self, **kwargs):
            class _Local:
                async def converse(self, *args, **kw):
                    return AgentTurn(assistant_message="local")
            return _Local()

    class Failing:
        async def converse(self, *args, **kwargs):
            raise RuntimeError("sin conexion con el proveedor")

    resolver = LLMResolver(local=Local(), catalog=catalog)
    workflow = Workflow.model_validate(definition("externo"))
    turn_acme = resolver.for_turn(workflow, 1, acme["id"])
    assert turn_acme.key != resolver.for_turn(workflow, 1, otro["id"]).key

    turn_acme.primary = Failing()
    for _ in range(BREAKER_FAILS):
        asyncio.run(turn_acme.converse(None, None, "hola"))
    assert resolver.breaker.is_open(turn_acme.key) is True

    # La otra key sigue entera: mismo modelo, otro cliente.
    turn_otro = resolver.for_turn(workflow, 1, otro["id"])
    assert resolver.breaker.is_open(turn_otro.key) is False and turn_otro.fell_back is False
    turn_acme2 = resolver.for_turn(workflow, 1, acme["id"])
    asyncio.run(turn_acme2.converse(None, None, "hola"))
    assert turn_acme2.fell_back is True and turn_acme2.reason == "circuito abierto"


def test_respuestas_sin_la_key_ni_el_texto_cifrado(api, admin):  # noqa: F811
    seed_default(api)
    server, _ = restricted_server(admin, api_key="sk-global-1111")
    acme = make_client(admin, "acme")
    out = enable(admin, server, acme, api_key="sk-cliente-secreta-4321")
    with api.sessions() as s:
        enc = s.get(InferenceServerClient, (server["id"], acme["id"])).api_key_enc
    assert enc.startswith("fernet:") and "secreta" not in enc
    catalog_of(api)
    user = client_user(api, admin, acme, email="acme@example.com")

    texts = [str(out), admin.get(f"{V1}/admin/llm-servers").text,
             admin.get(f"{V1}/admin/llm-servers/{server['id']}/clients").text,
             admin.get(f"{V1}/admin/llm-models").text, user.get(f"{V1}/llm/models").text,
             user.get(f"{V1}/llm/params").text]
    for text in texts:
        assert "sk-cliente-secreta-4321" not in text and "sk-global-1111" not in text
        assert enc not in text and "fernet:" not in text
    assert out["last4"] == "4321"
    # El cliente habilitado ve el modelo, nunca de donde sale ni con que key.
    assert "externo" in user.get(f"{V1}/llm/models").text


def test_403_para_el_cliente_y_para_el_admin_en_soporte(api, admin):  # noqa: F811
    server, _ = restricted_server(admin)
    acme = make_client(admin, "acme")
    user = client_user(api, admin, acme, email="acme@example.com")
    url = f"{V1}/admin/llm-servers/{server['id']}/clients/{acme['id']}"
    assert user.get(f"{V1}/admin/llm-servers/{server['id']}/clients").status_code == 403
    assert user.delete(url).status_code == 403
    assert user.put(url, json={}).status_code == 403

    support = {"X-Atentina-Client": acme["id"]}
    assert admin.get(f"{V1}/admin/llm-servers/{server['id']}/clients", headers=support).status_code == 403
    assert admin.put(url, json={}, headers=support).status_code == 403
    assert admin.delete(url, headers=support).status_code == 403


def test_put_rota_y_quita_al_cliente(admin):  # noqa: F811
    server, _ = restricted_server(admin)
    acme = make_client(admin, "acme")
    base = f"{V1}/admin/llm-servers/{server['id']}/clients"
    assert admin.get(base).json() == []

    first = enable(admin, server, acme)
    assert {k: first[k] for k in ("client_id", "name", "last4", "has_own_key")} == {
        "client_id": acme["id"], "name": acme["name"], "last4": "", "has_own_key": False}
    rotated = enable(admin, server, acme, api_key="sk-nueva-9876")
    assert rotated["last4"] == "9876" and rotated["has_own_key"] is True
    again = enable(admin, server, acme, api_key="sk-otra-5555")
    assert again["last4"] == "5555"
    listed = admin.get(base).json()
    assert len(listed) == 1 and listed[0]["last4"] == "5555" and "client_id" in listed[0]

    assert admin.delete(f"{base}/{acme['id']}").status_code == 204
    assert admin.get(base).json() == []
    assert admin.delete(f"{base}/{acme['id']}").status_code == 404

    unknown = "00000000-0000-0000-0000-000000000000"
    r = admin.put(f"{base}/{unknown}", json={})
    assert r.status_code == 404 and r.json()["code"] == "client_not_found"
    r = admin.put(f"{V1}/admin/llm-servers/no-existe/clients/{acme['id']}", json={})
    assert r.status_code == 404 and r.json()["code"] == "inference_server_not_found"


def test_servidor_interno_sin_filas_para_todos(api, admin):  # noqa: F811
    seed_default(api)
    server = new_server(admin)
    assert server["restricted"] is False
    new_model(admin, server, slug="propio")
    catalog = catalog_of(api)
    assert catalog.available("propio", "cualquier-cliente") and catalog.available("propio", None)
    for slug, email in (("unacliente", "uno@example.com"), ("otracliente", "dos@example.com")):
        user = client_user(api, admin, make_client(admin, slug), email=email)
        assert "propio" in [m["slug"] for m in user.get(f"{V1}/llm/models").json()]


def test_fila_con_key_ilegible_no_sirve_ni_cae_a_la_global(api, admin, monkeypatch):  # noqa: F811
    seed_default(api)
    # El servidor sin key propia (usa la interna): solo la fila del cliente queda ilegible.
    server, _ = restricted_server(admin, api_key=None)
    acme = make_client(admin, "acme")
    enable(admin, server, acme, api_key="sk-acme-1111")
    catalog = catalog_of(api)
    assert catalog.access("externo", acme["id"]).key == "sk-acme-1111"

    # Con otra WA_TOKEN_KEY la fila no se descifra: no sirve, y no se usa la global del servidor.
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    catalog.refresh()
    access = catalog.access("externo", acme["id"])
    assert catalog.get("externo") is not None          # el modelo sigue en el catalogo
    assert access.allowed is False and "descifrar" in access.reason
    turn = LLMResolver(catalog=catalog).for_turn(Workflow.model_validate(definition("externo")), 1, acme["id"])
    assert turn.primary is None and turn.fell_back is True and "descifrar" in turn.reason

    # Sin WA_TOKEN_KEY, igual.
    monkeypatch.setattr(settings, "wa_token_key", "")
    catalog.refresh()
    assert catalog.available("externo", acme["id"]) is False


# --- embeddings en el catalogo (E1, migracion 0080) --------------------------------------------

def test_catalogo_separa_chat_de_embeddings(api, admin):  # noqa: F811
    seed_default(api)
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    emb = new_embedding(admin, server, slug="embeddings", is_default=True)
    assert (emb["task"], emb["query_prefix"]) == ("embedding", "Instruct: x\nQuery: ")
    catalog = catalog_of(api)

    # default, entries y get son solo chat.
    assert catalog.default() == env_spec()
    assert DEFAULT_SLUG in catalog.entries() and "embeddings" not in catalog.entries()
    assert catalog.get("embeddings") is None
    assert catalog.available("embeddings", None) is False
    assert catalog.access("embeddings", None).allowed is False

    # El default de embeddings sale de la base, con los headers de OpenRouter y el prefijo.
    spec = catalog.embedding_default()
    assert (spec.slug, spec.model, spec.url, spec.query_prefix) == (
        "embeddings", "qwen/qwen3-embedding-8b", OPENROUTER_URL, "Instruct: x\nQuery: ")
    assert spec.headers == OPENROUTER_HEADERS and spec.key == "sk-or-v1-1234"
    assert "sk-or-v1-1234" not in repr(spec)
    assert "embeddings" in catalog.embedding_entries()

    # Ningun agente puede usar un slug de embeddings en una etapa ni en analysis.llm.
    acme = make_client(admin, "acme")
    user = client_user(api, admin, acme, email="acme-emb@example.com")
    r = admin.post(f"{V1}/agents", json={"client_id": acme["id"], "name": "E", "slug": "e",
                                         "definition": definition("embeddings")})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "llm.stages.0.model", r.text
    base = reference_data("sales_discovery")
    r = admin.post(f"{V1}/agents", json={
        "client_id": acme["id"], "name": "E2", "slug": "e2",
        "definition": {**base, "analysis": {**base["analysis"], "llm": {"model": "embeddings"}}}})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "analysis.llm.model", r.text

    # GET /llm/models igual que hoy: solo chat, con las mismas claves y sin el de embeddings.
    models = user.get(f"{V1}/llm/models").json()
    assert [m["slug"] for m in models] == [DEFAULT_SLUG]
    assert set(models[0]) == {"slug", "label", "description", "is_default", "params", "defaults",
                              "thinking_defaults"}
    assert "embeddings" not in user.get(f"{V1}/llm/params").text
    rows = {r["slug"]: r for r in admin.get(f"{V1}/admin/llm-models").json()}
    assert (rows[DEFAULT_SLUG]["task"], rows["embeddings"]["task"], rows["embeddings"]["used_by"]) == (
        "chat", "embedding", 0)


def test_default_por_task_y_task_inmutable(api, admin):
    server = new_server(admin)
    chat = new_model(admin, server, slug="chat", is_default=True)
    emb1 = new_embedding(admin, server, slug="emb1", is_default=True)
    emb2 = new_embedding(admin, server, slug="emb2")
    # Marcar otro default de embeddings no toca el de chat.
    r = admin.patch(f"{V1}/admin/llm-models/{emb2['id']}", json={"is_default": True})
    assert r.status_code == 200, r.text
    with api.sessions() as s:
        rows = {row.slug: row.is_default for row in s.scalars(select(InferenceModel))}
    assert rows == {"chat": True, "emb1": False, "emb2": True}
    # El tipo no se cambia.
    for model in (emb2, chat):
        r = admin.patch(f"{V1}/admin/llm-models/{model['id']}", json={"task": "chat" if model is emb2 else "embedding"})
        assert r.status_code == 422 and r.json()["code"] == "task_immutable"
    r = admin.patch(f"{V1}/admin/llm-models/{emb2['id']}", json={"query_prefix": ""})
    assert r.status_code == 200 and r.json()["query_prefix"] == ""


def test_embedding_sin_params_y_query_prefix_hasta_500(api, admin):
    server = new_server(admin)
    for extra in ({"params": ["temperature"]}, {"defaults": {"temperature": 0.5}},
                  {"thinking_defaults": {"temperature": 0.5}}, {"reasoning": "template"},
                  {"provider": {"only": ["baseten"]}}):
        r = admin.post(f"{V1}/admin/llm-models", json={
            "slug": "mala", "label": "x", "server_id": server["id"], "model": "m",
            "task": "embedding", **extra})
        assert r.status_code == 422 and r.json()["code"] == "invalid_embedding", extra
    r = admin.post(f"{V1}/admin/llm-models", json={
        "slug": "larga", "label": "x", "server_id": server["id"], "model": "m",
        "task": "embedding", "query_prefix": "x" * 501})
    assert r.status_code == 422
    ok = new_embedding(admin, server, slug="justa", query_prefix="x" * 500)
    assert len(ok["query_prefix"]) == 500
    # Un chat conserva params, defaults y razonamiento como hoy.
    chat = new_model(admin, server, slug="conv")
    assert chat["params"] == ["temperature", "max_tokens", "enable_thinking"]


def test_rotar_key_y_deshabilitar_openrouter_con_default_de_embeddings(api, admin):  # noqa: F811
    seed_default(api)
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1111")
    new_embedding(admin, server, slug="embeddings", is_default=True)
    # Rotar la key de OpenRouter funciona: el default de embeddings puede estar en un servidor restringido.
    r = admin.patch(f"{V1}/admin/llm-servers/{server['id']}", json={"api_key": "sk-or-v1-2222"})
    assert r.status_code == 200 and r.json()["last4"] == "2222", r.text
    catalog = catalog_of(api)
    assert catalog.embedding_default().key == "sk-or-v1-2222"
    # Deshabilitar el servidor del default de embeddings no.
    r = admin.patch(f"{V1}/admin/llm-servers/{server['id']}", json={"enabled": False})
    assert r.status_code == 422 and r.json()["code"] == "default_server_disabled"
    # Un default de chat en OpenRouter sigue prohibido.
    r = admin.post(f"{V1}/admin/llm-models", json={"slug": "chat-or", "label": "x", "server_id": server["id"],
                                                   "model": "vendor/m", "is_default": True})
    assert r.status_code == 422 and r.json()["code"] == "default_restricted"


def test_embedding_access_global_key_propia_e_ilegible(api, admin, monkeypatch):  # noqa: F811
    seed_default(api)
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-global-1111")
    new_embedding(admin, server, slug="embeddings", is_default=True)
    acme, otro, tercero = (make_client(admin, "acme"), make_client(admin, "otro"),
                           make_client(admin, "tercero"))
    enable(admin, server, otro, api_key="sk-otro-2222")
    enable(admin, server, tercero)              # fila sin key propia: la global
    catalog = catalog_of(api)
    assert catalog.embedding_default().key == "sk-global-1111"
    # Sin fila: la key global. La del cliente que no tiene equipo: la global.
    for client_id in (acme["id"], None):
        access = catalog.embedding_access(client_id)
        assert access.allowed is True and access.key is None
    own = catalog.embedding_access(otro["id"])
    assert own.allowed is True and own.key == "sk-otro-2222"
    shared = catalog.embedding_access(tercero["id"])
    assert shared.allowed is True and shared.key is None
    # Key ilegible: no cae a la global; el cliente sin fila sigue con la global. La key del servidor sigue bien.
    from app.whatsapp import crypto
    k1 = settings.wa_token_key
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    with api.sessions() as s:
        row = s.get(InferenceServerClient, (server["id"], otro["id"]))
        row.api_key_enc = crypto.encrypt("sk-otro-2222")
        s.commit()
    monkeypatch.setattr(settings, "wa_token_key", k1)
    catalog.refresh()
    bad = catalog.embedding_access(otro["id"])
    assert bad.allowed is False and "descifrar" in bad.reason and bad.key is None
    assert catalog.embedding_access(acme["id"]).allowed is True


def test_dbcatalog_start_carga_sincronica_antes_de_leer(api, admin, monkeypatch):  # noqa: F811
    """F1: un DbCatalog con el refresco en segundo plano apagado ya tiene cargado el default de la DB al
    construir; no usa el fallback del .env con default en la base."""
    from app.llm.catalog import DbCatalog

    seed_default(api)
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    new_embedding(admin, server, slug="qa-embed-e3b", model="qa-embed-e3c", is_default=True)
    monkeypatch.setattr(settings, "embeddings_api_key", "sk-env")
    monkeypatch.setattr(settings, "embeddings_model", "env-old-model")
    monkeypatch.setattr(DbCatalog, "_loop", lambda self: None)
    catalog = DbCatalog(api.sessions, start=True)
    assert catalog.embedding_default().slug == "qa-embed-e3b"
    assert catalog.embedding_default().model == "qa-embed-e3c"
    assert catalog.embedding_default().key == "sk-or-v1-1234"


def test_embedding_test_model_embebe_dos_textos(api, admin, monkeypatch):  # noqa: F811
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-9999")
    row = new_embedding(admin, server, slug="embeddings")
    calls = []

    def fake_embed_sync(emb, texts, timeout):
        calls.append((emb, texts, timeout))
        return [np.ones(4096, dtype=np.float32), np.ones(4096, dtype=np.float32)]

    monkeypatch.setattr(inference_embeddings, "embed_sync", fake_embed_sync)
    out = admin.post(f"{V1}/admin/llm-models/{row['id']}/test").json()
    assert out["last_test_ok"] is True
    assert out["last_test_detail"].startswith("4096 dimensiones · ") and out["last_test_detail"].endswith(" ms")
    emb, texts, _ = calls[0]
    assert len(texts) == 2 and emb.url == OPENROUTER_URL and emb.key == "sk-or-v1-9999"

    def fail(emb, texts, timeout):
        raise inference_embeddings.EmbedError("embeddings: HTTP 401")

    monkeypatch.setattr(inference_embeddings, "embed_sync", fail)
    out = admin.post(f"{V1}/admin/llm-models/{row['id']}/test").json()
    assert out["last_test_ok"] is False and out["last_test_detail"] == "embeddings: HTTP 401"
    assert "sk-or-v1-9999" not in json.dumps(out)

    monkeypatch.setattr(inference_embeddings, "embed_sync", lambda emb, texts, timeout: [np.ones(3), np.ones(4)])
    out = admin.post(f"{V1}/admin/llm-models/{row['id']}/test").json()
    assert out["last_test_ok"] is False and "dimensiones distintas" in out["last_test_detail"]


def test_seed_embeddings_sin_key_log_y_nada(sessions, capsys, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_api_key", "")
    with sessions() as s:
        seed_embeddings(s)
        s.commit()
        assert s.query(InferenceModel).count() == 0 and s.query(InferenceServer).count() == 0
    assert "EMBEDDINGS_API_KEY" in capsys.readouterr().out


def test_seed_embeddings_sin_wa_token_key(sessions, capsys, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_api_key", "sk-or-v1-emb-1234")
    monkeypatch.setattr(settings, "wa_token_key", "")
    with sessions() as s:
        seed_embeddings(s)
        s.commit()
        assert s.query(InferenceModel).count() == 0 and s.query(InferenceServer).count() == 0
    assert "WA_TOKEN_KEY" in capsys.readouterr().out


def test_seed_embeddings_crea_servidor_y_modelo_idempotente(sessions, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_url", OPENROUTER_URL)
    monkeypatch.setattr(settings, "embeddings_api_key", "sk-or-v1-emb-1234")
    monkeypatch.setattr(settings, "embeddings_model", "qwen/qwen3-embedding-8b")
    monkeypatch.setattr(settings, "embeddings_query_prefix", "Instruct: x\nQuery: ")
    with sessions() as s:
        seed_embeddings(s)
        seed_embeddings(s)
        s.commit()
        server = s.scalar(select(InferenceServer))
        assert (server.kind, server.base_url, server.last4) == ("openrouter", OPENROUTER_URL, "1234")
        assert server.api_key_enc.startswith("fernet:") and "emb-1234" not in server.api_key_enc
        model = s.scalar(select(InferenceModel).where(InferenceModel.task == "embedding"))
        assert (model.slug, model.model, model.query_prefix, model.is_default) == (
            DEFAULT_EMBEDDING_SLUG, "qwen/qwen3-embedding-8b", "Instruct: x\nQuery: ", True)
    catalog = DbCatalog(sessions, start=False)
    assert catalog.refresh() is True
    # Sembrar no cambia la huella: el default de la base es el mismo del .env (mismo slug y modelo).
    assert catalog.embedding_default() == env_embedding_spec()
    assert catalog.embedding_default().slug == DEFAULT_EMBEDDING_SLUG


def test_seed_embeddings_servidor_compatible_interno(sessions, monkeypatch):
    monkeypatch.setattr(settings, "inference_internal_hosts", "vllm-emb")
    monkeypatch.setattr(settings, "embeddings_url", "http://vllm-emb:8000/v1")
    monkeypatch.setattr(settings, "embeddings_api_key", "k-emb-5678")
    with sessions() as s:
        seed_embeddings(s)
        s.commit()
        server = s.scalar(select(InferenceServer))
        assert (server.kind, server.base_url, server.last4) == (
            "openai_compatible", "http://vllm-emb:8000/v1", "5678")


def test_catalogo_sin_embedding_en_la_base_usa_el_env(sessions, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_api_key", "sk-env-1")
    monkeypatch.setattr(settings, "embeddings_model", "env/model")
    with sessions() as s:
        seed_inference(s)
        s.commit()
    catalog = DbCatalog(sessions, start=False)
    assert catalog.refresh() is True
    spec = catalog.embedding_default()
    assert spec.slug == DEFAULT_EMBEDDING_SLUG and spec.model == "env/model"
    assert spec == env_embedding_spec()
    monkeypatch.setattr(settings, "embeddings_api_key", "")
    assert catalog.embedding_default() is None


# --- avance, reindex-preview y kick del default de embeddings (E3) ---------------------------

def _conocimiento(api, admin, *, slug="acme"):
    client = make_client(admin, slug, max_knowledge_entries=10)
    with api.sessions() as s:
        base = KnowledgeBase(client_id=client["id"], slug="info", name="Info")
        s.add(base)
        s.flush()
        s.commit()
        return client, base.id


def test_index_del_default_de_embeddings(api, admin):  # noqa: F811
    seed_default(api)
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    emb = new_embedding(admin, server, slug="embeddings", is_default=True)
    otro = new_embedding(admin, server, slug="otra", model="otro/model")
    client, base_id = _conocimiento(api, admin)
    current = "atentina:embeddings:qwen/qwen3-embedding-8b"
    with api.sessions() as s:
        s.add(KnowledgeEntry(base_id=base_id, client_id=client["id"], title="Hecha", content="Texto",
                             source="manual", embedding=b"\x00" * 16, embedding_model=current))
        s.add(KnowledgeEntry(base_id=base_id, client_id=client["id"], title="Pendiente", content="Texto",
                             source="manual"))
        s.add(KnowledgeGap(client_id=client["id"], question="¿Pregunta?", question_norm="pregunta",
                           occurrences=1, last_seen_at=utcnow(), status="pending",
                           embedding=b"\x00" * 16, embedding_model=current))
        s.commit()
    rows = {r["slug"]: r for r in admin.get(f"{V1}/admin/llm-models").json()}
    assert rows[emb["slug"]]["index"] == {"done": 2, "total": 3}
    assert rows[otro["slug"]]["index"] is None
    assert rows[DEFAULT_SLUG]["index"] is None


def test_reindex_preview_filas_tokens_y_costo(api, admin, monkeypatch):  # noqa: F811
    seed_default(api)
    # Servidor interno (no OpenRouter): no consulta precio y el costo es null.
    interno = new_server(admin)
    emb = new_embedding(admin, interno, slug="emb-interno", is_default=True)
    client, base_id = _conocimiento(api, admin, slug="qa_preview")
    current = f"atentina:emb-interno:{emb['model']}"
    with api.sessions() as s:
        s.add(KnowledgeEntry(base_id=base_id, client_id=client["id"], title="Hola", content="Mundo",
                             source="manual", embedding=b"\x00" * 16, embedding_model=current))
        s.add(KnowledgeEntry(base_id=base_id, client_id=client["id"], title="Pendiente", content="Texto",
                             source="manual"))
        s.add(KnowledgeGap(client_id=client["id"], question="¿Pregunta?", question_norm="pregunta",
                           occurrences=1, last_seen_at=utcnow(), status="pending"))
        s.commit()

    async def no_llamar(_model):
        raise AssertionError("un servidor que no es OpenRouter no consulta precio")

    monkeypatch.setattr(inference_catalog_service.openrouter, "model_price", no_llamar)
    out = admin.get(f"{V1}/admin/llm-models/{emb['id']}/reindex-preview").json()
    chars = len("Pendiente\nTexto") + len("¿Pregunta?")
    assert out == {"entries": 1, "gaps": 1, "tokens": chars // 4, "cost_usd": None}
    # Con otro modelo cambia la huella: entra también la que estaba con la huella vieja.
    out = admin.get(f"{V1}/admin/llm-models/{emb['id']}/reindex-preview",
                    params={"model": "vendor/nuevo"}).json()
    chars += len("Hola\nMundo")
    assert out["entries"] == 2 and out["tokens"] == chars // 4

    # OpenRouter: con precio de la API publica, costo = tokens * precio; sin precio, null.
    or_server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    emb_or = new_embedding(admin, or_server, slug="emb-or", model="qwen/qwen3-embedding-8b", is_default=True)
    pedidos = []

    async def precio(model):
        pedidos.append(model)
        return 0.000002

    monkeypatch.setattr(inference_catalog_service.openrouter, "model_price", precio)
    out = admin.get(f"{V1}/admin/llm-models/{emb_or['id']}/reindex-preview",
                    params={"model": "qwen/otro-embedding"}).json()
    assert pedidos == ["qwen/otro-embedding"]
    assert out["entries"] == 2 and out["gaps"] == 1
    assert out["cost_usd"] == pytest.approx(out["tokens"] * 0.000002)

    async def sin_precio(_model):
        return None

    monkeypatch.setattr(inference_catalog_service.openrouter, "model_price", sin_precio)
    out = admin.get(f"{V1}/admin/llm-models/{emb_or['id']}/reindex-preview").json()
    assert out["cost_usd"] is None


def test_cambiar_default_de_embeddings_refresca_y_despierta(api, admin, monkeypatch):  # noqa: F811
    seed_default(api)
    server = new_server(admin, name="OpenRouter", kind="openrouter", api_key="sk-or-v1-1234")
    emb1 = new_embedding(admin, server, slug="emb1", is_default=True)
    emb2 = new_embedding(admin, server, slug="emb2")
    catalog = catalog_of(api)
    assert catalog.embedding_default().slug == "emb1"
    kicks = []
    monkeypatch.setattr(knowledge, "kick", lambda: kicks.append(1))

    # Editar el label de un embedding no despierta al barredor.
    r = admin.patch(f"{V1}/admin/llm-models/{emb1['id']}", json={"label": "Otro"})
    assert r.status_code == 200 and kicks == []
    # Marcar otro default refresca el catálogo en el acto y despierta al barredor.
    r = admin.patch(f"{V1}/admin/llm-models/{emb2['id']}", json={"is_default": True})
    assert r.status_code == 200 and kicks == [1]
    assert catalog.embedding_default().slug == "emb2"
    # Cambiar el model del default también.
    r = admin.patch(f"{V1}/admin/llm-models/{emb2['id']}", json={"model": "vendor/nuevo"})
    assert r.status_code == 200 and kicks == [1, 1]
    assert catalog.embedding_default().model == "vendor/nuevo"
    # Crear un embedding default despierta y refresca.
    emb3 = new_embedding(admin, server, slug="emb3", is_default=True)
    assert kicks == [1, 1, 1] and catalog.embedding_default().slug == emb3["slug"]

    # Un modelo de chat no despierta al barredor de embeddings.
    chat = new_model(admin, new_server(admin, name="otro"), slug="chat-2", is_default=True)
    assert chat["is_default"] is True and kicks == [1, 1, 1]
