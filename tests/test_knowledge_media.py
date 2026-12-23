"""Medios de la base de conocimiento (T9): archivos, cuota compartida con los medios de las herramientas,
permisos, MCP (url o base64), búsqueda con medios y el comentario del backup (docs/features/CONOCIMIENTO.md)."""
import asyncio
import base64
import datetime
import json
import re
import uuid
from pathlib import Path

from app.db import utcnow
from app.models import Client, ConversationMedia, ConversationRow, KnowledgeBase, KnowledgeEntry, KnowledgeMedia, Tier
from app.services import media_store
from app.tools import media as M

from scripts.tools import mock_api

from .test_api import V1, admin, client_user, make_client, make_tier  # noqa: F401  (admin: fixture)
from .test_mcp import Mcp, new_key, ok
from .tools_mock import mock_api_url, mock_server  # noqa: F401  (fixtures)

IMG = mock_api._media_jpeg_exif()          # JPEG real (normalizado a JPEG)
IMG_SHA = M._normalize(IMG, None).sha256   # el sha del archivo que se guarda (normalizado)
VIDEO = mock_api._media_mp4("libx264", True, True)   # H.264 + AAC
VIDEO_SHA = M._normalize(VIDEO, None).sha256
H265 = mock_api._media_mp4("libx265", False, False)  # HEVC: no H.264 -> 422


def _cliente(admin, slug="acme", **extra):
    extra.setdefault("max_knowledge_entries", 100)
    return make_client(admin, slug=slug, **extra)


def _base(admin, cid, slug="info"):
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases", json={"slug": slug, "name": "Info"})
    if r.status_code == 409:
        return r
    assert r.status_code == 201, r.text
    return r


def _entrada(admin, cid, slug="info", title="Menu", content="El menu sale 18000 pesos."):
    _base(admin, cid, slug)
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/{slug}/entries",
                   json={"title": title, "content": content})
    assert r.status_code == 201, r.text
    return r.json()


def _base_y_entrada(admin, cid, slug="info", title="Menu", content="El menu sale 18000 pesos."):
    return _entrada(admin, cid, slug, title, content)


def _subir(http, cid, entry_id, data, description, base="info", mime="image/jpeg"):
    return http.post(f"{V1}/clients/{cid}/knowledge-bases/{base}/entries/{entry_id}/media",
                     files={"file": ("archivo.jpg", data, mime)}, data={"description": description})


def _media_list(http, cid, entry_id, base="info"):
    return http.get(f"{V1}/clients/{cid}/knowledge-bases/{base}/entries/{entry_id}/media")


# ---------- subir y servir ----------

def test_imagen_y_video_validos(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)

    r = _subir(admin, cid, e["id"], IMG, "La fachada")
    assert r.status_code == 201, r.text
    foto = r.json()
    assert (foto["tipo"], foto["mime"], foto["description"]) == ("imagen", "image/jpeg", "La fachada")

    r = _subir(admin, cid, e["id"], VIDEO, "Un recorrido", mime="video/mp4")
    assert r.status_code == 201, r.text
    assert (r.json()["tipo"], r.json()["mime"]) == ("video", "video/mp4")

    items = _media_list(admin, cid, e["id"]).json()
    assert [m["tipo"] for m in items] == ["imagen", "video"]
    assert [m["position"] for m in items] == [0, 1]

    # El archivo se sirve al panel (con sesion); el contenido es el normalizado.
    file_url = f"{V1}/clients/{cid}/knowledge-media/{foto['id']}/file"
    got = admin.get(file_url)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.content == M._normalize(IMG, None).data


def test_base_expone_has_media_de_entradas_habilitadas(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)

    def has_media():
        rows = admin.get(f"{V1}/clients/{cid}/knowledge-bases").json()
        return next(b["has_media"] for b in rows if b["slug"] == "info")

    assert has_media() is False
    m = _subir(admin, cid, e["id"], IMG, "La fachada").json()
    assert has_media() is True
    r = admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}", json={"enabled": False})
    assert r.status_code == 200
    assert has_media() is False
    assert admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}",
                       json={"enabled": True}).status_code == 200
    assert has_media() is True
    assert admin.delete(f"{V1}/clients/{cid}/knowledge-media/{m['id']}").status_code == 204
    assert has_media() is False


def test_plan_0_y_descripcion_obligatoria(api, admin):
    c = _cliente(admin, media_storage_mb=0)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    r = _subir(admin, cid, e["id"], IMG, "x")
    assert (r.status_code, r.json()["code"]) == (403, "media_not_in_plan")

    # Sin descripcion: 422.
    c2 = _cliente(admin, slug="condesc")
    e2 = _base_y_entrada(admin, c2["id"])
    r = admin.post(f"{V1}/clients/{c2['id']}/knowledge-bases/info/entries/{e2['id']}/media",
                   files={"file": ("foto.jpg", IMG, "image/jpeg")}, data={"description": ""})
    assert r.status_code == 422, r.text
    # Por JSON: sin descripcion o base64 invalido, 422 (no 500).
    r = admin.post(f"{V1}/clients/{c2['id']}/knowledge-bases/info/entries/{e2['id']}/media",
                   json={"data_base64": base64.b64encode(IMG).decode()})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_knowledge_media"), r.text
    r = admin.post(f"{V1}/clients/{c2['id']}/knowledge-bases/info/entries/{e2['id']}/media",
                   json={"description": "x", "data_base64": "no es base64!"})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_knowledge_media"), r.text


def test_video_no_h264_da_422(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    r = _subir(admin, cid, e["id"], H265, "Otro codec", mime="video/mp4")
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "media_invalid"


def test_sexto_medio_409(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    for i in range(5):
        assert _subir(admin, cid, e["id"], IMG, f"Foto {i}").status_code == 201
    r = _subir(admin, cid, e["id"], IMG, "La sexta")
    assert (r.status_code, r.json()["code"]) == (409, "knowledge_media_limit")


# ---------- editar y borrar ----------

def test_editar_descripcion_y_orden_y_borrar(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    first = _subir(admin, cid, e["id"], IMG, "Primera").json()
    second = _subir(admin, cid, e["id"], VIDEO, "Segunda", mime="video/mp4").json()

    r = admin.patch(f"{V1}/clients/{cid}/knowledge-media/{second['id']}",
                    json={"description": "Segunda editada", "position": 0})
    assert r.status_code == 200, r.text
    assert (r.json()["description"], r.json()["position"]) == ("Segunda editada", 0)

    # media_text de la entrada se rehace y la busqueda lexica la encuentra.
    r = admin.post(f"{V1}/clients/{cid}/knowledge/search", json={"query": "editada"})
    assert r.status_code == 200 and r.json()["results"], r.text

    assert admin.delete(f"{V1}/clients/{cid}/knowledge-media/{first['id']}").status_code == 204
    assert [m["id"] for m in _media_list(admin, cid, e["id"]).json()] == [second["id"]]
    # El archivo de la borrada ya no existe (ninguna otra entrada lo usa).
    assert not (media_store.knowledge_root() / cid / f"{IMG_SHA}.jpg").exists()
    # Si falta el archivo de un medio que sigue en la base, el panel recibe 404.
    second_path = media_store.knowledge_root() / cid / f"{VIDEO_SHA}.mp4"
    assert second_path.exists()
    second_path.unlink()
    assert admin.get(f"{V1}/clients/{cid}/knowledge-media/{second['id']}/file").status_code == 404


def test_borrar_deja_el_archivo_si_otra_entrada_lo_usa(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    a = _base_y_entrada(admin, cid, title="A", content="a")
    b = _base_y_entrada(admin, cid, title="B", content="b")
    _subir(admin, cid, a["id"], IMG, "Compartida")
    _subir(admin, cid, b["id"], IMG, "La misma")
    path = media_store.knowledge_root() / cid / f"{IMG_SHA}.jpg"
    assert path.exists()

    assert admin.delete(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{a['id']}").status_code == 204
    assert path.exists()    # la entrada B sigue usando el archivo


def test_borrar_cliente_saca_su_carpeta_de_medios(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    _subir(admin, cid, e["id"], IMG, "La fachada")
    folder = media_store.knowledge_root() / cid
    assert folder.is_dir()
    assert admin.delete(f"{V1}/clients/{cid}").status_code == 204
    assert not folder.exists()


def test_otro_cliente_404(api, admin):
    acme = _cliente(admin, slug="acme")
    other = _cliente(admin, slug="otra")
    e = _base_y_entrada(admin, acme["id"])
    media = _subir(admin, acme["id"], e["id"], IMG, "Foto").json()
    user = client_user(api, admin, other, email="otra@otra.com")

    assert user.get(f"{V1}/clients/{acme['id']}/knowledge-bases/info/entries/{e['id']}/media").status_code == 404
    assert user.get(f"{V1}/clients/{acme['id']}/knowledge-media/{media['id']}/file").status_code == 404
    assert user.patch(f"{V1}/clients/{acme['id']}/knowledge-media/{media['id']}",
                      json={"description": "x"}).status_code == 404
    assert user.delete(f"{V1}/clients/{acme['id']}/knowledge-media/{media['id']}").status_code == 404


def test_soporte_sube(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}/media",
                   files={"file": ("foto.jpg", IMG, "image/jpeg")}, data={"description": "del soporte"},
                   headers={"X-Atentina-Client": cid})
    assert r.status_code == 201, r.text


# ---------- cuota compartida ----------

def test_mismo_sha_en_base_y_conversation_cuenta_una_vez(sessions):
    with sessions() as s:
        tier = Tier(name="t", unified_minutes=False, media_storage_mb=200)
        s.add(tier)
        s.flush()
        client = Client(name="Acme", slug=f"c{uuid.uuid4().hex[:8]}", tier_id=tier.id)
        s.add(client)
        s.flush()
        sha = "a" * 64
        conv = ConversationRow(id=str(uuid.uuid4()), client_id=client.id, status="active",
                               fields={}, messages=[], progress={})
        s.add(conv)
        s.flush()
        base = KnowledgeBase(client_id=client.id, slug="info", name="Info", description="")
        s.add(base)
        s.flush()
        entry = KnowledgeEntry(base_id=base.id, client_id=client.id, title="T", content="C", source="manual")
        s.add(entry)
        s.flush()
        s.add(ConversationMedia(id=str(uuid.uuid4()), client_id=client.id, conversation_id=conv.id, turn=1,
                                tool_slug="fotos", tool_revision=1, sha256=sha, mime="image/jpeg",
                                bytes=600_000, status="ok", source_host="cdn.example.com",
                                created_at=utcnow(),
                                expires_at=utcnow() + datetime.timedelta(days=30)))
        s.add(KnowledgeMedia(client_id=client.id, entry_id=entry.id, sha256=sha, mime="image/jpeg",
                             bytes=600_000, description="misma", position=0))
        s.commit()
        assert media_store.used_bytes(s, client.id) == 600_000


def test_cuota_llena_por_la_base_deja_sin_espacio_a_una_herramienta(api, admin):
    from app.services.media_store import StoreSink

    c = make_client(admin, slug="llena", max_knowledge_entries=100, media_storage_mb=1)
    cid = c["id"]
    with api.sessions() as s:
        base = KnowledgeBase(client_id=cid, slug="info", name="Info", description="")
        s.add(base)
        s.flush()
        entry = KnowledgeEntry(base_id=base.id, client_id=cid, title="T", content="C", source="manual")
        s.add(entry)
        s.flush()
        s.add(KnowledgeMedia(client_id=cid, entry_id=entry.id, sha256="a" * 64, mime="image/jpeg",
                             bytes=media_store.MB, description="grande", position=0))
        s.commit()

    sink = StoreSink(api.sessions, cid, str(uuid.uuid4()), turn=1)
    assert sink.admit(1) == (0, M.REASON_NO_SPACE)


# ---------- MCP ----------

def test_mcp_url_a_host_privado_bloqueada(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    mcp = Mcp(api, new_key(admin, c), "knowledge")
    for url in ("http://192.168.1.1/foto.jpg", "https://10.0.0.5/foto.jpg",
                "https://169.254.169.254/latest"):
        out = mcp.call("upload_knowledge_media", slug="info", entry_id=e["id"],
                       description="x", url=url)
        assert out["isError"], (url, out)
        assert out["structuredContent"]["code"] == "media_blocked", (url, out)


def test_mcp_url_descarga_y_sube(api, admin, mock_api_url):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    mcp = Mcp(api, new_key(admin, c), "knowledge")
    created = ok(mcp.call("upload_knowledge_media", slug="info", entry_id=e["id"],
                          description="Por URL", url=mock_api_url + "/media/foto"))
    assert (created["tipo"], created["mime"]) == ("imagen", "image/jpeg")
    assert mock_api.RECEIVED and mock_api.RECEIVED[-1]["path"] == "/media/foto"


def test_mcp_upload_base64_y_listar(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    mcp = Mcp(api, new_key(admin, c), "knowledge")
    b64 = base64.b64encode(IMG).decode()
    created = ok(mcp.call("upload_knowledge_media", slug="info", entry_id=e["id"],
                          description="Por MCP", data_base64=b64))
    assert created["tipo"] == "imagen"
    listed = ok(mcp.call("list_knowledge_media", slug="info", entry_id=e["id"]))
    assert [m["description"] for m in listed["items"]] == ["Por MCP"]
    assert ok(mcp.call("update_knowledge_media", media_id=created["id"],
                       description="Renombrada"))["description"] == "Renombrada"
    assert ok(mcp.call("delete_knowledge_media", media_id=created["id"])) == {}


def test_body_limit_permite_la_subida_de_medios(api, admin, monkeypatch):
    from app.api import http
    from app.config import settings

    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    monkeypatch.setattr(settings, "api_max_body_bytes", 1000)
    data = {"description": "x", "data_base64": base64.b64encode(IMG).decode()}
    assert len(json.dumps(data)) > 1000
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}/media", json=data)
    assert r.status_code == 201, r.text
    monkeypatch.setattr(http, "KNOWLEDGE_MEDIA_MAX_BYTES", 1000)
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}/media", json=data)
    assert r.status_code == 413


# ---------- búsqueda con medios ----------

def test_busqueda_con_channel_lista_media_con_url(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid, title="Fachada del local", content="")
    _subir(admin, cid, e["id"], IMG, "La fachada del local")

    # En voz no van los medios.
    out = admin.post(f"{V1}/clients/{cid}/knowledge/search", json={"query": "fachada", "channel": "voice"}).json()
    assert out["results"][0].get("media") is None

    # En WhatsApp (canal que muestra medios) cada resultado lleva su medio con la URL del panel.
    out = admin.post(f"{V1}/clients/{cid}/knowledge/search",
                     json={"query": "fachada", "channel": "whatsapp"}).json()
    [media] = out["results"][0]["media"]
    assert media["tipo"] == "imagen" and media["descripcion"] == "La fachada del local"
    assert media["url"] == f"/api/v1/clients/{cid}/knowledge-media/{media['id']}/file"


async def test_motor_search_knowledge_trae_media_solo_en_whatsapp(api, admin):
    from app.agents.definitions import DbDefinitions
    from app.agents.templates import reference_data
    from app.conversation.engine import ConversationEngine
    from app.conversation.store import ConversationStore

    from .test_motor_tools import Script, llm_with

    c = _cliente(admin)
    cid = c["id"]
    e = _entrada(admin, cid, title="Fachada del local", content="")
    media = _subir(admin, cid, e["id"], IMG, "La fachada del local").json()
    definition = {**reference_data("demo_booking"), "knowledge": {"bases": ["info"]}}
    agent = admin.post(f"{V1}/agents", json={"client_id": cid, "name": "K", "slug": "k",
                                              "definition": definition}).json()

    async def first_tool_result(channel):
        script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]), ("Sí.", []))
        engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions),
                                    DbDefinitions(api.sessions))
        state, _ = engine.start_conversation(agent["id"], cid, channel=channel, opening=False)
        await engine.process_turn(state.conversation_id, "¿Tenés foto de la fachada?",
                                  on_message=lambda t: None)
        return json.loads(script.requests[1]["messages"][-1]["content"])["results"][0]

    whatsapp = await first_tool_result("whatsapp")
    assert whatsapp["media"] == [{"id": media["id"], "tipo": "imagen",
                                  "descripcion": "La fachada del local"}]
    voice = await first_tool_result("voice")
    assert "media" not in voice


def test_subir_medio_no_llama_al_proveedor_de_embeddings_dentro_del_lock(api, admin, monkeypatch,
                                                                          hash_embeddings):  # noqa: F811
    """Con un proveedor que falla, subir responde 201: el embedding no se calcula en el pedido ni con el
    lock tomado; la tarea de fondo lo intenta después del commit (fuera de `media_store._lock_client`)."""
    from sqlalchemy.orm import Session

    from app.services import knowledge as knowledge_service
    c = _cliente(admin)
    cid = c["id"]
    e = _base_y_entrada(admin, cid)
    state = {"locked": False, "calls": 0, "sync_calls": 0, "kicked": 0}
    real_lock = media_store._lock_client
    real_commit = Session.commit
    real_embed = knowledge_service.embeddings.embed

    def track_lock(s, client_id):
        state["locked"] = True
        return real_lock(s, client_id)

    def track_commit(self, *a, **k):
        res = real_commit(self, *a, **k)
        state["locked"] = False
        return res

    def track_sync(emb, texts, timeout, *, query=False):
        state["sync_calls"] += 1
        raise RuntimeError("proveedor caido")

    async def track_embed(emb, texts, timeout, *, query=False):
        state["calls"] += 1
        assert state["locked"] is False, "embeber no puede correr dentro del lock"
        raise RuntimeError("proveedor caido")

    def track_kick():
        state["kicked"] += 1

    monkeypatch.setattr(media_store, "_lock_client", track_lock)
    monkeypatch.setattr(Session, "commit", track_commit)
    monkeypatch.setattr(knowledge_service.embeddings, "embed_sync", track_sync)
    monkeypatch.setattr(knowledge_service.embeddings, "embed", track_embed)
    monkeypatch.setattr(knowledge_service, "kick", track_kick)
    r = _subir(admin, cid, e["id"], IMG, "La fachada")
    assert r.status_code == 201, r.text
    assert state["sync_calls"] == 0          # nada de embeddings en el pedido
    assert state["calls"] == 0               # la tarea de fondo solo despierta al barredor
    assert state["kicked"] == 1
    with api.sessions() as s:
        row = s.get(KnowledgeEntry, e["id"])
        assert row.media_text == "La fachada" and row.embedding is None
    # Una ronda del barredor con proveedor sano completa el embedding que quedo NULL.
    h = hash_embeddings
    monkeypatch.setattr(knowledge_service.embeddings, "embed", real_embed)
    assert asyncio.run(knowledge_service.embed_pending(api.sessions, 5)) == (1, False)
    with api.sessions() as s:
        row = s.get(KnowledgeEntry, e["id"])
        assert row.embedding == h.vectors([knowledge_service._entry_text(row)])[0].tobytes()


# ---------- backup ----------

def test_backup_excluye_solo_line_spool_y_media(admin):
    script = Path("scripts/ops/backup.sh").read_text()
    line = next(ln for ln in script.splitlines() if "s3 sync" in ln and "--exclude" in ln)
    excludes = re.findall(r"--exclude '([^']+)'", line)
    assert excludes == ["line-spool/*", "media/*"]
