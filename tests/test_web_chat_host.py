"""Chat web embebible (docs/features/CHAT_WEB.md): el host chat., la pagina del iframe con su CSP por
widget, la pagina de prueba, el loader y los headers de seguridad (frame-ancestors vs. XFO)."""
import datetime
import hashlib
import json
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import utcnow
from app.models import ConversationMedia, ConversationRow, WebChat, WebWidget
from app.services import media_serve, media_store

from .test_api import V1, client_user, make_agent, make_client
from .test_whatsapp_api import admin  # noqa: F401  (fixture)

HOST = "chat.example.com"
PANEL = "https://app.example.com"
TEMPLATE = "<html><head><!--CHAT_HEAD--></head><body><!--CHAT_DATA--></body></html>"
LINK_TEMPLATE = "<html><head><!--LINK_HEAD--></head><body><!--LINK_DATA--></body></html>"
WIDGET_JS = "console.log('loader');"


@pytest.fixture
def chat(api, admin, monkeypatch, tmp_path):  # noqa: F811  (fixture)
    monkeypatch.setattr(settings, "turnstile_secret_key", "secret")
    monkeypatch.setattr(settings, "turnstile_site_key", "site-key")
    monkeypatch.setattr(settings, "web_chat_base_url", f"https://{HOST}")
    monkeypatch.setattr(settings, "call_link_base_url", "https://llamar.example.com")
    monkeypatch.setattr(settings, "app_origins", f"{PANEL}, https://otro.example.com")
    monkeypatch.setattr(settings, "site_url", "https://atentina.example")
    (tmp_path / "chat.html").write_text(TEMPLATE)
    (tmp_path / "llamar.html").write_text(LINK_TEMPLATE)
    (tmp_path / "widget.js").write_text(WIDGET_JS)
    monkeypatch.setattr(settings, "web_dist_dir", tmp_path)
    api.acme = make_client(admin, slug="acme", max_web_widgets=1)
    api.agent = make_agent(admin, api.acme, template="demo_booking")
    api.user = client_user(api, admin, api.acme)
    return api


def create(api, **body):
    r = api.user.post(f"{V1}/agents/{api.agent['id']}/web-widget", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def page_data(html: str) -> dict:
    return json.loads(re.search(r'<script type="application/json" id="chat-data">(.*?)</script>', html).group(1))


# ---------- pagina del iframe ----------

def test_page_csp_with_allowed_domains_and_no_xfo(chat):
    widget = create(chat, title="Prueba", allowed_origins=["shop.com.ar", "*.ejemplo.com", "localhost:8299"])
    r = chat.client.get(f"/chat/w/{widget['token']}")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "script-src 'self' https://challenges.cloudflare.com" in csp
    assert csp.endswith("frame-ancestors 'self' https://app.example.com https://otro.example.com "
                        "https://shop.com.ar https://*.ejemplo.com http://localhost:8299 https://localhost:8299")
    # XFO pisa a frame-ancestors: la pagina que se puede embeber no lo lleva.
    assert "x-frame-options" not in r.headers
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-robots-tag"] == "noindex"
    assert "microphone=()" in r.headers["permissions-policy"]
    assert "<title>Chat con Prueba</title>" in r.text

    data = page_data(r.text)
    assert data["found"] and data["token"] == widget["token"] and data["available"] is True
    assert data["title"] == "Prueba"
    assert data["opening"] == ("Hola, te habla Sofía de Browix. ¿Tenés unos minutos para que te cuente nuestra "
                               "propuesta para tu empresa?")
    assert "welcome_text" not in data
    assert data["allowed_hosts"] == ["shop.com.ar", "*.ejemplo.com", "localhost:8299"]
    assert data["panel_origins"] == ["https://app.example.com", "https://otro.example.com"]
    assert data["api_base"] == "/api/v1/public/web-widgets"
    assert "home_url" not in data and "hide_branding" not in data
    assert data["turnstile_site_key"] == "site-key"


def test_not_found_and_revoked_have_frame_ancestors_none(chat):
    gone = chat.client.get("/chat/w/nope12345678")
    assert gone.status_code == 404
    assert page_data(gone.text) == {"found": False}
    assert "frame-ancestors 'none'" in gone.headers["content-security-policy"]
    assert gone.headers["x-frame-options"] == "DENY"

    widget = create(chat, allowed_origins=["shop.com.ar"])
    assert chat.user.delete(f"{V1}/agents/{chat.agent['id']}/web-widget").status_code == 204
    revoked = chat.client.get(f"/chat/w/{widget['token']}")
    assert revoked.status_code == 404
    assert page_data(revoked.text) == {"found": False}
    assert "frame-ancestors 'none'" in revoked.headers["content-security-policy"]


def test_paused_widget_still_serves_page_with_its_domains(chat):
    widget = create(chat, allowed_origins=["shop.com.ar"], paused=True)
    r = chat.client.get(f"/chat/w/{widget['token']}")
    assert r.status_code == 200
    assert page_data(r.text)["available"] is False
    assert "https://shop.com.ar" in r.headers["content-security-policy"]


def test_old_public_suffix_is_ignored_in_csp_and_allowed_hosts(chat):
    """Un valor guardado antes (por la API vieja) que no pasa la PSL no llega a frame-ancestors ni al iframe."""
    widget = create(chat, allowed_origins=["shop.com.ar"])
    with chat.sessions() as s:
        row = s.get(WebWidget, widget["id"])
        row.allowed_origins = ["*.com.ar", "*.github.io", "shop.com.ar"]
        s.commit()
    r = chat.client.get(f"/chat/w/{widget['token']}")
    csp = r.headers["content-security-policy"]
    assert "https://*.com.ar" not in csp and "github.io" not in csp
    assert "https://shop.com.ar" in csp
    assert page_data(r.text)["allowed_hosts"] == ["shop.com.ar"]


def test_widget_title_is_escaped_in_the_data_script(chat):
    widget = create(chat, title="</script><b>&")
    r = chat.client.get(f"/chat/w/{widget['token']}")
    assert "</script><b>" not in r.text
    assert "\\u003c/script\\u003e\\u003cb\\u003e\\u0026" in r.text
    assert page_data(r.text)["title"] == "</script><b>&"


def test_without_base_url_everything_lives_on_the_panel(chat, monkeypatch):
    widget = create(chat, allowed_origins=["shop.com.ar"])
    monkeypatch.setattr(settings, "web_chat_base_url", "")
    assert chat.client.get(f"/chat/w/{widget['token']}").status_code == 200
    assert chat.client.get(f"/chat/widget.js").text == WIDGET_JS
    test_page = chat.client.get(f"/chat/prueba/{widget['token']}")
    assert test_page.status_code == 200
    assert f'data-widget="{widget["token"]}"' in test_page.text


# ---------- host del chat ----------

def test_chat_host_serves_only_the_loader_page_and_test_page(chat):
    widget = create(chat, title="Prueba")
    host = TestClient(chat.app, base_url=f"https://{HOST}")

    page = host.get(f"/w/{widget['token']}")
    assert page.status_code == 200 and page_data(page.text)["token"] == widget["token"]
    assert "frame-ancestors" in page.headers["content-security-policy"]

    loader = host.get("/widget.js")
    assert loader.status_code == 200 and loader.text == WIDGET_JS
    assert loader.headers["content-type"].startswith("application/javascript")
    assert loader.headers["cache-control"] == "public, max-age=300"

    test_page = host.get(f"/prueba/{widget['token']}")
    assert test_page.status_code == 200
    assert f'data-widget="{widget["token"]}"' in test_page.text and "../widget.js" in test_page.text

    assert host.get(f"{V1}/public/web-widgets/{widget['token']}").status_code == 200
    assert host.get("/", follow_redirects=False).headers["location"] == "https://atentina.example"
    for path in (f"{V1}/agents", f"{V1}/auth/me", "/login", "/chat/w/x", "/admin"):
        assert host.get(path).status_code == 404, path


def test_chat_host_serves_signed_media_and_keeps_the_csp(chat):
    widget = create(chat, title="Prueba")
    conv_id, media_id = str(uuid.uuid4()), str(uuid.uuid4())
    data = b"\xff\xd8\xff\xe0foto"
    sha = hashlib.sha256(data).hexdigest()
    now = utcnow()
    with chat.sessions() as s:
        s.add(ConversationRow(id=conv_id, client_id=chat.acme["id"], agent_id=chat.agent["id"], agent_version=1,
                              channel="webchat", status="active", fields={}, messages=[]))
        s.flush()
        s.add(WebChat(conversation_id=conv_id, widget_id=widget["id"], client_id=chat.acme["id"],
                      agent_id=chat.agent["id"], last_user_at=now))
        s.add(ConversationMedia(
            id=media_id, client_id=chat.acme["id"], conversation_id=conv_id, turn=1, tool_slug="fotos",
            tool_revision=1, sha256=sha, mime="image/jpeg", bytes=len(data), width=10, height=20,
            duration_ms=None, caption="Foto", status="ok", reason=None, source_host="cdn.example.com",
            created_at=now, expires_at=now + datetime.timedelta(days=1)))
        s.commit()
    media_store._write_file(media_store.media_root(), chat.acme["id"], sha, "jpg", data)

    host = TestClient(chat.app, base_url=f"https://{HOST}")
    exp = int(now.replace(tzinfo=datetime.UTC).timestamp()) + 3600
    url = media_serve.public_url(widget["token"], widget["id"], media_id, exp)
    r = host.get(url)
    assert r.status_code == 200 and r.content == data
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"

    # La CSP del iframe no suma dominios ni directivas: img-src/media-src siguen en 'self'.
    page = host.get(f"/w/{widget['token']}")
    csp = page.headers["content-security-policy"]
    assert csp == ("default-src 'self'; script-src 'self' https://challenges.cloudflare.com; "
                   "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                   "frame-src https://challenges.cloudflare.com; object-src 'none'; base-uri 'self'; "
                   "form-action 'self'; frame-ancestors 'self' https://app.example.com https://otro.example.com")
    assert "media-src" not in csp


# ---------- headers de seguridad ----------

def test_panel_and_call_link_keep_xfo(chat):
    # El panel: CSP propia con frame-ancestors 'none' y su XFO.
    panel = chat.client.get("/health")
    assert panel.headers["x-frame-options"] == "DENY"
    frame_src = panel.headers["content-security-policy"].split("frame-src")[1].split(";")[0]
    assert "'self'" in frame_src and f"https://{HOST}" in frame_src

    # El link para llamar: su propia CSP, todo con 'none'.
    link = chat.user.post(f"{V1}/agents/{chat.agent['id']}/call-link", json={}).json()
    page = chat.client.get(f"/llamar/{link['token']}")
    assert page.status_code == 200
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
