"""Servido de medios: URL publica firmada del chat web y ruta del panel (app/services/media_serve.py).
Firma, vencimiento, aislamiento entre widgets/clientes/conversaciones, Range y CSP del host."""
import datetime
import hashlib
import uuid

from app.db import utcnow
from app.models import ConversationMedia, ConversationRow
from app.services import media_serve, media_store, security

from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401  (admin: fixture)
from .test_mcp import Mcp, new_key, ok
from .test_web_chats import SITE, chat, start  # noqa: F401  (chat: fixture)

IMAGE = b"\xff\xd8\xff\xe0" + b"foto" * 40
VIDEO = b"\x00\x00\x00\x18ftypmp42" + b"video" * 40


def _open(api, token=None):
    r = start(api, token=token)
    assert r.status_code == 201, r.text
    jwt = r.json()["session_token"]
    return jwt, security.decode_widget_session(jwt)


def _add_media(sessions, client_id, conversation_id, data=IMAGE, *, mime="image/jpeg",
               caption="La fachada", expires_at=None, status="ok", write=True):
    now = utcnow()
    ext = media_store.EXT_BY_MIME.get(mime, "jpg")
    sha = hashlib.sha256(data).hexdigest() if status != "rechazado" else None
    row = ConversationMedia(
        id=str(uuid.uuid4()), client_id=client_id, conversation_id=conversation_id, turn=1,
        tool_slug="fotos", tool_revision=1, sha256=sha, mime=mime if sha else None, bytes=len(data),
        width=10, height=20, duration_ms=None, caption=caption, status=status,
        reason="invalid" if status == "rechazado" else None, source_host="cdn.example.com", created_at=now,
        expires_at=expires_at or now + datetime.timedelta(days=1))
    if sha and write:
        media_store._write_file(media_store.media_root(), client_id, sha, ext, data)
    with sessions() as s:
        s.add(row)
        s.commit()
    return row.id


def _url_with_sig(url: str, exp: int, sig: str) -> str:
    return f"{url.split('?')[0]}?e={exp}&s={sig}"


def _new_widget(api, admin, slug):
    client = make_client(admin, slug=slug, max_web_widgets=1)
    agent = make_agent(admin, client, name=slug.title())
    user = client_user(api, admin, client, email=f"{slug}@x.com")
    r = user.post(f"{V1}/agents/{agent['id']}/web-widget", json={"allowed_origins": ["shop.example"]})
    assert r.status_code == 201, r.text
    return client, agent, user, r.json()


# ---------- publico: firma, headers y Range ----------

def test_public_media_signed_serves_with_headers_and_range(chat):
    jwt, claims = _open(chat)
    media_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"], IMAGE)
    url = media_serve.public_url(chat.token, claims["wid"], media_id, claims["exp"])

    r = chat.client.get(url)
    assert r.status_code == 200, r.text
    assert r.content == IMAGE
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"].startswith("private, max-age=")
    max_age = int(r.headers["cache-control"].split("max-age=")[1])
    assert 0 < max_age <= 7200
    assert r.headers["accept-ranges"] == "bytes"

    r = chat.client.get(url, headers={"Range": "bytes=0-3"})
    assert r.status_code == 206
    assert r.headers["content-range"] == f"bytes 0-3/{len(IMAGE)}"
    assert r.content == IMAGE[:4]

    video_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"], VIDEO, mime="video/mp4", caption="Demo")
    video = chat.client.get(media_serve.public_url(chat.token, claims["wid"], video_id, claims["exp"]))
    assert video.status_code == 200
    assert video.headers["content-type"] == "video/mp4"
    assert video.content == VIDEO


def test_public_media_rejects_bad_signature_expiry_and_inactive_widget(chat, admin):
    jwt, claims = _open(chat)
    wid, token, exp = claims["wid"], chat.token, claims["exp"]
    media_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"])
    good = media_serve.public_url(token, wid, media_id, exp)
    assert chat.client.get(good).status_code == 200

    # Sin e/s, con firma mala o con exp ajeno: 404 sin detalle (no 422).
    path = good.split("?")[0]
    assert chat.client.get(path).status_code == 404
    assert chat.client.get(_url_with_sig(good, exp, "0" * 64)).status_code == 404
    assert chat.client.get(_url_with_sig(good, exp, media_serve.sign(wid, media_id, exp + 1))).status_code == 404
    assert chat.client.get(f"{path}?e=no&s=x").status_code == 404
    # Firma valida pero vencida.
    now = int(utcnow().replace(tzinfo=datetime.UTC).timestamp())
    past = now - 10
    expired = _url_with_sig(good, past, media_serve.sign(wid, media_id, past))
    assert chat.client.get(expired).status_code == 404

    # Fila vencida, rechazada o sin archivo: 404 con la firma valida.
    with chat.sessions() as s:
        s.get(ConversationMedia, media_id).expires_at = utcnow() - datetime.timedelta(seconds=1)
        s.commit()
    assert chat.client.get(good).status_code == 404

    rejected_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"], status="rechazado")
    rejected = media_serve.public_url(token, wid, rejected_id, exp)
    assert chat.client.get(rejected).status_code == 404

    missing_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"], b"\xff\xd8\xff\xe0sin-archivo",
                            write=False)
    missing = media_serve.public_url(token, wid, missing_id, exp)
    assert chat.client.get(missing).status_code == 404

    # Widget pausado: deja de servir.
    fresh_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"])
    fresh = media_serve.public_url(token, wid, fresh_id, exp)
    assert chat.client.get(fresh).status_code == 200
    chat.user.patch(f"{V1}/agents/{chat.agent['id']}/web-widget", json={"paused": True}).raise_for_status()
    assert chat.client.get(fresh).status_code == 404


def test_public_media_rejects_other_widget_other_conversation_and_rotated_token(chat, admin):
    jwt, claims = _open(chat)
    wid, token, exp = claims["wid"], chat.token, claims["exp"]
    media_id = _add_media(chat.sessions, chat.acme["id"], claims["sub"])
    good = media_serve.public_url(token, wid, media_id, exp)

    # Otro widget (otro cliente): su firma no vale en este token y su medio no lo ve este cliente.
    other_client, _, _, other_widget = _new_widget(chat, admin, "otro")
    other_jwt, other_claims = _open(chat, token=other_widget["token"])
    other_media = _add_media(chat.sessions, other_client["id"], other_claims["sub"])
    other_url = media_serve.public_url(other_widget["token"], other_widget["id"], other_media, exp)
    assert chat.client.get(other_url).status_code == 200
    # La misma firma y medio con el token de este widget: la firma es de otro widget -> 404.
    assert chat.client.get(other_url.replace(other_widget["token"], token, 1)).status_code == 404
    # Firma de este widget para el medio de otro cliente: la fila no es de este cliente -> 404.
    cross = media_serve.public_url(token, wid, other_media, exp)
    assert chat.client.get(cross).status_code == 404

    # Medio de otra conversacion (no es un chat web): la conversacion del medio no pertenece al widget.
    plain_id = str(uuid.uuid4())
    with chat.sessions() as s:
        s.add(ConversationRow(id=plain_id, client_id=chat.acme["id"], status="active",
                              channel="voice", fields={}, messages=[]))
        s.commit()
    plain_media = _add_media(chat.sessions, chat.acme["id"], plain_id)
    assert chat.client.get(media_serve.public_url(token, wid, plain_media, exp)).status_code == 404

    # Rotar el token: el widget viejo queda revocado y el nuevo no dueno de la conversacion vieja.
    rotated = chat.user.post(f"{V1}/agents/{chat.agent['id']}/web-widget/rotate")
    assert rotated.status_code == 200, rotated.text
    new_widget = rotated.json()
    assert chat.client.get(good).status_code == 404
    new_url = media_serve.public_url(new_widget["token"], new_widget["id"], media_id, exp)
    assert chat.client.get(new_url).status_code == 404


# ---------- panel: ruta con sesion y listas del detalle ----------

def test_panel_media_route_is_scoped_and_serves_file(chat, admin):
    api = chat
    jwt, claims = _open(api)
    cid = claims["sub"]
    media_id = _add_media(api.sessions, api.acme["id"], cid, IMAGE)

    r = api.user.get(f"{V1}/calls/{cid}/media/{media_id}")
    assert r.status_code == 200, r.text
    assert r.content == IMAGE
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"].startswith("private")

    # Sin sesion, cliente B, otra conversacion, vencido o rechazado: 404 (sin sesion, 401).
    assert api.client.get(f"{V1}/calls/{cid}/media/{media_id}").status_code == 401
    other = make_client(admin, slug="otro")
    other_user = client_user(api, admin, other, email="otro@x.com")
    assert other_user.get(f"{V1}/calls/{cid}/media/{media_id}").status_code == 404

    other_cid = str(uuid.uuid4())
    with api.sessions() as s:
        s.add(ConversationRow(id=other_cid, client_id=api.acme["id"], status="active",
                              channel="voice", fields={}, messages=[]))
        s.commit()
    other_media = _add_media(api.sessions, api.acme["id"], other_cid)
    assert api.user.get(f"{V1}/calls/{cid}/media/{other_media}").status_code == 404
    assert api.user.get(f"{V1}/calls/{other_cid}/media/{media_id}").status_code == 404

    expired_id = _add_media(api.sessions, api.acme["id"], cid,
                            expires_at=utcnow() - datetime.timedelta(seconds=1))
    assert api.user.get(f"{V1}/calls/{cid}/media/{expired_id}").status_code == 404
    rejected_id = _add_media(api.sessions, api.acme["id"], cid, status="rechazado")
    assert api.user.get(f"{V1}/calls/{cid}/media/{rejected_id}").status_code == 404

    # El detalle del chat web y el de la llamada suman `media` con estado y disponibilidad.
    detail = api.user.get(f"{V1}/web-chats/{cid}").json()
    by_id = {m["id"]: m for m in detail["media"]}
    assert by_id[media_id] == {
        "id": media_id, "type": "image", "mime": "image/jpeg", "caption": "La fachada", "width": 10,
        "height": 20, "duration_ms": None, "status": "ok", "available": True}
    assert by_id[expired_id]["available"] is False
    assert by_id[rejected_id]["available"] is False and by_id[rejected_id]["type"] is None
    assert by_id[rejected_id]["status"] == "rechazado"

    call_id = str(uuid.uuid4())
    with api.sessions() as s:
        s.add(ConversationRow(id=call_id, client_id=api.acme["id"], status="active", channel="voice",
                              fields={}, messages=[{"role": "assistant", "text": "Foto"}]))
        s.commit()
    call_media = _add_media(api.sessions, api.acme["id"], call_id, caption="En la llamada")
    call = api.user.get(f"{V1}/calls/{call_id}").json()
    assert call["media"] == [{
        "id": call_media, "type": "image", "mime": "image/jpeg", "caption": "En la llamada", "width": 10,
        "height": 20, "duration_ms": None, "status": "ok", "available": True}]
    # MCP get_call lo trae sin cambiar el catalogo (mismo detalle de la API).
    mcp = Mcp(api, new_key(admin, api.acme))
    assert ok(mcp.call("get_call", conversation_id=call_id))["media"][0]["id"] == call_media
    assert api.user.get(f"{V1}/calls/{call_id}/media/{call_media}").status_code == 200
