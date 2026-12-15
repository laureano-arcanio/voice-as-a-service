"""WhatsApp por QR (no oficial, PoC): alta, API, eventos internos, transporte QrClient y flujo de mensajes.
El sidecar se simula con httpx.MockTransport; Graph y LLM falsos. Sin red ni contenedores."""
import json
import logging
import re

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.conversation.models import AgentTurn
from app.models import WaAccount, WaMessage
from app.whatsapp import qr, store
from app.whatsapp.graph import GraphError
from app.whatsapp.service import WhatsAppService, get_service

from .helpers import FakeLLM
from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401  (fixture admin)

TOKEN = "qr-token-secreto"
QR_PNG = "data:image/png;base64,iVBORw0KGgo="
SID_RE = re.compile(r"^qr[0-9a-f]{30}$")
WA_ID = "5493510000000"
SEND_TO = "543510000000"  # el wa_id argentino sin el 9 que usa recipient() para Meta
EVENT_HEADERS = {"Authorization": f"Bearer {TOKEN}"}


class Sidecar:
    """Sidecar wa-qr falso sobre httpx.MockTransport. Guarda llamadas y el estado de cada sesión."""

    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.down = False
        self.message_seq = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("sidecar caido", request=request)
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "unauthorized"})
        body = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = None
        self.calls.append((request.method, request.url.path, body))
        parts = request.url.path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != "sessions":
            return httpx.Response(404)
        sid, sub = parts[1], "/".join(parts[2:])
        if request.method == "POST" and sub == "":
            state = self.sessions.setdefault(sid, {"status": "qr", "qr_png": QR_PNG, "pairing_code": None,
                                                   "phone": None, "reason": None})
            return httpx.Response(202, json={"status": state["status"]})
        if request.method == "GET" and sub == "":
            state = self.sessions.get(sid)
            return httpx.Response(404, json={"error": "not_found"}) if state is None else httpx.Response(200, json=state)
        if request.method == "DELETE" and sub == "":
            self.sessions.pop(sid, None)
            return httpx.Response(204)
        if request.method == "POST" and sub == "pairing-code":
            state = self.sessions.get(sid)
            if state is None:
                return httpx.Response(404, json={"error": "not_found"})
            if state["status"] != "qr":
                return httpx.Response(409, json={"error": "not_ready"})
            state["pairing_code"] = "ABCD1234"
            return httpx.Response(200, json={"code": "ABCD1234"})
        if request.method == "POST" and sub == "messages":
            state = self.sessions.get(sid)
            if state is None or state["status"] != "connected":
                return httpx.Response(409, json={"error": "not_connected"})
            self.message_seq += 1
            return httpx.Response(200, json={"id": f"MSG{self.message_seq}"})
        if request.method == "POST" and sub == "read":
            return httpx.Response(204)
        return httpx.Response(404)

    def calls_to(self, method: str, suffix: str) -> list[tuple[str, str, dict | None]]:
        return [c for c in self.calls if c[0] == method and c[1].endswith(suffix)]


def make_real(monkeypatch, sidecar: Sidecar) -> None:
    def factory(session_id: str) -> qr.QrClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(sidecar))
        client = qr.QrClient(session_id, base_url="http://wa-qr:8090", token=TOKEN, http=http)
        client._owns_http = True
        return client

    monkeypatch.setattr(qr, "make_client", factory)


@pytest.fixture
def sidecar(monkeypatch):
    s = Sidecar()
    monkeypatch.setattr(settings, "wa_qr_enabled", True)
    monkeypatch.setattr(settings, "wa_qr_token", TOKEN)
    monkeypatch.setattr(settings, "wa_qr_url", "http://wa-qr:8090")
    make_real(monkeypatch, s)
    return s


def setup_client(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c, template="demo_booking")
    return c, agent


def create_qr(admin, client, agent, name="QR") -> dict:
    r = admin.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": client["id"], "agent_id": agent["id"], "name": name})
    assert r.status_code == 201, r.text
    return r.json()


# ---------- alta y API ----------

def test_create_qr_account_and_get_qr(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    assert acc["source"] == "qr" and acc["status"] == "pending" and acc["status_reason"] is None
    assert SID_RE.fullmatch(sid) and acc["waba_id"] == "" and acc["display_phone_number"] == ""
    assert acc["has_token"] is False
    assert sidecar.calls_to("POST", f"/sessions/{sid}")

    listed = admin.get(f"{V1}/whatsapp/accounts").json()
    assert [a["id"] for a in listed] == [acc["id"]] and listed[0]["source"] == "qr"
    assert admin.get(f"{V1}/whatsapp/config").json()["qr"] is True

    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "qr", "qr_png": QR_PNG, "pairing_code": None, "phone": None, "reason": None}

    # El sidecar conectado: el GET sincroniza estado y display_phone_number.
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200 and r.json()["status"] == "connected"
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.status == "connected" and row.display_phone_number == "+5493515551234"


def test_get_qr_session_not_found_syncs_disconnected(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    # La cuenta quedó connected en la base; el sidecar ya no tiene la sesión (logout sin evento).
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 200
    sidecar.sessions.pop(sid)
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "disconnected", "reason": "session_not_found", "qr_png": None,
                        "pairing_code": None, "phone": None}
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.status == "disconnected" and row.status_reason == "session_not_found"


def test_create_qr_sidecar_down_then_renew(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    sidecar.down = True
    r = admin.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR"})
    assert r.status_code == 201, r.text
    acc = r.json()
    sid = acc["phone_number_id"]
    assert acc["status"] == "pending" and acc["status_reason"] == "wa_qr_unavailable"

    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 502 and r.json()["code"] == "wa_qr_unavailable"
    sidecar.down = False
    sidecar.calls.clear()
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "qr" and r.json()["qr_png"] is None
    assert [c[0] for c in sidecar.calls] == ["DELETE", "POST"]
    assert sid in sidecar.sessions
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.status == "pending" and row.status_reason is None


def test_qr_flag_off_404(api, admin, sidecar, monkeypatch):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    monkeypatch.setattr(settings, "wa_qr_enabled", False)
    assert admin.post(f"{V1}/whatsapp/accounts/qr",
                      json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR"}).status_code == 404
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 404
    assert admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew").status_code == 404
    assert admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code",
                      json={"phone": "5491155551234"}).status_code == 404
    assert admin.get(f"{V1}/whatsapp/config").json()["qr"] is False


def test_qr_security_other_client_user_and_no_secrets_in_logs(api, admin, sidecar, caplog):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]

    # Usuario del cliente: 403 en todos los endpoints QR.
    user = client_user(api, admin, c, client_role="user")
    assert user.post(f"{V1}/whatsapp/accounts/qr", json={"agent_id": agent["id"], "name": "x"}).status_code == 403
    assert user.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 403
    assert user.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew").status_code == 403
    assert user.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code",
                     json={"phone": "5491155551234"}).status_code == 403

    # Admin de otro cliente: 404 (no se revela que existe).
    other = make_client(admin, slug="otro")
    other_admin = client_user(api, admin, other, email="b@otro.com", client_role="admin")
    assert other_admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 404
    assert other_admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew").status_code == 404
    assert other_admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code",
                            json={"phone": "5491155551234"}).status_code == 404
    other_agent = make_agent(admin, other)
    # Agente de otro cliente en el alta: 404 (check_agent).
    assert admin.post(f"{V1}/whatsapp/accounts/qr",
                      json={"client_id": c["id"], "agent_id": other_agent["id"]}).status_code == 404

    # Código de vinculación: sólo se devuelve al cliente dueño, sin guardarse ni loguearse.
    caplog.set_level(logging.DEBUG)
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", json={"phone": "5491155551234"})
    assert r.status_code == 200 and r.json() == {"code": "ABCD1234"}
    assert admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code",
                      json={"phone": "123"}).status_code == 422
    sidecar.sessions[sid]["status"] = "connected"
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", json={"phone": "5491155551234"})
    assert r.status_code == 409 and r.json()["code"] == "qr_not_ready"

    admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        text = str({c.name: getattr(row, c.name) for c in WaAccount.__table__.columns})
        assert "iVBOR" not in text and "ABCD1234" not in text and TOKEN not in text
    assert "iVBOR" not in caplog.text and "ABCD1234" not in caplog.text and TOKEN not in caplog.text


def test_qr_account_routes_meta_409_and_deactivate_deletes_sidecar(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    # Rutas de Meta (_get_managed): registro, refresh y plantillas dan 409 account_is_qr.
    for method, path, body in (("post", f"{V1}/whatsapp/accounts/{acc['id']}/register", {}),
                               ("post", f"{V1}/whatsapp/accounts/{acc['id']}/refresh", None),
                               ("get", f"{V1}/whatsapp/accounts/{acc['id']}/templates", None),
                               ("post", f"{V1}/whatsapp/accounts/{acc['id']}/templates",
                                {"name": "t", "category": "UTILITY", "body": "hola"})):
        r = getattr(admin, method)(path, json=body) if body is not None else getattr(admin, method)(path)
        assert r.status_code == 409 and r.json()["code"] == "account_is_qr", (path, r.text)
    # Register sin body (o con body inválido): el 409 account_is_qr corre antes de validar el body.
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/register")
    assert r.status_code == 409 and r.json()["code"] == "account_is_qr", r.text
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/register", json={"pin": "12"})
    assert r.status_code == 409 and r.json()["code"] == "account_is_qr", r.text

    # Un Admin del cliente (no admin de la plataforma) también recibe 409, no 403.
    user = client_user(api, admin, c, client_role="admin")
    r = user.post(f"{V1}/whatsapp/accounts/{acc['id']}/refresh")
    assert r.status_code == 409 and r.json()["code"] == "account_is_qr"

    # Deactivate: pide el DELETE al sidecar y deja la cuenta disconnected/account_deactivated.
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/deactivate")
    assert r.status_code == 200 and r.json()["active"] is False
    assert r.json()["status"] == "disconnected" and r.json()["status_reason"] == "account_deactivated"
    assert any(c[0] == "DELETE" and c[1] == f"/sessions/{sid}" for c in sidecar.calls)
    assert sid not in sidecar.sessions
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.status == "disconnected" and row.status_reason == "account_deactivated"

    # Si el sidecar no responde, deactivate igual desactiva y desconecta (solo se loguea el DELETE).
    acc2 = create_qr(admin, c, agent, name="QR2")
    sidecar.down = True
    r = admin.post(f"{V1}/whatsapp/accounts/{acc2['id']}/deactivate")
    assert r.status_code == 200 and r.json()["active"] is False
    assert r.json()["status"] == "disconnected" and r.json()["status_reason"] == "account_deactivated"


# ---------- endpoint interno ----------

class StubService:
    def __init__(self):
        self.payloads = []

    def handle_payload(self, payload):
        self.payloads.append(payload)


def test_internal_endpoint_auth_and_translation(api, sidecar, monkeypatch):
    sid = "qr" + "a" * 30
    stub = StubService()
    api.app.dependency_overrides[get_service] = lambda: stub

    event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W9", "from": WA_ID,
             "name": "Juan", "timestamp": 1700000000, "text": "hola"}
    # Sin token / token viejo / por el tunel (CF-Connecting-IP): 404 y no llega al service.
    assert api.client.post("/internal/wa-qr/events", json=event).status_code == 404
    assert api.client.post("/internal/wa-qr/events", json=event,
                           headers={"Authorization": "Bearer otro"}).status_code == 404
    assert api.client.post("/internal/wa-qr/events", json=event,
                           headers={**EVENT_HEADERS, "CF-Connecting-IP": "1.2.3.4"}).status_code == 404
    monkeypatch.setattr(settings, "wa_qr_token", "")
    assert api.client.post("/internal/wa-qr/events", json=event,
                           headers=EVENT_HEADERS).status_code == 404
    monkeypatch.setattr(settings, "wa_qr_token", TOKEN)
    monkeypatch.setattr(settings, "wa_qr_enabled", False)
    assert api.client.post("/internal/wa-qr/events", json=event,
                           headers=EVENT_HEADERS).status_code == 404
    assert stub.payloads == []
    monkeypatch.setattr(settings, "wa_qr_enabled", True)

    # session_id inválido: 400.
    assert api.client.post("/internal/wa-qr/events", json={**event, "session_id": "otro"},
                           headers=EVENT_HEADERS).status_code == 400

    r = api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
    assert r.status_code == 204
    (payload,) = stub.payloads
    value = payload["entry"][0]["changes"][0]["value"]
    assert payload["entry"][0]["changes"][0]["field"] == "messages"
    assert value["metadata"]["phone_number_id"] == sid
    msg = value["messages"][0]
    assert (msg["id"], msg["from"], msg["type"], msg["text"]["body"]) == (f"{sid}:W9", WA_ID, "text", "hola")
    assert value["contacts"] == [{"wa_id": WA_ID, "profile": {"name": "Juan"}}]

    echo = {"session_id": sid, "type": "echo", "message_type": "text", "id": "E1", "to": WA_ID,
            "timestamp": 1700000001, "text": "lo atiendo yo"}
    assert api.client.post("/internal/wa-qr/events", json=echo, headers=EVENT_HEADERS).status_code == 204
    change = stub.payloads[1]["entry"][0]["changes"][0]
    assert change["field"] == "smb_message_echoes"
    got = change["value"]["message_echoes"][0]
    assert (got["id"], got["to"], got["text"]["body"]) == (f"{sid}:E1", WA_ID, "lo atiendo yo")

    status = {"session_id": sid, "type": "status", "id": "MSG1", "to": WA_ID, "status": "delivered",
              "timestamp": 1700000002}
    assert api.client.post("/internal/wa-qr/events", json=status, headers=EVENT_HEADERS).status_code == 204
    st = stub.payloads[2]["entry"][0]["changes"][0]["value"]["statuses"][0]
    assert (st["id"], st["status"], st["recipient_id"]) == (f"{sid}:MSG1", "delivered", WA_ID)

    # Un tipo desconocido no rompe ni manda nada.
    assert api.client.post("/internal/wa-qr/events", json={"session_id": sid, "type": "otro"},
                           headers=EVENT_HEADERS).status_code == 204
    assert len(stub.payloads) == 3


def test_internal_connection_sync_duplicate_and_session_without_account(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    a1 = create_qr(admin, c, agent, name="Uno")
    sid1 = a1["phone_number_id"]

    # connection connected: guarda estado y teléfono.
    ev = {"session_id": sid1, "type": "connection", "status": "connected", "phone": "5493515551234"}
    assert api.client.post("/internal/wa-qr/events", json=ev, headers=EVENT_HEADERS).status_code == 204
    with api.sessions() as s:
        row = s.get(WaAccount, a1["id"])
        assert row.status == "connected" and row.display_phone_number == "+5493515551234"

    # Mismo número en otra cuenta (otro cliente): la nueva queda disconnected/numero_ya_conectado y se borra su sesión.
    c2 = make_client(admin, slug="otro")
    agent2 = make_agent(admin, c2)
    a2 = create_qr(admin, c2, agent2, name="Dos")
    sid2 = a2["phone_number_id"]
    sidecar.sessions[sid2]["status"] = "connected"
    ev2 = {"session_id": sid2, "type": "connection", "status": "connected", "phone": "+54 9 351 555 1234"}
    assert api.client.post("/internal/wa-qr/events", json=ev2, headers=EVENT_HEADERS).status_code == 204
    with api.sessions() as s:
        row = s.get(WaAccount, a2["id"])
        assert row.status == "disconnected" and row.status_reason == "numero_ya_conectado"
    assert any(c[0] == "DELETE" and c[1] == f"/sessions/{sid2}" for c in sidecar.calls)
    # Un disconnected posterior (logout del DELETE) no pisa numero_ya_conectado.
    ev_logout = {"session_id": sid2, "type": "connection", "status": "disconnected", "reason": "logged_out"}
    assert api.client.post("/internal/wa-qr/events", json=ev_logout, headers=EVENT_HEADERS).status_code == 204
    with api.sessions() as s:
        row = s.get(WaAccount, a2["id"])
        assert row.status == "disconnected" and row.status_reason == "numero_ya_conectado"

    # Desconexión normal (loggedOut en el celular).
    ev_off = {"session_id": sid1, "type": "connection", "status": "disconnected", "reason": "logged_out"}
    assert api.client.post("/internal/wa-qr/events", json=ev_off, headers=EVENT_HEADERS).status_code == 204
    with api.sessions() as s:
        row = s.get(WaAccount, a1["id"])
        assert row.status == "disconnected" and row.status_reason == "logged_out"

    # Cuenta desactivada con sesión viva: un connected dispara el DELETE.
    sidecar.sessions[sid1] = {"status": "connected", "qr_png": None, "pairing_code": None, "phone": None,
                              "reason": None}
    sidecar.calls.clear()
    admin.post(f"{V1}/whatsapp/accounts/{a1['id']}/deactivate").raise_for_status()
    sidecar.sessions[sid1] = {"status": "connected", "qr_png": None, "pairing_code": None, "phone": None,
                              "reason": None}
    sidecar.calls.clear()
    ev_live = {"session_id": sid1, "type": "connection", "status": "connected", "phone": "5493515551234"}
    assert api.client.post("/internal/wa-qr/events", json=ev_live, headers=EVENT_HEADERS).status_code == 204
    assert any(c[0] == "DELETE" and c[1] == f"/sessions/{sid1}" for c in sidecar.calls)
    with api.sessions() as s:
        assert s.get(WaAccount, a1["id"]).active is False

    # Sesión sin cuenta: también pide el DELETE.
    sidecar.calls.clear()
    ghost = "qr" + "b" * 30
    ev_ghost = {"session_id": ghost, "type": "connection", "status": "connected", "phone": "5493515559999"}
    assert api.client.post("/internal/wa-qr/events", json=ev_ghost, headers=EVENT_HEADERS).status_code == 204
    assert any(c[0] == "DELETE" and c[1] == f"/sessions/{ghost}" for c in sidecar.calls)


# ---------- QrClient y flujo de mensajes ----------

async def test_qr_client_media_and_templates_501(monkeypatch):
    sidecar = Sidecar()
    make_real(monkeypatch, sidecar)
    client = qr.make_client("qr" + "c" * 30)
    try:
        assert (await client.create())["status"] == "qr"
        for call in (client.get_media("m"), client.download_media("https://x", 10),
                     client.upload_media("qr" + "c" * 30, b"x"), client.send_audio("qr" + "c" * 30, "549", "m"),
                     client.send_template("qr" + "c" * 30, "549", "t", "es_AR")):
            with pytest.raises(GraphError) as err:
                await call
            assert err.value.status == 501
    finally:
        await client.aclose()


async def test_qr_message_reply_dedupe_echo_and_status(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    # Conectada por el sidecar y sincronizada por la API.
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 200

    api.llm.turns.append(AgentTurn(assistant_message="Hola, ¿en qué te ayudo?"))
    svc = WhatsAppService(api.engine, api.sessions, graph_factory=lambda token: None, debounce_seconds=0.01)
    api.app.dependency_overrides[get_service] = lambda: svc
    try:
        message = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
                   "name": "Juan", "timestamp": 1700000000, "text": "hola"}
        payload = qr.translate_event(message)
        svc.handle_payload(payload)
        await svc.drain()

        sent_calls = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
        assert len(sent_calls) == 1
        assert sent_calls[0][2] == {"to": WA_ID, "text": "Hola, ¿en qué te ayudo?"}   # sin quitar el 9
        assert sidecar.calls_to("POST", f"/sessions/{sid}/read")[0][2] == {"id": "W1"}
        with api.sessions() as s:
            inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:W1"))
            assert inbound is not None and inbound.status == "answered" and inbound.direction == "in"
            outbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:MSG1"))
            assert outbound is not None and outbound.status == "sent" and outbound.direction == "out"
            assert outbound.wa_id == WA_ID
            assert s.scalar(select(WaAccount.id).where(WaAccount.id == acc["id"])) == acc["id"]

        # Dedupe por wamid con prefijo.
        svc.handle_payload(payload)
        await svc.drain()
        assert len(sidecar.calls_to("POST", f"/sessions/{sid}/messages")) == 1

        # Eco del dueño: entra al hilo abierto como Dueño.
        echo = {"session_id": sid, "type": "echo", "message_type": "text", "id": "E1", "to": WA_ID,
                "timestamp": 1700000001, "text": "lo sigo yo"}
        svc.handle_payload(qr.translate_event(echo))
        await svc.drain()
        with api.sessions() as s:
            app_msg = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:E1"))
            assert app_msg is not None and app_msg.origin == "app" and app_msg.direction == "out"
        from app.models import ConversationRow
        with api.sessions() as s:
            conv = s.scalars(select(ConversationRow)).one()
        state = api.engine.store.get(conv.id)
        assert state.messages[-1].person == "Dueño" and state.messages[-1].text == "lo sigo yo"

        # Status del saliente: avanza sent -> delivered.
        status = {"session_id": sid, "type": "status", "id": "MSG1", "to": WA_ID, "status": "delivered",
                  "timestamp": 1700000002}
        svc.handle_payload(qr.translate_event(status))
        await svc.drain()
        with api.sessions() as s:
            outbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:MSG1"))
            assert outbound.status == "delivered"
    finally:
        await svc.aclose()


async def test_qr_audio_incoming_gets_fixed_reply(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    svc = WhatsAppService(api.engine, api.sessions, graph_factory=lambda token: None, debounce_seconds=0.01)
    try:
        event = {"session_id": sid, "type": "message", "message_type": "audio", "id": "A1", "from": WA_ID,
                 "name": "Juan", "timestamp": 1700000000, "text": None}
        svc.handle_payload(qr.translate_event(event))
        await svc.drain()
        sent = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
        assert len(sent) == 1 and sent[0][2] == {"to": WA_ID, "text": settings.wa_audio_error_reply}
        with api.sessions() as s:
            inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:A1"))
            assert inbound.status == "answered"
    finally:
        await svc.aclose()
