"""API: auth, permisos por cliente, tiers, clientes, agentes versionados, numeros y llamadas."""
import pytest

from app.agents.templates import reference_data
from app.conversation.models import WEB_CHAT_CHANNEL, AgentTurn, Extraction
from app.models import (
    CallMode,
    CallRow,
    CallStatus,
    CampaignContact,
    Contact,
    ConversationRow,
    Role,
    User,
    WaMessage,
    WaThread,
    WebChat,
    WebWidget,
)
from app.services.security import hash_password

V1 = "/api/v1"
ADMIN = ("admin@example.com", "admin-password-1")


@pytest.fixture
def admin(api):
    with api.sessions() as s:
        s.add(User(email=ADMIN[0], password_hash=hash_password(ADMIN[1]), role=Role.admin))
        s.commit()
    return api.login(*ADMIN)


def make_tier(admin, **limits):
    limits.setdefault("unified_minutes", False)     # como el modo separado de siempre
    r = admin.post(f"{V1}/tiers", json={"name": limits.pop("name", "Pyme"), **limits})
    assert r.status_code == 201, r.text
    return r.json()


def make_client(admin, slug="acme", tier=None, **tier_limits):
    tier = tier or make_tier(admin, name=f"tier-{slug}", **tier_limits)
    r = admin.post(f"{V1}/clients", json={"name": slug.title(), "slug": slug, "tier_id": tier["id"]})
    assert r.status_code == 201, r.text
    return r.json()


def make_agent(admin, client, template="sales_discovery", **extra):
    """template: un agente de referencia (app/agents/reference/), como definicion."""
    r = admin.post(f"{V1}/agents", json={"client_id": client["id"], "name": "Ventas",
                                         "definition": reference_data(template), **extra})
    assert r.status_code == 201, r.text
    return r.json()


def client_user(api, admin, client, email="ana@acme.com", client_role=None):
    body = {"email": email, "password": "cliente-password-1", "role": "client", "client_id": client["id"]}
    if client_role:
        body["client_role"] = client_role
    r = admin.post(f"{V1}/users", json=body)
    assert r.status_code == 201, r.text
    return api.login(email, "cliente-password-1")


# ---------- auth ----------

def test_login_me_logout(api, admin):
    me = admin.get(f"{V1}/auth/me").json()
    assert me["email"] == ADMIN[0] and me["role"] == "admin" and me["client_id"] is None
    assert admin.post(f"{V1}/auth/logout").status_code == 204
    assert admin.get(f"{V1}/auth/me").status_code == 401


def test_login_rejects_bad_password_and_unknown_email(api, admin):
    assert api.client.post(f"{V1}/auth/login", json={"email": ADMIN[0], "password": "nope"}).status_code == 401
    r = api.client.post(f"{V1}/auth/login", json={"email": "otro@example.com", "password": "nope"})
    assert r.status_code == 401 and r.json()["code"] == "invalid_credentials"


def test_requires_auth(api):
    assert api.client.get(f"{V1}/agents").status_code == 401


def test_deactivated_user_loses_access(api, admin):
    c = make_client(admin)
    user = client_user(api, admin, c)
    # Otro Admin: el cliente no puede quedar sin uno (services/team_access.py).
    admin.post(f"{V1}/users", json={"email": "otro-admin@acme.com", "password": "cliente-password-1",
                                     "role": "client", "client_id": c["id"]}).raise_for_status()
    uid = user.get(f"{V1}/auth/me").json()["id"]
    admin.patch(f"{V1}/users/{uid}", json={"active": False}).raise_for_status()
    assert user.get(f"{V1}/auth/me").status_code == 401


def test_api_key_auth_and_revoke(api, admin):
    c = make_client(admin)
    created = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "crm"}).json()
    assert created["key"].startswith("vaas_") and created["prefix"] == created["key"][:12]
    headers = {"Authorization": f"Bearer {created['key']}"}
    assert api.client.get(f"{V1}/agents", headers=headers).status_code == 200
    # Una API key no administra API keys ni ve otros clientes.
    assert api.client.get(f"{V1}/clients/{c['id']}/api-keys", headers=headers).status_code == 403
    admin.delete(f"{V1}/clients/{c['id']}/api-keys/{created['id']}")
    assert api.client.get(f"{V1}/agents", headers=headers).status_code == 401


# ---------- permisos ----------

def test_client_user_sees_only_its_client(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    make_agent(admin, acme)
    other_agent = make_agent(admin, other)
    user = client_user(api, admin, acme)
    assert [c["slug"] for c in user.get(f"{V1}/clients").json()] == ["acme"]
    assert {a["client_id"] for a in user.get(f"{V1}/agents").json()} == {acme["id"]}
    assert user.get(f"{V1}/agents", params={"client_id": other["id"]}).status_code == 403
    # Recurso de otro cliente: 404, no se revela que existe.
    assert user.get(f"{V1}/agents/{other_agent['id']}").status_code == 404
    assert user.get(f"{V1}/clients/{other['id']}/usage").status_code == 404


def test_client_user_cannot_administer(api, admin):
    acme = make_client(admin)
    user = client_user(api, admin, acme)
    assert user.get(f"{V1}/tiers").status_code == 403
    assert user.patch(f"{V1}/clients/{acme['id']}", json={"active": False}).status_code == 403
    # El prompt que arma el motor es del cliente tambien (desde el 27-oct-2026, docs/ARQUITECTURA.md).
    agent = make_agent(admin, acme)
    assert user.post(f"{V1}/agents/prompt", json={"definition": agent["definition"]}).status_code == 200


def test_client_user_manages_its_own_agents(api, admin):
    acme = make_client(admin)
    user = client_user(api, admin, acme)
    # Sin client_id: en su cliente. Con el suyo, tambien.
    r = user.post(f"{V1}/agents", json={"name": "Recepción", "template_id": "asistente"})
    assert r.status_code == 201, r.text
    agent = r.json()
    assert agent["client_id"] == acme["id"] and agent["slug"] == "recepcion" and agent["own_agent"] is False
    blank = user.post(f"{V1}/agents", json={"client_id": acme["id"], "name": "En blanco"})
    assert blank.status_code == 201 and blank.json()["client_id"] == acme["id"]
    assert user.post(f"{V1}/agents", json={"name": "Recepción"}).status_code == 409

    renamed = user.patch(f"{V1}/agents/{agent['id']}", json={"name": "Recepción 2", "description": "Atiende"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Recepción 2"
    definition = {**agent["definition"], "prompt": agent["definition"]["prompt"] + "\nAtendemos de 9 a 18."}
    v2 = user.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": definition})
    assert v2.status_code == 200 and v2.json()["version"] == 2
    versions = user.get(f"{V1}/agents/{agent['id']}/versions").json()
    assert [v["version"] for v in versions] == [2, 1] and versions[0]["created_by_email"] == "ana@acme.com"
    bad = user.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": {**definition, "prompt": "x" * 40_001}})
    assert bad.status_code == 422

    assert user.patch(f"{V1}/agents/{agent['id']}", json={"archived": True}).json()["archived"] is True
    assert user.patch(f"{V1}/agents/{agent['id']}", json={"archived": False}).json()["archived"] is False
    assert user.delete(f"{V1}/agents/{agent['id']}").status_code == 204
    assert [a["name"] for a in user.get(f"{V1}/agents").json()] == ["En blanco"]
    # Un admin sigue eligiendo el cliente: sin client_id no hay donde crearlo.
    assert admin.post(f"{V1}/agents", json={"name": "x"}).status_code == 422


@pytest.mark.parametrize("auth", ["user", "api_key"])
def test_client_cannot_touch_agents_of_another_client(api, admin, auth):
    """Crear, editar, versionar, archivar y borrar: solo en el cliente propio. Lo ajeno da 404 y queda igual."""
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    theirs = make_agent(admin, other)
    if auth == "user":
        mine = client_user(api, admin, acme)
        headers = {}
    else:
        key = admin.post(f"{V1}/clients/{acme['id']}/api-keys", json={"name": "erp"}).json()["key"]
        mine, headers = api.client, {"Authorization": f"Bearer {key}"}

    r = mine.post(f"{V1}/agents", json={"client_id": other["id"], "name": "Intruso"}, headers=headers)
    assert r.status_code == 404
    assert mine.post(f"{V1}/agents", json={"client_id": "no-existe", "name": "Intruso"}, headers=headers
                     ).status_code == 404
    url = f"{V1}/agents/{theirs['id']}"
    assert mine.patch(url, json={"name": "Tomado", "archived": True}, headers=headers).status_code == 404
    changed = {**theirs["definition"], "knowledge": "cambiado"}
    assert mine.put(f"{url}/definition", json={"definition": changed}, headers=headers).status_code == 404
    assert mine.get(f"{url}/versions", headers=headers).status_code == 404
    assert mine.get(f"{url}/versions/1", headers=headers).status_code == 404
    assert mine.delete(url, headers=headers).status_code == 404

    after = admin.get(url).json()
    assert (after["name"], after["version"], after["archived"]) == ("Ventas", 1, False)
    assert after["definition"] == theirs["definition"]
    assert [a["id"] for a in admin.get(f"{V1}/agents", params={"client_id": other["id"]}).json()] == [theirs["id"]]
    assert admin.get(f"{V1}/agents", params={"client_id": acme["id"]}).json() == []

    # En el suyo si: con la API key el autor de la version queda vacio.
    own = mine.post(f"{V1}/agents", json={"name": "Propio"}, headers=headers)
    assert own.status_code == 201 and own.json()["client_id"] == acme["id"]
    assert [a["id"] for a in mine.get(f"{V1}/agents", headers=headers).json()] == [own.json()["id"]]


# ---------- tiers y clientes ----------

def test_tier_crud_and_in_use(api, admin):
    tier = make_tier(admin, name="Basico", max_concurrent_calls=2, inbound_minutes=100)
    assert tier["outbound_minutes"] is None
    assert admin.post(f"{V1}/tiers", json={"name": "Basico"}).status_code == 409
    upd = admin.patch(f"{V1}/tiers/{tier['id']}", json={"inbound_minutes": None, "outbound_minutes": 50}).json()
    assert upd["inbound_minutes"] is None and upd["outbound_minutes"] == 50 and upd["max_concurrent_calls"] == 2
    make_client(admin, tier=tier)
    assert admin.delete(f"{V1}/tiers/{tier['id']}").status_code == 409
    assert admin.post(f"{V1}/tiers", json={"name": "x", "inbound_minutes": -1}).status_code == 422
    # Cantidad de llamadas por hora, dia y mes: se cargan y se sacan como los demas limites.
    free = make_tier(admin, name="Free", max_calls_per_hour=20, max_calls_per_day=20)
    assert (free["max_calls_per_hour"], free["max_calls_per_day"], free["max_calls_per_month"]) == (20, 20, None)
    upd = admin.patch(f"{V1}/tiers/{free['id']}", json={"max_calls_per_day": None, "max_calls_per_month": 100}).json()
    assert (upd["max_calls_per_hour"], upd["max_calls_per_day"], upd["max_calls_per_month"]) == (20, None, 100)
    assert admin.post(f"{V1}/tiers", json={"name": "y", "max_calls_per_hour": -1}).status_code == 422


def test_tier_minutes_modes_and_derivation(api, admin):
    # Unificado sin call_minutes: el mayor de los dos sentidos. Con alguno ilimitado, ilimitado.
    t = admin.post(f"{V1}/tiers", json={"name": "Uni", "inbound_minutes": 100, "outbound_minutes": 300})
    assert t.status_code == 201, t.text
    assert (t.json()["unified_minutes"], t.json()["call_minutes"]) == (True, 300)
    assert admin.post(f"{V1}/tiers", json={"name": "Uni2", "inbound_minutes": None, "outbound_minutes": 300}
                      ).json()["call_minutes"] is None
    # Dos bolsas: call_minutes se guarda pero no se deriva ni se pisa.
    sep = admin.post(f"{V1}/tiers", json={"name": "Sep", "unified_minutes": False, "inbound_minutes": 20,
                                          "outbound_minutes": 30})
    assert (sep.json()["unified_minutes"], sep.json()["call_minutes"]) == (False, None)
    # Pasar a unificado sin call_minutes lo deriva de los valores vigentes...
    upd = admin.patch(f"{V1}/tiers/{sep.json()['id']}", json={"unified_minutes": True}).json()
    assert (upd["call_minutes"], upd["inbound_minutes"], upd["outbound_minutes"]) == (30, 20, 30)
    # ...y no pisa uno existente.
    upd = admin.patch(f"{V1}/tiers/{sep.json()['id']}", json={"unified_minutes": False, "call_minutes": 5}
                      ).json()
    upd = admin.patch(f"{V1}/tiers/{sep.json()['id']}", json={"unified_minutes": True}).json()
    assert upd["call_minutes"] == 5
    # Se lee y se ajusta como cualquier limite numerico.
    assert admin.get(f"{V1}/tiers/{t.json()['id']}").json()["call_minutes"] == 300


def test_client_create_and_change_tier(api, admin):
    c = make_client(admin)
    assert admin.post(f"{V1}/clients", json={"name": "A", "slug": "acme", "tier_id": c["tier"]["id"]}
                      ).status_code == 409
    assert admin.post(f"{V1}/clients", json={"name": "A", "slug": "Mal Slug", "tier_id": c["tier"]["id"]}
                      ).status_code == 422
    gold = make_tier(admin, name="Gold")
    assert admin.patch(f"{V1}/clients/{c['id']}", json={"tier_id": gold["id"]}).json()["tier"]["name"] == "Gold"


def test_client_with_conversations_cannot_be_deleted(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    admin.post(f"{V1}/calls", json={"agent_id": agent["id"]})
    assert admin.delete(f"{V1}/clients/{c['id']}").status_code == 409
    empty = make_client(admin, "vacio")
    assert admin.delete(f"{V1}/clients/{empty['id']}").status_code == 204


# ---------- agentes ----------

def test_agent_from_template_and_versions(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c, template="demo_booking")
    assert agent["slug"] == "ventas" and agent["version"] == 1 and agent["own_agent"] is False
    assert agent["definition"]["id"] == "ventas" and agent["voice"] == "sofia"

    definition = agent["definition"]
    definition["first_message"] = "Hola, soy Sofía."
    v2 = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": definition}).json()
    assert v2["version"] == 2 and v2["definition"]["version"] == 2
    # Sin cambios no crea version.
    same = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": v2["definition"]}).json()
    assert same["version"] == 2
    versions = admin.get(f"{V1}/agents/{agent['id']}/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    v1 = admin.get(f"{V1}/agents/{agent['id']}/versions/1").json()
    assert v1["definition"]["first_message"] != "Hola, soy Sofía."


def test_invalid_definition_reports_paths(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    analysis = agent["definition"]["analysis"]
    bad = {**agent["definition"], "analysis": {**analysis, "fields": [{"name": "Mal Nombre", "description": "x"}]}}
    r = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": bad})
    assert r.status_code == 422 and r.json()["code"] == "invalid_definition"
    assert r.json()["errors"] == [{"path": "analysis.fields.0.name",
                                   "message": "Mal Nombre: usar minusculas, numeros y _ (ej. contact_name)"}]
    wrong_voice = {**agent["definition"], "agent": {**agent["definition"]["agent"], "voice": "no_existe"}}
    r = admin.post(f"{V1}/agents/validate", json={"definition": wrong_voice}).json()
    assert r["errors"][0]["path"] == "agent.voice"


def test_agent_slug_unique_per_client(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    make_agent(admin, acme)
    assert admin.post(f"{V1}/agents", json={"client_id": acme["id"], "name": "Ventas", "template_id": "asistente"}
                      ).status_code == 409
    make_agent(admin, other)


def test_archived_agent_cannot_call_and_used_agent_cannot_be_deleted(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).status_code == 201
    assert admin.delete(f"{V1}/agents/{agent['id']}").status_code == 409
    assert admin.patch(f"{V1}/agents/{agent['id']}", json={"archived": True}).json()["archived"] is True
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).status_code == 409
    assert admin.get(f"{V1}/agents").json() == []
    assert len(admin.get(f"{V1}/agents", params={"include_archived": True}).json()) == 1


def test_templates_and_schema(api, admin):
    # La UI ofrece el asistente basico y una por rubro; los agentes de referencia (seed, eval, tests) no.
    templates = admin.get(f"{V1}/agent-templates").json()
    assert [t["id"] for t in templates] == ["asistente", "cobranzas", "gastronomia", "gimnasio", "inmobiliaria",
                                            "salud"]
    assert all("[AGENTE]" not in t["agent"] for t in templates)   # las marcas se completan
    assert admin.get(f"{V1}/agent-templates/asistente").json()["id"] == "asistente"
    assert admin.get(f"{V1}/agent-templates/demo_booking").status_code == 404
    props = admin.get(f"{V1}/agents/schema").json()["properties"]
    assert {"prompt", "first_message", "variables", "analysis"} <= set(props) and "objective" not in props


def test_create_agent_blank_or_template(api, admin):
    c = make_client(admin)
    # Sin definicion ni plantilla: en blanco, valido. Hay un solo motor: el motor que mande un cliente viejo
    # se ignora y no queda en la definicion.
    blank = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Nuevo", "engine": "structured"})
    assert blank.status_code == 201, blank.text
    assert blank.json()["own_agent"] is False and "engine" not in blank.json()["definition"]
    template = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Asistente",
                                                "template_id": "asistente"}).json()
    assert template["own_agent"] is False and "engine" not in template["definition"]
    assert admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "x", "template_id": "asistente",
                                            "definition": template["definition"]}).status_code == 422
    # La plantilla lleva la empresa del cliente y la voz elegida, que le da el nombre al agente.
    salud = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Turnos", "template_id": "salud",
                                             "voice": "tomas"}).json()
    assert salud["voice"] == "tomas" and salud["definition"]["agent"]["name"] == "Tomás"
    assert c["name"] in salud["definition"]["first_message"] and "[EMPRESA]" not in str(salud["definition"])
    assert admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "y", "voice": "tomas"}).status_code == 422
    assert admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "z", "template_id": "salud",
                                            "voice": "nadie"}).status_code == 422


def test_prompt_preview_comes_from_definition(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c, template="demo_booking")
    d = {**agent["definition"], "prompt": "# Objetivo\nObjetivo de prueba."}
    classic = admin.post(f"{V1}/agents/prompt", json={"definition": d}).json()
    assert "Objetivo de prueba." in classic["system"] and set(classic) == {"system", "tools"}
    whatsapp = admin.post(f"{V1}/agents/prompt", json={"definition": d, "channel": "whatsapp"}).json()
    assert "Objetivo de prueba." in whatsapp["system"] and "WhatsApp" in whatsapp["system"]
    # Una definicion vieja con motor (structured, assistant...) se lee igual: el motor se descarta.
    legacy = admin.post(f"{V1}/agents/prompt", json={"definition": {**d, "engine": "structured"}}).json()
    assert legacy["system"] == classic["system"]
    # Tu propio agente: solo el prompt opcional que se antepone (el resto es del cliente).
    own = admin.post(f"{V1}/agents/prompt", json={"definition": {
        **d, "external": {"connection": "c", "system": "Sos el agente de Acme."}}}).json()
    assert own["system"] == "Sos el agente de Acme."
    bad = admin.post(f"{V1}/agents/prompt", json={"definition": {**d, "prompt": "{{secrets.X}}"}})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_definition"


# ---------- numeros ----------

def test_phone_numbers(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    agent, other_agent = make_agent(admin, acme), make_agent(admin, other)
    n = admin.post(f"{V1}/phone-numbers", json={"client_id": acme["id"], "e164": "+541152630861",
                                                 "agent_id": agent["id"]}).json()
    assert n["agent_name"] == "Ventas"
    assert admin.post(f"{V1}/phone-numbers", json={"client_id": other["id"], "e164": "+541152630861"}
                      ).status_code == 409
    assert admin.patch(f"{V1}/phone-numbers/{n['id']}", json={"agent_id": other_agent["id"]}).status_code == 422
    assert admin.post(f"{V1}/phone-numbers", json={"client_id": acme["id"], "e164": "1152630861"}).status_code == 422
    assert admin.patch(f"{V1}/phone-numbers/{n['id']}", json={"agent_id": None}).json()["agent_id"] is None


# ---------- llamadas ----------

def test_test_call_and_outbound_call(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    number = admin.post(f"{V1}/phone-numbers", json={"client_id": c["id"], "e164": "+541100000001"}).json()
    test = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).json()
    assert test["mode"] == "prueba" and test["join_url"].endswith(test["room"])
    # Progreso de la derivacion con nombres en la prueba del panel; por telefono, nada.
    assert api.dispatched[-1]["handoff_progress"] == "names"
    out = admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "phone": "+54 9 11 5555-1234"}).json()
    assert out["mode"] == "saliente" and out["join_url"] is None
    meta = api.dispatched[-1]
    assert meta["phone"] == "+5491155551234" and meta["from_number"] == number["e164"]
    assert "handoff_progress" not in meta
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "phone": "123"}).status_code == 422
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "voice": "nadie"}).status_code == 422

    page = admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()
    assert page["total"] == 2 and {i["mode"] for i in page["items"]} == {"prueba", "saliente"}
    detail = admin.get(f"{V1}/calls/{out['conversation_id']}").json()
    assert detail["agent_name"] == "Ventas" and detail["call"]["client_number"] == number["e164"]


def test_call_recordings(api, admin, monkeypatch, tmp_path):
    from app.config import settings

    monkeypatch.setattr(settings, "call_recordings_dir", tmp_path)
    c = make_client(admin)
    agent = make_agent(admin, c)
    call = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).json()
    conversation_id = call["conversation_id"]

    assert admin.get(f"{V1}/calls/{conversation_id}").json()["recordings"] == []
    assert admin.get(f"{V1}/calls/{conversation_id}/recordings/1").status_code == 404

    rec_dir = tmp_path / conversation_id
    rec_dir.mkdir()
    (rec_dir / "001.wav").write_bytes(b"RIFF....WAVEfmt ")
    (rec_dir / "002.wav").write_bytes(b"RIFF....WAVEfmt ")

    assert admin.get(f"{V1}/calls/{conversation_id}").json()["recordings"] == [1, 2]
    r = admin.get(f"{V1}/calls/{conversation_id}/recordings/1")
    assert r.status_code == 200 and r.content == b"RIFF....WAVEfmt " and r.headers["content-type"] == "audio/wav"
    assert admin.get(f"{V1}/calls/{conversation_id}/recordings/3").status_code == 404

    # Otro cliente no puede escuchar las grabaciones de esta llamada.
    other = make_client(admin, "otro")
    key = admin.post(f"{V1}/clients/{other['id']}/api-keys", json={"name": "k"}).json()["key"]
    headers = {"Authorization": f"Bearer {key}"}
    assert api.client.get(f"{V1}/calls/{conversation_id}/recordings/1", headers=headers).status_code == 404


def test_delete_conversations_admin_only_and_not_active(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    conversation_id = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).json()["conversation_id"]

    # Solo admin: un usuario del cliente (y una API key) no borran.
    user = client_user(api, admin, c)
    assert user.delete(f"{V1}/calls/{conversation_id}").status_code == 403
    assert user.post(f"{V1}/calls/bulk-delete", json={"ids": [conversation_id]}).status_code == 403
    assert api.client.delete(f"{V1}/calls/{conversation_id}").status_code == 401
    # Con la llamada activa no se borra: el worker la recrearia.
    r = admin.delete(f"{V1}/calls/{conversation_id}")
    assert r.status_code == 409 and r.json()["code"] == "call_in_progress"
    with api.sessions() as s:
        s.query(CallRow).update({"status": CallStatus.finalizada})
        s.commit()
    assert admin.get(f"{V1}/calls/{conversation_id}").status_code == 200
    assert admin.delete(f"{V1}/calls/{conversation_id}").status_code == 204
    assert admin.get(f"{V1}/calls/{conversation_id}").status_code == 404
    assert admin.delete(f"{V1}/calls/{conversation_id}").status_code == 404


def test_delete_conversations_cascade_and_consumption(api, admin, monkeypatch, tmp_path):
    from app.config import settings

    monkeypatch.setattr(settings, "call_recordings_dir", tmp_path)
    c = make_client(admin, outbound_minutes=1)
    agent = make_agent(admin, c)
    call = admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "phone": "+5491155551234"}).json()
    conversation_id = call["conversation_id"]
    with api.sessions() as s:
        s.query(CallRow).update({"status": CallStatus.finalizada, "duration_seconds": 60})
        # Hilo, mensaje de WhatsApp y registro de campana que cuelgan de la conversacion.
        s.add(WaThread(conversation_id=conversation_id, account_id="acc-1", wa_id="5493515550000"))
        s.add(WaMessage(wamid="wamid-1", account_id="acc-1", conversation_id=conversation_id,
                        direction="in", wa_id="5493515550000", type="text", status="received"))
        contact = Contact(client_id=c["id"], phone="+5493515550000")
        s.add(CampaignContact(campaign_id="cmp-1", contact=contact, vars={"params": []},
                              conversation_id=conversation_id))
        s.commit()
    rec_dir = tmp_path / conversation_id
    rec_dir.mkdir()
    (rec_dir / "001.wav").write_bytes(b"RIFF....WAVEfmt ")
    assert admin.get(f"{V1}/reports/summary", params={"client_id": c["id"]}).json()["kpis"]["minutes"] == 1.0

    # En bloque: ids repetidos o inexistentes no fallan; devuelve cuantas habia.
    r = admin.post(f"{V1}/calls/bulk-delete", json={"ids": [conversation_id, conversation_id, "nope"]})
    assert r.status_code == 200 and r.json() == {"deleted": 1}

    assert not rec_dir.exists()
    assert admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()["total"] == 0
    # El consumo del mes tambien se va (la CallRow es la que cuenta minutos).
    kpis = admin.get(f"{V1}/reports/summary", params={"client_id": c["id"]}).json()["kpis"]
    assert kpis["conversations"] == 0 and kpis["minutes"] == 0
    assert admin.post(f"{V1}/calls/bulk-delete", json={"ids": ["nope"]}).json() == {"deleted": 0}
    assert admin.post(f"{V1}/calls/bulk-delete", json={"ids": []}).status_code == 422
    with api.sessions() as s:
        assert s.get(ConversationRow, conversation_id) is None
        assert s.get(CallRow, conversation_id) is None
        assert s.get(WaThread, conversation_id) is None
        assert s.query(WaMessage).filter_by(conversation_id=conversation_id).count() == 0
        recipient = s.query(CampaignContact).filter_by(campaign_id="cmp-1").one()
        assert recipient.conversation_id is None


def test_reanalyze_call_overwrites_fields_and_summary(api, admin):
    """POST /calls/{id}/analyze re-corre el análisis de una conversación terminada: pisa los datos y el
    resumen (lo que no extrae queda en null), suma tokens y marca la traza como re-análisis. La lista
    muestra `has_analysis` para el botón de la UI."""
    c = make_client(admin)
    agent = make_agent(admin, c)
    api.llm.turns = [AgentTurn(assistant_message="Gracias, Juan.", status="completed")]
    api.llm.extractions = [{"contact_name": "Juan"}]
    cid = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()["conversation_id"]
    admin.post(f"{V1}/conversations/{cid}/turns", json={"message": "Juan."})

    async def extract(workflow, state):
        return Extraction(fields={"company_name": "Acme"}, summary="Juan quiere una demo.",
                          input_tokens=7, output_tokens=3)
    api.llm.extract = extract
    r = admin.post(f"{V1}/calls/{cid}/analyze")
    assert r.status_code == 200 and r.json() == {"pending": False}
    detail = admin.get(f"{V1}/calls/{cid}").json()
    values = {f["name"]: f["value"] for f in detail["fields"]}
    assert values["company_name"] == "Acme" and values["contact_name"] is None
    assert detail["summary"] == "Juan quiere una demo."
    assert detail["messages"][-1]["llm"][-1]["kind"] == "reanalisis"
    # Los tokens de la corrida se suman; no toca minutos (la conversación de texto no tiene llamada).
    with api.sessions() as s:
        row = s.get(ConversationRow, cid)
        assert (row.llm_input_tokens, row.llm_output_tokens) == (7, 3)
    items = admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()["items"]
    assert items[0]["has_analysis"] is True


def test_reanalyze_call_with_the_latest_agent_version(api, admin):
    """`version=latest` re-corre el análisis con la última versión del agente: su prompt, campos, tipos y etapa
    del LLM (el extractor ve la definición nueva y el resultado queda con sus campos). La conversación conserva
    su `agent_version`; sin `version` (o con `conversation`) vuelve a la suya. 409 si la última no tiene análisis."""
    c = make_client(admin)
    definition = reference_data("sales_discovery")
    definition["analysis"]["prompt"] = "Analizá la llamada (v1)."
    definition["analysis"]["fields"] = [{"name": "motivo", "description": "Por qué llamó"}]
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Ventas",
                                             "definition": definition}).json()
    api.llm.turns = [AgentTurn(assistant_message="Gracias.", status="active")]
    cid = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()["conversation_id"]
    admin.post(f"{V1}/conversations/{cid}/turns", json={"message": "Quería consultar."})

    # v2: otro prompt y otro campo.
    v2 = {**definition, "analysis": {
        "prompt": "Analizá la llamada (v2).", "summary": True,
        "fields": [{"name": "acuerdo", "description": "Qué acordaron", "type": "string"}]}}
    assert admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": v2}).status_code == 200

    seen = []

    async def extract(workflow, state):
        seen.append({"version": workflow.version, "prompt": workflow.analysis.prompt,
                     "fields": sorted(state.fields)})
        return Extraction(fields={"acuerdo": "El viernes"}, summary="Acordaron el viernes.",
                          input_tokens=5, output_tokens=2)
    api.llm.extract = extract

    r = admin.post(f"{V1}/calls/{cid}/analyze", params={"version": "latest"})
    assert r.status_code == 200 and r.json() == {"pending": False}
    # El extractor vio la definición de v2, con sus campos y sin los viejos.
    assert seen[-1] == {"version": 2, "prompt": "Analizá la llamada (v2).", "fields": ["acuerdo"]}
    detail = admin.get(f"{V1}/calls/{cid}").json()
    assert detail["agent_version"] == 1                 # la historia no se reescribe
    assert [f["name"] for f in detail["fields"]] == ["acuerdo"]
    assert detail["fields"][0]["value"] == "El viernes"
    assert detail["summary"] == "Acordaron el viernes."
    items = admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()["items"]
    assert (items[0]["captured"], items[0]["total"]) == (1, 1)

    # Con la versión de la conversación vuelve a v1: sus campos, y lo que v2 extrajo se va.
    r = admin.post(f"{V1}/calls/{cid}/analyze", params={"version": "conversation"})
    assert r.status_code == 200 and seen[-1]["version"] == 1
    detail = admin.get(f"{V1}/calls/{cid}").json()
    assert [f["name"] for f in detail["fields"]] == ["motivo"]
    assert {f["name"]: f["value"] for f in detail["fields"]} == {"motivo": None}
    items = admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()["items"]
    assert (items[0]["captured"], items[0]["total"]) == (0, 1)

    # Una última versión sin análisis: 409 al pedirla; la de la conversación sigue andando.
    no_analysis = {k: v for k, v in v2.items() if k != "analysis"}
    assert admin.put(f"{V1}/agents/{agent['id']}/definition",
                     json={"definition": no_analysis}).status_code == 200
    r = admin.post(f"{V1}/calls/{cid}/analyze", params={"version": "latest"})
    assert r.status_code == 409 and r.json()["code"] == "no_analysis"
    assert admin.post(f"{V1}/calls/{cid}/analyze").status_code == 200


def test_reanalyze_call_conflicts(api, admin, monkeypatch):
    """409 sin análisis, con tu propio agente (external) o con la llamada en curso; en esos casos la
    lista no muestra el botón (`has_analysis` false para los dos primeros)."""
    from cryptography.fernet import Fernet

    from app.config import settings
    from app.services import llm_connections as conn_svc

    c = make_client(admin)
    plain = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Sin análisis",
                                             "definition": {k: v for k, v in reference_data(
                                                 "sales_discovery").items() if k != "analysis"}}).json()
    plain_cid = admin.post(f"{V1}/conversations", json={"agent_id": plain["id"]}).json()["conversation_id"]
    r = admin.post(f"{V1}/calls/{plain_cid}/analyze")
    assert r.status_code == 409 and r.json()["code"] == "no_analysis"

    tier = make_tier(admin, name="ext", external_agent=True)
    ext_client = make_client(admin, "extcli", tier=tier)
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    monkeypatch.setattr(conn_svc, "check_base_url", lambda u: u)
    conn = admin.post(f"{V1}/clients/{ext_client['id']}/llm-connections", json={
        "name": "propio", "kind": "openai_compatible", "base_url": "http://agent.test/v1",
        "api_key": "sk-1", "default_model": "acme-agent"}).json()
    own = admin.post(f"{V1}/agents", json={"client_id": ext_client["id"], "name": "Propio", "definition": {
        **reference_data("sales_discovery"), "external": {"connection": conn["id"]}}}).json()
    own_cid = admin.post(f"{V1}/conversations", json={"agent_id": own["id"]}).json()["conversation_id"]
    assert admin.post(f"{V1}/calls/{own_cid}/analyze").status_code == 409
    page = admin.get(f"{V1}/calls", params={"client_id": ext_client["id"]}).json()
    assert page["items"][0]["has_analysis"] is False
    page = admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()
    assert all(not i["has_analysis"] for i in page["items"])

    agent = make_agent(admin, c)
    live = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).json()
    r = admin.post(f"{V1}/calls/{live['conversation_id']}/analyze")
    assert r.status_code == 409 and r.json()["code"] == "call_in_progress"


def test_analysis_status_in_the_panel_and_reanalyze(api, admin):
    """El detalle y la lista traen analysis_status; con el análisis en curso el re-análisis da 409
    `analysis_in_progress` y con failed (o armed) lo toma el usuario: la fila queda NULL antes de correr."""
    c = make_client(admin)
    agent = make_agent(admin, c)
    api.llm.turns = [AgentTurn(assistant_message="Gracias, Juan.", status="completed")]
    cid = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()["conversation_id"]
    admin.post(f"{V1}/conversations/{cid}/turns", json={"message": "Juan."})
    with api.sessions() as s:
        s.get(ConversationRow, cid).analysis_status = "pending"
        s.commit()
    assert admin.get(f"{V1}/calls/{cid}").json()["analysis_status"] == "pending"
    items = admin.get(f"{V1}/calls", params={"client_id": c["id"]}).json()["items"]
    assert items[0]["analysis_status"] == "pending"
    r = admin.post(f"{V1}/calls/{cid}/analyze")
    assert r.status_code == 409 and r.json()["code"] == "analysis_in_progress"
    with api.sessions() as s:
        s.get(ConversationRow, cid).analysis_status = "failed"
        s.commit()
    api.llm.extractions = [{"contact_name": "Juan"}]
    assert admin.post(f"{V1}/calls/{cid}/analyze").status_code == 200
    with api.sessions() as s:
        assert s.get(ConversationRow, cid).analysis_status is None


def test_reanalyze_call_admin_only_isolated_and_limited(api, admin):
    """Re-correrlo es de un Admin del cliente: un Usuario no puede (403), el de otro cliente no la ve
    (404), la API key del cliente sí; y tiene tope por hora (429)."""
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    agent = make_agent(admin, acme)
    cid = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()["conversation_id"]
    url = f"{V1}/calls/{cid}/analyze"
    assert api.client.post(url).status_code == 401
    assert client_user(api, admin, acme, client_role="user").post(url).status_code == 403
    assert client_user(api, admin, other, email="admin@otro.com", client_role="admin").post(url).status_code == 404
    key = admin.post(f"{V1}/clients/{acme['id']}/api-keys", json={"name": "erp"}).json()["key"]
    assert api.client.post(url, headers={"Authorization": f"Bearer {key}"}).status_code == 200
    other_key = admin.post(f"{V1}/clients/{other['id']}/api-keys", json={"name": "erp"}).json()["key"]
    assert api.client.post(url, headers={"Authorization": f"Bearer {other_key}"}).status_code == 404
    assert admin.post(f"{V1}/calls/no-existe/analyze").status_code == 404

    # El admin de plataforma cuenta por si mismo: 30 por hora (el 404 de arriba tambien consumio).
    for _ in range(29):
        assert admin.post(url).status_code == 200
    r = admin.post(url)
    assert r.status_code == 429 and r.json()["code"] == "rate_limited"


def test_concurrency_limit(api, admin):
    c = make_client(admin, max_concurrent_calls=1)
    agent = make_agent(admin, c)
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).status_code == 201
    r = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]})
    assert r.status_code == 429 and r.json()["code"] == "concurrency_limit"
    with api.sessions() as s:     # termina la primera
        s.query(CallRow).update({"status": CallStatus.finalizada})
        s.commit()
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).status_code == 201


def test_outbound_minutes_limit(api, admin):
    import datetime

    c = make_client(admin, outbound_minutes=1)
    agent = make_agent(admin, c)
    r = admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "phone": "+5491155551234"})
    assert r.status_code == 201 and api.dispatched[-1]["max_duration_seconds"] == 60
    with api.sessions() as s:
        s.query(CallRow).update({"status": CallStatus.finalizada, "duration_seconds": 60,
                                 "started_at": datetime.datetime.now(datetime.UTC).replace(tzinfo=None)})
        s.commit()
    r = admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "phone": "+5491155551234"})
    assert r.status_code == 429 and r.json()["code"] == "outbound_minutes"
    # Las de prueba no consumen minutos.
    assert admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).status_code == 201
    usage = admin.get(f"{V1}/clients/{c['id']}/usage").json()
    projected = usage["outbound"].pop("projected_minutes")
    assert usage["outbound"] == {"used_seconds": 60, "used_minutes": 1, "limit_minutes": 1, "remaining_minutes": 0}
    assert projected >= 1.0      # el mes en curso se proyecta a su fin (nunca menos que lo ya usado)
    past = admin.get(f"{V1}/clients/{c['id']}/usage", params={"month": "2020-01"}).json()
    assert past["outbound"]["projected_minutes"] is None
    assert usage["inbound"]["limit_minutes"] is None and usage["active_calls"] == 1


def test_usage_endpoint_unified_and_separated(api, admin):
    import datetime

    now = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
    c = make_client(admin, "uni", unified_minutes=True, call_minutes=300, inbound_minutes=10, outbound_minutes=10)
    with api.sessions() as s:
        for mode, seconds in ((CallMode.entrante, 6000), (CallMode.saliente, 9000)):
            conv = ConversationRow(id=f"u-{mode.value}", client_id=c["id"], status="active", fields={}, messages=[])
            s.add(conv)
            s.flush()
            s.add(CallRow(conversation_id=conv.id, client_id=c["id"], mode=mode, status=CallStatus.finalizada,
                          duration_seconds=seconds, started_at=now, created_at=now))
        s.commit()
    u = admin.get(f"{V1}/clients/{c['id']}/usage").json()
    assert u["unified_minutes"] is True
    # 100 entrantes + 150 salientes: la bolsa de 300 queda con el restante compartido en los tres.
    assert (u["minutes"]["used_minutes"], u["minutes"]["limit_minutes"], u["minutes"]["remaining_minutes"]) == (
        250, 300, 50)
    for side, used in (("inbound", 100), ("outbound", 150)):
        assert u[side]["used_minutes"] == used
        assert (u[side]["limit_minutes"], u[side]["remaining_minutes"]) == (300, 50)
    # En separado, cada uno con su tope y sin bolsa.
    sep = make_client(admin, "sep", unified_minutes=False, inbound_minutes=300, outbound_minutes=300)
    with api.sessions() as s:
        for mode, seconds in ((CallMode.entrante, 6000), (CallMode.saliente, 9000)):
            conv = ConversationRow(id=f"s-{mode.value}", client_id=sep["id"], status="active", fields={},
                                   messages=[])
            s.add(conv)
            s.flush()
            s.add(CallRow(conversation_id=conv.id, client_id=sep["id"], mode=mode, status=CallStatus.finalizada,
                          duration_seconds=seconds, started_at=now, created_at=now))
        s.commit()
    u = admin.get(f"{V1}/clients/{sep['id']}/usage").json()
    assert u["unified_minutes"] is False and u["minutes"] is None
    assert (u["inbound"]["remaining_minutes"], u["outbound"]["remaining_minutes"]) == (200, 150)


def test_usage_endpoint_web_chat(api, admin):
    import datetime

    c = make_client(admin, "chat", max_web_widgets=1, web_chat_conversations_month=30,
                    web_chat_max_concurrent=1, web_chat_turns_month=150)
    agent = make_agent(admin, c)
    now = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
    with api.sessions() as s:
        widget = WebWidget(client_id=c["id"], agent_id=agent["id"], token="qa-token")
        s.add(widget)
        s.flush()
        conv = ConversationRow(id="qa-chat", client_id=c["id"], status="active", fields={}, messages=[])
        s.add(conv)
        s.flush()
        s.add(WebChat(conversation_id=conv.id, widget_id=widget.id, client_id=c["id"], agent_id=agent["id"],
                      turns=3, last_user_at=now, created_at=now))
        s.commit()
    u = admin.get(f"{V1}/clients/{c['id']}/usage").json()["web_chat"]
    assert u == {"widgets": {"used": 1, "limit": 1}, "conversations": {"used": 1, "limit": 30},
                 "turns": {"used": 3, "limit": 150}, "active": {"used": 1, "limit": 1}}
    # Un mes pasado: sin conversaciones ni turnos (el chat es de este mes); widgets y a la vez, de ahora.
    past = admin.get(f"{V1}/clients/{c['id']}/usage", params={"month": "2020-01"}).json()["web_chat"]
    assert past == {"widgets": {"used": 1, "limit": 1}, "conversations": {"used": 0, "limit": 30},
                    "turns": {"used": 0, "limit": 150}, "active": {"used": 1, "limit": 1}}


def test_inactive_client_cannot_call(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    admin.patch(f"{V1}/clients/{c['id']}", json={"active": False})
    r = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]})
    assert r.status_code == 429 and r.json()["code"] == "client_inactive"


def test_client_api_key_starts_calls_for_its_agents_only(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    mine, theirs = make_agent(admin, acme), make_agent(admin, other)
    key = admin.post(f"{V1}/clients/{acme['id']}/api-keys", json={"name": "crm"}).json()["key"]
    headers = {"Authorization": f"Bearer {key}"}
    assert api.client.post(f"{V1}/calls", json={"agent_id": mine["id"]}, headers=headers).status_code == 201
    assert api.client.post(f"{V1}/calls", json={"agent_id": theirs["id"]}, headers=headers).status_code == 404
    assert api.client.get(f"{V1}/calls", headers=headers).json()["total"] == 1


# ---------- conversacion por texto ----------

def test_text_conversation(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    api.llm.turns = [AgentTurn(assistant_message="Gracias, Juan.", status="completed")]
    api.llm.extractions = [{"contact_name": "Juan"}]
    started = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()
    assert started["state"]["agent_version"] == 1 and started["state"]["client_id"] == c["id"]
    body = admin.post(f"{V1}/conversations/{started['conversation_id']}/turns", json={"message": "Juan."}).json()
    assert body["state"]["fields"]["contact_name"] == "Juan"
    assert body["message"] == "Gracias, Juan." and body["status"] == "completed"
    assert admin.post(f"{V1}/conversations", json={"agent_id": "nope"}).status_code == 404


def test_api_turn_on_a_web_chat_conversation_is_409(api, admin):
    """Los turnos del chat web llegan por el chat: por API se cruzarían con el del visitante."""
    c = make_client(admin)
    agent = make_agent(admin, c)
    state, _ = api.engine.start_conversation(agent["id"], c["id"], channel=WEB_CHAT_CHANNEL, opening=False)
    r = admin.post(f"{V1}/conversations/{state.conversation_id}/turns", json={"message": "hola"})
    assert r.status_code == 409 and r.json()["code"] == "web_chat_conversation"
    assert "chat web" in r.json()["detail"]


def test_conversation_keeps_its_agent_version(api, admin):
    """Editar el agente no cambia las conversaciones que ya empezaron."""
    c = make_client(admin)
    agent = make_agent(admin, c)
    started = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()
    definition = agent["definition"]
    definition["analysis"]["fields"].append({"name": "extra", "description": "Dato nuevo"})
    admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": definition})
    detail = admin.get(f"{V1}/calls/{started['conversation_id']}").json()
    assert detail["agent_version"] == 1 and "extra" not in {f["name"] for f in detail["fields"]}


# ---------- entrantes ----------

def test_inbound_routed_by_dialed_number(api, admin):
    from app.services import calls as call_service

    c = make_client(admin, max_concurrent_calls=1)
    agent = make_agent(admin, c)
    admin.post(f"{V1}/phone-numbers", json={"client_id": c["id"], "e164": "+541152630861", "agent_id": agent["id"]})
    with api.sessions() as s:
        inbound = call_service.start_inbound(s, api.engine, "+541152630861", "+5491100000000")
    assert inbound.client_id == c["id"]
    detail = admin.get(f"{V1}/calls/{inbound.conversation_id}").json()
    assert detail["call"]["mode"] == CallMode.entrante and detail["call"]["phone"] == "+5491100000000"

    # Al tope de concurrencia: queda registrada como rechazada.
    from app.services.errors import NotFound, QuotaExceeded
    with api.sessions() as s, pytest.raises(QuotaExceeded):
        call_service.start_inbound(s, api.engine, "541152630861", "+5491100000001")
    rejected = admin.get(f"{V1}/calls", params={"status": "rechazada"}).json()["items"]
    assert len(rejected) == 1 and rejected[0]["ended_reason"] == "concurrency_limit"
    with api.sessions() as s, pytest.raises(NotFound):
        call_service.start_inbound(s, api.engine, "+541199999999", None)


def test_remaining_seconds_during_call(api, admin):
    """Lo que mira el worker cada QUOTA_CHECK_SECONDS para cortar."""
    from app.services import calls as call_service

    c = make_client(admin, outbound_minutes=2)
    agent = make_agent(admin, c)
    out = admin.post(f"{V1}/calls", json={"agent_id": agent["id"], "phone": "+5491155551234"}).json()
    with api.sessions() as s:
        assert call_service.call_remaining_seconds(s, out["conversation_id"]) == 120
    admin.patch(f"{V1}/clients/{c['id']}", json={"active": False})
    with api.sessions() as s:
        assert call_service.call_remaining_seconds(s, out["conversation_id"]) == 0


def test_date_filters_use_local_days_and_multiple_status(api, admin):
    import datetime

    from app.models import ConversationRow

    c = make_client(admin)
    agent = make_agent(admin, c)
    cid = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).json()["conversation_id"]
    # 30-sep 23:30 en Buenos Aires = 1-oct 02:30 UTC: cuenta el 30-sep.
    with api.sessions() as s:
        s.get(ConversationRow, cid).created_at = datetime.datetime(2026, 10, 1, 2, 30)
        s.commit()
    q = {"client_id": c["id"], "date_from": "2026-09-30", "date_to": "2026-09-30"}
    assert admin.get(f"{V1}/calls", params=q).json()["total"] == 1
    assert admin.get(f"{V1}/calls", params={**q, "tz": "UTC"}).json()["total"] == 0
    # Los reportes cuentan el dia local igual (la de prueba entra con include_tests).
    summary = admin.get(f"{V1}/reports/summary", params={**q, "include_tests": True}).json()
    assert [d["voice_in"] for d in summary["daily"]] == [1]
    assert [d["voice_in"] for d in admin.get(f"{V1}/reports/summary", params={**q, "include_tests": True, "tz": "UTC"}
                                          ).json()["daily"]] == [0]
    live = admin.get(f"{V1}/calls", params={"status": ["pendiente", "en_curso"]}).json()
    assert live["total"] == 1
    assert admin.get(f"{V1}/calls", params={"tz": "Marte/Base"}).status_code == 422


def test_turn_llm_failure_is_502_json(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c)
    started = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()
    api.llm.turns = []      # el FakeLLM falla (pop de lista vacia)
    r = admin.post(f"{V1}/conversations/{started['conversation_id']}/turns", json={"message": "Hola"})
    assert r.status_code == 502 and r.json()["code"] == "upstream_error"


# ---------- inventario de numeros ----------

def test_bulk_load_into_inventory(api, admin):
    r = admin.post(f"{V1}/phone-numbers/bulk", json={"numbers": ["+54 11 5263-0861", "+541152630862", "123",
                                                                  "+541152630861", ""], "label": "Lote sep"})
    body = r.json()
    assert r.status_code == 201 and [n["e164"] for n in body["created"]] == ["+541152630861", "+541152630862"]
    assert {s["number"] for s in body["skipped"]} == {"123", "+541152630861"}
    assert all(n["client_id"] is None and n["provider"] == "anura" for n in body["created"])
    assert len(admin.get(f"{V1}/phone-numbers", params={"status": "free"}).json()) == 2


def test_assign_respects_tier_limit_and_release(api, admin):
    c = make_client(admin, max_phone_numbers=1)
    agent = make_agent(admin, c)
    a, b = admin.post(f"{V1}/phone-numbers/bulk", json={"numbers": ["+541100000001", "+541100000002"]}).json()["created"]
    assigned = admin.post(f"{V1}/phone-numbers/{a['id']}/assign", json={"client_id": c["id"]}).json()
    assert assigned["client_name"] == "Acme" and assigned["assigned_at"]
    r = admin.post(f"{V1}/phone-numbers/{b['id']}/assign", json={"client_id": c["id"]})
    assert r.status_code == 409 and r.json()["code"] == "phone_numbers_limit"
    other = make_client(admin, "otro")
    r = admin.post(f"{V1}/phone-numbers/{a['id']}/assign", json={"client_id": other["id"]})
    assert r.status_code == 409 and r.json()["code"] == "number_assigned"
    assert admin.get(f"{V1}/clients/{c['id']}/usage").json()["phone_numbers"] == {"used": 1, "limit": 1}

    admin.patch(f"{V1}/phone-numbers/{a['id']}", json={"agent_id": agent["id"]})
    assert admin.delete(f"{V1}/phone-numbers/{a['id']}").status_code == 409
    released = admin.post(f"{V1}/phone-numbers/{a['id']}/release").json()
    assert released["client_id"] is None and released["agent_id"] is None
    assert admin.delete(f"{V1}/phone-numbers/{a['id']}").status_code == 204
    # Libre: no se le puede poner agente.
    r = admin.patch(f"{V1}/phone-numbers/{b['id']}", json={"agent_id": agent["id"]})
    assert r.status_code == 422 and r.json()["code"] == "number_unassigned"


def test_tier_downgrade_blocked_by_numbers(api, admin):
    c = make_client(admin, max_phone_numbers=2)
    for n in admin.post(f"{V1}/phone-numbers/bulk", json={"numbers": ["+541100000001", "+541100000002"]}).json()["created"]:
        admin.post(f"{V1}/phone-numbers/{n['id']}/assign", json={"client_id": c["id"]})
    small = make_tier(admin, name="Chico", max_phone_numbers=1)
    r = admin.patch(f"{V1}/clients/{c['id']}", json={"tier_id": small["id"]})
    assert r.status_code == 409 and r.json()["code"] == "phone_numbers_limit"
    r = admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_phone_numbers": 1})
    assert r.status_code == 409


def test_client_routes_its_numbers_to_its_agents(api, admin):
    acme, other = make_client(admin, "acme"), make_client(admin, "otro")
    mine, theirs = make_agent(admin, acme), make_agent(admin, other)
    n, free = admin.post(f"{V1}/phone-numbers/bulk", json={"numbers": ["+541100000001", "+541100000002"]}).json()["created"]
    admin.post(f"{V1}/phone-numbers/{n['id']}/assign", json={"client_id": acme["id"]})
    user = client_user(api, admin, acme)
    assert [x["e164"] for x in user.get(f"{V1}/phone-numbers").json()] == ["+541100000001"]
    assert user.patch(f"{V1}/phone-numbers/{n['id']}", json={"agent_id": mine["id"]}).json()["agent_name"] == "Ventas"
    assert user.patch(f"{V1}/phone-numbers/{n['id']}", json={"agent_id": theirs["id"]}).status_code == 422
    assert user.patch(f"{V1}/phone-numbers/{free['id']}", json={"label": "x"}).status_code == 404
    assert user.post(f"{V1}/phone-numbers/{n['id']}/release").status_code == 403
    assert user.post(f"{V1}/phone-numbers/bulk", json={"numbers": ["+541100000003"]}).status_code == 403


def test_inbound_to_free_number_is_not_answered(api, admin):
    from app.services import calls as call_service
    from app.services.errors import NotFound

    admin.post(f"{V1}/phone-numbers/bulk", json={"numbers": ["+541100000009"]})
    with api.sessions() as s, pytest.raises(NotFound):
        call_service.start_inbound(s, api.engine, "+541100000009", None)
