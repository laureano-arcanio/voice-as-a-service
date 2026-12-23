"""Chat web publico (docs/features/CHAT_WEB.md): sesiones y mensajes del visitante, admision con los topes del
tier y el global, SSE con un worker, cierre y transcripcion. LLM falso; sin Turnstile ni base reales."""
import asyncio
import datetime
import hashlib
import json
import re
import uuid

import pytest
from sqlalchemy import update

from app.conversation.models import AgentTurn
from app.db import utcnow
from app.models import Client, ConversationMedia, ConversationRow, WebChat, WebWidget
from app.services import demo as demo_service
from app.services import media_store, security, web_chats
from app.services import web_chats as service
from app.config import settings

from .test_api import V1, client_user, make_agent, make_client
from .test_mcp import Mcp, new_key, ok
from .test_web_widgets import _image
from .test_whatsapp_api import admin  # noqa: F401  (fixture)

# La request de TestClient: el origen propio es http://testserver (el Host); el sitio, el del cliente.
ORIGIN = {"Origin": "http://testserver"}
SITE = "https://shop.example"
# El first_message de la plantilla demo_booking (la del fixture), sin variables.
OPENING = ("Hola, te habla Sofía de Browix. ¿Tenés unos minutos para que te cuente nuestra propuesta "
           "para tu empresa?")


@pytest.fixture
def chat(api, admin, monkeypatch, tmp_path):  # noqa: F811  (fixture)
    monkeypatch.setattr(settings, "turnstile_secret_key", "secret")
    monkeypatch.setattr(settings, "turnstile_site_key", "site-key")
    monkeypatch.setattr(settings, "web_chat_base_url", "https://chat.example.com")
    monkeypatch.setattr(settings, "app_origins", "https://panel.example.com")
    monkeypatch.setattr(settings, "call_link_images_dir", tmp_path / "images")
    # Las consultas del servicio van por el mismo SQLite del test (el worker real usa get_sessionmaker()).
    monkeypatch.setattr(service, "get_sessionmaker", lambda: api.sessions)
    web_chats.limiter.reset()
    web_chats._locks.clear()
    web_chats._tasks.clear()

    async def verified(token, ip):
        return True

    monkeypatch.setattr(demo_service, "verify_turnstile", verified)
    api.acme = make_client(admin, slug="acme", max_web_widgets=1)
    api.agent = make_agent(admin, api.acme, template="demo_booking")
    api.user = client_user(api, admin, api.acme)
    r = api.user.post(f"{V1}/agents/{api.agent['id']}/web-widget", json={"allowed_origins": ["shop.example"]})
    assert r.status_code == 201, r.text
    api.widget = r.json()
    api.token = api.widget["token"]
    return api


def sessions_url(chat, token=None):
    return f"{V1}/public/web-widgets/{token or chat.token}/sessions"


def messages_url(chat, token=None):
    return f"{V1}/public/web-widgets/{token or chat.token}/messages"


def start(chat, token=None, site=SITE, page_url="", **body):
    return chat.client.post(sessions_url(chat, token),
                            json={"turnstile_token": "t", "site": site, "page_url": page_url, **body},
                            headers=ORIGIN)


def send(chat, jwt, text, token=None, headers=None):
    return chat.client.post(messages_url(chat, token), json={"text": text},
                            headers={**ORIGIN, "Authorization": f"Bearer {jwt}", **(headers or {})})


def parse_sse(text: str) -> list[tuple[str, dict | None]]:
    events, name = [], None
    for line in text.splitlines():
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            events.append((name, json.loads(line[6:])))
        elif line == ": ping":
            events.append(("ping", None))
    return events


def stream_llm(chat, monkeypatch, *turns, parts=("Hola", " mundo")):
    """FakeLLM que empuja deltas antes de devolver el turno final."""
    chat.llm.turns.extend(turns)
    original = chat.llm.converse

    async def converse(workflow, state, user_message, on_message=None, tools=None):
        for part in parts:
            if on_message is not None:
                on_message(part)
        return await original(workflow, state, user_message, on_message=None, tools=tools)

    monkeypatch.setattr(chat.llm, "converse", converse)


def _chat_row(chat, conversation_id):
    with chat.sessions() as s:
        return s.get(WebChat, conversation_id)


@pytest.fixture
def spies(chat, monkeypatch):
    """Espia el fin (agendado por el router) y el armado del post-call del cierre."""
    ended, armed = [], []

    async def end_chats(engine, ids):
        ended.append(list(ids))

    def arm_text_end(s, conversation_id, definitions):
        armed.append(conversation_id)

    monkeypatch.setattr(service, "end_chats", end_chats)
    monkeypatch.setattr(service, "_arm_text_end", arm_text_end)
    return ended, armed


def _open_chat(chat):
    jwt = start(chat).json()["session_token"]
    return jwt, security.decode_widget_session(jwt)["sub"]


# ---------- sesion y turno ----------

def test_session_and_turn_end_to_end(chat, monkeypatch):
    r = start(chat, page_url="https://shop.example/productos?x=1#top")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["expires_in"] > 7000 and body["opening"] == OPENING
    jwt = body["session_token"]
    claims = security.decode_widget_session(jwt)
    assert claims["wid"] == chat.widget["id"]
    with chat.sessions() as s:
        row = s.get(WebChat, claims["sub"])
        assert (row.site_host, row.page_url, row.turns) == ("shop.example", "https://shop.example/productos", 0)
        widget = s.get(WebWidget, chat.widget["id"])
        assert widget.last_seen_host == "shop.example" and widget.last_seen_at is not None

    stream_llm(chat, monkeypatch, AgentTurn(assistant_message="Hola, ¿en qué te ayudo?"))
    r = send(chat, jwt, "  Quiero turnos  ")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    assert events == [("delta", {"text": "Hola"}), ("delta", {"text": " mundo"}),
                      ("done", {"message": "Hola, ¿en qué te ayudo?", "ended": False, "media": []})]

    r = chat.client.get(messages_url(chat), headers={"Authorization": f"Bearer {jwt}"})
    assert r.status_code == 200
    body = r.json()
    assert [(m["role"], m["text"]) for m in body["messages"]] == [
        ("assistant", OPENING), ("user", "Quiero turnos"), ("assistant", "Hola, ¿en qué te ayudo?")]
    # Solo role, text, at y media: sin llm, tools ni fields.
    assert all(set(m) == {"role", "text", "at", "media"} and m["media"] == [] for m in body["messages"])
    assert body["closed"] is False and body["busy"] is False
    assert _chat_row(chat, claims["sub"]).turns == 1


def _media(chat, conversation_id, data=b"\xff\xd8\xff\xe0foto", *, caption="La fachada",
           mime="image/jpeg", expires_at=None, status="ok"):
    sha = hashlib.sha256(data).hexdigest()
    now = utcnow()
    row = ConversationMedia(
        id=str(uuid.uuid4()), client_id=chat.acme["id"], conversation_id=conversation_id, turn=1,
        tool_slug="fotos", tool_revision=1, sha256=sha, mime=mime, bytes=len(data), width=10, height=20,
        duration_ms=None, caption=caption, status=status, reason=None, source_host="cdn.example.com",
        created_at=now, expires_at=expires_at or now + datetime.timedelta(days=1))
    if status != "rechazado":
        media_store._write_file(media_store.media_root(), chat.acme["id"], sha, media_store.EXT_BY_MIME[mime], data)
    with chat.sessions() as s:
        s.add(row)
        s.commit()
    return row.id


def test_turn_media_in_done_and_transcript(chat, monkeypatch):
    """El turno con medios suma `media` firmado al `done` y a la transcripcion; vencido queda no disponible."""
    jwt, conversation_id = _open_chat(chat)
    media_id = _media(chat, conversation_id, caption="La fachada")
    with chat.sessions() as s:
        conv = s.get(ConversationRow, conversation_id)
        conv.progress = {**(conv.progress or {}), "carry_media": [media_id]}
        s.commit()
    stream_llm(chat, monkeypatch, AgentTurn(assistant_message="Te paso la foto."))
    r = send(chat, jwt, "foto")
    assert r.status_code == 200, r.text
    done = next(data for name, data in parse_sse(r.text) if name == "done")
    assert done["message"] == "Te paso la foto."
    entry = done["media"][0]
    claims = security.decode_widget_session(jwt)
    prefix = f"/api/v1/public/web-widgets/{chat.token}/media/{media_id}?e={claims['exp']}&s="
    assert entry["type"] == "image" and entry["caption"] == "La fachada"
    assert entry["url"].startswith(prefix)
    image = chat.client.get(entry["url"])
    assert image.status_code == 200 and image.content.startswith(b"\xff\xd8\xff")

    r = chat.client.get(messages_url(chat), headers={"Authorization": f"Bearer {jwt}"})
    assert r.status_code == 200
    assistant = r.json()["messages"][-1]
    assert assistant["media"] == [
        {"type": "image", "url": entry["url"], "caption": "La fachada", "available": True}]
    assert r.json()["messages"][0]["media"] == []

    with chat.sessions() as s:
        s.get(ConversationMedia, media_id).expires_at = utcnow() - datetime.timedelta(seconds=1)
        s.commit()
    r = chat.client.get(messages_url(chat), headers={"Authorization": f"Bearer {jwt}"})
    assert r.json()["messages"][-1]["media"] == [
        {"type": "image", "url": None, "caption": "La fachada", "available": False}]


def test_turn_succeeds_without_media_if_building_media_fails(chat, monkeypatch):
    jwt, conversation_id = _open_chat(chat)
    stream_llm(chat, monkeypatch, AgentTurn(assistant_message="Te paso la foto."))

    def boom(*args, **kwargs):
        raise RuntimeError("error de base al armar los medios")

    monkeypatch.setattr(service.media_serve, "done_media", boom)

    r = send(chat, jwt, "foto")
    assert r.status_code == 200, r.text
    events = parse_sse(r.text)
    assert not any(name == "error" for name, _ in events)
    assert [data for name, data in events if name == "done"] == [
        {"message": "Te paso la foto.", "ended": False, "media": []}]
    assert _chat_row(chat, conversation_id).turns == 1
    with chat.sessions() as s:
        messages = s.get(ConversationRow, conversation_id).messages
    assert [(m["role"], m["text"]) for m in messages] == [
        ("assistant", OPENING), ("user", "foto"), ("assistant", "Te paso la foto.")]


def test_first_message_is_the_opening(chat, admin):  # noqa: F811  (fixture)
    """La pagina, la vista publica y la sesion traen el first_message renderizado, y es lo que se guarda."""
    definition = admin.get(f"{V1}/agents/{chat.agent['id']}").json()["definition"]
    definition["first_message"] = "Hola {{channel}} {{agent.slug}}: {{motivo}}."
    definition["variables"] = [*definition["variables"],
                               {"name": "interno", "default": "no mostrar", "description": "Solo para el LLM"}]
    for variable in definition["variables"]:
        if variable["name"] == "motivo":
            variable["default"] = "turnos"
    r = admin.put(f"{V1}/agents/{chat.agent['id']}/definition", json={"definition": definition})
    assert r.status_code == 200, r.text
    expected = f"Hola webchat {chat.agent['slug']}: turnos."

    r = chat.client.get(f"/chat/w/{chat.token}")
    assert r.status_code == 200
    data = json.loads(re.search(r'<script type="application/json" id="chat-data">(.*?)</script>',
                                r.text).group(1))
    assert data["opening"] == expected and "no mostrar" not in r.text
    public = chat.client.get(f"{V1}/public/web-widgets/{chat.token}").json()
    assert public["opening"] == expected and "no mostrar" not in str(public)

    r = start(chat)
    assert r.status_code == 201, r.text
    assert r.json()["opening"] == expected
    claims = security.decode_widget_session(r.json()["session_token"])
    with chat.sessions() as s:
        row = s.get(ConversationRow, claims["sub"])
        assert [(m["role"], m["text"]) for m in row.messages] == [("assistant", expected)]


def test_first_message_empty_or_without_value_means_no_opening(chat, admin):  # noqa: F811
    for text in ("", "{{desconocida}}"):
        definition = admin.get(f"{V1}/agents/{chat.agent['id']}").json()["definition"]
        definition["first_message"] = text
        assert admin.put(f"{V1}/agents/{chat.agent['id']}/definition",
                         json={"definition": definition}).status_code == 200
        r = start(chat)
        assert r.status_code == 201 and r.json()["opening"] == ""
        claims = security.decode_widget_session(r.json()["session_token"])
        with chat.sessions() as s:
            assert s.get(ConversationRow, claims["sub"]).messages == []


def test_pre_call_opening_is_the_session_opening(chat, monkeypatch):
    async def pre_call(conversation_id, actor=None):
        return "Hola, te llamo por el pre-call."

    monkeypatch.setattr(chat.engine, "run_pre_call", pre_call)
    r = start(chat)
    assert r.status_code == 201 and r.json()["opening"] == "Hola, te llamo por el pre-call."


def test_first_message_is_escaped_in_the_page(chat, admin):  # noqa: F811
    definition = admin.get(f"{V1}/agents/{chat.agent['id']}").json()["definition"]
    definition["first_message"] = "</script><b>Hola</b>"
    assert admin.put(f"{V1}/agents/{chat.agent['id']}/definition",
                     json={"definition": definition}).status_code == 200
    r = chat.client.get(f"/chat/w/{chat.token}")
    assert "</script><b>Hola</b>" not in r.text
    assert "\\u003c/script\\u003e\\u003cb\\u003eHola\\u003c/b\\u003e" in r.text


# ---------- sesion: origin, sitio y JWT ----------

def test_null_and_foreign_origin_are_rejected(chat):
    r = chat.client.post(sessions_url(chat), json={"turnstile_token": "t", "site": SITE},
                         headers={"Origin": "null"})
    assert r.status_code == 403 and r.json()["code"] == "origin_not_allowed"
    r = chat.client.post(sessions_url(chat), json={"turnstile_token": "t", "site": SITE},
                         headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "origin_not_allowed"


def test_foreign_site_is_rejected(chat):
    r = start(chat, site="https://evil.example")
    assert r.status_code == 403 and r.json()["code"] == "origin_not_allowed"


def test_old_public_suffix_in_the_widget_is_ignored(chat):
    """Un widget guardado con `*.com.ar` (API vieja) no deja entrar a x.com.ar: se ignora al leer."""
    with chat.sessions() as s:
        widget = s.get(WebWidget, chat.widget["id"])
        widget.allowed_origins = ["*.com.ar", "shop.example"]
        s.commit()
    assert start(chat).status_code == 201
    r = start(chat, site="https://x.com.ar")
    assert r.status_code == 403 and r.json()["code"] == "origin_not_allowed"


def test_localhost_site_keeps_the_port(chat):
    chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget",
                    json={"allowed_origins": ["http://localhost:8299"]}).raise_for_status()
    r = start(chat, site="http://localhost:8299", page_url="http://localhost:8299/chat.html")
    assert r.status_code == 201, r.text
    claims = security.decode_widget_session(r.json()["session_token"])
    row = _chat_row(chat, claims["sub"])
    assert (row.site_host, row.page_url) == ("localhost:8299", "http://localhost:8299/chat.html")


def test_captcha_failure(chat, monkeypatch):
    async def rejected(token, ip):
        return False

    monkeypatch.setattr(demo_service, "verify_turnstile", rejected)
    r = start(chat)
    assert r.status_code == 403 and r.json()["code"] == "captcha_failed"


def test_paused_widget_is_unavailable(chat):
    chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget", json={"paused": True}).raise_for_status()
    r = start(chat)
    assert r.status_code == 503 and r.json()["code"] == "unavailable"


def test_jwt_of_another_widget_is_rejected(chat, admin):
    other = make_client(admin, slug="otro", max_web_widgets=1)
    agent = make_agent(admin, other, name="Otro")
    user = client_user(chat, admin, other, email="otro@otro.com")
    widget = user.post(f"{V1}/agents/{agent['id']}/web-widget", json={}).json()
    jwt = start(chat).json()["session_token"]
    r = send(chat, jwt, "hola", token=widget["token"])
    assert r.status_code == 401 and r.json()["code"] == "session_invalid"
    r = chat.client.get(messages_url(chat, widget["token"]), headers={"Authorization": f"Bearer {jwt}"})
    assert r.status_code == 401 and r.json()["code"] == "session_invalid"


def test_revoked_token_is_not_found(chat):
    jwt = start(chat).json()["session_token"]
    chat.user.post(f"{V1}/agents/{chat.agent['id']}/web-widget/rotate").raise_for_status()
    r = send(chat, jwt, "hola")
    assert r.status_code == 404 and r.json()["code"] == "widget_not_found"


# ---------- mensajes: validacion ----------

def test_message_validation(chat):
    jwt = start(chat).json()["session_token"]
    r = send(chat, jwt, "x" * 1001)
    assert r.status_code == 422 and r.json()["code"] == "message_too_long"
    r = send(chat, jwt, "   ")
    assert r.status_code == 422 and r.json()["code"] == "message_empty"


def test_message_in_flight_is_409(chat):
    async def run():
        jwt, _, _ = await service.start_session(chat.engine, chat.token, "t", SITE, "", "1.2.3.4")
        conversation_id = security.decode_widget_session(jwt)["sub"]
        lock = service._lock_for(conversation_id)
        await lock.acquire()
        try:
            with pytest.raises(service.TurnInProgress):
                await service.send_message(chat.engine, chat.token, jwt, "hola", "1.2.3.4")
        finally:
            lock.release()

    asyncio.run(run())


# ---------- topes ----------

def _limited(chat, admin, **limits):
    client = make_client(admin, slug=f"c{abs(hash(tuple(sorted(limits.items())))) % 100000}",
                         max_web_widgets=1, **limits)
    agent = make_agent(admin, client, name="Limitado")
    user = client_user(chat, admin, client, email=f"{client['slug']}@x.com")
    widget = user.post(f"{V1}/agents/{agent['id']}/web-widget", json={"allowed_origins": ["shop.example"]})
    assert widget.status_code == 201, widget.text
    return widget.json()["token"]


def test_month_conversations_limit(chat, admin):
    token = _limited(chat, admin, web_chat_conversations_month=1)
    assert start(chat, token=token).status_code == 201
    r = start(chat, token=token)
    assert r.status_code == 503 and r.json()["code"] == "unavailable"


def test_client_concurrency_limit(chat, admin):
    token = _limited(chat, admin, web_chat_max_concurrent=1)
    assert start(chat, token=token).status_code == 201
    r = start(chat, token=token)
    assert r.status_code == 429 and r.json()["code"] == "busy"


def test_global_concurrency_limit(chat, admin, monkeypatch):
    monkeypatch.setattr(settings, "web_chat_max_concurrent", 1)
    assert start(chat).status_code == 201
    token = _limited(chat, admin)
    r = start(chat, token=token)
    assert r.status_code == 429 and r.json()["code"] == "busy"


def test_month_turns_limit_closes_the_chat(chat, admin):
    token = _limited(chat, admin, web_chat_turns_month=0)
    jwt = start(chat, token=token).json()["session_token"]
    conversation_id = security.decode_widget_session(jwt)["sub"]
    r = send(chat, jwt, "hola", token=token)
    assert r.status_code == 503 and r.json()["code"] == "unavailable"
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "limit" and row.turns == 0


def test_closed_chat_returns_410(chat):
    jwt = start(chat).json()["session_token"]
    conversation_id = security.decode_widget_session(jwt)["sub"]
    with chat.sessions() as s:
        s.execute(update(WebChat).where(WebChat.conversation_id == conversation_id)
                  .values(last_user_at=utcnow() - service.IDLE - datetime.timedelta(seconds=1)))
        s.commit()
    assert asyncio.run(service.sweep(chat.engine, chat.sessions)) == 1
    r = send(chat, jwt, "hola")
    assert r.status_code == 410 and r.json()["code"] == "chat_closed"
    assert _chat_row(chat, conversation_id).close_reason == "idle"


def test_failed_turn_is_not_counted(chat, monkeypatch):
    jwt = start(chat).json()["session_token"]
    conversation_id = security.decode_widget_session(jwt)["sub"]

    async def boom(*args, **kwargs):
        raise RuntimeError("el LLM fallo")

    monkeypatch.setattr(chat.llm, "converse", boom)
    r = send(chat, jwt, "hola")
    assert r.status_code == 200
    events = parse_sse(r.text)
    assert events[-1][0] == "error" and events[-1][1]["code"] == "unavailable"
    row = _chat_row(chat, conversation_id)
    assert row.turns == 0
    with chat.sessions() as s:
        assert [(m["role"], m["text"]) for m in s.get(ConversationRow, conversation_id).messages] == [
            ("assistant", OPENING)]


# ---------- cierre, finish y stream cortado ----------

def test_close_runs_finish_and_mark_ended(chat, monkeypatch):
    finished, marked = [], []
    monkeypatch.setattr(chat.engine, "finish", lambda cid, timeout=10: _record(finished, cid))
    monkeypatch.setattr(service.workflows, "mark_ended", lambda sessions, cid: marked.append(cid))

    async def run():
        jwt, _, _ = await service.start_session(chat.engine, chat.token, "t", SITE, "", "1.2.3.4")
        conversation_id = security.decode_widget_session(jwt)["sub"]
        with chat.sessions() as s:
            s.execute(update(WebChat).where(WebChat.conversation_id == conversation_id)
                      .values(last_user_at=utcnow() - service.IDLE - datetime.timedelta(seconds=1)))
            s.commit()
        assert await service.sweep(chat.engine, chat.sessions) == 1
        await service.drain()
        return conversation_id

    conversation_id = asyncio.run(run())
    assert finished == [conversation_id] and marked == [conversation_id]
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "idle"


async def _record(bucket, value):
    bucket.append(value)


def test_closing_the_stream_keeps_the_turn(chat, monkeypatch):
    gate = asyncio.Event()

    async def run():
        jwt, _, _ = await service.start_session(chat.engine, chat.token, "t", SITE, "", "1.2.3.4")
        conversation_id = security.decode_widget_session(jwt)["sub"]
        original = chat.llm.converse

        async def slow(workflow, state, user_message, on_message=None, tools=None):
            if on_message is not None:
                on_message("Hola")
            await gate.wait()
            return await original(workflow, state, user_message, on_message=None, tools=tools)

        chat.llm.turns.append(AgentTurn(assistant_message="Respuesta completa"))
        monkeypatch.setattr(chat.llm, "converse", slow)

        stream = await service.send_message(chat.engine, chat.token, jwt, "hola", "1.2.3.4")
        first = await stream.__anext__()
        assert first.startswith("event: delta")
        await stream.aclose()                    # el visitante cierra la pestana
        assert service._lock_for(conversation_id).locked()     # el turno sigue
        gate.set()
        await service.drain()
        return conversation_id

    conversation_id = asyncio.run(run())
    with chat.sessions() as s:
        messages = [m["text"] for m in s.get(ConversationRow, conversation_id).messages]
        assert messages == [OPENING, "hola", "Respuesta completa"]
        assert s.get(WebChat, conversation_id).turns == 1


# ---------- widget_off: pausar, regenerar y borrar ----------

def test_pause_closes_open_chats(chat, spies):
    ended, armed = spies
    jwt, conversation_id = _open_chat(chat)
    r = chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget", json={"paused": True})
    assert r.status_code == 200, r.text
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "widget_off"
    assert ended == [[conversation_id]] and armed == [conversation_id]

    r = send(chat, jwt, "hola")
    assert r.status_code == 503 and r.json()["code"] == "unavailable"

    assert chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget",
                           json={"paused": False}).status_code == 200
    r = send(chat, jwt, "hola")
    assert r.status_code == 410 and r.json()["code"] == "chat_closed"
    assert start(chat).status_code == 201          # una sesión nueva anda


def test_rotate_closes_open_chats(chat, spies):
    ended, _ = spies
    jwt, conversation_id = _open_chat(chat)
    old_token = chat.token
    assert chat.user.post(f"{V1}/agents/{chat.agent['id']}/web-widget/rotate").status_code == 200
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "widget_off"
    assert ended == [[conversation_id]]
    r = send(chat, jwt, "hola", token=old_token)
    assert r.status_code == 404 and r.json()["code"] == "widget_not_found"


def test_delete_closes_open_chats(chat, spies):
    ended, _ = spies
    jwt, conversation_id = _open_chat(chat)
    assert chat.user.delete(f"{V1}/agents/{chat.agent['id']}/web-widget").status_code == 204
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "widget_off"
    assert ended == [[conversation_id]]
    r = send(chat, jwt, "hola")
    assert r.status_code == 404 and r.json()["code"] == "widget_not_found"


def test_patch_only_closes_when_paused(chat, spies):
    ended, _ = spies
    jwt, conversation_id = _open_chat(chat)
    r = chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget", json={"title": "Nuevo"})
    assert r.status_code == 200
    assert _chat_row(chat, conversation_id).closed_at is None and ended == []

    r = chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget",
                        json={"paused": True, "allowed_origins": ["a.com; x"]})
    assert r.status_code == 422 and r.json()["code"] == "invalid_origin"
    assert _chat_row(chat, conversation_id).closed_at is None and ended == []


def test_mcp_pause_closes_open_chats(chat, admin, spies):  # noqa: F811  (fixture)
    _, conversation_id = _open_chat(chat)
    mcp = Mcp(chat, new_key(admin, chat.acme), "web_chat")
    ok(mcp.call("update_web_widget", agent_id=chat.agent["id"], paused=True))
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "widget_off"


def test_close_widget_chats_works_with_an_inactive_client(chat):
    _, conversation_id = _open_chat(chat)
    with chat.sessions() as s:
        s.get(Client, chat.acme["id"]).active = False
        s.commit()
    with chat.sessions() as s:
        widget = s.get(WebWidget, chat.widget["id"])
        assert service.close_widget_chats(s, widget, chat.engine.definitions) == [conversation_id]
        s.commit()
    row = _chat_row(chat, conversation_id)
    assert row.closed_at is not None and row.close_reason == "widget_off"


def test_end_chats_waits_for_the_running_turn(chat, monkeypatch):
    finished, marked = [], []
    monkeypatch.setattr(chat.engine, "finish", lambda cid, timeout=10: _record(finished, cid))
    monkeypatch.setattr(service.workflows, "mark_ended", lambda sessions, cid: marked.append(cid))

    async def run():
        jwt, _, _ = await service.start_session(chat.engine, chat.token, "t", SITE, "", "1.2.3.4")
        conversation_id = security.decode_widget_session(jwt)["sub"]
        lock = service._lock_for(conversation_id)
        await lock.acquire()
        try:
            await service.end_chats(chat.engine, [conversation_id])
            for _ in range(3):
                await asyncio.sleep(0)
            assert finished == [] and marked == []      # el turno en curso todavia tiene el lock
        finally:
            lock.release()
        await service.drain()
        return conversation_id

    conversation_id = asyncio.run(run())
    assert finished == [conversation_id] and marked == [conversation_id]


# ---------- publico: ficha e imagen ----------

def test_public_widget_view_and_image(chat):
    r = chat.client.get(f"{V1}/public/web-widgets/{chat.token}")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True and body["allowed_origins"] == ["shop.example"]
    assert body["title"] == "Sofía" and body["image_url"] is None
    assert chat.client.get(f"{V1}/public/web-widgets/{chat.token}/image").status_code == 404

    chat.user.put(f"{V1}/agents/{chat.agent['id']}/web-widget/image",
                  files={"file": ("logo.png", _image(), "image/png")}).raise_for_status()
    r = chat.client.get(f"{V1}/public/web-widgets/{chat.token}/image")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
