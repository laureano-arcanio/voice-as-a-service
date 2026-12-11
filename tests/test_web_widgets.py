"""Chat web embebible (docs/features/CHAT_WEB.md): el widget del agente, sus dominios permitidos, la
imagen, el tope del plan, la columna Publicado en de la lista de agentes y las herramientas del MCP."""
import io

import pytest
from PIL import Image
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.config import settings
from app.models import WaAccount
from app.services import web_widgets
from app.services.errors import Invalid, NotFound

from .test_api import V1, client_user, make_agent, make_client
from .test_mcp import Mcp, new_key, ok
from .test_whatsapp_api import admin  # noqa: F401  (fixture)


@pytest.fixture
def chat(api, admin, monkeypatch, tmp_path):  # noqa: F811  (fixture)
    monkeypatch.setattr(settings, "turnstile_secret_key", "secret")
    monkeypatch.setattr(settings, "turnstile_site_key", "site-key")
    monkeypatch.setattr(settings, "web_chat_base_url", "https://chat.example.com")
    monkeypatch.setattr(settings, "call_link_images_dir", tmp_path / "images")
    api.acme = make_client(admin, slug="acme", max_web_widgets=1)
    api.agent = make_agent(admin, api.acme, template="demo_booking")
    api.user = client_user(api, admin, api.acme)
    return api


def url(api, agent=None):
    return f"{V1}/agents/{(agent or api.agent)['id']}/web-widget"


def create(api, agent=None, **body):
    return api.user.post(url(api, agent), json=body)


def state(api, agent=None):
    return api.user.get(url(api, agent)).json()


def _image(fmt="PNG", size=(900, 600)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(out, fmt)
    return out.getvalue()


# ---------- del cliente ----------

def test_create_read_update_rotate_delete(chat):
    current = state(chat)
    assert current["widget"] is None
    assert (current["plan_max"], current["plan_used"], current["enabled"]) == (1, 0, True)
    assert current["default_title"] == "Sofía"
    assert current["usage"]["widgets"] == {"used": 0, "limit": 1}

    r = create(chat, subtitle="Turnos y consultas", allowed_origins=["https://Shop.com.ar/x"])
    assert r.status_code == 201, r.text
    widget = r.json()
    assert len(widget["token"]) == 12
    assert widget["page_url"] == f"https://chat.example.com/w/{widget['token']}"
    assert widget["test_url"] == f"https://chat.example.com/prueba/{widget['token']}"
    assert widget["script_url"] == "https://chat.example.com/widget.js"
    assert widget["snippet"] == (f'<script src="https://chat.example.com/widget.js" '
                                 f'data-widget="{widget["token"]}" async></script>')
    assert widget["allowed_origins"] == ["shop.com.ar"] and widget["image_url"] is None
    assert widget["position"] == "right" and not widget["paused"]
    duplicate = create(chat)
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "web_widget_exists"

    r = chat.user.patch(url(chat), json={"title": " Hola ", "position": "left", "paused": True,
                                         "allowed_origins": ["*.shop.com.ar", "ñandú.com", "SHOP.com.ar"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["title"], body["position"], body["paused"]) == ("Hola", "left", True)
    assert body["allowed_origins"] == ["*.shop.com.ar", "xn--and-6ma2c.com", "shop.com.ar"]
    assert state(chat)["widget"]["title"] == "Hola"

    rotated = chat.user.post(f"{url(chat)}/rotate").json()
    assert rotated["token"] != widget["token"] and rotated["title"] == "Hola" and rotated["paused"]
    with chat.sessions() as s:
        with pytest.raises(NotFound):
            web_widgets.public_view(s, widget["token"], chat.engine.definitions)
    with chat.sessions() as s:
        assert web_widgets.public_view(s, rotated["token"], chat.engine.definitions).title == "Hola"

    assert chat.user.delete(url(chat)).status_code == 204
    assert state(chat)["widget"] is None
    assert create(chat).status_code == 201      # revocado: no cuenta para el tope


def test_invalid_values_are_rejected(chat):
    create(chat)
    payload = chat.user.patch(url(chat), json={"allowed_origins": ["a.com; script-src *"]})
    assert payload.status_code == 422
    body = payload.json()
    assert body["code"] == "invalid_origin" and body["errors"][0]["path"] == "allowed_origins.0"
    for value, code in (({"color": "rojo"}, "invalid_color"),
                        ({"privacy_url": "javascript:alert(1)"}, "invalid_privacy_url")):
        r = chat.user.patch(url(chat), json=value)
        assert r.status_code == 422 and r.json()["code"] == code


def test_plan_limit_and_other_client(chat, admin):
    free = make_client(admin, slug="free", max_web_widgets=0)
    agent = make_agent(admin, free)
    r = admin.post(f"{V1}/agents/{agent['id']}/web-widget", json={})
    assert r.status_code == 429 and r.json()["code"] == "web_chat_not_in_plan"
    assert "no incluye" in r.json()["detail"]

    assert create(chat).status_code == 201
    other_agent = make_agent(admin, chat.acme, name="Otro")
    r = chat.user.post(f"{V1}/agents/{other_agent['id']}/web-widget", json={})
    assert r.status_code == 429 and r.json()["code"] == "web_widgets_limit"

    other = make_client(admin, slug="otro", max_web_widgets=1)
    user = client_user(chat, admin, other, email="otro@otro.com")
    assert user.get(url(chat)).status_code == 404
    assert user.patch(url(chat), json={"paused": True}).status_code == 404


def test_image_upload_share_on_rotate_and_remove(chat):
    assert chat.user.put(f"{url(chat)}/image",
                         files={"file": ("logo.png", _image(), "image/png")}).status_code == 404
    widget = create(chat).json()
    images = settings.call_link_images_dir

    r = chat.user.put(f"{url(chat)}/image", files={"file": ("logo.png", _image(), "image/png")})
    assert r.status_code == 200, r.text
    uploaded = r.json()
    assert uploaded["image_url"].startswith(f"{V1}/public/web-widgets/{widget['token']}/image?v=")
    names = list(images.iterdir())
    assert len(names) == 1 and names[0].name.startswith("w-")

    rotated = chat.user.post(f"{url(chat)}/rotate").json()
    assert rotated["image_url"] is not None and len(list(images.iterdir())) == 1

    assert chat.user.delete(f"{url(chat)}/image").json()["image_url"] is None
    assert list(images.iterdir()) == []


def test_base_url_without_web_chat_base_url(chat, monkeypatch):
    monkeypatch.setattr(settings, "web_chat_base_url", "")
    monkeypatch.setattr(settings, "app_origins", "https://panel.example.com,https://otro.example.com")
    assert web_widgets.base_url() == "https://panel.example.com/chat"
    widget = create(chat).json()
    assert widget["page_url"].startswith("https://panel.example.com/chat/w/")
    assert widget["script_url"] == "https://panel.example.com/chat/widget.js"


# ---------- dominios ----------

def test_normalize_origins():
    assert web_widgets.normalize_origins(
        ["https://Shop.com.ar/x", "ñandú.com", "SHOP.com.ar", "http://localhost:3000/x", "*.ñandú.com",
         "misitio.com.ar", "*.misitio.com.ar", "tienda.misitio.com.ar", "usuario.github.io", "shop.example"]
    ) == ["shop.com.ar", "xn--and-6ma2c.com", "localhost:3000", "*.xn--and-6ma2c.com", "misitio.com.ar",
          "*.misitio.com.ar", "tienda.misitio.com.ar", "usuario.github.io", "shop.example"]
    for bad in ("a.com; script-src *", '"a.com"', "1.2.3.4", "*.", "*", "http://localhost", "a.com/path", "x.y"):
        with pytest.raises(Invalid) as exc:
            web_widgets.normalize_origins([bad])
        detail = exc.value.details[0]
        assert exc.value.code == "invalid_origin" and detail["path"] == "allowed_origins.0"
        assert "no es un dominio" in detail["message"] and "sin https" in detail["message"]
    # Sufijos publicos (incluida la seccion privada): no son el dominio de un sitio.
    for bad in ("com.ar", "*.com.ar", "gob.ar", "*.co.uk", "*.github.io", "*.xn--p1ai"):
        with pytest.raises(Invalid) as exc:
            web_widgets.normalize_origins(["misitio.com.ar", bad])
        detail = exc.value.details[0]
        assert exc.value.code == "invalid_origin" and detail["path"] == "allowed_origins.1"
        assert "dominio público" in detail["message"] and bad in detail["message"]
    with pytest.raises(Invalid):
        web_widgets.normalize_origins([f"a{i}.com" for i in range(21)])


def test_host_matches_and_frame_ancestors():
    patterns = ["*.shop.com.ar", "a.com", "localhost:8299", "*.com.ar", "*.github.io"]
    assert web_widgets.host_matches("sub.shop.com.ar", patterns)
    assert not web_widgets.host_matches("shop.com.ar", patterns)      # *.x no incluye x
    assert web_widgets.host_matches("a.com", patterns)
    assert web_widgets.host_matches("localhost:8299", patterns)
    assert web_widgets.host_matches("usuario.github.io", ["usuario.github.io"])
    assert not web_widgets.host_matches("x.com.ar", patterns)          # sufijo publico viejo: se ignora
    assert not web_widgets.host_matches("shop.github.io", patterns)    # seccion privada vieja: se ignora
    assert web_widgets.frame_ancestors(patterns) == (
        "https://*.shop.com.ar https://a.com http://localhost:8299 https://localhost:8299")
    assert web_widgets.usable_origins(["shop.com.ar", "*.com.ar", "SHOP.com.ar", "bad value"]) == ["shop.com.ar"]


# ---------- Publicado en ----------

def test_agent_list_has_published(chat, admin):
    create(chat)
    admin.post(f"{V1}/phone-numbers", json={"e164": "+541152630861", "client_id": chat.acme["id"],
                                            "agent_id": chat.agent["id"]}).raise_for_status()
    with chat.sessions() as s:
        s.add(WaAccount(client_id=chat.acme["id"], agent_id=chat.agent["id"], phone_number_id="1", waba_id="w",
                        display_phone_number="+54 9 11 5555-0000"))
        s.commit()
    row = next(a for a in chat.user.get(f"{V1}/agents").json() if a["id"] == chat.agent["id"])
    assert row["published"] == {"phone_numbers": ["+541152630861"],
                                "whatsapp_numbers": ["+54 9 11 5555-0000"],
                                "call_link_url": None, "web_chat": True}
    assert row["call_link_url"] is None      # compatible con la columna anterior


def test_published_queries_are_one_per_table(chat, admin):
    create(chat)
    for i in range(3):
        other = make_agent(admin, chat.acme, name=f"Otro {i}")
        admin.post(f"{V1}/phone-numbers", json={"e164": f"+54115263086{i}", "client_id": chat.acme["id"],
                                                "agent_id": other["id"]}).raise_for_status()

    statements = []

    def record(state):
        if state.is_select:
            statements.append({t.name for t in state.statement.get_final_froms() if hasattr(t, "name")})

    event.listen(Session, "do_orm_execute", record)
    try:
        assert chat.user.get(f"{V1}/agents").status_code == 200
    finally:
        event.remove(Session, "do_orm_execute", record)
    for table in ("phone_numbers", "wa_accounts", "call_links", "web_widgets"):
        assert sum(table in tables for tables in statements) == 1, (table, statements)


def test_legacy_hide_branding_is_ignored(chat):
    """Un cuerpo viejo con `hide_branding` sigue dando 200/201 y el campo se descarta; ya no se devuelve."""
    r = create(chat, hide_branding=True, title="Hola")
    assert r.status_code == 201, r.text
    widget = r.json()
    assert widget["title"] == "Hola" and "hide_branding" not in widget
    assert "hide_branding" not in state(chat)["widget"]

    r = chat.user.patch(url(chat), json={"hide_branding": True, "title": "Nuevo"})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Nuevo" and "hide_branding" not in r.json()

    public = chat.client.get(f"{V1}/public/web-widgets/{widget['token']}")
    assert public.status_code == 200 and "hide_branding" not in public.json()


def test_legacy_welcome_text_is_ignored(chat):
    """Un cuerpo viejo con `welcome_text` sigue dando 200/201 y el campo se descarta; ya no se devuelve."""
    r = create(chat, welcome_text="Hola", title="Hola")
    assert r.status_code == 201, r.text
    widget = r.json()
    assert widget["title"] == "Hola" and "welcome_text" not in widget
    assert "welcome_text" not in state(chat)["widget"]

    r = chat.user.patch(url(chat), json={"welcome_text": "Otro", "title": "Nuevo"})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Nuevo" and "welcome_text" not in r.json()

    public = chat.client.get(f"{V1}/public/web-widgets/{widget['token']}")
    assert public.status_code == 200 and "welcome_text" not in public.json()


# ---------- MCP ----------

def test_mcp_tools(chat, admin):  # noqa: F811  (fixture)
    mcp = Mcp(chat, new_key(admin, chat.acme), "web_chat")
    tools = mcp.tools()
    assert {"get_web_widget", "create_web_widget", "update_web_widget", "rotate_web_widget",
            "delete_web_widget"} <= set(tools)
    assert tools["get_web_widget"]["annotations"]["readOnlyHint"] is True
    assert tools["delete_web_widget"]["annotations"]["destructiveHint"] is True

    created = ok(mcp.call("create_web_widget", agent_id=chat.agent["id"], title="Hola",
                          allowed_origins=["shop.com.ar"]))
    assert created["title"] == "Hola" and created["allowed_origins"] == ["shop.com.ar"]
    assert ok(mcp.call("get_web_widget", agent_id=chat.agent["id"]))["widget"]["token"] == created["token"]
    assert ok(mcp.call("update_web_widget", agent_id=chat.agent["id"], paused=True))["paused"] is True
    rotated = ok(mcp.call("rotate_web_widget", agent_id=chat.agent["id"]))
    assert rotated["token"] != created["token"]
    ok(mcp.call("delete_web_widget", agent_id=chat.agent["id"]))


def test_mcp_rejects_hide_branding(chat, admin):  # noqa: F811  (fixture)
    mcp = Mcp(chat, new_key(admin, chat.acme), "web_chat")
    ok(mcp.call("create_web_widget", agent_id=chat.agent["id"]))
    out = mcp.call("update_web_widget", agent_id=chat.agent["id"], hide_branding=True)
    assert out["isError"] and out["structuredContent"]["code"] == "invalid_arguments"


def test_mcp_rejects_welcome_text(chat, admin):  # noqa: F811  (fixture)
    mcp = Mcp(chat, new_key(admin, chat.acme), "web_chat")
    ok(mcp.call("create_web_widget", agent_id=chat.agent["id"]))
    out = mcp.call("update_web_widget", agent_id=chat.agent["id"], welcome_text="Hola")
    assert out["isError"] and out["structuredContent"]["code"] == "invalid_arguments"
