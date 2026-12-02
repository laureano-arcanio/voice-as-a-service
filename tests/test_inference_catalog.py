"""Catalogo de inferencia de Atentina (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina"): tabla,
seed, catalogo de la base, API del admin y sus reglas (SSRF, keys, default unico)."""
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.agents.templates import reference_data
from app.cli import seed_inference
from app.config import settings
from app.llm import checks
from app.llm.catalog import DEFAULT_SLUG, DbCatalog, EnvCatalog, set_catalog
from app.llm.spec import env_spec
from app.models import Agent, InferenceModel, InferenceServer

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


def test_available_does_not_restrict_yet(sessions):
    """En esta fase `available` solo mira que exista y este habilitado; los servidores externos llegan
    con la disponibilidad por cliente."""
    with sessions() as s:
        seed_inference(s)
        s.commit()
    catalog = DbCatalog(sessions, start=False)
    catalog.refresh()
    assert catalog.available(DEFAULT_SLUG, "cualquier-cliente") is True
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
