"""WhatsApp fase 1 en la API: cuentas (admin) y conversaciones de WhatsApp en el
listado, el detalle y los indicadores del dashboard."""
import pytest

from app.conversation.models import Message
from app.conversation.store import ConversationStore
from app.models import Role, User, WaAccount, WaMessage
from app.services.security import hash_password
from app.whatsapp import store

from .test_api import ADMIN, V1, client_user, make_agent, make_client

PNID = "100000000000002"
WA_ID = "5493510000000"
SECRET = "EAAG-token-secreto-del-cliente"


@pytest.fixture(autouse=True)
def token_key(monkeypatch):
    """Los tokens de las cuentas se guardan cifrados: sin clave, el alta con token da 503."""
    from cryptography.fernet import Fernet

    from app.config import settings
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())


def account_body(client, agent, **extra):
    return {"client_id": client["id"], "agent_id": agent["id"], "phone_number_id": PNID,
            "waba_id": "200000000000003", "display_phone_number": "+1 555 145 6632", "name": "Prueba", **extra}


@pytest.fixture
def admin(api):
    with api.sessions() as s:
        s.add(User(email=ADMIN[0], password_hash=hash_password(ADMIN[1]), role=Role.admin))
        s.commit()
    return api.login(*ADMIN)


@pytest.fixture
def setup(api, admin):
    c = make_client(admin)
    agent = make_agent(admin, c, template="demo_booking")
    r = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent, access_token=SECRET))
    assert r.status_code == 201, r.text
    return c, agent, r.json()


def wa_conversation(api, account_id: str, failed_error: dict | None = None) -> str:
    """Una conversacion de WhatsApp como la deja el service: sin apertura, con hilo."""
    with api.sessions() as s:
        account = s.get(WaAccount, account_id)
        state, _ = api.engine.new_conversation(account.agent_id, account.client_id, s, channel="whatsapp",
                                               opening=False)
        state.messages = [Message(role="user", text="hola"), Message(role="assistant", text="¡Hola!")]
        ConversationStore.add(s, state)
        store.add_thread(s, conversation_id=state.conversation_id, account=account, wa_id=WA_ID,
                         contact_name="Juan")
        if failed_error:
            store.record_outbound(s, wamid=None, account_id=account.id, conversation_id=state.conversation_id,
                                  wa_id=WA_ID, type="text", status="failed", error=failed_error)
        s.commit()
        return state.conversation_id


def test_account_crud_never_returns_token(api, admin, setup):
    _, agent, acc = setup
    assert acc["has_token"] is True and acc["active"] is True
    assert acc["client_name"] == "Acme" and acc["agent_name"] == "Ventas"
    assert SECRET not in str(acc) and "access_token" not in acc

    listed = admin.get(f"{V1}/whatsapp/accounts").json()
    assert [a["id"] for a in listed] == [acc["id"]] and SECRET not in str(listed)
    assert admin.get(f"{V1}/whatsapp/accounts", params={"client_id": "otro"}).json() == []

    upd = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"name": "Turnos", "access_token": ""}).json()
    assert upd["name"] == "Turnos" and upd["has_token"] is False
    with api.sessions() as s:
        assert s.get(WaAccount, acc["id"]).access_token is None

    # null en columnas NOT NULL: sin cambio.
    same = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"agent_id": None, "name": None}).json()
    assert same["agent_id"] == agent["id"] and same["name"] == "Turnos"

    off = admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/deactivate").json()
    assert off["active"] is False
    on = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"active": True}).json()
    assert on["active"] is True
    assert admin.patch(f"{V1}/whatsapp/accounts/nada", json={"name": "x"}).status_code == 404


def test_account_validation(api, admin, setup):
    c, agent, acc = setup
    # phone_number_id repetido.
    r = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent))
    assert r.status_code == 409
    # Solo digitos.
    assert admin.post(f"{V1}/whatsapp/accounts",
                      json=account_body(c, agent, phone_number_id="+5491100")).status_code == 422
    # Agente de otro cliente.
    other = make_client(admin, "otro")
    theirs = make_agent(admin, other)
    r = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, theirs, phone_number_id="999"))
    assert r.status_code in (404, 422)
    r = admin.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"agent_id": theirs["id"]})
    assert r.status_code in (404, 422)
    # Agente archivado.
    archived = make_agent(admin, c, template="sales_discovery", name="Viejo")
    admin.patch(f"{V1}/agents/{archived['id']}", json={"archived": True})
    r = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, archived, phone_number_id="998"))
    assert r.status_code == 422


def test_client_user_manages_only_own_accounts(api, admin, setup):
    """Fase 2: el usuario del cliente ve y edita sus cuentas (agente, nombre, activa); el
    token, el numero visible y el alta manual quedan para admin."""
    c, agent, acc = setup
    user = client_user(api, admin, c)
    listed = user.get(f"{V1}/whatsapp/accounts").json()
    assert [a["id"] for a in listed] == [acc["id"]] and SECRET not in str(listed)
    assert user.get(f"{V1}/whatsapp/accounts", params={"client_id": "otro"}).status_code == 403
    assert user.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"name": "x"}).json()["name"] == "x"
    assert user.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"access_token": "t"}).status_code == 403
    assert user.patch(f"{V1}/whatsapp/accounts/{acc['id']}",
                      json={"display_phone_number": "+54"}).status_code == 403
    assert user.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent, phone_number_id="9")).status_code == 403
    assert user.post(f"{V1}/whatsapp/accounts/{acc['id']}/deactivate").json()["active"] is False
    assert api.client.get(f"{V1}/whatsapp/accounts").status_code == 401
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "crm"}).json()["key"]
    assert [a["id"] for a in api.client.get(f"{V1}/whatsapp/accounts",
                                            headers={"Authorization": f"Bearer {key}"}).json()] == [acc["id"]]

    # Otro cliente no la ve ni la toca (404, no 403: no se revela que existe).
    other = client_user(api, admin, make_client(admin, slug="otro"), email="b@otro.com")
    assert other.get(f"{V1}/whatsapp/accounts").json() == []
    assert other.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"name": "y"}).status_code == 404
    assert other.post(f"{V1}/whatsapp/accounts/{acc['id']}/deactivate").status_code == 404


def test_whatsapp_conversation_in_list_detail_and_stats(api, admin, setup):
    c, agent, acc = setup
    error = {"code": 131047, "subcode": None, "message": "Re-engagement"}
    cid = wa_conversation(api, acc["id"], failed_error=error)
    test_call = admin.post(f"{V1}/calls", json={"agent_id": agent["id"]}).json()["conversation_id"]
    api_conv = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()["conversation_id"]

    page = admin.get(f"{V1}/calls", params={"mode": "whatsapp"}).json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["id"] == cid and item["mode"] == "whatsapp" and item["phone"] == WA_ID
    assert item["status"] is None and item["duration_seconds"] == 0 and item["latency_avg"] is None

    only_api = admin.get(f"{V1}/calls", params={"mode": "api"}).json()
    assert [i["id"] for i in only_api["items"]] == [api_conv]
    assert {i["id"] for i in admin.get(f"{V1}/calls").json()["items"]} == {cid, test_call, api_conv}
    # Los filtros de estado son de llamadas: WhatsApp no tiene.
    live = admin.get(f"{V1}/calls", params={"status": ["pendiente", "en_curso"]}).json()["items"]
    assert cid not in {i["id"] for i in live}

    detail = admin.get(f"{V1}/calls/{cid}").json()
    assert detail["call"] is None
    wa = detail["whatsapp"]
    assert wa["wa_id"] == WA_ID and wa["contact_name"] == "Juan"
    assert wa["business_number"] == "+1 555 145 6632" and wa["account_id"] == acc["id"]
    assert wa["failed_messages"] == 1 and wa["last_error"]["code"] == 131047
    assert detail["messages"][0]["role"] == "user"
    assert admin.get(f"{V1}/calls/{test_call}").json()["whatsapp"] is None

    # Los reportes cuentan la de WhatsApp; la de prueba y la de la API, solo con include_tests.
    kpis = admin.get(f"{V1}/reports/summary", params={"client_id": c["id"]}).json()["kpis"]
    assert kpis["conversations"] == 1 and kpis["by_channel"]["whatsapp"] == 1
    kpis = admin.get(f"{V1}/reports/summary", params={"client_id": c["id"], "include_tests": True}).json()["kpis"]
    assert kpis["conversations"] == 3 and kpis["by_channel"] == {"voice_in": 2, "voice_out": 0, "whatsapp": 1, "web": 0}


def test_client_user_sees_its_whatsapp_conversations(api, admin, setup):
    c, _, acc = setup
    cid = wa_conversation(api, acc["id"])
    user = client_user(api, admin, c)
    assert user.get(f"{V1}/calls", params={"mode": "whatsapp"}).json()["total"] == 1
    assert user.get(f"{V1}/calls/{cid}").json()["whatsapp"]["failed_messages"] == 0
    other = make_client(admin, "otro")
    outsider = client_user(api, admin, other, email="otro@otro.com")
    assert outsider.get(f"{V1}/calls/{cid}").status_code == 404
    with api.sessions() as s:
        assert s.query(WaMessage).count() == 0


def test_api_turn_on_whatsapp_conversation_is_409(api, admin, setup):
    _, _, acc = setup
    cid = wa_conversation(api, acc["id"])
    r = admin.post(f"{V1}/conversations/{cid}/turns", json={"message": "hola"})
    assert r.status_code == 409 and r.json()["code"] == "whatsapp_conversation"


def test_delete_agent_or_client_with_whatsapp_account_is_409(api, admin, setup):
    # En PostgreSQL wa_accounts tiene FK RESTRICT: sin el chequeo seria un 500.
    c, agent, acc = setup
    r = admin.delete(f"{V1}/agents/{agent['id']}")
    assert r.status_code == 409 and "atiende un número" in r.json()["detail"]
    assert admin.delete(f"{V1}/clients/{c['id']}").status_code == 409
    # Archivada (sin historial): la fila queda, y el agente y el cliente siguen sin poder borrarse.
    archive_row(api, acc["id"])
    r = admin.delete(f"{V1}/agents/{agent['id']}")
    assert r.status_code == 409 and r.json()["code"] == "agent_in_use"
    assert "archivado: archivá el agente" in r.json()["detail"]
    r = admin.delete(f"{V1}/clients/{c['id']}")
    assert r.status_code == 409 and "también los archivados" in r.json()["detail"]


def archive_row(api, account_id: str) -> None:
    """Lo que deja POST /archive en la fila."""
    from app.db import utcnow
    with api.sessions() as s:
        row = s.get(WaAccount, account_id)
        row.archived_at, row.active = utcnow(), False
        s.commit()


def test_archived_account_is_gone_for_the_api(api, admin, setup):
    """Una cuenta archivada no se lista ni se edita (404 en todo lo que pasa por store.get_account) y no figura
    en los numeros publicados del agente."""
    c, agent, acc = setup
    user = client_user(api, admin, c)
    assert user.get(f"{V1}/agents").json()[0]["published"]["whatsapp_numbers"] == ["+1 555 145 6632"]
    archive_row(api, acc["id"])
    assert admin.get(f"{V1}/whatsapp/accounts").json() == []
    assert user.get(f"{V1}/whatsapp/accounts").json() == []
    base = f"{V1}/whatsapp/accounts/{acc['id']}"
    assert admin.patch(base, json={"active": True}).status_code == 404
    assert admin.post(f"{base}/deactivate").status_code == 404
    assert admin.put(f"{base}/routes", json=[]).status_code == 404
    assert admin.post(f"{base}/register", json={}).status_code == 404
    assert admin.post(f"{base}/refresh").status_code == 404
    assert admin.get(f"{base}/templates").status_code == 404
    assert admin.post(f"{base}/messages", json={"to": "5493510000000", "template": "t"}).status_code == 404
    assert user.get(f"{V1}/agents").json()[0]["published"]["whatsapp_numbers"] == []
    with api.sessions() as s:
        assert s.get(WaAccount, acc["id"]).active is False     # la fila sigue
    # El mismo numero se vuelve a dar de alta (fila nueva).
    r = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent))
    assert r.status_code == 201 and r.json()["id"] != acc["id"]


def test_close_whatsapp_conversation(api, admin, setup):
    c, _, acc = setup
    cid = wa_conversation(api, acc["id"])
    assert admin.get(f"{V1}/calls/{cid}").json()["whatsapp"]["closed_at"] is None
    other = make_client(admin, "otro")
    outsider = client_user(api, admin, other, email="otro@otro.com")
    assert outsider.post(f"{V1}/whatsapp/threads/{cid}/close").status_code == 404
    # El usuario del cliente la puede cerrar; cerrar dos veces no cambia la fecha.
    user = client_user(api, admin, c)
    assert user.post(f"{V1}/whatsapp/threads/{cid}/close").status_code == 204
    closed = admin.get(f"{V1}/calls/{cid}").json()["whatsapp"]["closed_at"]
    assert closed is not None
    assert admin.post(f"{V1}/whatsapp/threads/{cid}/close").status_code == 204
    assert admin.get(f"{V1}/calls/{cid}").json()["whatsapp"]["closed_at"] == closed
    assert admin.post(f"{V1}/whatsapp/threads/no-existe/close").status_code == 404


def test_account_attendance_default_patch_and_config(api, admin, setup):
    """Modo de atencion por numero (coexistencia): por defecto agent, lo edita el usuario del cliente y
    /whatsapp/config dice si el alta ofrece coexistencia."""
    c, _, acc = setup
    assert acc["attendance"] == "agent" and acc["on_biz_app"] is None
    assert admin.get(f"{V1}/whatsapp/config").json()["coexistence"] is True

    user = client_user(api, admin, c)
    upd = user.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"attendance": "owner"}).json()
    assert upd["attendance"] == "owner"
    with api.sessions() as s:
        assert s.get(WaAccount, acc["id"]).attendance == "owner"

    assert user.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"attendance": "both"}).status_code == 422
    other = client_user(api, admin, make_client(admin, slug="otro"), email="b@otro.com")
    assert other.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"attendance": "owner"}).status_code == 404


def test_account_show_owner_messages_patch(api, admin, setup):
    """El Admin del cliente prende y apaga los ecos en Mensajes; otro cliente da 404; el rol Usuario, 403."""
    c, _, acc = setup
    assert acc["show_owner_messages"] is False
    user = client_user(api, admin, c)
    url = f"{V1}/whatsapp/accounts/{acc['id']}"
    assert user.patch(url, json={"show_owner_messages": True}).json()["show_owner_messages"] is True
    with api.sessions() as s:
        assert s.get(WaAccount, acc["id"]).show_owner_messages is True
    assert user.patch(url, json={"name": "z"}).json()["show_owner_messages"] is True   # no se pisa
    assert user.patch(url, json={"show_owner_messages": False}).json()["show_owner_messages"] is False
    other = client_user(api, admin, make_client(admin, slug="otro"), email="b@otro.com")
    assert other.patch(url, json={"show_owner_messages": True}).status_code == 404
    member = client_user(api, admin, c, email="m@acme.com", client_role="user")
    assert member.patch(url, json={"show_owner_messages": True}).status_code == 403


def test_manual_account_saves_attendance(api, admin, setup):
    c, agent, _ = setup
    r = admin.post(f"{V1}/whatsapp/accounts",
                   json=account_body(c, agent, phone_number_id="777", attendance="owner"))
    assert r.status_code == 201 and r.json()["attendance"] == "owner"
    assert admin.post(f"{V1}/whatsapp/accounts",
                      json=account_body(c, agent, phone_number_id="778", attendance="both")).status_code == 422


def test_whatsapp_owner_message_in_detail(api, admin, setup):
    _, _, acc = setup
    cid = wa_conversation(api, acc["id"])
    state = api.engine.store.get(cid)
    state.messages.append(Message(role="assistant", text="Te llamo en un rato", person="Dueño", owner=True))
    api.engine.store.save(state)
    messages = admin.get(f"{V1}/calls/{cid}").json()["messages"]
    assert messages[-1]["owner"] is True and messages[0]["owner"] is False


# ---------- archivar ----------

def test_archive_permissions_and_twice(api, admin, setup):
    """Admin del cliente, admin y API key archivan; un Usuario da 403; otro cliente, una ya archivada o una
    inexistente, 404; sin sesion, 401."""
    c, agent, acc = setup
    url = f"{V1}/whatsapp/accounts/{acc['id']}/archive"
    member = client_user(api, admin, c, email="m@acme.com", client_role="user")
    r = member.post(url)
    assert r.status_code == 403 and r.json()["code"] == "client_admin_required"
    other = client_user(api, admin, make_client(admin, slug="otro"), email="b@otro.com")
    assert other.post(url).status_code == 404
    assert api.client.post(url).status_code == 401
    assert admin.post(f"{V1}/whatsapp/accounts/no-existe/archive").status_code == 404
    owner = client_user(api, admin, c)
    r = owner.post(url)
    assert r.status_code == 204 and r.content == b""
    assert owner.post(url).status_code == 404
    assert admin.post(url).status_code == 404
    # API key del cliente: cuenta como Admin.
    second = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent, phone_number_id="555"))
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "crm"}).json()["key"]
    r = api.client.post(f"{V1}/whatsapp/accounts/{second.json()['id']}/archive",
                        headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 204
    assert owner.get(f"{V1}/whatsapp/accounts").json() == []


def test_archive_in_use_is_409_with_the_usages(api, admin, setup, monkeypatch):
    """Campaña viva de la cuenta, seguimiento de una campaña de voz viva, área y codigos de Primera vez: 409
    account_in_use con {kind, id, name}. Una campaña terminada no cuenta. Sin usos, se archiva."""
    from app.config import settings
    from app.models import Campaign, HandoffArea

    c, agent, acc = setup
    url = f"{V1}/whatsapp/accounts/{acc['id']}/archive"
    with api.sessions() as s:
        live = Campaign(client_id=c["id"], channel="whatsapp", account_id=acc["id"], name="Recordatorio",
                        status="scheduled", template_name="t", template_language="es_AR")
        done = Campaign(client_id=c["id"], channel="whatsapp", account_id=acc["id"], name="Vieja", status="done",
                        template_name="t", template_language="es_AR")
        voice = Campaign(client_id=c["id"], channel="voice", agent_id=agent["id"], name="Cobranza", status="draft",
                         concurrency=1, followup={"account_id": acc["id"], "template_name": "t"})
        other_voice = Campaign(client_id=c["id"], channel="voice", agent_id=agent["id"], name="Otra",
                               status="running", concurrency=1, followup={"account_id": "otra-cuenta"})
        area = HandoffArea(client_id=c["id"], name="Guardia", whatsapp={"account_id": acc["id"]})
        s.add_all([live, done, voice, other_voice, area])
        s.commit()
        ids = {"live": live.id, "voice": voice.id, "area": area.id}
    monkeypatch.setattr(settings, "phone_verify_wa_number_id", PNID)
    r = admin.post(url)
    assert r.status_code == 409 and r.json()["code"] == "account_in_use", r.text
    assert r.json()["errors"] == [
        {"kind": "campaign", "id": ids["live"], "name": "Recordatorio"},
        {"kind": "followup", "id": ids["voice"], "name": "Cobranza"},
        {"kind": "area", "id": ids["area"], "name": "Guardia"},
        {"kind": "platform", "id": acc["id"], "name": "códigos de verificación de Primera vez"}]
    assert "Recordatorio" in r.json()["detail"] and "Guardia" in r.json()["detail"]
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.archived_at is None and row.active is True     # el 409 no toca nada
    monkeypatch.setattr(settings, "phone_verify_wa_number_id", "")
    with api.sessions() as s:
        s.get(Campaign, ids["live"]).status = "cancelled"
        s.get(Campaign, ids["voice"]).status = "done"
        s.get(HandoffArea, ids["area"]).whatsapp = None
        s.commit()
    assert admin.post(url).status_code == 204


def test_archive_keeps_the_row_and_its_history(api, admin, setup):
    """Con historial: la fila queda archivada, inactiva y disconnected/account_archived, sin secretos ni reglas y con
    el PIN; la conversacion abierta y su rotacion quedan cerradas, y Mensajes y el detalle la siguen mostrando.
    Sin historial: igual, la fila no se borra."""
    import datetime

    from app.db import utcnow
    from app.models import WaAccountStatusLog, WaRoute, WaThread
    from app.whatsapp import crypto

    c, agent, acc = setup
    cid = wa_conversation(api, acc["id"])
    admin.put(f"{V1}/whatsapp/accounts/{acc['id']}/routes",
              json=[{"agent_id": agent["id"], "contacts": ["5493511111111"]}]).raise_for_status()
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        row.pin_enc = crypto.encrypt("123456")
        thread = s.get(WaThread, cid)
        thread.handoff_status, thread.handoff_deadline = "waiting", utcnow() + datetime.timedelta(minutes=5)
        s.commit()
    before = utcnow()
    assert admin.post(f"{V1}/whatsapp/accounts/{acc['id']}/archive").status_code == 204
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        assert row.archived_at is not None and row.active is False
        assert (row.status, row.status_reason) == ("disconnected", "account_archived")
        assert row.access_token is None and row.app_secret is None and row.verify_token is None
        assert row.webhook_key is None and crypto.decrypt(row.pin_enc) == "123456"
        assert s.query(WaRoute).filter_by(account_id=acc["id"]).count() == 0
        thread = s.get(WaThread, cid)
        assert thread.closed_at is not None and thread.handoff_status == "closed"
        assert thread.handoff_deadline <= utcnow() and thread.handoff_closed_at >= before
        assert [log.status for log in s.query(WaAccountStatusLog).filter_by(account_id=acc["id"])
                .order_by(WaAccountStatusLog.at)][-1] == "disconnected"
    assert admin.get(f"{V1}/calls/{cid}").json()["whatsapp"]["closed_at"] is not None
    items = admin.get(f"{V1}/messages", params={"client_id": c["id"]}).json()["items"]
    assert [(i["id"], i["business_number"]) for i in items if i["kind"] == "chat"] == [(cid, "+1 555 145 6632")]

    empty = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent, phone_number_id="555")).json()
    assert admin.post(f"{V1}/whatsapp/accounts/{empty['id']}/archive").status_code == 204
    with api.sessions() as s:
        assert s.get(WaAccount, empty["id"]).archived_at is not None
