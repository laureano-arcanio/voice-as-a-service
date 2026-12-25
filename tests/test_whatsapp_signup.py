"""WhatsApp fase 2: Embedded Signup (app/whatsapp/signup.py) por la API, cifrado de los
secretos, cuentas desconectadas (token rechazado y account_update) y la migracion 0005.
Meta simulado (FakeMeta): sin red."""
import logging

import httpx
import pytest
from cryptography.fernet import Fernet

from app.api import deps
from app.config import settings
from app.db import utcnow
from app.models import WaAccount
from app.whatsapp import crypto, signup, store
from app.whatsapp.graph import GraphClient, GraphError

from .helpers import FakeLLM
from .test_api import V1, client_user, make_agent, make_client
from .test_whatsapp_api import admin  # noqa: F401  (fixture)
from .test_whatsapp_service import PNID as SERVICE_PNID
from .test_whatsapp_service import make_wa, reply, send, text_payload

APP_SECRET = "app-secret-de-meta-123"
CODE = "AQD-codigo-del-popup-xyz"
BIZ_TOKEN = "EAAG-business-token-del-cliente-789"
WABA = "300000000000001"
PNID = "400000000000001"
DISPLAY = "+54 9 351 555-0000"


class FakeMeta:
    """Graph API simulada para el alta. fail: {metodo: GraphError}. Registra cada llamada
    con el token del cliente que la hizo."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.fail: dict[str, GraphError] = {}
        self.numbers = [{"id": PNID, "display_phone_number": DISPLAY, "verified_name": "Acme Turnos",
                         "quality_rating": "GREEN"}]
        self.on_biz_app = True
        self.platform_type = "CLOUD_API"
        self.templates = [
            {"id": "111", "name": "recordatorio", "language": "es_AR", "category": "UTILITY", "status": "APPROVED",
             "components": [{"type": "BODY", "text": "Hola {{1}}"}]},
            {"id": "222", "name": "promo", "language": "es_AR", "category": "MARKETING", "status": "REJECTED",
             "rejected_reason": "PROMOTIONAL", "components": []},
        ]

    def client(self, token: str):
        meta = self

        class Client:
            async def _call(self, name, *args):
                meta.calls.append((name, token, *args))
                if name in meta.fail:
                    raise meta.fail[name]

            async def exchange_code(self, app_id, app_secret, code):
                await self._call("exchange_code", app_id, app_secret, code)
                return BIZ_TOKEN

            async def list_phone_numbers(self, waba_id):
                await self._call("list_phone_numbers", waba_id)
                return meta.numbers

            async def unsubscribe_app(self, waba_id):
                await self._call("unsubscribe_app", waba_id)
                return {"success": True}

            async def subscribe_app(self, waba_id):
                await self._call("subscribe_app", waba_id)
                return {"success": True}

            async def register(self, pnid, pin):
                await self._call("register", pnid, pin)
                return {"success": True}

            async def get_phone_number(self, pnid, fields=""):
                await self._call("get_phone_number", pnid, fields)
                return {"id": pnid, "display_phone_number": DISPLAY, "quality_rating": "YELLOW",
                        "is_on_biz_app": meta.on_biz_app, "platform_type": meta.platform_type}

            async def list_templates(self, waba_id, limit=100):
                await self._call("list_templates", waba_id)
                return meta.templates

            async def create_template(self, waba_id, payload):
                await self._call("create_template", waba_id, payload)
                return {"id": "333", "status": "PENDING", "category": payload["category"]}

            async def get_template(self, template_id, fields=""):
                await self._call("get_template", template_id)
                for t in meta.templates:
                    if t["id"] == template_id:
                        return t
                raise GraphError("Template does not exist", code=100, status=404)

            async def edit_template(self, template_id, payload):
                await self._call("edit_template", template_id, payload)
                for t in meta.templates:
                    if t["id"] == template_id:
                        t["components"] = payload["components"]
                        if "category" in payload:
                            t["category"] = payload["category"]
                        return {"success": True}
                raise GraphError("Template does not exist", code=100, status=404)

            async def delete_template(self, waba_id, template_id):
                # Borra de meta.templates: el list posterior lo refleja (Meta es la fuente de verdad).
                await self._call("delete_template", waba_id, template_id)
                for t in meta.templates:
                    if t["id"] == template_id:
                        meta.templates.remove(t)
                        return {"success": True}
                raise GraphError("Template does not exist", code=100, status=404)

            async def aclose(self):
                pass

        return Client()

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture
def meta(monkeypatch):
    m = FakeMeta()
    monkeypatch.setattr(signup, "graph_for", m.client)
    monkeypatch.setattr(settings, "wa_app_id", "2192489028351511")
    monkeypatch.setattr(settings, "wa_app_secret", APP_SECRET)
    monkeypatch.setattr(settings, "wa_config_id", "cfg-123")
    monkeypatch.setattr(settings, "wa_embedded_signup", True)
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    deps.api_limiter.reset()
    yield m
    deps.api_limiter.reset()


@pytest.fixture
def acme(api, admin):  # noqa: F811
    c = make_client(admin)
    agent = make_agent(admin, c, template="demo_booking")
    return c, agent, client_user(api, admin, c)


def body(agent, **extra):
    return {"code": CODE, "waba_id": WABA, "phone_number_id": PNID, "business_id": "500", "event": "FINISH",
            "agent_id": agent["id"], **extra}


def signup_ok(user, agent, **extra) -> dict:
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent, **extra))
    assert r.status_code == 201, r.text
    return r.json()


# ---------- alta ----------

def test_signup_saves_attendance(api, meta, acme):
    _, agent, user = acme
    acc = signup_ok(user, agent, attendance="owner")
    assert acc["attendance"] == "owner"
    with api.sessions() as s:
        assert s.get(WaAccount, acc["id"]).attendance == "owner"
    # Reconectar sin modo vuelve al default agent.
    acc = signup_ok(user, agent)
    assert acc["attendance"] == "agent"


def test_signup_show_owner_messages_default_save_and_reconnect(api, meta, acme):
    _, agent, user = acme
    acc = signup_ok(user, agent)
    assert acc["show_owner_messages"] is False
    acc = signup_ok(user, agent, show_owner_messages=True)
    assert acc["show_owner_messages"] is True
    # Reconectar sin el dato no lo pisa.
    assert signup_ok(user, agent)["show_owner_messages"] is True
    assert signup_ok(user, agent, show_owner_messages=False)["show_owner_messages"] is False


def test_signup_happy_path_encrypts_secrets(api, meta, acme, caplog):
    c, agent, user = acme
    caplog.set_level(logging.DEBUG)
    acc = signup_ok(user, agent)

    assert acc["status"] == "connected" and acc["source"] == "embedded_signup"
    assert acc["client_id"] == c["id"] and acc["agent_id"] == agent["id"]
    assert (acc["display_phone_number"], acc["name"], acc["quality_rating"]) == (DISPLAY, "Acme Turnos", "GREEN")
    assert acc["has_token"] is True and acc["has_pin"] is True and acc["business_id"] == "500"
    assert acc["on_biz_app"] is True
    # Orden de Meta: codigo -> numeros de la WABA -> suscripcion -> registro -> coexistencia, con el token del cliente.
    assert meta.names() == ["exchange_code", "list_phone_numbers", "subscribe_app", "register", "get_phone_number"]
    assert meta.calls[-1][3] == "is_on_biz_app,platform_type"
    assert meta.calls[0] == ("exchange_code", "", "2192489028351511", APP_SECRET, CODE)
    assert all(call[1] == BIZ_TOKEN for call in meta.calls[1:])
    pin = meta.calls[3][3]
    assert len(pin) == 6 and pin.isdigit()

    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.access_token.startswith("fernet:") and BIZ_TOKEN not in row.access_token
        assert row.pin_enc.startswith("fernet:") and pin not in row.pin_enc
        assert store.token_for(row) == BIZ_TOKEN and store.pin_for(row) == pin
        assert row.connected_by is not None and row.status_changed_at is not None

    # Nada secreto en la respuesta, el listado ni los logs.
    listed = user.get(f"{V1}/whatsapp/accounts").json()
    for secret in (BIZ_TOKEN, APP_SECRET, CODE, pin):
        assert secret not in str(acc) and secret not in str(listed) and secret not in caplog.text


def test_signup_register_failure_is_pending_then_retry(api, meta, acme):
    _, agent, user = acme
    meta.fail["register"] = GraphError("Two step verification PIN Mismatch", code=133005, status=400)
    acc = signup_ok(user, agent)
    assert acc["status"] == "pending" and "133005" in acc["status_reason"]

    del meta.fail["register"]
    retry = user.post(f"{V1}/whatsapp/accounts/{acc['id']}/register", json={"pin": "123456"})
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "connected" and retry.json()["status_reason"] is None
    assert meta.calls[-2:] == [("subscribe_app", BIZ_TOKEN, WABA), ("register", BIZ_TOKEN, PNID, "123456")]
    with api.sessions() as s:
        assert store.pin_for(s.get(WaAccount, acc["id"])) == "123456"


def test_signup_subscribe_failure_is_pending(meta, acme):
    _, agent, user = acme
    meta.fail["subscribe_app"] = GraphError("Unsupported post request", code=100, status=400)
    acc = signup_ok(user, agent)
    assert acc["status"] == "pending" and acc["status_reason"].startswith("subscribed_apps")
    assert "register" not in meta.names()


def test_signup_coexistence_skips_register_and_sync(meta, acme):
    _, agent, user = acme
    # El evento de coexistencia solo trae waba_id: el numero es el unico de la WABA.
    acc = signup_ok(user, agent, event="FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING", phone_number_id="")
    assert acc["source"] == "coexistence" and acc["status"] == "connected"
    assert acc["phone_number_id"] == PNID and acc["has_pin"] is False and acc["on_biz_app"] is True
    # El numero sigue en la app del dueno: no se registra ni se piden historial ni contactos.
    assert meta.names() == ["exchange_code", "list_phone_numbers", "subscribe_app", "get_phone_number"]


def test_signup_coexistence_retry_only_subscribes(api, meta, acme):
    _, agent, user = acme
    acc = signup_ok(user, agent, event="FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING", phone_number_id="")
    with api.sessions() as s:
        store.mark_status(s, s.get(WaAccount, acc["id"]), "pending", "subscribed_apps: code=100")
        s.commit()
    meta.calls.clear()
    r = user.post(f"{V1}/whatsapp/accounts/{acc['id']}/register", json={})
    assert r.status_code == 200 and r.json()["status"] == "connected"
    assert meta.names() == ["subscribe_app"]


def test_on_biz_app_null_or_false(api, meta, acme):
    _, agent, user = acme
    # Un error de esa lectura no cambia el estado de la cuenta y la deja NULL (no pasa a pending).
    meta.numbers.append({"id": "400000000000002", "display_phone_number": "+1 555 2",
                         "verified_name": "Otra", "quality_rating": "GREEN"})
    meta.fail["get_phone_number"] = GraphError("boom", code=1, status=500)
    acc = signup_ok(user, agent, phone_number_id="400000000000002")
    assert acc["status"] == "connected" and acc["on_biz_app"] is None
    del meta.fail["get_phone_number"]
    # is_on_biz_app false, o una plataforma que no es la Cloud API.
    meta.on_biz_app = False
    assert signup_ok(user, agent)["on_biz_app"] is False
    meta.on_biz_app = True
    meta.platform_type = "ON_PREMISE"
    assert signup_ok(user, agent)["on_biz_app"] is False


def test_signup_coexistence_ambiguous_waba(meta, acme):
    _, agent, user = acme
    # Con varios numeros en la WABA no se adivina cual.
    meta.numbers = meta.numbers + [{"id": "400000000000002", "display_phone_number": "+1"}]
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent, event="FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING",
                                                     phone_number_id=""))
    assert r.status_code == 400 and r.json()["code"] == "signup_no_phone"
    # Sin numero, un FINISH comun sigue rechazado.
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent, phone_number_id=""))
    assert r.status_code == 422


def test_signup_reconnect_reuses_pin_and_keeps_it_on_failure(api, meta, acme):
    _, agent, user = acme
    first = signup_ok(user, agent)
    pin_a = next(c for c in meta.calls if c[0] == "register")[3]
    with api.sessions() as s:
        store.mark_status(s, s.get(WaAccount, first["id"]), "disconnected", "token_invalid code=190")
        s.commit()
    # Reconexion sin PIN: se registra con el guardado, no con uno nuevo.
    meta.calls.clear()
    again = signup_ok(user, agent)
    assert again["status"] == "connected" and ("register", BIZ_TOKEN, PNID, pin_a) in meta.calls
    # Un PIN pedido que falla no pisa el guardado.
    meta.fail["register"] = GraphError("Two step verification PIN Mismatch", code=133005, status=400)
    third = signup_ok(user, agent, pin="999999")
    assert third["status"] == "pending"
    with api.sessions() as s:
        assert store.pin_for(s.get(WaAccount, first["id"])) == pin_a


def _archive(api_or_sessions, account_id):
    """Lo que deja POST /archive en la fila (sin el resto de los pasos)."""
    sessions = getattr(api_or_sessions, "sessions", api_or_sessions)
    with sessions() as s:
        row = s.get(WaAccount, account_id)
        row.archived_at, row.active = utcnow(), False
        s.commit()


def test_signup_after_archive_new_row_with_the_clients_old_pin(api, admin, meta, acme, monkeypatch):  # noqa: F811
    """El mismo cliente vuelve a conectar un numero archivado: fila nueva, registrada con el PIN de la archivada
    (el numero ya tiene la verificacion en dos pasos con ese). Otro cliente: PIN nuevo, nunca el ajeno."""
    _, agent, user = acme
    first = signup_ok(user, agent)
    pin_a = next(c for c in meta.calls if c[0] == "register")[3]
    _archive(api, first["id"])
    assert user.get(f"{V1}/whatsapp/accounts").json() == []
    monkeypatch.setattr(crypto, "new_pin", lambda: "000000" if pin_a != "000000" else "111111")

    meta.calls.clear()
    again = signup_ok(user, agent)
    assert again["id"] != first["id"] and again["status"] == "connected"
    assert ("register", BIZ_TOKEN, PNID, pin_a) in meta.calls
    with api.sessions() as s:
        assert store.pin_for(s.get(WaAccount, again["id"])) == pin_a
        assert s.get(WaAccount, first["id"]).archived_at is not None    # la archivada sigue como estaba
    # Si el registro falla, el reintento usa el de la archivada (la fila nueva no guardo el PIN que fallo).
    _archive(api, again["id"])
    meta.fail["register"] = GraphError("temporal", code=2, status=500)
    pending = signup_ok(user, agent)
    assert pending["status"] == "pending" and pending["has_pin"] is False
    del meta.fail["register"]
    meta.calls.clear()
    assert user.post(f"{V1}/whatsapp/accounts/{pending['id']}/register", json={}).status_code == 200
    assert ("register", BIZ_TOKEN, PNID, pin_a) in meta.calls

    _archive(api, pending["id"])
    other = make_client(admin, slug="otro")
    other_agent = make_agent(admin, other, template="demo_booking")
    other_user = client_user(api, admin, other, email="b@otro.com")
    meta.calls.clear()
    theirs = signup_ok(other_user, other_agent)
    assert theirs["client_id"] == other["id"]
    (register,) = [c for c in meta.calls if c[0] == "register"]
    assert register[3] != pin_a
    assert user.get(f"{V1}/whatsapp/accounts").json() == []
    assert [a["id"] for a in other_user.get(f"{V1}/whatsapp/accounts").json()] == [theirs["id"]]


async def test_archived_number_of_a_connected_by_b_routes_to_b(sessions, meta):
    """A archiva el numero P (con historial); B lo conecta por Embedded Signup. Un mensaje a P lo atiende B y el
    historial de A no cambia; un status tardio de un saliente de A sigue en la cuenta de A."""
    from sqlalchemy import select

    from app.agents.templates import reference_data
    from app.models import Client, ConversationRow, Tier, WaMessage, WaThread
    from app.services import agents as agent_service

    from .test_whatsapp_service import status_payload

    w = make_wa(sessions, llm=FakeLLM(reply("Hola desde A"), reply("Hola desde B")))
    await send(w, text_payload("hola A", "wamid.in1"))
    _archive(sessions, w.account_id)
    with sessions() as s:
        (thread_a,) = s.scalars(select(WaThread).where(WaThread.account_id == w.account_id)).all()
        conv_a = thread_a.conversation_id
        before = list(s.get(ConversationRow, conv_a).messages)
        tier = Tier(name="TB", unified_minutes=False)
        s.add(tier)
        s.flush()
        b = Client(name="Otro", slug="otro", tier_id=tier.id)
        s.add(b)
        s.flush()
        agent_b = agent_service.create_agent(s, b, name="B", slug="b", description="",
                                             definition=reference_data("demo_booking"), template_id=None,
                                             user_id=None)
        s.commit()
        b_id, agent_b_id = b.id, agent_b.id
    meta.numbers = [{"id": SERVICE_PNID, "display_phone_number": "+1 555 000 0000", "verified_name": "B"}]
    with sessions() as s:
        acc_b = await signup.connect(s, client_id=b_id, agent_id=agent_b_id, code=CODE, waba_id=WABA,
                                     phone_number_id=SERVICE_PNID, event="FINISH")
        acc_b_id = acc_b.id
    assert acc_b_id != w.account_id

    await send(w, text_payload("hola B", "wamid.in2"), status_payload("status_read.json", "wamid.out1"))
    with sessions() as s:
        inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == "wamid.in2"))
        assert (inbound.account_id, inbound.client_id) == (acc_b_id, b_id)
        (thread_b,) = s.scalars(select(WaThread).where(WaThread.account_id == acc_b_id)).all()
        assert thread_b.client_id == b_id and thread_b.conversation_id != conv_a
        assert s.get(ConversationRow, thread_b.conversation_id).client_id == b_id
        # El historial de A, intacto.
        assert [t.conversation_id for t in s.scalars(
            select(WaThread).where(WaThread.account_id == w.account_id))] == [conv_a]
        assert s.get(ConversationRow, conv_a).messages == before
        out_a = s.scalar(select(WaMessage).where(WaMessage.wamid == "wamid.out1"))
        assert (out_a.account_id, out_a.status) == (w.account_id, "read")
    assert w.graph.sent[-1][2] == "Hola desde B"


def test_archive_unsubscribes_the_app_unless_the_waba_is_shared(api, meta, acme):
    """Embedded Signup: archivar pide DELETE subscribed_apps con el token del cliente (leido antes de borrarlo),
    salvo que otro numero vivo comparta la WABA. Si Meta falla, igual 204."""
    c, agent, user = acme
    acc = signup_ok(user, agent)
    with api.sessions() as s:     # otro numero vivo en la misma WABA
        shared = store.create_account(s, client_id=c["id"], agent_id=agent["id"], phone_number_id="400000000000002",
                                      waba_id=WABA, display_phone_number="+54 9 351 555-0001",
                                      access_token=BIZ_TOKEN, source="embedded_signup")
        s.commit()
        shared_id = shared.id
    meta.calls.clear()
    assert user.post(f"{V1}/whatsapp/accounts/{acc['id']}/archive").status_code == 204
    assert "unsubscribe_app" not in meta.names()
    # El ultimo de la WABA si desuscribe; con Meta caida, igual se archiva.
    meta.fail["unsubscribe_app"] = GraphError("Service unavailable", code=2, status=500)
    assert user.post(f"{V1}/whatsapp/accounts/{shared_id}/archive").status_code == 204
    assert meta.calls == [("unsubscribe_app", BIZ_TOKEN, WABA)]
    with api.sessions() as s:
        row = s.get(WaAccount, shared_id)
        assert row.archived_at is not None and row.access_token is None
    # Volver a conectar el numero archivado: fila nueva y vuelve a suscribir.
    meta.calls.clear()
    again = signup_ok(user, agent)
    assert again["id"] != acc["id"] and "subscribe_app" in meta.names()


def test_archive_manual_account_does_not_call_meta(api, admin, meta, acme):  # noqa: F811
    """Alta manual (WABA de Atentina), aunque tenga token: no se llama a Meta."""
    c, agent, _ = acme
    r = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": PNID, "waba_id": WABA,
        "display_phone_number": DISPLAY, "access_token": BIZ_TOKEN})
    assert r.status_code == 201, r.text
    assert admin.post(f"{V1}/whatsapp/accounts/{r.json()['id']}/archive").status_code == 204
    assert meta.calls == []


def test_manual_account_actions_are_admin_only(api, admin, meta, acme, monkeypatch):  # noqa: F811
    c, agent, user = acme
    r = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "400000000000009",
        "waba_id": WABA, "display_phone_number": "+1 555"})
    assert r.status_code == 201, r.text
    acc = r.json()
    base = f"{V1}/whatsapp/accounts/{acc['id']}"
    # El cliente no usa nuestro token (WABA de la plataforma) para registro, Meta ni plantillas.
    tpl_body = {"name": "x", "language": "es_AR", "category": "UTILITY", "body": "Hola", "examples": []}
    for method, path, payload in (("post", "/register", {"pin": "123456"}), ("post", "/refresh", None),
                                  ("get", "/templates", None), ("post", "/templates", tpl_body),
                                  ("put", "/templates/999", tpl_body), ("delete", "/templates/999", None)):
        r = getattr(user, method)(base + path, **({"json": payload} if payload is not None else {}))
        assert r.status_code == 403, (path, r.text)
    assert meta.calls == []
    # Sigue pudiendo elegir el agente y desactivarlo.
    assert user.patch(base, json={"name": "Piloto"}).status_code == 200
    # Admin: retry_register usa WA_REGISTRATION_PIN (nunca uno al azar); sin el, 422.
    monkeypatch.setattr(settings, "wa_access_token", "token-global")
    monkeypatch.setattr(settings, "wa_registration_pin", "")
    r = admin.post(base + "/register", json={})
    assert r.status_code == 422 and "register" not in meta.names()
    monkeypatch.setattr(settings, "wa_registration_pin", "246810")
    r = admin.post(base + "/register", json={})
    assert r.status_code == 200, r.text
    assert meta.calls[-1] == ("register", "token-global", "400000000000009", "246810")
    assert r.json()["has_pin"] is False


def test_retry_reason_names_the_failed_step(meta, acme):
    _, agent, user = acme
    meta.fail["register"] = GraphError("Two step verification PIN Mismatch", code=133005, status=400)
    acc = signup_ok(user, agent)
    meta.fail = {"subscribe_app": GraphError("(#200) Permissions error", code=200, status=403)}
    r = user.post(f"{V1}/whatsapp/accounts/{acc['id']}/register", json={})
    assert r.status_code == 502
    (after,) = user.get(f"{V1}/whatsapp/accounts").json()
    assert after["status_reason"].startswith("subscribed_apps:")


def test_signup_reconnect_same_client_updates(api, meta, acme):
    _, agent, user = acme
    first = signup_ok(user, agent)
    with api.sessions() as s:
        store.mark_status(s, s.get(WaAccount, first["id"]), "disconnected", "token_invalid code=190")
        s.commit()
    again = signup_ok(user, agent)
    assert again["id"] == first["id"] and again["status"] == "connected"


def test_signup_rejections(api, admin, meta, acme):  # noqa: F811
    _, agent, user = acme
    # Solo con WABA, sin numero.
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent, event="FINISH_ONLY_WABA", phone_number_id=""))
    assert r.status_code == 400 and r.json()["code"] == "signup_no_phone"
    # Agente de otro cliente.
    other = make_client(admin, slug="otro")
    other_agent = make_agent(admin, other, template="demo_booking")
    assert user.post(f"{V1}/whatsapp/signup", json=body(other_agent)).status_code == 404
    # El client_id del cuerpo no vale para un usuario de cliente: se le fuerza el suyo.
    r = user.post(f"{V1}/whatsapp/signup", json=body(other_agent, client_id=other["id"]))
    assert r.status_code == 404
    # El numero no es de esa WABA.
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent, phone_number_id="999"))
    assert r.status_code == 400 and r.json()["code"] == "signup_mismatch"
    # Codigo vencido (Meta da 100 en el intercambio).
    meta.fail["exchange_code"] = GraphError("This authorization code has expired.", code=100, status=400)
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent))
    assert r.status_code == 400 and r.json()["code"] == "signup_code_expired"
    # Otro error de Meta: 502 con el codigo de Meta, sin el secret.
    meta.fail["exchange_code"] = GraphError("Error validating client secret.", code=1, status=400)
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent))
    assert r.status_code == 502 and r.json()["code"] == "meta_error"
    assert r.json()["errors"] == [{"meta_code": 1, "meta_subcode": None}] and APP_SECRET not in r.text
    # Ninguna cuenta creada.
    assert user.get(f"{V1}/whatsapp/accounts").json() == []


def test_signup_number_of_other_client_is_409(api, admin, meta, acme):  # noqa: F811
    _, agent, user = acme
    signup_ok(user, agent)
    other = make_client(admin, slug="otro")
    other_agent = make_agent(admin, other, template="demo_booking")
    other_user = client_user(api, admin, other, email="b@otro.com")
    calls = len(meta.calls)
    r = other_user.post(f"{V1}/whatsapp/signup", json=body(other_agent))
    assert r.status_code == 409
    assert len(meta.calls) == calls     # sin gastar el codigo
    # Tampoco ve ni maneja la cuenta del otro.
    assert other_user.get(f"{V1}/whatsapp/accounts").json() == []
    acc_id = user.get(f"{V1}/whatsapp/accounts").json()[0]["id"]
    for path in ("register", "refresh"):
        assert other_user.post(f"{V1}/whatsapp/accounts/{acc_id}/{path}", json={}).status_code == 404


def test_signup_admin_for_a_client(api, admin, meta, acme):  # noqa: F811
    c, agent, _ = acme
    r = admin.post(f"{V1}/whatsapp/signup", json=body(agent, client_id=c["id"]))
    assert r.status_code == 201 and r.json()["client_id"] == c["id"]


def test_signup_with_an_api_key_acts_as_an_admin(api, admin, meta, acme):  # noqa: F811
    c, agent, _ = acme
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "crm"}).json()["key"]
    r = api.client.post(f"{V1}/whatsapp/signup", json=body(agent), headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 201, r.text
    assert api.client.post(f"{V1}/whatsapp/signup", json=body(agent)).status_code == 401


def test_signup_rate_limit(meta, acme, monkeypatch):
    _, agent, user = acme
    monkeypatch.setattr(settings, "wa_signup_per_hour", 1)
    signup_ok(user, agent)
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent))
    assert r.status_code == 429 and r.headers.get("retry-after")


def test_config_endpoint(api, meta, acme, monkeypatch):
    _, agent, user = acme
    cfg = user.get(f"{V1}/whatsapp/config").json()
    assert cfg == {"enabled": True, "reason": None, "app_id": "2192489028351511", "config_id": "cfg-123",
                   "graph_version": settings.wa_graph_version, "sdk_locale": settings.wa_sdk_locale,
                   "coexistence": True, "qr": False, "qr_calls": False, "qr_risk_url": None, "qr_risk_statement": None}
    monkeypatch.setattr(settings, "wa_config_id", "")
    cfg = user.get(f"{V1}/whatsapp/config").json()
    assert cfg["enabled"] is False and "WA_CONFIG_ID" in cfg["reason"]
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent))
    assert r.status_code == 503 and r.json()["code"] == "wa_signup_disabled"
    monkeypatch.setattr(settings, "wa_config_id", "cfg-123")
    monkeypatch.setattr(settings, "wa_token_key", "")
    cfg = user.get(f"{V1}/whatsapp/config").json()
    assert cfg["enabled"] is False and "WA_TOKEN_KEY" in cfg["reason"]
    r = user.post(f"{V1}/whatsapp/signup", json=body(agent))
    assert r.status_code == 503 and r.json()["code"] == "wa_token_key_missing"
    assert api.client.get(f"{V1}/whatsapp/config").status_code == 401


def test_refresh_updates_quality_and_190_disconnects(api, meta, acme):
    _, agent, user = acme
    acc = signup_ok(user, agent)
    meta.on_biz_app = False
    r = user.post(f"{V1}/whatsapp/accounts/{acc['id']}/refresh")
    assert r.status_code == 200 and r.json()["quality_rating"] == "YELLOW" and r.json()["on_biz_app"] is False
    meta.fail["get_phone_number"] = GraphError("Error validating access token", code=190, status=401)
    r = user.post(f"{V1}/whatsapp/accounts/{acc['id']}/refresh")
    assert r.status_code == 502 and r.json()["errors"][0]["meta_code"] == 190
    (after,) = user.get(f"{V1}/whatsapp/accounts").json()
    assert after["status"] == "disconnected" and after["status_reason"] == "token_invalid code=190"


# ---------- cuenta desconectada en el servicio ----------

def own_token(w, monkeypatch):
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    with w.sessions() as s:
        store.update_account(s, s.get(WaAccount, w.account_id), access_token="token-del-cliente")
        s.commit()


async def test_401_on_send_disconnects_and_stops_replying(sessions, monkeypatch):
    w = make_wa(sessions, llm=FakeLLM(reply("Hola")))
    own_token(w, monkeypatch)
    w.graph.fail = GraphError("Error validating access token", code=190, status=401)
    await send(w, text_payload("hola", "wamid.in1"))
    with sessions() as s:
        account = s.get(WaAccount, w.account_id)
        assert account.status == "disconnected" and account.status_reason == "token_invalid code=190"
    # El siguiente no llega al LLM (no tiene mas turnos: fallaria) ni se intenta enviar.
    w.graph.fail = None
    await send(w, text_payload("sigo", "wamid.in2"))
    assert w.graph.sent == [] and w.llm.turns == [] and len(w.llm.calls) == 1


async def test_401_with_global_token_only_logs(sessions, monkeypatch, caplog):
    w = make_wa(sessions, llm=FakeLLM(reply("Hola")))
    w.graph.fail = GraphError("Error validating access token", code=190, status=401)
    await send(w, text_payload("hola", "wamid.in1"))
    with sessions() as s:
        assert s.get(WaAccount, w.account_id).status == "connected"
    assert "token global" in caplog.text


async def test_account_update_and_quality_events(sessions, caplog):
    caplog.set_level(logging.INFO, logger="app.whatsapp")
    w = make_wa(sessions)
    with sessions() as s:
        account = s.get(WaAccount, w.account_id)
        waba, display = account.waba_id, account.display_phone_number

    def event(field, value):
        return {"object": "whatsapp_business_account",
                "entry": [{"id": waba, "time": 1, "changes": [{"field": field, "value": value}]}]}

    await send(w, event("phone_number_quality_update", {
        "display_phone_number": "15550000000", "event": "UPGRADE", "current_limit": "TIER_10K",
        "old_limit": "TIER_1K"}))
    await send(w, event("account_update", {"event": "PARTNER_APP_INSTALLED", "waba_info": {"waba_id": waba}}))
    with sessions() as s:
        account = s.get(WaAccount, w.account_id)
        assert account.messaging_limit == "TIER_10K" and account.status == "connected"
        assert display  # el numero visible con espacios coincide por digitos
    await send(w, event("account_update", {"event": "PARTNER_REMOVED", "waba_info": {"waba_id": waba},
                                           "disconnection_info": {"reason": "x"}}))
    with sessions() as s:
        account = s.get(WaAccount, w.account_id)
        assert account.status == "disconnected" and account.status_reason == "account_update PARTNER_REMOVED x"
    # DISABLED_UPDATE: SCHEDULE_FOR_DISABLE solo avisa; DISABLE desconecta; REINSTATE reconecta
    # solo lo que desconecto un DISABLE (no el PARTNER_REMOVED de arriba).
    def disabled(state):
        return event("account_update", {"event": "DISABLED_UPDATE",
                                        "ban_info": {"waba_ban_state": state, "waba_ban_date": "April 17, 2025"}})

    await send(w, disabled("REINSTATE"))
    with sessions() as s:
        assert s.get(WaAccount, w.account_id).status_reason == "account_update PARTNER_REMOVED x"
    with sessions() as s:
        store.mark_status(s, s.get(WaAccount, w.account_id), "connected")
        s.commit()
    await send(w, disabled("SCHEDULE_FOR_DISABLE"))
    with sessions() as s:
        assert s.get(WaAccount, w.account_id).status == "connected"
    await send(w, disabled(["DISABLE"]))
    with sessions() as s:
        account = s.get(WaAccount, w.account_id)
        assert account.status == "disconnected" and account.status_reason == "account_update DISABLED_UPDATE"
    await send(w, disabled("REINSTATE"))
    with sessions() as s:
        assert s.get(WaAccount, w.account_id).status == "connected"
    await send(w, event("account_update", {"event": "ACCOUNT_DELETED", "waba_info": {"waba_id": waba}}))
    await send(w, event("message_template_status_update", {
        "event": "APPROVED", "message_template_id": 123, "message_template_name": "recordatorio",
        "message_template_language": "es_AR", "reason": "NONE"}))
    assert "message_template_status_update event=APPROVED" in caplog.text
    # Desconectada: no responde.
    await send(w, text_payload("hola", "wamid.in9", pnid=SERVICE_PNID))
    assert w.graph.sent == []


# ---------- crypto ----------

def test_crypto_roundtrip_legacy_rotation_and_missing_key(monkeypatch, caplog):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "wa_token_key", old)
    assert crypto.enabled()
    enc = crypto.encrypt("secreto")
    assert enc.startswith("fernet:") and "secreto" not in enc and crypto.decrypt(enc) == "secreto"
    # Rotacion: la nueva primero cifra; la vieja sigue descifrando.
    monkeypatch.setattr(settings, "wa_token_key", f"{new},{old}")
    assert crypto.decrypt(enc) == "secreto"
    assert crypto.decrypt(crypto.encrypt("otro")) == "otro"
    # Legado en claro: se lee igual, con warning.
    with caplog.at_level(logging.WARNING):
        monkeypatch.setattr(crypto, "_warned_legacy", False)
        assert crypto.decrypt("EAAG-en-claro") == "EAAG-en-claro"
    assert "en claro" in caplog.text and "EAAG-en-claro" not in caplog.text
    assert crypto.decrypt(None) is None and crypto.decrypt("") is None
    # Sin clave o con otra clave: TokenKeyMissing (503), sin el valor en el mensaje.
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    with pytest.raises(crypto.TokenKeyMissing):
        crypto.decrypt(enc)
    monkeypatch.setattr(settings, "wa_token_key", "")
    assert not crypto.enabled()
    with pytest.raises(crypto.TokenKeyMissing) as e:
        crypto.encrypt("x")
    assert e.value.status_code == 503
    monkeypatch.setattr(settings, "wa_token_key", "no-es-fernet")
    assert not crypto.enabled()
    pins = {crypto.new_pin() for _ in range(50)}
    assert all(len(p) == 6 and p.isdigit() for p in pins) and len(pins) > 1


def test_manual_account_without_key_is_503(api, admin, acme, monkeypatch):  # noqa: F811
    c, agent, _ = acme
    monkeypatch.setattr(settings, "wa_token_key", "")
    r = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "77", "waba_id": "1",
        "display_phone_number": "+1", "access_token": "EAAG-x"})
    assert r.status_code == 503 and r.json()["code"] == "wa_token_key_missing"
    # Sin token propio (usa WA_ACCESS_TOKEN) no hace falta la clave.
    r = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "77", "waba_id": "1",
        "display_phone_number": "+1"})
    assert r.status_code == 201 and r.json()["has_token"] is False


# ---------- Graph: llamadas nuevas ----------

async def test_graph_signup_calls(caplog):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/oauth/access_token"):
            return httpx.Response(200, json={"access_token": BIZ_TOKEN, "token_type": "bearer"})
        if path.endswith("/phone_numbers"):
            return httpx.Response(200, json={"data": [{"id": PNID}]})
        if path.endswith("/message_templates") and request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "t1", "name": "x"}], "paging": {}})
        if path.endswith("/message_templates") and request.method == "DELETE":
            return httpx.Response(200, json={"success": True})
        if request.headers.get("authorization") == "Bearer vencido":
            return httpx.Response(401, json={"error": {"message": "Error validating access token", "code": 190}})
        return httpx.Response(200, json={"success": True, "id": "t9", "status": "PENDING"})

    caplog.set_level(logging.DEBUG)
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await GraphClient("", http=http).exchange_code("app1", APP_SECRET, CODE) == BIZ_TOKEN
    ex = seen[0]
    assert "authorization" not in ex.headers
    assert ex.url.params["client_secret"] == APP_SECRET and ex.url.params["code"] == CODE
    assert APP_SECRET not in caplog.text and CODE not in caplog.text

    g = GraphClient(BIZ_TOKEN, http=http)
    assert await g.list_phone_numbers(WABA) == [{"id": PNID}]
    assert "verified_name" in seen[-1].url.params["fields"]
    await g.subscribe_app(WABA)
    assert seen[-1].method == "POST" and seen[-1].url.path == f"/v25.0/{WABA}/subscribed_apps"
    assert await g.list_templates(WABA) == [{"id": "t1", "name": "x"}]
    assert (await g.create_template(WABA, {"name": "x"}))["id"] == "t9"
    # Editar y borrar van por id: POST /{template_id} y DELETE /{waba}/message_templates?hsm_ids=[id].
    assert await g.get_template("102943710656801") == {"success": True, "id": "t9", "status": "PENDING"}
    assert seen[-1].method == "GET" and seen[-1].url.path == "/v25.0/102943710656801"
    assert "language" in seen[-1].url.params["fields"]
    result = await g.edit_template("102943710656801", {"components": []})
    assert result["success"] is True
    assert seen[-1].method == "POST" and seen[-1].url.path == "/v25.0/102943710656801"
    assert await g.delete_template(WABA, "102943710656801") == {"success": True}
    assert seen[-1].method == "DELETE" and seen[-1].url.path == f"/v25.0/{WABA}/message_templates"
    assert seen[-1].url.params["hsm_ids"] == "[102943710656801]"

    with pytest.raises(GraphError) as e:
        await GraphClient("vencido", http=http).get_phone_number(PNID)
    assert e.value.is_auth_error and e.value.code == 190
    assert not GraphError("sin permiso", code=10, status=403).is_auth_error
