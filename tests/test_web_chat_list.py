"""Panel del chat web (docs/features/CHAT_WEB.md, "Panel: Chat web"): lista y detalle por API y MCP, con el
alcance por cliente. Los chats se abren por la API publica (T4), con el LLM falso y sin servicios reales."""
import datetime

from sqlalchemy import update

from app.db import utcnow
from app.models import ConversationRow, WebChat
from app.services import security

from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401  (admin: fixture)
from .test_mcp import Mcp, new_key
from .test_web_chats import SITE, chat, start  # noqa: F401  (chat: fixture)

OTHER_SITE = "https://otro.example"


def _new(api, admin, slug):
    """Otro cliente con su agente y su widget, en `otro.example`."""
    client = make_client(admin, slug=slug, max_web_widgets=1)
    agent = make_agent(admin, client, name=slug.title())
    user = client_user(api, admin, client, email=f"{slug}@x.com")
    r = user.post(f"{V1}/agents/{agent['id']}/web-widget", json={"allowed_origins": ["otro.example"]})
    assert r.status_code == 201, r.text
    return client, agent, user, r.json()["token"]


def _open(api, token=None, site=SITE):
    """Abre un chat por la API publica y devuelve su conversation_id."""
    r = start(api, token=token, site=site)
    assert r.status_code == 201, r.text
    return security.decode_widget_session(r.json()["session_token"])["sub"]


def _ids(api, **params):
    r = api.user.get(f"{V1}/web-chats", params=params)
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()["items"]]


# ---------- lista y detalle ----------

def test_list_and_detail_are_scoped(chat, admin):
    api = chat
    acme_id = _open(api)
    other, other_agent, other_user, token = _new(api, admin, "otro")
    other_id = _open(api, token=token, site=OTHER_SITE)

    body = api.user.get(f"{V1}/web-chats").json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item == {
        "id": acme_id, "client_id": api.acme["id"], "client_name": "Acme",
        "agent_id": api.agent["id"], "agent_name": "Ventas", "site_host": "shop.example",
        "started_at": item["started_at"], "last_message_at": item["last_message_at"],
        "turns": 0, "duration_seconds": item["duration_seconds"], "status": "active",
        "conversion": "empty", "has_analysis": True, "analysis_status": None,
    }
    # Otro cliente ve solo lo suyo, ni el detalle ajeno; el admin ve todos o el que pida.
    assert [i["id"] for i in other_user.get(f"{V1}/web-chats").json()["items"]] == [other_id]
    assert other_user.get(f"{V1}/web-chats/{acme_id}").status_code == 404
    assert api.user.get(f"{V1}/web-chats/{other_id}").status_code == 404
    assert api.user.get(f"{V1}/web-chats/{acme_id}").status_code == 200
    assert admin.get(f"{V1}/web-chats").json()["total"] == 2
    assert _ids(api, client_id=api.acme["id"]) == [acme_id]
    assert admin.get(f"{V1}/web-chats", params={"client_id": other["id"]}).json()["items"][0]["id"] == other_id


def test_detail_has_messages_with_traces_fields_and_post_call(chat):
    api = chat
    conversation_id = _open(api)
    with api.sessions() as s:
        conv = s.get(ConversationRow, conversation_id)
        conv.fields = {"contact_name": "Ana"}
        conv.messages = [
            {"role": "user", "text": "Quiero un turno", "at": "2026-12-10T10:00:00Z"},
            {"role": "assistant", "text": "¡Hola!", "at": "2026-12-10T10:00:01Z",
             "llm": [{"kind": "converse", "input": "p", "output": "¡Hola!"}]},
        ]
        conv.post_call_status = "done"
        conv.post_call_note = "Registrado"
        s.commit()

    body = api.user.get(f"{V1}/web-chats/{conversation_id}").json()
    assert body["agent_version"] == api.agent["version"]
    assert body["site_host"] == "shop.example" and body["page_url"] == ""
    assert body["close_reason"] is None
    assert [(m["role"], m["text"]) for m in body["messages"]] == [
        ("user", "Quiero un turno"), ("assistant", "¡Hola!")]
    # La vista privada sí trae las trazas del LLM y los datos con su etiqueta.
    assert body["messages"][1]["llm"][0]["output"] == "¡Hola!"
    field = next(f for f in body["fields"] if f["name"] == "contact_name")
    assert field["value"] == "Ana" and field["label"]
    assert body["post_call_status"] == "done" and body["post_call_note"] == "Registrado"
    # No aparece por Conversaciones (T2): su detalle es solo la pestaña Chat web.
    assert api.user.get(f"{V1}/calls/{conversation_id}").status_code == 404


def test_list_has_analysis_and_status_from_the_conversation(chat):
    api = chat
    conversation_id = _open(api)
    with api.sessions() as s:
        s.get(ConversationRow, conversation_id).analysis_status = "running"
        s.commit()
    item = api.user.get(f"{V1}/web-chats").json()["items"][0]
    assert item["has_analysis"] is True and item["analysis_status"] == "running"


def test_bulk_delete_web_chat_rejects_active_and_removes_the_row(chat, admin):
    api = chat
    conversation_id = _open(api)
    # En curso: el visitante sigue la conversación.
    r = admin.post(f"{V1}/calls/bulk-delete", json={"ids": [conversation_id]})
    assert r.status_code == 409 and r.json()["code"] == "chat_in_progress"

    with api.sessions() as s:
        s.execute(update(WebChat).where(WebChat.conversation_id == conversation_id)
                  .values(closed_at=utcnow(), close_reason="idle"))
        s.commit()
    r = admin.post(f"{V1}/calls/bulk-delete", json={"ids": [conversation_id]})
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    with api.sessions() as s:
        assert s.get(WebChat, conversation_id) is None
        assert s.get(ConversationRow, conversation_id) is None
    assert admin.get(f"{V1}/web-chats").json()["total"] == 0


# ---------- filtros ----------

def test_filters_status_agent_dates_and_paging(chat, admin):
    api = chat
    active = _open(api)
    idle = _open(api)
    closed = _open(api)
    with api.sessions() as s:
        old = utcnow() - datetime.timedelta(minutes=10)
        s.execute(update(WebChat).where(WebChat.conversation_id == idle).values(last_user_at=old))
        s.execute(update(WebChat).where(WebChat.conversation_id == closed)
                  .values(closed_at=utcnow(), close_reason="idle"))
        s.commit()

    assert _ids(api, status="active") == [active]
    assert _ids(api, status="idle") == [idle]
    assert _ids(api, status="closed") == [closed]
    assert _ids(api, agent_id=api.agent["id"]) == [closed, idle, active]
    assert _ids(api, agent_id="otro") == []

    today = utcnow().date().isoformat()
    tomorrow = (utcnow().date() + datetime.timedelta(days=1)).isoformat()
    assert _ids(api, date_from=today, date_to=today, tz="UTC") == [closed, idle, active]
    assert _ids(api, date_from=tomorrow, tz="UTC") == []

    r = api.user.get(f"{V1}/web-chats", params={"limit": 1})
    assert r.json()["total"] == 3 and len(r.json()["items"]) == 1
    r = api.user.get(f"{V1}/web-chats", params={"limit": 1, "offset": 1})
    assert r.json()["items"][0]["id"] == idle
    assert api.user.get(f"{V1}/web-chats", params={"tz": "Nope/Zone"}).status_code == 422


# ---------- MCP ----------

def test_mcp_list_and_detail_respect_the_client(chat, admin):
    api = chat
    acme_id = _open(api)
    _, _, _, token = _new(api, admin, "otro")
    other_id = _open(api, token=token, site=OTHER_SITE)

    mcp = Mcp(api, new_key(admin, api.acme), "web_chat")
    tools = mcp.tools()
    assert "list_web_chats" in tools and "get_web_chat" in tools
    out = mcp.call("list_web_chats")
    assert not out.get("isError")
    assert [i["id"] for i in out["structuredContent"]["items"]] == [acme_id]
    out = mcp.call("get_web_chat", conversation_id=acme_id)
    assert not out.get("isError") and out["structuredContent"]["id"] == acme_id
    # El chat de otro cliente no es alcanzable.
    out = mcp.call("get_web_chat", conversation_id=other_id)
    assert out.get("isError") and out["structuredContent"]["http_status"] in (403, 404)


def test_filtra_por_los_datos_del_analisis(chat, admin):
    api = chat
    ana, beto = _open(api), _open(api)
    with api.sessions() as s:
        s.get(ConversationRow, ana).fields = {"contact_name": "Ana"}
        s.get(ConversationRow, beto).fields = {"contact_name": None}
        s.commit()
    agent = api.agent["id"]
    assert _ids(api, agent_id=agent, field="contact_name:contains:an") == [ana]
    assert _ids(api, agent_id=agent, field="contact_name:empty") == [beto]
    assert sorted(_ids(api, agent_id=agent, field="contact_name:present")) == [ana]
    assert api.user.get(f"{V1}/web-chats", params={"field": "contact_name:present"}).status_code == 422
    other, other_agent, other_user, _ = _new(api, admin, "otro")
    assert other_user.get(f"{V1}/web-chats", params={"agent_id": agent, "field": "contact_name:present"}
                          ).status_code == 404
