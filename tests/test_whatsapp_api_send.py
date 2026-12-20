"""Envío transaccional de WhatsApp por API (app/whatsapp/api_send.py): POST /whatsapp/accounts/{id}/messages.
Meta simulado (sin red): reemplaza signup.graph_for, que usan el listado de plantillas y el envío."""
import asyncio

import httpx
import pytest
from cryptography.fernet import Fernet

from app.api import deps
from app.config import settings
from app.models import Client, Tier, WaAccount, WaMessage
from app.services import phones
from app.whatsapp import api_send, campaigns, channel, qr, signup, store
from app.whatsapp.graph import GraphClient, GraphError

from .test_api import V1, client_user, make_agent, make_client
from .test_whatsapp_api import admin  # noqa: F401  (fixture)
from .test_whatsapp_qr import TOKEN as QR_TOKEN
from .test_whatsapp_qr import Sidecar, create_qr, setup_client

TOKEN = "EAAG-token-del-hotel"
PNID = "700000000000001"
WABA = "700000000000002"
TO = "+54 9 11 3671-6644"
WA_ID = "5491136716644"
TPL = "confirmacion_reserva"


class Meta:
    """Graph simulada: plantillas de la WABA y envío. fail: {metodo: GraphError}. on_send: corre antes de
    responder el envío (para simular un status que llega antes, o esperar)."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.fail: dict[str, GraphError] = {}
        self.on_send = None
        self.sent = 0
        self.templates = [
            {"name": TPL, "language": "es_AR", "category": "UTILITY", "status": "APPROVED",
             "components": [{"type": "BODY", "text": "Hola {{1}}, tu reserva del {{2}} está confirmada."}]},
            {"name": "promo", "language": "es_AR", "category": "MARKETING", "status": "APPROVED",
             "components": [{"type": "BODY", "text": "Oferta"}]},
            {"name": "pendiente", "language": "es_AR", "category": "UTILITY", "status": "PENDING",
             "components": [{"type": "BODY", "text": "Hola"}]},
        ]

    def client(self, token: str):
        meta = self

        class Client:
            async def list_templates(self, waba_id, limit=100):
                meta.calls.append(("list_templates", token, waba_id))
                if "list_templates" in meta.fail:
                    raise meta.fail["list_templates"]
                return meta.templates

            async def send_template(self, pnid, to, name, language, params=None):
                meta.calls.append(("send_template", token, pnid, to, name, language, list(params or [])))
                if meta.on_send is not None:
                    await meta.on_send()
                if "send_template" in meta.fail:
                    raise meta.fail["send_template"]
                meta.sent += 1
                return {"messages": [{"id": f"wamid.api{meta.sent}"}]}

            async def aclose(self):
                pass

        return Client()

    def sends(self) -> list[tuple]:
        return [c for c in self.calls if c[0] == "send_template"]


@pytest.fixture
def meta(monkeypatch):
    m = Meta()
    monkeypatch.setattr(signup, "graph_for", m.client)
    monkeypatch.setattr(channel, "_default_graph", m.client)
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    deps.api_limiter.reset()
    yield m
    deps.api_limiter.reset()


def new_account(api, admin, c, *, source="coexistence", token=TOKEN, pnid=PNID) -> str:  # noqa: F811
    """Una cuenta como la deja la coexistencia (el alta manual por API siempre es source=manual)."""
    agent = make_agent(admin, c, template="demo_booking", name=f"Agente {pnid}")
    body = {"client_id": c["id"], "agent_id": agent["id"], "phone_number_id": pnid, "waba_id": WABA,
            "display_phone_number": "+54 9 11 5555-0000", "name": "Hotel"}
    if token:
        body["access_token"] = token
    r = admin.post(f"{V1}/whatsapp/accounts", json=body)
    assert r.status_code == 201, r.text
    with api.sessions() as s:
        s.get(WaAccount, r.json()["id"]).source = source
        s.commit()
    return r.json()["id"]


def key_for(admin, c) -> dict:  # noqa: F811
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "pms"}).json()["key"]
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def hotel(api, admin, meta):  # noqa: F811
    c = make_client(admin, "hotel")
    return c, new_account(api, admin, c), key_for(admin, c)


def send(api, account_id, headers, **body):
    body = {"to": TO, "template": TPL, "params": ["Ana", "12/1"], **body}
    return api.client.post(f"{V1}/whatsapp/accounts/{account_id}/messages", json=body, headers=headers)


def rows(api, **where) -> list[WaMessage]:
    with api.sessions() as s:
        return list(s.query(WaMessage).filter_by(**where).order_by(WaMessage.created_at))


# ---------- número ----------

@pytest.mark.parametrize("raw,expected", [
    ("+54 9 11 3671-6644", "+5491136716644"), ("+54 11 3671-6644", "+5491136716644"),
    ("011 3671-6644", "+5491136716644"), ("11 3671 6644", "+5491136716644"), ("351 555-1234", "+5493515551234"),
    ("+34 600 123 456", "+34600123456"), ("0034600123456", "+34600123456"),
])
def test_normalize_strict_accepts(raw, expected):
    assert phones.normalize_strict(raw) == expected


@pytest.mark.parametrize("raw", ["61735741", "11 15 3671 6644", "1536716644", "15 3671 6644", "+54 15 3671 6644",
                                 "+54 9 0123456789", "+54 9 1236716644", "", "hola"])
def test_normalize_strict_rejects(raw):
    with pytest.raises(ValueError):
        phones.normalize_strict(raw)


# ---------- envío ----------

def test_send_ok_is_a_message_of_the_client(api, admin, meta, hotel):  # noqa: F811
    c, account_id, headers = hotel
    r = send(api, account_id, headers)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out == {"id": out["id"], "wamid": "wamid.api1", "status": "sent", "to": "+5491136716644",
                   "replayed": False}
    # El token es el de la cuenta; el 549 de Argentina sale sin el 9 (service.recipient).
    assert meta.sends() == [("send_template", TOKEN, PNID, "541136716644", TPL, "es_AR", ["Ana", "12/1"])]
    [msg] = rows(api)
    assert (msg.id, msg.client_id, msg.account_id, msg.type, msg.direction, msg.conversation_id, msg.wa_id) == (
        out["id"], c["id"], account_id, "template", "out", None, WA_ID)
    assert msg.detail == {"purpose": "api", "template": {"name": TPL, "language": "es_AR", "params": [
        {"name": None, "value": "Ana"}, {"name": None, "value": "12/1"}]}}
    detail = api.client.get(f"{V1}/messages/{out['id']}", headers=headers).json()
    assert (detail["purpose"], detail["template_name"], detail["status"]) == ("api", TPL, "sent")
    listed = api.client.get(f"{V1}/messages", params={"type": "template"}, headers=headers).json()
    assert [i["id"] for i in listed["items"]] == [out["id"]]


def test_params_are_cleaned_and_validated(api, meta, hotel):
    _, account_id, headers = hotel
    r = send(api, account_id, headers, params=["Ana\n  María", "12/1"])
    assert r.status_code == 201, r.text
    assert meta.sends()[-1][-1] == ["Ana María", "12/1"]
    # Un parámetro que queda vacío al limpiarlo, o de más / de menos: 422 sin enviar.
    for params in (["  ", "12/1"], ["Ana"], ["Ana", "12/1", "x"]):
        r = send(api, account_id, headers, params=params)
        assert (r.status_code, r.json().get("code")) == (422, "template_params"), r.text
    assert len(meta.sends()) == 1 and len(rows(api)) == 1


def test_platform_accounts_are_refused(api, admin, meta):  # noqa: F811
    """Sin token propio la cuenta usaría el de Atentina (WA_ACCESS_TOKEN) y sus plantillas."""
    c = make_client(admin, "hotel")
    headers = key_for(admin, c)
    manual = new_account(api, admin, c, source="manual")
    no_token = new_account(api, admin, c, token=None, pnid="700000000000009")
    for account_id in (manual, no_token):
        r = send(api, account_id, headers)
        assert (r.status_code, r.json()["code"]) == (403, "account_not_own"), r.text
    assert meta.calls == [] and rows(api) == []


def test_other_client_gets_404(api, admin, meta, hotel):  # noqa: F811
    _, account_id, _ = hotel
    other = make_client(admin, "otro")
    r = send(api, account_id, key_for(admin, other))
    assert r.status_code == 404
    assert meta.calls == [] and rows(api) == []


def test_roles(api, admin, meta, hotel):  # noqa: F811
    c, account_id, _ = hotel
    user = client_user(api, admin, c, email="operador@hotel.com", client_role="user")
    r = user.post(f"{V1}/whatsapp/accounts/{account_id}/messages", json={"to": TO, "template": TPL,
                                                                         "params": ["Ana", "1"]})
    assert (r.status_code, r.json()["code"]) == (403, "client_admin_required")
    assert api.client.post(f"{V1}/whatsapp/accounts/{account_id}/messages",
                           json={"to": TO, "template": TPL}).status_code == 401
    # El admin que entró como el cliente puede (no es cuenta, plan ni cobros).
    r = admin.post(f"{V1}/whatsapp/accounts/{account_id}/messages", json={"to": TO, "template": TPL,
                                                                          "params": ["Ana", "1"]},
                   headers={"X-Atentina-Client": c["id"]})
    assert r.status_code == 201, r.text
    assert rows(api)[0].client_id == c["id"]


def test_plan_client_and_account_state(api, meta, hotel):
    c, account_id, headers = hotel
    with api.sessions() as s:
        s.get(WaAccount, account_id).status = "disconnected"
        s.commit()
    r = send(api, account_id, headers)
    assert (r.status_code, r.json()["code"]) == (409, "account_unavailable")
    with api.sessions() as s:
        a = s.get(WaAccount, account_id)
        a.status, a.active = "connected", False
        s.commit()
    assert send(api, account_id, headers).json()["code"] == "account_unavailable"
    with api.sessions() as s:
        s.get(WaAccount, account_id).active = True
        s.get(Tier, s.get(Client, c["id"]).tier_id).whatsapp = False
        s.commit()
    r = send(api, account_id, headers)
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_not_in_plan")
    assert meta.calls == [] and rows(api) == []


@pytest.mark.parametrize("to", ["61735741", "11 15 3671 6644", "1536716644"])
def test_invalid_phone_leaves_no_row(api, meta, hotel, to):
    _, account_id, headers = hotel
    r = send(api, account_id, headers, to=to)
    assert (r.status_code, r.json()["code"]) == (422, "invalid_phone"), r.text
    assert meta.calls == [] and rows(api) == []


def test_cloud_with_text_is_rejected(api, meta, hotel):
    _, account_id, headers = hotel
    r = api.client.post(f"{V1}/whatsapp/accounts/{account_id}/messages",
                        json={"to": TO, "text": "Hola Ana"}, headers=headers)
    assert (r.status_code, r.json()["code"]) == (422, "text_not_supported"), r.text
    assert meta.calls == [] and rows(api) == []


@pytest.mark.parametrize("body", [
    {"template": TPL, "text": "Hola Ana"}, {"to": TO, "text": "Hola Ana", "template": TPL},
    {"to": TO}, {"to": TO, "params": ["Ana"]},
])
def test_send_requires_one_form(api, meta, hotel, body):
    _, account_id, headers = hotel
    body = {"to": TO, **body}
    r = api.client.post(f"{V1}/whatsapp/accounts/{account_id}/messages", json=body, headers=headers)
    assert r.status_code == 422, r.text
    assert meta.calls == [] and rows(api) == []


def test_opted_out_recipient(api, meta, hotel):
    c, account_id, headers = hotel
    with api.sessions() as s:
        campaigns.add_optout(s, c["id"], WA_ID, "manual")
        s.commit()
    r = send(api, account_id, headers)
    assert (r.status_code, r.json()["code"]) == (409, "recipient_opted_out")
    [msg] = rows(api)
    assert r.json()["errors"] == [{"message_id": msg.id}]
    assert (msg.status, msg.error, msg.detail["purpose"], msg.client_id) == (
        "not_sent", {"reason": "optout"}, "api", c["id"])
    assert meta.calls == []


@pytest.mark.parametrize("template,params,fragment", [
    ("no_existe", [], "No existe"), ("pendiente", [], "no está aprobada"), ("promo", [], "UTILITY"),
])
def test_template_checks(api, meta, hotel, template, params, fragment):
    _, account_id, headers = hotel
    r = send(api, account_id, headers, template=template, params=params)
    assert r.status_code == 422 and fragment in r.json()["detail"], r.text
    assert meta.sends() == [] and rows(api) == []


def test_meta_down_while_listing_leaves_no_row(api, meta, hotel):
    _, account_id, headers = hotel
    meta.fail["list_templates"] = GraphError("Service unavailable", code=2, status=503)
    r = send(api, account_id, headers)
    assert r.status_code == 502 and r.json()["code"] == "meta_error"
    assert meta.sends() == [] and rows(api) == []


def test_meta_rejects_send(api, meta, hotel):
    _, account_id, headers = hotel
    meta.fail["send_template"] = GraphError("Message undeliverable", code=131026, status=400)
    r = send(api, account_id, headers)
    assert (r.status_code, r.json()["code"]) == (502, "meta_rejected")
    [msg] = rows(api)
    assert r.json()["errors"] == [{"message_id": msg.id, "meta_code": 131026, "meta_subcode": None}]
    assert (msg.status, msg.wamid, msg.error["code"], msg.detail["purpose"]) == ("failed", None, 131026, "api")
    with api.sessions() as s:
        assert s.get(WaAccount, account_id).status == "connected"


def real_graph(monkeypatch, send):
    """GraphClient real con un transporte simulado: el listado responde y el POST de envío lo resuelve `send`."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/message_templates"):
            return httpx.Response(200, json={"data": Meta().templates})
        return send(request)
    factory = lambda token: GraphClient(
        token, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(signup, "graph_for", factory)
    monkeypatch.setattr(channel, "_default_graph", factory)


def test_meta_without_response_is_ambiguous(api, meta, hotel, monkeypatch):
    """El POST de envío no responde (vence el timeout de httpx, antes que SEND_DEADLINE): el mensaje pudo haber
    salido. 502 meta_timeout, sin fila failed, y un reintento con la misma clave vuelve a enviar."""
    _, account_id, headers = hotel
    posts = []

    def no_answer(request):
        posts.append(request)
        raise httpx.ReadTimeout("sin respuesta", request=request)
    real_graph(monkeypatch, no_answer)
    h = {**headers, "Idempotency-Key": "reserva-red"}
    r = send(api, account_id, h)
    assert (r.status_code, r.json()["code"]) == (502, "meta_timeout"), r.text
    assert rows(api) == []
    with api.sessions() as s:
        assert s.get(WaAccount, account_id).status == "connected"
    real_graph(monkeypatch, lambda request: posts.append(request) or httpx.Response(
        200, json={"messages": [{"id": "wamid.reintento"}]}))
    r = send(api, account_id, h)
    assert (r.status_code, r.json()["wamid"], r.json()["replayed"]) == (201, "wamid.reintento", False)
    assert len(posts) == 2 and [m.status for m in rows(api)] == ["sent"]


def test_meta_error_response_is_a_rejection(api, meta, hotel, monkeypatch):
    """Meta respondió con un error: no salió. Fila failed y 502 meta_rejected."""
    _, account_id, headers = hotel
    real_graph(monkeypatch, lambda request: httpx.Response(400, json={"error": {
        "message": "Message undeliverable", "code": 131026}}))
    r = send(api, account_id, headers)
    assert (r.status_code, r.json()["code"]) == (502, "meta_rejected"), r.text
    [msg] = rows(api)
    assert (msg.status, msg.error["code"]) == ("failed", 131026)


def test_token_rejected_disconnects_the_account(api, meta, hotel):
    _, account_id, headers = hotel
    meta.fail["send_template"] = GraphError("Error validating access token", code=190, status=401)
    r = send(api, account_id, headers)
    assert r.status_code == 502
    with api.sessions() as s:
        a = s.get(WaAccount, account_id)
        assert (a.status, a.status_reason) == ("disconnected", "token_invalid code=190")
    assert rows(api)[0].status == "failed"


def test_token_key_missing(api, meta, hotel, monkeypatch):
    _, account_id, headers = hotel
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())   # no descifra lo guardado
    r = send(api, account_id, headers)
    assert (r.status_code, r.json()["code"]) == (503, "wa_token_key_missing")
    [msg] = rows(api)
    assert (msg.status, msg.error) == ("not_sent", {"reason": "token_key_missing"})
    assert meta.calls == []


def test_status_before_response_completes_the_row(api, meta, hotel):
    """El webhook de Meta puede traer `delivered` antes que la respuesta del envío: una sola fila, con el detalle."""
    c, account_id, headers = hotel

    async def webhook_first():
        with api.sessions() as s:
            store.apply_status(s, wamid=f"wamid.api{meta.sent + 1}", status="delivered", error=None, meta_ts=None,
                               account_id=account_id, wa_id=WA_ID)
            s.commit()
    meta.on_send = webhook_first
    r = send(api, account_id, headers)
    assert r.status_code == 201 and r.json()["status"] == "delivered"
    [msg] = rows(api)
    assert (msg.type, msg.status, msg.client_id, msg.detail["purpose"]) == ("template", "delivered", c["id"], "api")


# ---------- idempotencia ----------

def test_idempotency_replay_and_conflict(api, meta, hotel):
    _, account_id, headers = hotel
    h = {**headers, "Idempotency-Key": "reserva-123"}
    first = send(api, account_id, h)
    assert first.status_code == 201
    again = send(api, account_id, h, to="+54 11 3671-6644")     # el mismo número, escrito distinto
    assert again.status_code == 200
    assert again.json() == {**first.json(), "replayed": True}
    assert len(meta.sends()) == 1 and len(rows(api)) == 1
    r = send(api, account_id, h, params=["Juan", "12/1"])
    assert (r.status_code, r.json()["code"]) == (409, "idempotency_conflict")
    assert r.json()["errors"] == [{"message_id": first.json()["id"]}]
    # Otra clave, u otra sin clave: se envía.
    assert send(api, account_id, {**headers, "Idempotency-Key": "reserva-124"}).status_code == 201
    assert send(api, account_id, headers).status_code == 201
    assert len(meta.sends()) == 3
    # Header fuera de formato: 422 de validación.
    assert send(api, account_id, {**headers, "Idempotency-Key": "x" * 256}).status_code == 422


def test_idempotency_is_per_client(api, admin, meta, hotel):  # noqa: F811
    _, account_id, headers = hotel
    other = make_client(admin, "otro")
    other_account = new_account(api, admin, other, pnid="700000000000005")
    assert send(api, account_id, {**headers, "Idempotency-Key": "k1"}).status_code == 201
    assert send(api, other_account, {**key_for(admin, other), "Idempotency-Key": "k1"}).status_code == 201
    assert len(meta.sends()) == 2


def test_idempotency_retries_after_a_failure(api, meta, hotel):
    _, account_id, headers = hotel
    h = {**headers, "Idempotency-Key": "reserva-9"}
    meta.fail["send_template"] = GraphError("Rate limit", code=130429, status=400)
    assert send(api, account_id, h).status_code == 502
    del meta.fail["send_template"]
    r = send(api, account_id, h)
    assert r.status_code == 201 and r.json()["replayed"] is False
    assert [m.status for m in rows(api)] == ["failed", "sent"]
    # Ya salió: ahora sí es repetición.
    assert send(api, account_id, h).status_code == 200
    assert len(meta.sends()) == 2


async def test_concurrent_requests_with_the_same_key_send_once(api, meta, hotel):
    _, account_id, headers = hotel
    h = {**headers, "Idempotency-Key": "doble"}
    gate = asyncio.Event()
    lock_key = (hotel[0]["id"], "doble")

    async def wait_gate():
        await asyncio.wait_for(gate.wait(), 5)
    meta.on_send = wait_gate

    async def both_waiting():
        # El primero está en Meta y el segundo, esperando el lock.
        while api_send._locks.get(lock_key, (None, 0))[1] < 2:
            await asyncio.sleep(0.001)
        gate.set()

    body = {"to": TO, "template": TPL, "params": ["Ana", "12/1"]}
    url = f"{V1}/whatsapp/accounts/{account_id}/messages"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test") as c:
        r1, r2, _ = await asyncio.wait_for(asyncio.gather(
            c.post(url, json=body, headers=h), c.post(url, json=body, headers=h), both_waiting()), 10)
    assert sorted([r1.status_code, r2.status_code]) == [200, 201], (r1.text, r2.text)
    assert len(meta.sends()) == 1 and len(rows(api)) == 1
    assert api_send._locks == {}


# ---------- tope ----------

def test_hourly_limit_counts_rejections(api, meta, hotel, monkeypatch):
    _, account_id, headers = hotel
    monkeypatch.setattr(settings, "wa_api_sends_per_hour", 3)
    assert send(api, account_id, headers).status_code == 201
    assert send(api, account_id, headers, to="61735741").status_code == 422
    assert send(api, account_id, headers).status_code == 201
    r = send(api, account_id, headers)
    assert r.status_code == 429 and r.headers.get("Retry-After")
    assert len(meta.sends()) == 2


# ---------- QR ----------

TEXT = "Hola Ana, confirmamos tu reserva para el 12 de enero a las 14:00."


@pytest.fixture
def qr_sidecar(monkeypatch):
    """Sidecar wa-qr falso (httpx.MockTransport) y settings de QR como en desarrollo."""
    s = Sidecar()
    monkeypatch.setattr(settings, "wa_qr_enabled", True)
    monkeypatch.setattr(settings, "wa_qr_token", QR_TOKEN)
    monkeypatch.setattr(settings, "wa_qr_url", "http://wa-qr:8090")

    def factory(session_id: str) -> qr.QrClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(s))
        client = qr.QrClient(session_id, base_url=settings.wa_qr_url, token=settings.wa_qr_token, http=http)
        client._owns_http = True
        return client

    monkeypatch.setattr(qr, "make_client", factory)
    deps.api_limiter.reset()
    yield s
    deps.api_limiter.reset()


@pytest.fixture
def qr_hotel(api, admin, qr_sidecar):  # noqa: F811
    c, agent = setup_client(api, admin)
    acc = create_qr(admin, c, agent)
    sid = acc["phone_number_id"]
    qr_sidecar.sessions[sid].update(status="connected", qr_png=None, phone="+54 9 351 555 1234")
    assert admin.get(f"{V1}/whatsapp/accounts/{acc['id']}/qr").status_code == 200
    return c, acc["id"], sid, key_for(admin, c)


def qr_sends(sidecar: Sidecar, sid: str) -> list[tuple]:
    return [c for c in sidecar.calls_to("POST", f"/sessions/{sid}/messages")]


def post_msg(api, account_id: str, headers, **body):
    return api.client.post(f"{V1}/whatsapp/accounts/{account_id}/messages", json=body, headers=headers)


def test_qr_text_send_ok(api, admin, qr_sidecar, qr_hotel, monkeypatch):  # noqa: F811
    c, account_id, sid, headers = qr_hotel
    monkeypatch.setattr(settings, "wa_token_key", "")   # una cuenta QR no necesita WA_TOKEN_KEY
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out == {"id": out["id"], "wamid": f"{sid}:MSG1", "status": "sent", "to": "+5491136716644",
                   "replayed": False}
    # QrChannel manda el wa_id tal cual (con el 9): WhatsApp Web usa el jid original.
    assert qr_sends(qr_sidecar, sid) == [
        ("POST", f"/sessions/{sid}/messages", {"to": WA_ID, "text": TEXT})]
    [msg] = rows(api)
    assert (msg.id, msg.client_id, msg.account_id, msg.type, msg.direction, msg.conversation_id, msg.wa_id) == (
        out["id"], c["id"], account_id, "template", "out", None, WA_ID)
    assert msg.detail == {"purpose": "api", "body": TEXT}
    detail = api.client.get(f"{V1}/messages/{out['id']}", headers=headers).json()
    assert (detail["purpose"], detail["template_name"], detail["status"]) == ("api", None, "sent")
    assert detail["detail"] == {"purpose": "api", "body": TEXT}
    listed = api.client.get(f"{V1}/messages", params={"type": "template"}, headers=headers).json()
    assert [i["id"] for i in listed["items"]] == [out["id"]]


def test_qr_with_template_is_rejected(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    _, account_id, sid, headers = qr_hotel
    r = post_msg(api, account_id, headers, to=TO, template=TPL, params=["Ana", "12/1"])
    assert (r.status_code, r.json()["code"]) == (422, "template_not_supported"), r.text
    assert qr_sends(qr_sidecar, sid) == [] and rows(api) == []


def test_qr_other_client_gets_404(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    _, account_id, sid, _ = qr_hotel
    other = make_client(admin, "otro")
    r = post_msg(api, account_id, key_for(admin, other), to=TO, text=TEXT)
    assert r.status_code == 404
    assert qr_sends(qr_sidecar, sid) == [] and rows(api) == []


def test_qr_plan_without_qr_is_403_without_row(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    c, account_id, sid, headers = qr_hotel
    admin.patch(f"{V1}/tiers/{c['tier']['id']}", json={"max_wa_qr_accounts": 0}).raise_for_status()
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert (r.status_code, r.json()["code"]) == (403, "whatsapp_qr_not_in_plan"), r.text
    assert qr_sends(qr_sidecar, sid) == [] and rows(api) == []


def test_qr_user_role_is_403(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    c, account_id, sid, _ = qr_hotel
    user = client_user(api, admin, c, email="operador-qr@hotel.com", client_role="user")
    r = user.post(f"{V1}/whatsapp/accounts/{account_id}/messages", json={"to": TO, "text": TEXT})
    assert (r.status_code, r.json()["code"]) == (403, "client_admin_required"), r.text
    assert qr_sends(qr_sidecar, sid) == [] and rows(api) == []


def test_qr_idempotency_replay_and_conflict(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    _, account_id, sid, headers = qr_hotel
    h = {**headers, "Idempotency-Key": "qr-123"}
    first = post_msg(api, account_id, h, to=TO, text=TEXT)
    assert first.status_code == 201, first.text
    again = post_msg(api, account_id, h, to="+54 11 3671-6644", text=TEXT)
    assert again.status_code == 200 and again.json() == {**first.json(), "replayed": True}
    changed = post_msg(api, account_id, h, to=TO, text="Otro texto")
    assert (changed.status_code, changed.json()["code"]) == (409, "idempotency_conflict")
    assert changed.json()["errors"] == [{"message_id": first.json()["id"]}]
    assert len(qr_sends(qr_sidecar, sid)) == 1 and len(rows(api)) == 1


def test_qr_opted_out_recipient(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    c, account_id, sid, headers = qr_hotel
    with api.sessions() as s:
        campaigns.add_optout(s, c["id"], WA_ID, "manual")
        s.commit()
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert (r.status_code, r.json()["code"]) == (409, "recipient_opted_out")
    [msg] = rows(api)
    assert r.json()["errors"] == [{"message_id": msg.id}]
    assert (msg.status, msg.error, msg.detail) == (
        "not_sent", {"reason": "optout"}, {"purpose": "api", "body": TEXT})
    assert qr_sends(qr_sidecar, sid) == []


def test_qr_send_limit_is_429_without_row(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    _, account_id, sid, headers = qr_hotel
    qr_sidecar.send_limit_sessions.add(sid)
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert (r.status_code, r.json()["code"]) == (429, "send_limit"), r.text
    assert len(qr_sends(qr_sidecar, sid)) == 1 and rows(api) == []
    with api.sessions() as s:
        assert s.get(WaAccount, account_id).status == "connected"


def test_qr_not_connected_is_503_without_row(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    _, account_id, sid, headers = qr_hotel
    qr_sidecar.sessions.pop(sid)        # el sidecar ya no tiene la sesión
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert (r.status_code, r.json()["code"]) == (503, "channel_unavailable"), r.text
    assert len(qr_sends(qr_sidecar, sid)) == 1 and rows(api) == []
    with api.sessions() as s:
        assert s.get(WaAccount, account_id).status == "connected"


def test_qr_sidecar_unauthorized_is_503_without_row(api, admin, qr_sidecar, qr_hotel, monkeypatch):  # noqa: F811
    _, account_id, _, headers = qr_hotel
    monkeypatch.setattr(settings, "wa_qr_token", "otro-token")   # el sidecar responde 401
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert (r.status_code, r.json()["code"]) == (503, "channel_unavailable"), r.text
    assert rows(api) == []
    with api.sessions() as s:
        assert s.get(WaAccount, account_id).status == "connected"


def test_qr_sidecar_no_response_is_ambiguous(api, admin, qr_sidecar, qr_hotel):  # noqa: F811
    _, account_id, sid, headers = qr_hotel
    qr_sidecar.down = True
    r = post_msg(api, account_id, headers, to=TO, text=TEXT)
    assert (r.status_code, r.json()["code"]) == (502, "meta_timeout"), r.text
    assert rows(api) == []
    with api.sessions() as s:
        assert s.get(WaAccount, account_id).status == "connected"
    # Reintento con la misma clave: vuelve a mandar (al menos una vez).
    qr_sidecar.down = False
    r = post_msg(api, account_id, {**headers, "Idempotency-Key": "qr-retry"}, to=TO, text=TEXT)
    assert r.status_code == 201 and len(qr_sends(qr_sidecar, sid)) == 1
