"""WhatsApp por QR (no oficial, PoC): alta, API, eventos internos, transporte QrClient y flujo de mensajes.
El sidecar se simula con httpx.MockTransport; Graph y LLM falsos. Sin red ni contenedores."""
import asyncio
import datetime
import base64
import json
import logging
import re

import httpx
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import legal
from app.api.deps import MCP_INTERNAL_HEADER, MCP_INTERNAL_SECRET
from app.config import settings
from app.conversation.models import AgentTurn
from app.db import utcnow
from app.models import (
    Agent,
    Campaign,
    CampaignContact,
    Contact,
    ContactOptout,
    HandoffArea,
    HandoffAreaMember,
    HandoffLeg,
    LegalAcceptance,
    TeamMember,
    User,
    WaAccount,
    WaMessage,
    WaThread,
)
from app.services import agents as agent_service
from app.services import legal as legal_service
from app.services import media_store
from app.whatsapp import own_app, qr, signup, store, team_notify
from app.whatsapp.channel import QrChannel
from app.whatsapp.graph import GraphError, MediaTooLarge
from app.whatsapp.sender import CampaignSender
from app.whatsapp.service import WhatsAppService, get_service

from .helpers import FakeLLM
from .test_whatsapp_audio import FakeAudio
from .test_whatsapp_service import MediaRowsLLM
from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401  (fixture admin)
from .test_oauth import connect, register
from .test_whatsapp_signup import WABA, body as signup_body, meta  # noqa: F401  (meta: fixture)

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
        self.media: dict[tuple[str, str], bytes] = {}
        self.too_large_media: set[tuple[str, str]] = set()
        self.send_limit_sessions: set[str] = set()
        self.bad_request_sessions: set[str] = set()
        self.timeout_sessions: set[str] = set()
        self.idless_sessions: set[str] = set()
        self.audio_posts: list[dict] = []
        self.media_posts: list[dict] = []
        self.media_429_remaining = 0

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
            if sid in self.timeout_sessions:
                raise httpx.ReadTimeout("timeout", request=request)
            if sid in self.send_limit_sessions:
                return httpx.Response(429, json={"error": "send_limit"})
            if sid in self.bad_request_sessions:
                return httpx.Response(400, json={"error": "invalid_request"})
            if sid in self.idless_sessions:
                return httpx.Response(200, json={"ok": True})
            self.message_seq += 1
            return httpx.Response(200, json={"id": f"MSG{self.message_seq}"})
        if request.method == "GET" and sub.startswith("media/"):
            media_id = sub.split("/", 1)[1]
            if (sid, media_id) in self.too_large_media:
                return httpx.Response(413, json={"error": "media_too_large"})
            data = self.media.get((sid, media_id))
            if data is None:
                return httpx.Response(404, json={"error": "media_not_found"})
            return httpx.Response(200, content=data, headers={"content-type": "audio/ogg; codecs=opus"})
        if request.method == "POST" and sub == "audio":
            state = self.sessions.get(sid)
            if state is None or state["status"] != "connected":
                return httpx.Response(409, json={"error": "not_connected"})
            if sid in self.timeout_sessions:
                raise httpx.ReadTimeout("timeout", request=request)
            if sid in self.send_limit_sessions:
                return httpx.Response(429, json={"error": "send_limit"})
            if sid in self.idless_sessions:
                return httpx.Response(200, json={"ok": True})
            to = request.url.params.get("to")
            if not to or not request.content:
                return httpx.Response(400, json={"error": "invalid_request"})
            self.audio_posts.append({"sid": sid, "to": to, "voice": request.url.params.get("voice"),
                                     "data": request.content, "mime": request.headers.get("content-type")})
            self.message_seq += 1
            return httpx.Response(200, json={"id": f"MSG{self.message_seq}"})
        if request.method == "POST" and sub == "media":
            state = self.sessions.get(sid)
            if state is None or state["status"] != "connected":
                return httpx.Response(409, json={"error": "not_connected"})
            if sid in self.timeout_sessions:
                raise httpx.ReadTimeout("timeout", request=request)
            if sid in self.send_limit_sessions:
                return httpx.Response(429, json={"error": "send_limit"})
            if self.media_429_remaining > 0:
                self.media_429_remaining -= 1
                return httpx.Response(429, json={"error": "send_limit"})
            to = request.url.params.get("to")
            mtype = request.url.params.get("type")
            query_caption = request.url.params.get("caption")
            header_caption = None
            raw_caption = request.headers.get("x-wa-caption")
            if raw_caption is not None:
                try:
                    padded = raw_caption + "=" * (-len(raw_caption) % 4)
                    header_caption = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
                except (ValueError, UnicodeDecodeError):
                    return httpx.Response(400, json={"error": "invalid_request"})
            # Como el sidecar: el header gana sobre la query vieja.
            caption = header_caption if header_caption is not None else (query_caption or "")
            mime = (request.headers.get("content-type") or "").split(";")[0].strip()
            allowed = {"image": {"image/jpeg", "image/png"}, "video": {"video/mp4"}}
            units = len(caption.encode("utf-16-le")) // 2
            if not to or mtype not in allowed or mime not in allowed[mtype] or units > 1024 \
                    or not request.content:
                return httpx.Response(400, json={"error": "invalid_request"})
            if sid in self.idless_sessions:
                return httpx.Response(200, json={"ok": True})
            self.media_posts.append({"sid": sid, "to": to, "type": mtype, "caption": caption,
                                     "header_caption": header_caption, "query_caption": query_caption,
                                     "mime": mime, "data": request.content,
                                     "params": dict(request.url.params),
                                     "timeout": request.extensions.get("timeout")})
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
    c = make_client(admin, max_wa_qr_accounts=5)
    agent = make_agent(admin, c, template="demo_booking")
    return c, agent


def client_admin_for(admin, client):
    """Sesion del panel de un Admin del cliente (creado con el admin de plataforma): el alta QR la acepta un
    usuario del cliente, no el admin de plataforma (C13)."""
    email = f"qr-admin-{client['id']}@example.com"
    r = admin.post(f"{V1}/users", json={"email": email, "name": "QA QR Admin", "password": "cliente-password-1",
                                         "role": "client", "client_id": client["id"], "client_role": "admin"})
    assert r.status_code in (201, 409), r.text
    c = TestClient(admin.app)
    r = c.post(f"{V1}/auth/login", json={"email": email, "password": "cliente-password-1"})
    assert r.status_code == 200, r.text
    return c


def create_qr(admin, client, agent, name="QR") -> dict:
    caller = client_admin_for(admin, client)
    r = caller.post(f"{V1}/whatsapp/accounts/qr",
                    json={"client_id": client["id"], "agent_id": agent["id"], "name": name, "accept_risk": True})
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
    r = client_admin_for(admin, c).post(
        f"{V1}/whatsapp/accounts/qr",
        json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR", "accept_risk": True})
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
                      json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR",
                            "accept_risk": True}).status_code == 404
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
    assert user.post(f"{V1}/whatsapp/accounts/qr",
                     json={"agent_id": agent["id"], "name": "x", "accept_risk": True}).status_code == 403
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
                      json={"client_id": c["id"], "agent_id": other_agent["id"],
                            "accept_risk": True}).status_code == 404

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


def test_archive_qr_closes_the_session_and_frees_the_quota(api, admin, sidecar):
    """Archivar una QR pide el DELETE de la sesion al sidecar (despues de responder) y libera el cupo
    max_wa_qr_accounts; la sesion archivada no se vincula mas. Con el sidecar caido, igual 204, y el proximo
    evento de esa sesion la vuelve a cerrar."""
    c = make_client(admin, slug="cupo_archivo", max_wa_qr_accounts=1)
    agent = make_agent(admin, c, template="demo_booking")
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    owner = client_admin_for(admin, c)
    r = owner.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": c["id"], "agent_id": agent["id"], "accept_risk": True})
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_qr_limit")
    assert owner.post(f"{V1}/whatsapp/accounts/{acc['id']}/archive").status_code == 204
    assert sidecar.calls_to("DELETE", f"/sessions/{sid}") and sid not in sidecar.sessions
    assert owner.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 404
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.archived_at is not None and row.status_reason == "account_archived"

    second = create_qr(admin, c, agent, name="QR2")
    assert second["phone_number_id"] != sid
    sidecar.down = True
    assert owner.post(f"{V1}/whatsapp/accounts/{second['id']}/archive").status_code == 204
    sidecar.down = False
    sidecar.calls.clear()
    event = {"session_id": second["phone_number_id"], "type": "connection", "status": "connected", "phone": WA_ID}
    assert api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS).status_code == 204
    assert sidecar.calls_to("DELETE", f"/sessions/{second['phone_number_id']}")
    with api.sessions() as s:
        assert s.get(WaAccount, second["id"]).status_reason == "account_archived"


def test_qr_routes_only_the_panel_session_of_a_client_admin(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    # API key (Admin del cliente): 403 en todas las rutas QR.
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "crm"}).json()["key"]
    auth = {"Authorization": f"Bearer {key}"}
    r = api.client.post(f"{V1}/whatsapp/accounts/qr", headers=auth,
                        json={"client_id": c["id"], "agent_id": agent["id"], "accept_risk": True})
    assert r.status_code == 403, r.text
    assert api.client.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr", headers=auth).status_code == 403
    assert api.client.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew", headers=auth).status_code == 403
    assert api.client.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", headers=auth,
                           json={"phone": "5491155551234"}).status_code == 403
    # Token OAuth del MCP (por dentro, con el secreto interno): 403 en todas las rutas QR.
    cadmin = client_user(api, admin, c, email="oauth-admin@acme.com", client_role="admin")
    access = connect(api, (c, agent, cadmin, register(api)))["access_token"]
    oauth = {"Authorization": f"Bearer {access}", MCP_INTERNAL_HEADER: MCP_INTERNAL_SECRET}
    r = api.client.post(f"{V1}/whatsapp/accounts/qr", headers=oauth,
                        json={"client_id": c["id"], "agent_id": agent["id"], "accept_risk": True})
    assert r.status_code == 403, r.text
    assert api.client.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr", headers=oauth).status_code == 403
    assert api.client.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew", headers=oauth).status_code == 403
    assert api.client.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", headers=oauth,
                           json={"phone": "5491155551234"}).status_code == 403


def test_qr_support_sees_and_renews_but_cannot_create(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    support = {"X-Atentina-Client": c["id"]}
    r = admin.post(f"{V1}/whatsapp/accounts/qr", headers=support,
                   json={"agent_id": agent["id"], "name": "x", "accept_risk": True})
    assert (r.status_code, r.json()["code"]) == (403, "support_read_only")
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr", headers=support)
    assert r.status_code == 200 and r.json()["status"] == "qr", r.text
    assert admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew", headers=support).status_code == 200
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", headers=support,
                   json={"phone": "5491155551234"})
    assert r.status_code == 200 and r.json() == {"code": "ABCD1234"}, r.text
    # El admin en soporte no acepto el riesgo por el cliente: no hay fila nueva y hay una sola cuenta.
    with api.sessions() as s:
        assert len(list(s.scalars(select(LegalAcceptance)))) == 1   # la del alta de setup, de un Admin del cliente


def test_qr_create_requires_risk_acceptance(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    for extra in ({}, {"accept_risk": False}):
        r = admin.post(f"{V1}/whatsapp/accounts/qr",
                       json={"client_id": c["id"], "agent_id": agent["id"], **extra})
        assert (r.status_code, r.json()["code"]) == (422, "wa_qr_risk_required"), r.text
    with api.sessions() as s:
        assert s.scalar(select(WaAccount)) is None
        assert s.scalar(select(LegalAcceptance)) is None


def test_qr_create_records_the_risk_acceptance_and_is_not_pending(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    cadmin = client_user(api, admin, c, email="admin-qr@acme.com", client_role="admin")
    r = cadmin.post(f"{V1}/whatsapp/accounts/qr", headers={"user-agent": "Prueba/1.0"},
                    json={"agent_id": agent["id"], "name": "QR", "accept_risk": True})
    assert r.status_code == 201, r.text
    version = legal.current(legal.WHATSAPP_QR.id)
    with api.sessions() as s:
        row = s.scalar(select(LegalAcceptance).where(LegalAcceptance.document == "whatsapp_qr"))
        user = s.scalar(select(User).where(User.email == "admin-qr@acme.com"))
    assert row is not None
    assert (row.version, row.sha256, row.channel, row.user_agent, row.statement) == (
        version.version, version.sha256, "whatsapp_qr", "Prueba/1.0", legal_service.WHATSAPP_QR_STATEMENT)
    assert (row.user_id, row.client_id, row.email) == (user.id, c["id"], "admin-qr@acme.com")
    assert row.ip
    # No aparece en legal_pending del propio usuario ni de otro usuario del cliente.
    pending = cadmin.get(f"{V1}/auth/me").json()["legal_pending"]
    assert "whatsapp_qr" not in {p["document"] for p in pending}
    other = client_user(api, admin, c, email="otro-qr@acme.com", client_role="user")
    assert "whatsapp_qr" not in {p["document"] for p in other.get(f"{V1}/auth/me").json()["legal_pending"]}
    # El config da el link a la version exacta del texto y el texto de la casilla.
    config = cadmin.get(f"{V1}/whatsapp/config").json()
    assert config["qr_risk_url"] == version.url and config["qr_risk_statement"] == legal_service.WHATSAPP_QR_STATEMENT


def test_qr_limits_by_plan_client_quota_and_global_capacity(api, admin, sidecar, monkeypatch):
    # Plan por defecto (0): no incluido.
    c0 = make_client(admin, slug="sinqr")
    a0 = make_agent(admin, c0)
    r = admin.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": c0["id"], "agent_id": a0["id"], "accept_risk": True})
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_qr_not_in_plan"), r.text
    # Cupo del cliente (1 activa).
    c1 = make_client(admin, slug="cupo", max_wa_qr_accounts=1)
    a1 = make_agent(admin, c1)
    create_qr(admin, c1, a1)
    r = admin.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": c1["id"], "agent_id": a1["id"], "accept_risk": True})
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_qr_limit"), r.text
    # Tope global de sesiones (las activas de todos).
    monkeypatch.setattr(settings, "wa_qr_max_sessions", 1)
    c2 = make_client(admin, slug="capacidad", max_wa_qr_accounts=5)
    a2 = make_agent(admin, c2)
    r = admin.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": c2["id"], "agent_id": a2["id"], "accept_risk": True})
    assert (r.status_code, r.json()["code"]) == (429, "wa_qr_capacity"), r.text


def test_qr_requires_whatsapp_in_plan_for_create_and_reactivate(api, admin, sidecar):
    # Plan sin WhatsApp con cupo QR 2 y con NULL: el alta da 429 whatsapp_not_in_plan, sin aceptación ni sidecar.
    for slug, cap in (("sinwa2", 2), ("sinwanull", None)):
        c = make_client(admin, slug=slug, whatsapp=False, max_wa_qr_accounts=cap)
        agent = make_agent(admin, c, template="demo_booking")
        r = client_admin_for(admin, c).post(
            f"{V1}/whatsapp/accounts/qr",
            json={"agent_id": agent["id"], "name": "QR", "accept_risk": True})
        assert (r.status_code, r.json()["code"]) == (429, "whatsapp_not_in_plan"), r.text
    with api.sessions() as s:
        assert list(s.scalars(select(WaAccount))) == []
        assert list(s.scalars(select(LegalAcceptance))) == []
    assert sidecar.calls == []
    # Cuenta QR existente: al quitar WhatsApp del plan no se puede reactivar.
    c2 = make_client(admin, slug="waapagado", max_wa_qr_accounts=2)
    a2 = make_agent(admin, c2, template="demo_booking")
    acc = create_qr(admin, c2, a2)
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False}).status_code == 200
    admin.patch(f"{V1}/tiers/{c2['tier']['id']}", json={"whatsapp": False}).raise_for_status()
    sidecar.calls.clear()
    r = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": True})
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_not_in_plan"), r.text
    assert sidecar.calls == []
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.active is False and row.status == "disconnected"


def test_qr_create_acceptance_must_be_a_client_user(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    other = make_client(admin, slug="otro", max_wa_qr_accounts=5)
    make_agent(admin, other, template="demo_booking")
    sidecar.calls.clear()
    # Admin de plataforma con client_id de un cliente: 403 wa_qr_client_user_required.
    r = admin.post(f"{V1}/whatsapp/accounts/qr",
                   json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR", "accept_risk": True})
    assert (r.status_code, r.json()["code"]) == (403, "wa_qr_client_user_required"), r.text
    # Usuario de otro cliente con el client_id ajeno: 403 por scoped_client_id.
    other_admin = client_user(api, admin, other, email="otro-c13@otro.com", client_role="admin")
    r = other_admin.post(f"{V1}/whatsapp/accounts/qr",
                         json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR", "accept_risk": True})
    assert r.status_code == 403, r.text
    with api.sessions() as s:
        assert list(s.scalars(select(LegalAcceptance))) == []
        assert list(s.scalars(select(WaAccount))) == []
    assert sidecar.calls == []
    # Un Admin del cliente sigue creando y la aceptación queda a su nombre.
    cadmin = client_user(api, admin, c, email="admin-c13@acme.com", client_role="admin")
    r = cadmin.post(f"{V1}/whatsapp/accounts/qr",
                    json={"client_id": c["id"], "agent_id": agent["id"], "name": "QR", "accept_risk": True})
    assert r.status_code == 201, r.text
    with api.sessions() as s:
        row = s.scalar(select(LegalAcceptance).where(LegalAcceptance.document == "whatsapp_qr"))
        user = s.scalar(select(User).where(User.email == "admin-c13@acme.com"))
    assert row is not None and (row.user_id, row.client_id, row.email) == (
        user.id, c["id"], "admin-c13@acme.com")


def test_qr_link_rate_limit_per_client(api, admin, sidecar, monkeypatch):
    monkeypatch.setattr(settings, "wa_qr_links_per_hour", 2)
    c, agent = setup_client(api, admin)
    cadmin = client_user(api, admin, c, email="admin-rate@acme.com", client_role="admin")
    r = cadmin.post(f"{V1}/whatsapp/accounts/qr",
                    json={"agent_id": agent["id"], "name": "QR", "accept_risk": True})
    assert r.status_code == 201, r.text
    acc = r.json()
    assert cadmin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew").status_code == 200
    # El tercer pedido de vinculacion del cliente (codigo) ya esta limitado.
    r = cadmin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code",
                    json={"phone": "5491155551234"})
    assert r.status_code == 429 and r.json()["code"] == "rate_limited", r.text
    assert r.headers.get("retry-after")
    # Otro cliente no queda afectado por el tope del primero.
    c2 = make_client(admin, slug="otrorate", max_wa_qr_accounts=5)
    a2 = make_agent(admin, c2)
    c2admin = client_user(api, admin, c2, email="admin-rate2@otro.com", client_role="admin")
    r = c2admin.post(f"{V1}/whatsapp/accounts/qr",
                     json={"agent_id": a2["id"], "name": "QR", "accept_risk": True})
    assert r.status_code == 201, r.text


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
    c2 = make_client(admin, slug="otro", max_wa_qr_accounts=5)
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


def test_event_view_solo_acepta_el_contrato_documentado():
    sid = "qr" + "a" * 30
    event = {"session_id": sid, "type": "message", "message_type": "audio", "id": "W1", "from": WA_ID,
             "timestamp": 1700000000, "text": None}
    assert qr.event_view(event) == ("message", event)
    assert qr.translate_event(event)["entry"][0]["changes"][0]["value"]["messages"][0]["type"] == "audio"
    # Sin `type` de evento, con el tipo de contenido en su lugar o anidado: no se reconocen.
    assert qr.event_view({"from": WA_ID, "id": "W1", "text": "hola"})[0] is None
    assert qr.event_view({"session_id": sid, "type": "text", "id": "W1", "from": WA_ID})[0] is None
    nested = {"session_id": sid, "type": "message", "message": {"id": "W1", "from": WA_ID, "message_type": "text"}}
    assert qr.translate_event(nested) is None


# ---------- QrClient y flujo de mensajes ----------

async def test_qr_client_media_caption_header_y_utf16(monkeypatch):
    sidecar = Sidecar()
    make_real(monkeypatch, sidecar)
    sid = "qr" + "d" * 30
    client = qr.make_client(sid)
    channel = QrChannel(client)
    try:
        await client.create()
        sidecar.sessions[sid]["status"] = "connected"
        # 512 emojis = 1024 unidades UTF-16: llega justo en el header y en la query de transicion.
        top = "😀" * 512
        assert await channel.send_media("5493511234567", "image", b"\xff\xd8jpeg", "image/jpeg", top,
                                        "a" * 64) == f"{sid}:MSG1"
        post = sidecar.media_posts[-1]
        assert post["caption"] == top
        assert post["header_caption"] == top and post["query_caption"] == top
        assert post["params"] == {"to": "5493511234567", "type": "image", "caption": top}
        # 600 emojis (1200 unidades): se corta a 512 emojis (1024 unidades) en los dos lugares.
        assert await client.send_media("5493511234567", b"\xff\xd8jpeg", "image", "image/jpeg",
                                       "😀" * 600) == "MSG2"
        post = sidecar.media_posts[-1]
        assert post["caption"] == post["header_caption"] == post["query_caption"] == "😀" * 512
        # 1023 'a' + emoji (1025 unidades): se corta antes del emoji, sin partir el par surogado.
        assert await client.send_media("5493511234567", b"\xff\xd8jpeg", "image", "image/jpeg",
                                       "a" * 1023 + "😀") == "MSG3"
        post = sidecar.media_posts[-1]
        assert post["caption"] == post["header_caption"] == post["query_caption"] == "a" * 1023
        # 511 'a' + emoji + 511 'a' = 1024 unidades exactas: entra completa.
        exact = "a" * 511 + "😀" + "a" * 511
        assert await client.send_media("5493511234567", b"\xff\xd8jpeg", "image", "image/jpeg",
                                       exact) == "MSG4"
        post = sidecar.media_posts[-1]
        assert post["caption"] == post["header_caption"] == post["query_caption"] == exact
        # 1024 'a' entra justo y 1025 se corta a 1024.
        assert await client.send_media("5493511234567", b"\xff\xd8jpeg", "image", "image/jpeg",
                                       "a" * 1025) == "MSG5"
        post = sidecar.media_posts[-1]
        assert post["caption"] == post["header_caption"] == post["query_caption"] == "a" * 1024
        # Ningun caption enviado supera 1024 unidades UTF-16 en header ni en query.
        for post in sidecar.media_posts:
            for value in (post["header_caption"], post["query_caption"]):
                assert value is None or len(value.encode("utf-16-le")) // 2 <= 1024
    finally:
        await client.aclose()


async def test_qr_client_media_audio_and_channel(monkeypatch):
    sidecar = Sidecar()
    make_real(monkeypatch, sidecar)
    sid = "qr" + "c" * 30
    client = qr.make_client(sid)
    try:
        assert (await client.create())["status"] == "qr"
        sidecar.sessions[sid]["status"] = "connected"
        sidecar.media[(sid, "A1")] = b"OggS-entrante"
        assert await client.download("A1", 100) == b"OggS-entrante"
        with pytest.raises(MediaTooLarge):
            await client.download("A1", 4)
        with pytest.raises(GraphError):
            await client.download("", 100)
        # 413 del sidecar también es MediaTooLarge.
        sidecar.too_large_media.add((sid, "A2"))
        with pytest.raises(MediaTooLarge):
            await client.download("A2", 100)
        # 404 (media vencido o sin guardar).
        with pytest.raises(GraphError) as err:
            await client.download("NOPE", 100)
        assert err.value.status == 404

        raw = await client.send_audio("5493511234567", b"OggS-respuesta")
        assert raw == "MSG1"
        assert len(sidecar.audio_posts) == 1
        post = sidecar.audio_posts[0]
        assert (post["sid"], post["to"], post["voice"], post["data"]) == (
            sid, "5493511234567", "1", b"OggS-respuesta")
        with pytest.raises(GraphError):
            await client.send_audio("5493511234567", b"")

        channel = QrChannel(client)
        assert await channel.send_text("5493511234567", "hola") == f"{sid}:MSG2"
        assert await channel.send_voice_note("5493511234567", b"OggS-otra") == f"{sid}:MSG3"
        assert await client.send_media("5493511234567", b"\xff\xd8jpeg", "image", "image/jpeg",
                                       "La fachada") == "MSG4"
        post = sidecar.media_posts[0]
        assert (post["sid"], post["to"], post["type"], post["caption"], post["mime"], post["data"]) == (
            sid, "5493511234567", "image", "La fachada", "image/jpeg", b"\xff\xd8jpeg")
        assert post["header_caption"] == post["query_caption"] == "La fachada"
        # Timeout propio de 60 s para el envio de medios.
        assert post["timeout"]["read"] == 60.0 and post["timeout"]["connect"] == 5.0
        assert await channel.send_media("5493511234567", "video", b"\x00mp4", "video/mp4", "", "a" * 64) == (
            f"{sid}:MSG5")
        post = sidecar.media_posts[1]
        assert post["type"] == "video" and post["caption"] == ""
        # Sin pie no se manda caption ni en el header ni en la query.
        assert post["header_caption"] is None and post["query_caption"] is None
        assert post["params"] == {"to": "5493511234567", "type": "video"}
        with pytest.raises(GraphError):
            await client.send_media("5493511234567", b"", "image", "image/jpeg")
        with pytest.raises(GraphError) as err:
            await client.send_media("5493511234567", b"x", "audio", "audio/ogg")
        assert err.value.status == 400
        # Un 2xx sin id lleva el status real (no es una falla de red ambigua).
        sidecar.idless_sessions.add(sid)
        for send in (lambda: client.send_text("5493511234567", "hola"),
                     lambda: client.send_audio("5493511234567", b"OggS-sin-id")):
            with pytest.raises(GraphError) as err:
                await send()
            assert (err.value.status, err.value.no_response) == (200, False)
        sidecar.idless_sessions.clear()
        await channel.mark_read(f"{sid}:MSG2")
        assert sidecar.calls_to("POST", f"/sessions/{sid}/read")[-1][2] == {"id": "MSG2"}
        await channel.mark_read("MSG3")
        assert sidecar.calls_to("POST", f"/sessions/{sid}/read")[-1][2] == {"id": "MSG3"}
        with pytest.raises(GraphError) as err:
            await channel.send_template("549", "t", "es_AR")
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


async def test_qr_rotation_taken_by_text_answer(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 200
    member = admin.post(f"{V1}/team", params={"client_id": c["id"]},
                        json={"name": "Ana", "phone": "3515551111", "whatsapp_notify": True})
    assert member.status_code == 201, member.text
    r = admin.post(f"{V1}/handoff-areas", params={"client_id": c["id"]}, json={
        "name": "Guardia", "delivery": "call", "member_ids": [member.json()["id"]],
        "whatsapp": {"account_id": acc["id"],
                     "template": {"text": "Derivación de {{area}}: {{resumen}}. Contacto: {{cliente}}. "
                                          "Respondé este mensaje para tomarlo."}}})
    assert r.status_code == 201, r.text
    area = r.json()
    with api.sessions() as s:
        row = s.get(Agent, agent["id"])
        definition = {**row.definition, "handoff": {"areas": [{"area_id": area["id"], "when": "Emergencias"}]}}
        agent_service.update_definition(s, row, definition, None)
        s.commit()

    api.llm.turns.append(AgentTurn(assistant_message="Te paso con el equipo.", handoff="Guardia"))
    svc = WhatsAppService(api.engine, api.sessions, graph_factory=lambda token: None, debounce_seconds=0.01)
    try:
        customer = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
                    "name": "Juan", "timestamp": 1700000000, "text": "me desmayé"}
        svc.handle_payload(qr.translate_event(customer))
        await svc.drain()
        sent = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
        rotation = [call[2] for call in sent if call[2]["to"] == "5493515551111"]
        assert len(rotation) == 1 and "Respondé este mensaje para tomarlo." in rotation[0]["text"], sent

        tap = {"session_id": sid, "type": "message", "message_type": "text", "id": "T1", "from": "5493515551111",
               "timestamp": 1700000001, "text": "lo tomo"}
        svc.handle_payload(qr.translate_event(tap))
        await svc.drain()
        with api.sessions() as s:
            thread = s.scalar(select(WaThread).where(WaThread.wa_id == WA_ID))
            leg = s.scalar(select(HandoffLeg))
            assert thread.handoff_status == "accepted"
            assert leg.answered_at is not None and leg.result == "connected"
            outbound = list(s.scalars(select(WaMessage).where(WaMessage.account_id == acc["id"],
                                                               WaMessage.direction == "out")))
        assert any(m.type == "team_notice" and (m.detail or {}).get("purpose") == "acuse" for m in outbound)
        assert any(m.type == "team_notice" and "Contacto:" in ((m.detail or {}).get("body") or "")
                   for m in outbound)
        sent_after = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
        assert any(call[2]["to"] == WA_ID and "recibió tu pedido" in call[2]["text"]
                   for call in sent_after[len(sent):])
        assert sidecar.calls_to("POST", f"/sessions/{sid}/read")[-1][2] == {"id": "T1"}
    finally:
        await svc.aclose()


async def test_qr_send_limit_429_queda_failed_sin_reintento(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    sidecar.send_limit_sessions.add(sid)
    api.llm.turns.append(AgentTurn(assistant_message="Hola, ¿en qué te ayudo?"))
    svc = WhatsAppService(api.engine, api.sessions, graph_factory=lambda token: None, debounce_seconds=0.01)
    api.app.dependency_overrides[get_service] = lambda: svc
    try:
        event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
                 "name": "Juan", "timestamp": 1700000000, "text": "hola"}
        svc.handle_payload(qr.translate_event(event))
        await svc.drain()

        # Un solo intento: el 429 send_limit no se reintenta.
        sent = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
        assert len(sent) == 1
        with api.sessions() as s:
            inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:W1"))
            assert inbound is not None and inbound.status == "error"
            outbound = s.scalars(select(WaMessage).where(
                WaMessage.account_id == acc["id"], WaMessage.direction == "out")).all()
            assert len(outbound) == 1
            row = outbound[0]
            assert row.status == "failed" and row.wamid is None and row.wa_id == WA_ID
            assert row.error == {"code": None, "subcode": None, "message": "send_limit"}
    finally:
        await svc.aclose()


async def test_qr_response_with_media_429_marks_failed_without_cutting_the_rest(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    llm = MediaRowsLLM(
        AgentTurn(assistant_message="Te mando las dos."),
        sessions=api.sessions,
        media=[[{"data": b"\xff\xd8jpeg1", "caption": "Primera"},
                {"data": b"\xff\xd8jpeg2", "mime": "image/png", "caption": "Segunda"}]])
    api.engine.llms.local = llm
    api.engine.llm = llm
    from app.conversation.models import ToolSettings
    from app.tools.conversation import TurnTools
    from app.tools.runtime import ToolContext
    api.engine.tools.turn = lambda workflow, state, actor: TurnTools(
        specs=[], ctx=ToolContext(), settings=ToolSettings())
    sidecar.media_429_remaining = 1

    def graph_factory(token):
        raise AssertionError("una cuenta QR no debe llamar a Graph")

    svc = WhatsAppService(api.engine, api.sessions, graph_factory=graph_factory, debounce_seconds=0.01)
    api.app.dependency_overrides[get_service] = lambda: svc
    try:
        event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
                 "name": "Juan", "timestamp": 1700000000, "text": "mandame fotos"}
        svc.handle_payload(qr.translate_event(event))
        await svc.drain()

        # Texto y despues los dos medios: el primero da 429 (fallido), el segundo sale igual.
        assert len(sidecar.calls_to("POST", f"/sessions/{sid}/messages")) == 1
        assert len(sidecar.calls_to("POST", f"/sessions/{sid}/media")) == 2
        assert len(sidecar.media_posts) == 1
        post = sidecar.media_posts[0]
        assert (post["to"], post["type"], post["caption"], post["mime"], post["data"]) == (
            WA_ID, "image", "Segunda", "image/png", b"\xff\xd8jpeg2")
        first_id, second_id = llm.saved
        with api.sessions() as s:
            inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:W1"))
            assert inbound is not None and inbound.status == "answered"
            out = list(s.scalars(select(WaMessage).where(
                WaMessage.account_id == acc["id"], WaMessage.direction == "out").order_by(WaMessage.created_at)))
            assert len(out) == 3
            text = next(m for m in out if m.type == "text")
            assert text.status == "sent" and text.wamid == f"{sid}:MSG1"
            rows = {m.detail["media_id"]: m for m in out if m.type == "image"}
            assert set(rows) == {first_id, second_id}
            assert rows[first_id].status == "failed" and rows[first_id].wamid is None
            assert rows[first_id].error == {"code": None, "subcode": None, "message": "send_limit"}
            assert rows[second_id].status == "sent"
            assert media_store.get(s, c["id"], first_id).status == "fallido"
            assert media_store.get(s, c["id"], second_id).status == "enviado"
    finally:
        await svc.aclose()


async def test_qr_audio_incoming_transcribed_and_replies_voice_note(api, admin, sidecar, monkeypatch):
    monkeypatch.setattr(settings, "wa_audio_reply", "mirror")
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    sidecar.media[(sid, "A1")] = b"OggS-entrante"
    audio = FakeAudio("quiero un turno para el lunes")
    reply = "Perfecto, te anoto para el lunes a las diez."

    def graph_factory(token):
        raise AssertionError("una cuenta QR no debe llamar a Graph")

    api.llm.turns.append(AgentTurn(assistant_message=reply))
    svc = WhatsAppService(api.engine, api.sessions, graph_factory=graph_factory, debounce_seconds=0.01,
                          audio=audio)
    api.app.dependency_overrides[get_service] = lambda: svc
    try:
        event = {"session_id": sid, "type": "message", "message_type": "audio", "id": "A1", "from": WA_ID,
                 "name": "Juan", "timestamp": 1700000000, "text": None}
        payload = qr.translate_event(event)
        msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
        assert msg["type"] == "audio" and msg["audio"] == {
            "id": "A1", "mime_type": "audio/ogg; codecs=opus"}
        svc.handle_payload(payload)
        await svc.drain()

        assert sidecar.calls_to("GET", f"/sessions/{sid}/media/A1")
        assert audio.heard == [(b"OggS-entrante", "audio/ogg; codecs=opus")]
        assert api.llm.calls[-1][0] == "quiero un turno para el lunes"
        assert [text for text, _ in audio.spoken] == [reply]
        assert sidecar.calls_to("POST", f"/sessions/{sid}/messages") == []
        assert len(sidecar.audio_posts) == 1
        post = sidecar.audio_posts[0]
        assert (post["sid"], post["to"], post["voice"], post["data"]) == (
            sid, WA_ID, "1", b"OggS-respuesta")
        with api.sessions() as s:
            inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:A1"))
            assert inbound is not None and inbound.status == "answered" and inbound.type == "audio"
            outbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:MSG1"))
            assert outbound is not None and outbound.status == "sent" and outbound.type == "audio"
            assert outbound.direction == "out" and outbound.wa_id == WA_ID
    finally:
        await svc.aclose()


async def test_qr_audio_too_large_gets_fixed_reply(api, admin, sidecar, monkeypatch):
    monkeypatch.setattr(settings, "wa_audio_reply", "mirror")
    monkeypatch.setattr(settings, "wa_audio_max_bytes", 4)
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    sidecar.media[(sid, "A1")] = b"OggS-entrante"
    audio = FakeAudio("no deberia transcribirse")
    api.llm.turns.append(AgentTurn(assistant_message="no deberia responder el LLM"))

    def graph_factory(token):
        raise AssertionError("una cuenta QR no debe llamar a Graph")

    svc = WhatsAppService(api.engine, api.sessions, graph_factory=graph_factory, debounce_seconds=0.01,
                          audio=audio)
    api.app.dependency_overrides[get_service] = lambda: svc
    try:
        event = {"session_id": sid, "type": "message", "message_type": "audio", "id": "A1", "from": WA_ID,
                 "name": "Juan", "timestamp": 1700000000, "text": None}
        svc.handle_payload(qr.translate_event(event))
        await svc.drain()
        assert audio.heard == [] and audio.spoken == []
        sent = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
        assert len(sent) == 1 and sent[0][2] == {"to": WA_ID, "text": settings.wa_audio_too_long_reply}
        assert sidecar.audio_posts == []
        with api.sessions() as s:
            inbound = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:A1"))
            assert inbound is not None and inbound.status == "answered"
    finally:
        await svc.aclose()


# ---------- ciclo de vida, bloqueos y coexistencia (T3b) ----------

def test_qr_patch_closes_session_admin_fields_and_inactive_renew(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"

    # Campos de admin en una cuenta QR: 409 account_is_qr.
    for field in ({"display_phone_number": "+54 351 000-0000"}, {"access_token": ""}, {"access_token": None}):
        r = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json=field)
        assert (r.status_code, r.json()["code"]) == (409, "account_is_qr"), (field, r.text)
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"name": "Nuevo"}).json()["name"] == "Nuevo"

    # PATCH active=false: cierra la sesión en el sidecar y deja disconnected/account_deactivated.
    sidecar.calls.clear()
    r = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False})
    assert r.status_code == 200, r.text
    assert r.json()["active"] is False
    assert (r.json()["status"], r.json()["status_reason"]) == ("disconnected", "account_deactivated")
    assert any(call[0] == "DELETE" and call[1] == f"/sessions/{sid}" for call in sidecar.calls)
    assert sid not in sidecar.sessions
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.active is False and (row.status, row.status_reason) == ("disconnected", "account_deactivated")

    # Cuenta inactiva: renovar y pedir código dan 409 account_inactive.
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew")
    assert (r.status_code, r.json()["code"]) == (409, "account_inactive"), r.text
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", json={"phone": "5491155551234"})
    assert (r.status_code, r.json()["code"]) == (409, "account_inactive"), r.text

    # Reactivar con cupo: queda activa pero disconnected (sin sesión) hasta volver a vincular.
    r = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": True})
    assert r.status_code == 200, r.text
    assert r.json()["active"] is True and r.json()["status"] == "disconnected"
    assert not sidecar.calls_to("POST", f"/sessions/{sid}")


def test_qr_reactivate_without_quota_is_429(api, admin, sidecar):
    c = make_client(admin, slug="cupo_reactivar", max_wa_qr_accounts=1)
    agent = make_agent(admin, c, template="demo_booking")
    a1 = create_qr(admin, c, agent, name="Uno")
    assert admin.patch(f"{V1}/whatsapp/accounts/{a1['id']}", json={"active": False}).status_code == 200
    a2 = create_qr(admin, c, agent, name="Dos")
    r = admin.patch(f"{V1}/whatsapp/accounts/{a1['id']}", json={"active": True})
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_qr_limit"), r.text
    with api.sessions() as s:
        row = s.get(WaAccount, a1["id"])
        assert row.active is False and row.status == "disconnected"

    # Plan sin WhatsApp por QR: tampoco se reactiva.
    assert admin.patch(f"{V1}/whatsapp/accounts/{a2['id']}", json={"active": False}).status_code == 200
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    r = admin.patch(f"{V1}/whatsapp/accounts/{a1['id']}", json={"active": True})
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_qr_not_in_plan"), r.text


def _mcp_call(api, key: str, name: str, **arguments) -> dict:
    r = api.client.post("/mcp", headers={"Authorization": f"Bearer {key}"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_qr_patch_foreign_404_and_mcp_update_closes_own_session(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    other = make_client(admin, slug="otro", max_wa_qr_accounts=5)
    make_agent(admin, other)
    accs = [create_qr(admin, c, agent, name) for name in ("Panel", "MCP")]
    for acc, phone in zip(accs, ("5493515551234", "5493515555678")):
        sid = acc["phone_number_id"]
        sidecar.sessions[sid].update(status="connected", qr_png=None, phone=phone)
        assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"

    # Otro cliente (panel y MCP): 404 y no toca la sesión ajena.
    other_user = client_user(api, admin, other, email="b@otro.com", client_role="admin")
    assert other_user.patch(f"{V1}/whatsapp/accounts/{accs[0]['id']}", json={"active": False}).status_code == 404
    other_key = admin.post(f"{V1}/clients/{other['id']}/api-keys",
                           json={"name": "agente", "scopes": ["mcp"]}).json()["key"]
    out = _mcp_call(api, other_key, "update_whatsapp_account", account_id=accs[1]["id"], active=False)
    assert out["isError"] and out["structuredContent"]["http_status"] == 404, out
    for acc in accs:
        assert acc["phone_number_id"] in sidecar.sessions
        with api.sessions() as s:
            row = s.get(WaAccount, acc["id"])
            assert row.active is True and row.status == "connected"

    # Panel: PATCH active=false cierra la sesión propia.
    r = admin.patch(f"{V1}/whatsapp/accounts/{accs[0]['id']}", json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    assert accs[0]["phone_number_id"] not in sidecar.sessions
    assert any(call[0] == "DELETE" and call[1] == f"/sessions/{accs[0]['phone_number_id']}"
               for call in sidecar.calls)

    # MCP update_whatsapp_account: igual sobre la propia.
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys",
                     json={"name": "agente", "scopes": ["mcp"]}).json()["key"]
    out = _mcp_call(api, key, "update_whatsapp_account", account_id=accs[1]["id"], active=False)
    assert not out.get("isError"), out
    assert out["structuredContent"]["active"] is False
    assert accs[1]["phone_number_id"] not in sidecar.sessions
    with api.sessions() as s:
        row = s.get(WaAccount, accs[1]["id"])
        assert row.active is False and (row.status, row.status_reason) == ("disconnected", "account_deactivated")


@pytest.mark.parametrize(("scenario", "reason"), [("cliente", "cliente inactivo"),
                                                  ("plan_qr", "plan sin WhatsApp por QR")])
def test_internal_message_blocked_is_forwarded_and_closes_once(api, admin, sidecar, scenario, reason):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"
    if scenario == "cliente":
        admin.patch(f"{V1}/clients/{c['id']}", json={"active": False}).raise_for_status()
    else:
        admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    with api.sessions() as s:
        assert WhatsAppService._why_ignore(None, s, s.get(WaAccount, acc["id"]), WA_ID) == reason

    stub = StubService()
    api.app.dependency_overrides[get_service] = lambda: stub
    sidecar.calls.clear()
    event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
             "name": "Juan", "timestamp": 1700000000, "text": "hola"}
    r = api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
    assert r.status_code == 204
    # Se sigue a handle_payload (la registra ignored, como en Meta) y se programa un solo cierre.
    assert len(stub.payloads) == 1
    assert sid not in sidecar.sessions
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid}")) == 1
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert (row.status, row.status_reason) == ("disconnected", reason)


async def test_qr_area_is_422_and_notify_is_not_sent_without_graph(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"

    # Guardar un área con una cuenta QR y una plantilla de Meta: 422 (validate_whatsapp, path del momento).
    r = admin.post(f"{V1}/handoff-areas", params={"client_id": c["id"]}, json={
        "name": "Area QR", "delivery": "call",
        "whatsapp": {"account_id": acc["id"],
                     "template": {"name": "equipo", "language": "es_AR", "params": ["area"]}}})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "whatsapp.template", r.text

    # Con un texto se guarda y el aviso sale por el sidecar, con detail.body en wa_messages.
    member = admin.post(f"{V1}/team", params={"client_id": c["id"]},
                        json={"name": "Op", "phone": "3515551111", "whatsapp_notify": True})
    assert member.status_code == 201, member.text
    text = "Aviso de {{area}}: {{resumen}}. Contacto: {{cliente}}."
    r = admin.post(f"{V1}/handoff-areas", params={"client_id": c["id"]}, json={
        "name": "Aviso QR", "delivery": "whatsapp", "member_ids": [member.json()["id"]],
        "whatsapp": {"account_id": acc["id"], "template": {"text": text}}})
    assert r.status_code == 201, r.text
    area = r.json()
    assert area["whatsapp"]["template"] == {"text": text}
    sidecar.calls.clear()
    notice = await team_notify.notify_area(api.sessions, c["id"], area["id"],
                                           {"resumen": "consulta", "cliente": "+5493510000000"}, None)
    assert (notice.ok, notice.wamid) == (True, f"{sid}:MSG1")
    [call] = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
    body = "Aviso de Aviso QR: consulta. Contacto: +5493510000000."
    assert call[2] == {"to": "5493515551111", "text": body}
    with api.sessions() as s:
        [row] = list(s.scalars(select(WaMessage).where(WaMessage.type == "team_notice")))
    assert row.status == "sent" and row.detail["body"] == body and "template" not in row.detail

    # Un área ya guardada con una cuenta QR y una plantilla no llama a Graph: not_sent con account_is_qr.
    with api.sessions() as s:
        legacy = HandoffArea(client_id=c["id"], name="Aviso QR viejo", delivery="whatsapp",
                             whatsapp={"account_id": acc["id"],
                                       "template": {"name": "equipo_consulta", "language": "es_AR",
                                                    "params": ["area", "persona", "cliente", "resumen", "ficha"]}})
        s.add(legacy)
        s.flush()
        s.add(HandoffAreaMember(area_id=legacy.id, member_id=member.json()["id"], position=0))
        s.commit()
        legacy_id = legacy.id

    def factory(token):
        raise AssertionError("no debe llamar a Graph")

    notice = await team_notify.notify_area(api.sessions, c["id"], legacy_id, {"cliente": "+5493510000000"}, None,
                                           graph_factory=factory)
    assert notice.ok is False and notice.error == {"reason": "account_is_qr"}
    with api.sessions() as s:
        rows = list(s.scalars(select(WaMessage).where(WaMessage.status == "not_sent")))
    assert len(rows) == 1
    assert rows[0].type == "team_notice" and rows[0].error == {"reason": "account_is_qr"}


@pytest.mark.parametrize(("jid_phone", "meta_display"), [
    ("5493515551234", "+54 351 555-1234"),   # jid con 9, Meta sin 9
    ("543515551234", "+54 9 351 555-1234"),   # jid sin 9, Meta con 9
])
def test_official_altas_with_number_in_qr_are_409(api, admin, sidecar, meta, monkeypatch, jid_phone,
                                                 meta_display):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone=jid_phone)
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"

    meta.numbers[0]["display_phone_number"] = meta_display
    meta.calls.clear()
    r = admin.post(f"{V1}/whatsapp/signup", json={**signup_body(agent), "client_id": c["id"]})
    assert (r.status_code, r.json()["code"]) == (409, "numero_en_qr"), r.text
    # Antes de escribir en Meta: solo canjeó el código y leyó los números (sin suscribir ni registrar).
    assert meta.names() == ["exchange_code", "list_phone_numbers"]

    # Alta con la app propia: tampoco llega a suscribir la app.
    monkeypatch.setattr(own_app, "graph_for", meta.client)
    meta.calls.clear()
    r = admin.post(f"{V1}/whatsapp/accounts/own-app", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": meta.numbers[0]["id"],
        "waba_id": WABA, "access_token": "EAAG-" + "x" * 30, "app_secret": "secret-" + "x" * 20})
    assert (r.status_code, r.json()["code"]) == (409, "numero_en_qr"), r.text
    assert meta.names() == ["list_phone_numbers"]

    # Alta manual: 409 numero_en_qr antes de crear la cuenta.
    r = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "400000000000077",
        "waba_id": "200000000000003", "display_phone_number": meta_display, "name": "Manual"})
    assert (r.status_code, r.json()["code"]) == (409, "numero_en_qr"), r.text


async def test_sender_does_not_call_graph_for_qr_account(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"
    with api.sessions() as s:
        campaign = Campaign(client_id=c["id"], channel="whatsapp", account_id=acc["id"], name="C",
                            template_name="demo", template_language="es_AR", template_category="MARKETING",
                            template_body="Hola", template_params=0, status="running", rate_per_minute=60,
                            window_start=0, window_end=24)
        s.add(campaign)
        s.flush()
        contact = Contact(client_id=c["id"], phone="+5493515554321")
        s.add(contact)
        s.flush()
        cc = CampaignContact(campaign_id=campaign.id, contact=contact, vars={"params": []})
        s.add(cc)
        s.commit()
        cc_id = cc.id

    calls = []

    def factory(token):
        calls.append(token)
        raise AssertionError("no debe llamar a Graph")

    sender = CampaignSender(api.sessions, graph_factory=factory, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    assert calls == []
    with api.sessions() as s:
        row = s.get(CampaignContact, cc_id)
        assert row.status == "failed" and row.error["reason"] == "template_unsupported"
        msg = s.scalar(select(WaMessage).where(WaMessage.account_id == acc["id"], WaMessage.type == "template"))
        assert msg is not None and msg.status == "not_sent" and msg.error == {"reason": "template_unsupported"}


# ---------- campanas y seguimientos por QR (T5) ----------

def qr_campaign_setup(api, admin, sidecar, *, channels=("whatsapp",), followup=False):
    """Cliente con plan de campanas, cuenta QR conectada y su admin del cliente."""
    c, agent = setup_client(api, admin)
    r = admin.patch(f"{V1}/tiers/{c['tier']['id']}",
                    json={"campaign_channels": list(channels), "campaign_followup": followup})
    assert r.status_code == 200, r.text
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"
    return c, agent, acc, sid


def qr_text_campaign(admin, acc, text="Hola {{1}}, probá gratis nuestro agente.", **extra):
    body = {"channel": "whatsapp", "account_id": acc["id"], "name": "Promo QR", "text": text,
            "recipients": [{"phone": "+" + WA_ID, "params": ["Ana"]}], "rate_per_minute": 60,
            "window_start": 0, "window_end": 24, **extra}
    return admin.post(f"{V1}/campaigns", json=body)


def raising_graph(token):
    raise AssertionError("una cuenta QR no debe llamar a Graph")


async def test_qr_campaign_text_created_without_meta_and_sent_via_sidecar(api, admin, sidecar, monkeypatch):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)

    async def boom(*a, **k):
        raise AssertionError("una cuenta QR no debe leer plantillas de Meta")

    monkeypatch.setattr(signup, "list_templates", boom)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["added"] == 1
    out = created["campaign"]
    assert (out["template_name"], out["template_category"], out["template_params"]) == ("", "TEXT", 1)
    assert out["template_body"] == "Hola {{1}}, probá gratis nuestro agente."
    cid = out["id"]
    r = admin.post(f"{V1}/campaigns/{cid}/start")
    assert r.status_code == 200 and r.json()["status"] == "running", r.text

    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 1
    finally:
        await sender.aclose()
    [post] = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
    assert post[2] == {"to": WA_ID, "text": "Hola Ana, probá gratis nuestro agente."}
    with api.sessions() as s:
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert (cc.status, cc.result, cc.wamid) == ("done", "sent", f"{sid}:MSG1")
        msg = s.scalar(select(WaMessage).where(WaMessage.account_id == acc["id"], WaMessage.type == "template"))
        assert msg is not None and msg.status == "sent" and msg.wamid == f"{sid}:MSG1"
        assert msg.detail == {"purpose": "campana", "campaign_id": cid, "campaign_contact_id": cc.id,
                              "body": "Hola Ana, probá gratis nuestro agente."}


def test_qr_campaign_alias_csv_two_params_maps_from_contact(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = admin.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "CSV QR dos variables",
        "text": "Hola {{1}}, tu deuda es {{2}}.",
        "param_names": ["nombre", "telefono"], "recipients": [],
        "csv": "telefono,nombre\n351 555-7601,Ana\n"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["added"], out["skipped"]) == (1, [])
    cid = out["campaign"]["id"]
    page = admin.get(f"{V1}/whatsapp/campaigns/{cid}/recipients").json()["items"]
    assert [(i["wa_id"], i["params"]) for i in page] == [("5493515557601", ["Ana", "+5493515557601"])]
    with api.sessions() as s:
        contact = s.scalar(select(Contact).where(Contact.client_id == c["id"],
                                                 Contact.phone == "+5493515557601"))
        assert contact is not None and contact.name == "Ana" and contact.source == "csv"


def test_qr_campaign_alias_csv_phone_param_updates_contact(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    with api.sessions() as s:
        s.add(Contact(client_id=c["id"], phone="+5493515557602", name="Vieja"))
        s.commit()
    r = admin.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "CSV QR telefono",
        "text": "Hola {{1}}", "param_names": ["telefono"], "recipients": [],
        "csv": "telefono,nombre\n351 555-7602,Eva\n"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["added"], out["skipped"]) == (1, [])
    cid = out["campaign"]["id"]
    page = admin.get(f"{V1}/whatsapp/campaigns/{cid}/recipients").json()["items"]
    assert [(i["wa_id"], i["params"]) for i in page] == [("5493515557602", ["+5493515557602"])]
    with api.sessions() as s:
        contact = s.scalar(select(Contact).where(Contact.client_id == c["id"],
                                                 Contact.phone == "+5493515557602"))
        assert contact is not None and contact.name == "Eva"


def test_qr_campaign_alias_creates_text_and_rejects_template(api, admin, sidecar, monkeypatch):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)

    async def boom(*a, **k):
        raise AssertionError("una cuenta QR no debe leer plantillas de Meta")

    monkeypatch.setattr(signup, "list_templates", boom)
    r = admin.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "Alias QR", "text": "Hola {{1}}",
        "recipients": [{"phone": "+" + WA_ID, "params": ["Ana"]}]})
    assert r.status_code == 201, r.text
    out = r.json()["campaign"]
    assert (out["template_name"], out["template_category"]) == ("", "TEXT")
    assert admin.post(f"{V1}/whatsapp/campaigns/{out['id']}/start").status_code == 200

    r = admin.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "QR plantilla", "template_name": "demo",
        "recipients": [{"phone": "+" + WA_ID, "params": ["Ana"]}]})
    assert r.status_code == 422 and "no admite plantillas" in r.json()["detail"], r.text
    r = admin.post(f"{V1}/campaigns", json={
        "channel": "whatsapp", "account_id": acc["id"], "name": "QR plantilla",
        "template_name": "demo"})
    assert r.status_code == 422 and "no admite plantillas" in r.json()["detail"], r.text


async def test_qr_campaign_reply_opens_with_the_rendered_text(api, admin, sidecar):
    from app.models import ConversationRow

    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 1
    finally:
        await sender.aclose()
    sidecar.calls.clear()

    api.llm.turns.append(AgentTurn(assistant_message="Dale, te anoto."))
    svc = WhatsAppService(api.engine, api.sessions, graph_factory=raising_graph, debounce_seconds=0.01)
    try:
        event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
                 "name": "Ana", "timestamp": 1700000000, "text": "sí, contame"}
        svc.handle_payload(qr.translate_event(event))
        await svc.drain()
    finally:
        await svc.aclose()
    sent = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
    assert sent[-1][2] == {"to": WA_ID, "text": "Dale, te anoto."}
    with api.sessions() as s:
        conv = s.scalars(select(ConversationRow)).one()
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert cc.replied_at is not None and cc.conversation_id == conv.id
        messages = conv.messages
    assert [(m["role"], m["text"]) for m in messages][:2] == [
        ("assistant", "Hola Ana, probá gratis nuestro agente."), ("user", "sí, contame")]


async def test_qr_campaign_optout_by_text_works(api, admin, sidecar):
    from app.models import ConversationRow

    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 1
    finally:
        await sender.aclose()
    sidecar.calls.clear()

    svc = WhatsAppService(api.engine, api.sessions, graph_factory=raising_graph, debounce_seconds=0.01)
    try:
        event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
                 "name": "Ana", "timestamp": 1700000000, "text": "BAJA"}
        svc.handle_payload(qr.translate_event(event))
        await svc.drain()
    finally:
        await svc.aclose()
    [post] = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
    assert post[2] == {"to": WA_ID, "text": settings.wa_optout_reply}
    with api.sessions() as s:
        assert s.scalars(select(ConversationRow)).all() == []
        optout = s.scalar(select(ContactOptout).where(ContactOptout.client_id == c["id"],
                                                      ContactOptout.phone == "+" + WA_ID,
                                                      ContactOptout.channel == "whatsapp"))
        assert optout is not None and optout.source == "keyword"


async def test_qr_campaign_send_limit_waits_and_keeps_running(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    sidecar.send_limit_sessions.add(sid)
    clock = [1000.0]
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: clock[0])
    try:
        assert await sender.tick() == 0
        with api.sessions() as s:
            (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
            assert cc.status == "pending"
            assert s.get(Campaign, cid).status == "running"
            assert s.scalars(select(WaMessage).where(WaMessage.account_id == acc["id"])).all() == []
        # Pasada la espera, sale.
        sidecar.send_limit_sessions.discard(sid)
        clock[0] += 61
        assert await sender.tick() == 1
        with api.sessions() as s:
            (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
            assert (cc.status, cc.result) == ("done", "sent")
    finally:
        await sender.aclose()


async def test_qr_campaign_400_fails_only_that_contact(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    sidecar.bad_request_sessions.add(sid)
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    with api.sessions() as s:
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert cc.status == "failed" and cc.error["message"] == "invalid_request"
        assert s.get(Campaign, cid).status == "running"
        msg = s.scalar(select(WaMessage).where(WaMessage.account_id == acc["id"],
                                                WaMessage.status == "failed"))
        assert msg is not None and msg.type == "template" and msg.detail["body"] == "Hola Ana, probá gratis nuestro agente."


async def test_qr_campaign_timeout_fails_without_retry(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    sidecar.timeout_sessions.add(sid)
    clock = [1000.0]
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: clock[0])
    try:
        assert await sender.tick() == 0
        with api.sessions() as s:
            (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
            assert cc.status == "failed" and "fallo de red" in cc.error["message"]
            assert s.get(Campaign, cid).status == "running"
        # Pasada la espera no se reintenta: el mensaje pudo haber salido.
        clock[0] += 61
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    assert len(sidecar.calls_to("POST", f"/sessions/{sid}/messages")) == 1
    with api.sessions() as s:
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert cc.status == "failed"


async def test_qr_campaign_not_connected_pauses_with_reason(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    sidecar.sessions[sid]["status"] = "disconnected"
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    with api.sessions() as s:
        assert s.get(Campaign, cid).status == "paused"
        assert s.get(Campaign, cid).status_reason == "El número de WhatsApp por QR no está vinculado"
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert cc.status == "pending"


@pytest.mark.parametrize(("setting", "age"), [
    ("wa_qr_campaign_per_hour", datetime.timedelta(minutes=30)),
    ("wa_qr_campaign_per_day", datetime.timedelta(hours=2)),
])
async def test_qr_campaign_reserve_blocks_sends(api, admin, sidecar, monkeypatch, setting, age):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    with api.sessions() as s:
        s.add(WaMessage(wamid=None, account_id=acc["id"], client_id=c["id"], direction="out", wa_id=WA_ID,
                        type="template", status="sent", detail={"purpose": "campana"},
                        created_at=utcnow() - age))
        s.commit()
    monkeypatch.setattr(settings, setting, 1)
    sidecar.calls.clear()
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    assert sidecar.calls_to("POST", f"/sessions/{sid}/messages") == []
    with api.sessions() as s:
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert cc.status == "pending"
        assert s.get(Campaign, cid).status == "running"


async def test_qr_campaign_reserve_caps_batch_across_campaigns(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    campaign_ids = []
    for n in range(2):
        recipients = [{"phone": f"351 555 {7900 + n * 10 + i}", "params": [f"Ana{i}"]} for i in range(4)]
        r = qr_text_campaign(admin, acc, name=f"Reserva {n}", recipients=recipients, rate_per_minute=100)
        assert r.status_code == 201, r.text
        cid = r.json()["campaign"]["id"]
        campaign_ids.append(cid)
        assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    with api.sessions() as s:
        for _ in range(55):
            s.add(WaMessage(wamid=None, account_id=acc["id"], client_id=c["id"], direction="out", wa_id=WA_ID,
                            type="template", status="sent", detail={"purpose": "campana"}, created_at=utcnow()))
        s.commit()
    sidecar.calls.clear()
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 5
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    assert len(sidecar.calls_to("POST", f"/sessions/{sid}/messages")) == 5
    with api.sessions() as s:
        contacts = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id.in_(campaign_ids))))
        assert sum(cc.status == "done" for cc in contacts) == 5
        assert sum(cc.status == "pending" for cc in contacts) == 3
        assert {s.get(Campaign, cid).status for cid in campaign_ids} == {"running"}


async def test_qr_campaign_plan_without_qr_rejects_create_and_start(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 422 and "Tu plan no incluye WhatsApp por QR" in r.json()["detail"], r.text
    r = admin.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "Plan sin QR", "text": "Hola"})
    assert r.status_code == 422 and "Tu plan no incluye WhatsApp por QR" in r.json()["detail"], r.text
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 5}).raise_for_status()
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    r = admin.post(f"{V1}/campaigns/{cid}/start")
    assert r.status_code == 422 and "Tu plan no incluye WhatsApp por QR" in r.json()["detail"], r.text
    r = admin.post(f"{V1}/whatsapp/campaigns/{cid}/start")
    assert r.status_code == 422 and "Tu plan no incluye WhatsApp por QR" in r.json()["detail"], r.text


async def test_qr_sender_pauses_when_plan_loses_qr(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    sidecar.calls.clear()
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    assert sidecar.calls_to("POST", f"/sessions/{sid}/messages") == []
    with api.sessions() as s:
        cmp = s.get(Campaign, cid)
        assert (cmp.status, cmp.status_reason) == ("paused", "Tu plan no incluye WhatsApp por QR")
        (cc,) = list(s.scalars(select(CampaignContact).where(CampaignContact.campaign_id == cid)))
        assert cc.status == "pending"


async def test_qr_voice_followup_text_sends_via_sidecar(api, admin, sidecar, monkeypatch):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar, channels=("whatsapp", "voice"), followup=True)

    async def boom(*a, **k):
        raise AssertionError("una cuenta QR no debe leer plantillas de Meta")

    monkeypatch.setattr(signup, "list_templates", boom)
    text = "Hola {{1}}, no pudimos hablar. Si no querés recibir más mensajes, respondé BAJA."
    r = admin.post(f"{V1}/campaigns", json={
        "channel": "voice", "client_id": c["id"], "name": "Voz QR", "agent_id": agent["id"],
        "contacts": [{"phone": "351 555-1001", "name": "Ana"}],
        "concurrency": 1, "rate_per_minute": 60, "max_attempts": 1,
        "followup": {"account_id": acc["id"], "text": text, "params": ["nombre"]}})
    assert r.status_code == 201, r.text
    camp = r.json()["campaign"]
    cid = camp["id"]
    f = camp["followup_config"]
    assert (f["template_name"], f["template_category"], f["template_body"], f["params"]) == (
        "", "TEXT", text, ["nombre"])
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    with api.sessions() as s:
        cc = s.scalar(select(CampaignContact).where(CampaignContact.campaign_id == cid))
        cc.status, cc.result, cc.followup_status = "done", "no_answer", "pending"
        s.commit()
        cc_id = cc.id

    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: 1000.0)
    try:
        assert await sender.tick() == 1
    finally:
        await sender.aclose()
    rendered = "Hola Ana, no pudimos hablar. Si no querés recibir más mensajes, respondé BAJA."
    [post] = sidecar.calls_to("POST", f"/sessions/{sid}/messages")
    assert post[2] == {"to": "5493515551001", "text": rendered}
    with api.sessions() as s:
        cc = s.get(CampaignContact, cc_id)
        assert (cc.followup_status, cc.followup_wamid) == ("sent", f"{sid}:MSG1")
        msg = s.scalar(select(WaMessage).where(WaMessage.detail["purpose"].as_string() == "seguimiento"))
        assert msg is not None and msg.type == "template" and msg.detail["body"] == rendered


async def test_qr_voice_followup_timeout_fails_without_retry(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar, channels=("whatsapp", "voice"), followup=True)
    text = "Hola {{1}}, no pudimos hablar."
    r = admin.post(f"{V1}/campaigns", json={
        "channel": "voice", "client_id": c["id"], "name": "Voz QR timeout", "agent_id": agent["id"],
        "contacts": [{"phone": "351 555-1001", "name": "Ana"}],
        "concurrency": 1, "rate_per_minute": 60, "max_attempts": 1,
        "followup": {"account_id": acc["id"], "text": text, "params": ["nombre"]}})
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    assert admin.post(f"{V1}/campaigns/{cid}/start").status_code == 200
    with api.sessions() as s:
        cc = s.scalar(select(CampaignContact).where(CampaignContact.campaign_id == cid))
        cc.status, cc.result, cc.followup_status = "done", "no_answer", "pending"
        s.commit()
        cc_id = cc.id

    sidecar.timeout_sessions.add(sid)
    clock = [1000.0]
    sender = CampaignSender(api.sessions, graph_factory=raising_graph, hour=lambda: 12, clock=lambda: clock[0])
    try:
        assert await sender.tick() == 0
        clock[0] += 601
        assert await sender.tick() == 0
    finally:
        await sender.aclose()
    assert len(sidecar.calls_to("POST", f"/sessions/{sid}/messages")) == 1
    with api.sessions() as s:
        cc = s.get(CampaignContact, cc_id)
        assert cc.followup_status == "failed" and "fallo de red" in cc.followup_error["message"]


def test_qr_campaign_access_other_client_404_and_user_403(api, admin, sidecar):
    c, agent, acc, sid = qr_campaign_setup(api, admin, sidecar)
    r = qr_text_campaign(admin, acc)
    assert r.status_code == 201, r.text
    cid = r.json()["campaign"]["id"]
    user = client_user(api, admin, c, client_role="user")
    body = {"channel": "whatsapp", "account_id": acc["id"], "name": "X", "text": "Hola"}
    assert user.post(f"{V1}/campaigns", json=body).status_code == 403
    assert user.post(f"{V1}/campaigns/{cid}/start").status_code == 403
    assert user.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "X", "text": "Hola"}).status_code == 403
    other = make_client(admin, slug="otro")
    other_admin = client_user(api, admin, other, email="b@otro.com", client_role="admin")
    assert other_admin.post(f"{V1}/campaigns", json=body).status_code == 404
    assert other_admin.post(f"{V1}/campaigns/{cid}/start").status_code == 404
    assert other_admin.post(f"{V1}/whatsapp/campaigns", json={
        "account_id": acc["id"], "name": "X", "text": "Hola"}).status_code == 404


# ---------- correcciones de la revisión: C5-C7 ----------

@pytest.mark.parametrize(("official_display", "jid_phone"), [
    ("+54 9 351 555-1234", "543515551234"),   # Meta con 9, jid sin 9
    ("+54 351 555-1234", "5493515551234"),   # Meta sin 9, jid con 9
])
def test_reactivate_or_renumber_official_with_number_in_qr_is_409(api, admin, sidecar, official_display,
                                                                    jid_phone):
    c, agent = setup_client(api, admin)
    official = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "400000000000011",
        "waba_id": "200000000000003", "display_phone_number": official_display, "name": "Oficial"}).json()
    assert admin.patch(f"{V1}/whatsapp/accounts/{official['id']}", json={"active": False}).status_code == 200

    qracc = create_qr(admin, c, agent, name="QR")
    sid = qracc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone=jid_phone)
    assert admin.get(f"{V1}/whatsapp/accounts/{qracc['id']}/qr").json()["status"] == "connected"

    # Panel: reactivar la oficial con el número en una QR activa da 409 y queda inactiva.
    r = admin.patch(f"{V1}/whatsapp/accounts/{official['id']}", json={"active": True})
    assert (r.status_code, r.json()["code"]) == (409, "numero_en_qr"), r.text
    with api.sessions() as s:
        assert s.get(WaAccount, official["id"]).active is False

    # MCP update_whatsapp_account usa el mismo endpoint: 409 y sigue inactiva.
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys",
                     json={"name": "agente", "scopes": ["mcp"]}).json()["key"]
    out = _mcp_call(api, key, "update_whatsapp_account", account_id=official["id"], active=True)
    assert out["isError"] and out["structuredContent"]["code"] == "numero_en_qr", out
    assert out["structuredContent"]["http_status"] == 409
    with api.sessions() as s:
        assert s.get(WaAccount, official["id"]).active is False

    # Cambiar display_phone_number al de una cuenta QR activa: 409.
    other = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "400000000000012",
        "waba_id": "200000000000003", "display_phone_number": "+54 351 555-9999", "name": "Otra"}).json()
    r = admin.patch(f"{V1}/whatsapp/accounts/{other['id']}",
                    json={"display_phone_number": official_display})
    assert (r.status_code, r.json()["code"]) == (409, "numero_en_qr"), r.text
    with api.sessions() as s:
        assert s.get(WaAccount, other["id"]).display_phone_number == "+54 351 555-9999"

    # Sin ese número en QR, reactivar sigue andando.
    assert admin.patch(f"{V1}/whatsapp/accounts/{other['id']}", json={"active": False}).status_code == 200
    r = admin.patch(f"{V1}/whatsapp/accounts/{other['id']}", json={"active": True})
    assert r.status_code == 200 and r.json()["active"] is True, r.text


@pytest.mark.parametrize(("scenario", "status_code", "code"), [
    ("plan_qr", 429, "whatsapp_qr_not_in_plan"),
    ("plan_wa", 429, "whatsapp_not_in_plan"),
    ("cliente", 409, "client_inactive"),
])
def test_qr_renew_and_code_reject_blocked_plan_or_client(api, admin, sidecar, scenario, status_code, code):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    if scenario == "plan_qr":
        admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    elif scenario == "plan_wa":
        admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"whatsapp": False}).raise_for_status()
    else:
        admin.patch(f"{V1}/clients/{c['id']}", json={"active": False}).raise_for_status()
    sidecar.calls.clear()
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/renew")
    assert (r.status_code, r.json()["code"]) == (status_code, code), r.text
    r = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/qr/pairing-code", json={"phone": "5491155551234"})
    assert (r.status_code, r.json()["code"]) == (status_code, code), r.text
    assert sid not in sidecar.sessions or not sidecar.calls
    assert sidecar.calls == []


def test_get_qr_blocked_returns_disconnected_without_qr_and_closes(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    sidecar.sessions[sid].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").json()["status"] == "connected"
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    sidecar.calls.clear()
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "disconnected", "qr_png": None, "pairing_code": None, "phone": None,
                        "reason": "plan sin WhatsApp por QR"}
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid}")) == 1
    assert sid not in sidecar.sessions
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert (row.status, row.status_reason) == ("disconnected", "plan sin WhatsApp por QR")


def test_internal_inactive_and_blocked_account_closes_once(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False}).status_code == 200
    admin.patch(f"{V1}/clients/{c['id']}", json={"active": False}).raise_for_status()
    stub = StubService()
    api.app.dependency_overrides[get_service] = lambda: stub
    sidecar.calls.clear()
    event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
             "name": "Juan", "timestamp": 1700000000, "text": "hola"}
    r = api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
    assert r.status_code == 204
    assert len(stub.payloads) == 1
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid}")) == 1
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert (row.status, row.status_reason) == ("disconnected", "account_deactivated")


async def test_internal_message_blocked_records_ignored_and_closes_once(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    sidecar.calls.clear()

    def no_graph(token):
        raise AssertionError("una cuenta QR bloqueada no debe llamar a Graph")

    svc = WhatsAppService(api.engine, api.sessions, graph_factory=no_graph, debounce_seconds=0.01)
    api.app.dependency_overrides[get_service] = lambda: svc
    event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
             "name": "Juan", "timestamp": 1700000000, "text": "hola"}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test") as client:
            r = await client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
        assert r.status_code == 204
        await svc.drain()
        for _ in range(200):
            if sidecar.calls_to("DELETE", f"/sessions/{sid}"):
                break
            await asyncio.sleep(0.005)
    finally:
        await svc.aclose()
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid}")) == 1
    with api.sessions() as s:
        row = s.scalar(select(WaMessage).where(WaMessage.wamid == f"{sid}:W1"))
        assert row is not None and row.direction == "in" and row.status == "ignored"
        account = s.get(WaAccount, acc["id"])
        assert (account.status, account.status_reason) == ("disconnected", "plan sin WhatsApp por QR")


async def test_close_later_runs_after_response_and_dedupes_in_progress(sidecar, monkeypatch):
    calls = []

    async def slow_close(session_id):
        calls.append(session_id)
        await asyncio.sleep(0)

    monkeypatch.setattr(qr, "close_session_quiet", slow_close)
    background = BackgroundTasks()
    sid = "qr" + "c" * 30
    qr.close_later(background, sid)
    qr.close_later(background, sid)     # en la misma BackgroundTasks, no se programa dos veces
    assert calls == []                  # no se ejecuta en el handler: queda para despues de responder
    assert sid not in qr._closing       # recien se marca cuando la tarea corre
    await background()
    assert calls == [sid]
    assert sid not in qr._closing


def test_area_with_qr_and_changed_template_is_422_without_meta(api, admin, sidecar, meta, monkeypatch, caplog):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    # templates_or_none real (el fixture global lo reemplaza por None): una cuenta QR no consulta Meta.
    monkeypatch.setattr(signup, "templates_or_none", signup.templates_or_none.real)
    meta.calls.clear()
    caplog.set_level(logging.WARNING)
    r = admin.post(f"{V1}/handoff-areas", params={"client_id": c["id"]}, json={
        "name": "Area QR template", "delivery": "call",
        "whatsapp": {"account_id": acc["id"],
                     "template": {"name": "equipo", "language": "es_AR", "params": ["area"]}}})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "whatsapp.template", r.text
    assert meta.calls == []
    assert "token global" not in caplog.text.lower()
    assert "no se pudieron listar las plantillas" not in caplog.text.lower()


def test_event_failure_after_close_later_does_not_leak_closing(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False}).status_code == 200
    sidecar.calls.clear()

    class Boom:
        def handle_payload(self, payload):
            raise RuntimeError("falla despues de programar el cierre")

    api.app.dependency_overrides[get_service] = lambda: Boom()
    event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
             "name": "Juan", "timestamp": 1700000000, "text": "hola"}
    with pytest.raises(RuntimeError):
        api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
    # La request fallo: la tarea de fondo no corrio y el sid no quedo trabao en _closing.
    assert sid not in qr._closing
    assert sidecar.calls_to("DELETE", f"/sessions/{sid}") == []

    # El reintento del sidecar si cierra la sesion.
    api.app.dependency_overrides[get_service] = lambda: StubService()
    r = api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
    assert r.status_code == 204
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid}")) == 1
    assert sid not in qr._closing


async def _asgi_request(api, method: str, path: str, *, headers: dict | None = None, body: bytes = b""):
    """Corre la app por ASGI y devuelve (task, status, body) cuando se envio la respuesta, sin esperar las tareas
    de fondo: el task queda pendiente hasta que terminan."""
    response_sent = asyncio.Event()
    outcome = {}
    chunks = []
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
        "path": path, "raw_path": path.encode(), "root_path": "", "query_string": b"",
        "headers": raw_headers, "server": ("test", 80), "client": ("127.0.0.1", 12345),
        "state": {}, "app": api.app,
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            outcome["status"] = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b"") or b"")
            if not message.get("more_body"):
                response_sent.set()

    task = asyncio.create_task(api.app(scope, receive, send))
    await asyncio.wait_for(response_sent.wait(), 1)
    return task, outcome["status"], b"".join(chunks)


def _slow_delete_sidecar(monkeypatch, sidecar, *, started: asyncio.Event, release: asyncio.Event) -> None:
    async def handler(request):
        if request.method == "DELETE":
            started.set()
            await release.wait()
        return sidecar(request)

    def factory(session_id: str) -> qr.QrClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = qr.QrClient(session_id, base_url="http://wa-qr:8090", token=TOKEN, http=http)
        client._owns_http = True
        return client

    monkeypatch.setattr(qr, "make_client", factory)


async def test_duplicate_number_event_responds_without_waiting_for_sidecar(api, admin, sidecar, monkeypatch):
    c, agent = setup_client(api, admin)
    first = create_qr(admin, c, agent, name="Primera")
    sid1 = first["phone_number_id"]
    sidecar.sessions[sid1].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{first['id']}/qr").json()["status"] == "connected"
    second = create_qr(admin, c, agent, name="Segunda")
    sid2 = second["phone_number_id"]
    started, release = asyncio.Event(), asyncio.Event()
    _slow_delete_sidecar(monkeypatch, sidecar, started=started, release=release)
    sidecar.calls.clear()
    event = {"session_id": sid2, "type": "connection", "status": "connected", "phone": "5493515551234"}
    task, status, _ = await _asgi_request(api, "POST", "/internal/wa-qr/events", body=json.dumps(event).encode(),
                                          headers={"Authorization": f"Bearer {TOKEN}",
                                                   "content-type": "application/json"})
    assert status == 204
    assert not task.done()             # la respuesta ya salio; el cierre sigue en segundo plano
    await asyncio.wait_for(started.wait(), 1)
    release.set()
    await task
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid2}")) == 1
    with api.sessions() as s:
        row = s.get(WaAccount, second["id"])
        assert (row.status, row.status_reason) == ("disconnected", "numero_ya_conectado")


async def test_get_qr_duplicate_number_responds_without_waiting_for_sidecar(api, admin, sidecar, monkeypatch):
    c, agent = setup_client(api, admin)
    first = create_qr(admin, c, agent, name="Primera")
    sid1 = first["phone_number_id"]
    sidecar.sessions[sid1].update(status="connected", qr_png=None, phone="5493515551234")
    assert admin.get(f"{V1}/whatsapp/accounts/{first['id']}/qr").json()["status"] == "connected"
    second = create_qr(admin, c, agent, name="Segunda")
    sid2 = second["phone_number_id"]
    sidecar.sessions[sid2].update(status="connected", qr_png=None, phone="5493515551234")
    started, release = asyncio.Event(), asyncio.Event()
    _slow_delete_sidecar(monkeypatch, sidecar, started=started, release=release)
    sidecar.calls.clear()
    cookie = f"vaas_session={admin.cookies.get('vaas_session')}"
    task, status, body = await _asgi_request(api, "GET", f"{V1}/whatsapp/accounts/{second['id']}/qr",
                                             headers={"cookie": cookie})
    assert status == 200
    data = json.loads(body)
    assert (data["status"], data["reason"], data["qr_png"]) == ("disconnected", "numero_ya_conectado", None)
    assert not task.done()
    await asyncio.wait_for(started.wait(), 1)
    release.set()
    await task
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid2}")) == 1
    with api.sessions() as s:
        row = s.get(WaAccount, second["id"])
        assert (row.status, row.status_reason) == ("disconnected", "numero_ya_conectado")


def test_inactive_account_with_plan_zero_keeps_account_deactivated(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False}).status_code == 200
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    stub = StubService()
    api.app.dependency_overrides[get_service] = lambda: stub
    event = {"session_id": sid, "type": "message", "message_type": "text", "id": "W1", "from": WA_ID,
             "name": "Juan", "timestamp": 1700000000, "text": "hola"}
    assert api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS).status_code == 204
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert (row.status, row.status_reason) == ("disconnected", "account_deactivated")

    sidecar.sessions[sid] = {"status": "connected", "qr_png": None, "pairing_code": None, "phone": None,
                             "reason": None}
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200, r.text
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert (row.status, row.status_reason) == ("disconnected", "account_deactivated")


def test_get_qr_inactive_returns_disconnected_without_qr_or_sidecar(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False}).status_code == 200
    # El sidecar sigue mostrando la sesión en qr (o está caído): la cuenta inactiva no muestra el QR.
    sidecar.sessions[sid] = {"status": "qr", "qr_png": QR_PNG, "pairing_code": "ABCD1234", "phone": None,
                             "reason": None}
    sidecar.calls.clear()
    expected = {"status": "disconnected", "qr_png": None, "pairing_code": None, "phone": None,
                "reason": "account_deactivated"}
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200, r.text
    assert r.json() == expected
    assert sidecar.calls_to("GET", f"/sessions/{sid}") == []
    assert len(sidecar.calls_to("DELETE", f"/sessions/{sid}")) == 1
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert (row.active, row.status, row.status_reason) == (False, "disconnected", "account_deactivated")

    sidecar.down = True
    sidecar.calls.clear()
    r = admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr")
    assert r.status_code == 200, r.text
    assert r.json() == expected
    assert sidecar.calls_to("GET", f"/sessions/{sid}") == []


def test_reactivate_qr_with_inactive_client_is_409(api, admin, sidecar):
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    assert admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": False}).status_code == 200
    admin.patch(f"{V1}/clients/{c['id']}", json={"active": False}).raise_for_status()
    sidecar.calls.clear()
    r = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": True})
    assert (r.status_code, r.json()["code"]) == (409, "client_inactive"), r.text
    assert sidecar.calls_to("POST", f"/sessions/{sid}") == []
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.active is False and (row.status, row.status_reason) == ("disconnected", "account_deactivated")
