"""Catalogo de inferencia de Atentina (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina"): tabla,
seed, catalogo de la base, API del admin y sus reglas (SSRF, keys, default unico), clientes habilitados en
un servidor restringido y su key propia."""
import asyncio
import json

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.agents.templates import reference_data
from app.cli import seed_inference
from app.config import settings
from app.conversation.engine import ConversationEngine
from app.conversation.models import AgentTurn, Workflow
from app.llm import checks
from app.llm import client as client_module
from app.llm.catalog import DEFAULT_SLUG, DbCatalog, EnvCatalog, set_catalog
from app.llm.resolver import BREAKER_FAILS, LLMResolver
from app.llm.spec import env_spec
from app.models import Agent, InferenceModel, InferenceServer, InferenceServerClient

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
