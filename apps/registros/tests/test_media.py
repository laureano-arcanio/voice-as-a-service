"""Archivos por tenant: panel, contenido, API /v1, tipos, topes, cuota, aislamiento y auditoría."""
import datetime
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from registros import media
from registros.db import new_id, utcnow
from registros.models import AuditLog, MediaFile

JPEG = b"\xff\xd8\xff" + b"\x00" * 17
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 12
WEBP = b"RIFF\x10\x00\x00\x00WEBP" + b"\x00" * 8


def mp4_ftyp(major: bytes, *compatible: bytes) -> bytes:
    body = major + b"\x00\x00\x00\x00" + b"".join(compatible)
    return (len(body) + 8).to_bytes(4, "big") + b"ftyp" + body


MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8

PANEL = "/panel/api/media"
API = "/v1/media"


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def uno(make_tenant, make_user):
    tenant = make_tenant("uno")
    make_user(tenant)
    return tenant


@pytest.fixture
def dos(make_tenant, make_user):
    tenant = make_tenant("dos")
    make_user(tenant)
    return tenant


@pytest.fixture
def panel(new_client, login):
    def make(tenant, email: str = "ana@example.com"):
        c = new_client()
        r = login(c, tenant, email=email)
        assert r.status_code == 200, r.text
        return c

    return make


def upload(client, data: bytes, *, etiqueta: str = "fotos", descripcion: str = "", persona: str = "",
           content_type: str = "application/octet-stream"):
    params = {"etiqueta": etiqueta}
    if descripcion:
        params["descripcion"] = descripcion
    if persona:
        params["persona"] = persona
    return client.post(PANEL, params=params, content=data, headers={"Content-Type": content_type})


def add_media(session, tenant, *, etiqueta: str = "fotos", persona=None, descripcion: str = "foto",
              mime: str = "image/jpeg", data: bytes = JPEG, created_at=None, created_by=None) -> MediaFile:
    row = MediaFile(
        id=new_id(), tenant_id=tenant.id, etiqueta=etiqueta, person_id=persona.id if persona else None,
        descripcion=descripcion, mime=mime, bytes=len(data), data=data,
        created_at=created_at or utcnow(), created_by=created_by,
    )
    session.add(row)
    session.commit()
    return row


def _audits(session):
    session.expire_all()
    rows = list(session.scalars(select(AuditLog).where(AuditLog.action.like("media_%")).order_by(AuditLog.at)))
    session.commit()
    return rows


# --- Panel ---


def test_subir_listar_editar_y_borrar_en_el_panel(panel, uno, make_person, session):
    person = make_person(uno, "Ana Ejemplo", celular="+5493515551234")
    client = panel(uno)
    r = upload(client, PNG, etiqueta="estudios", descripcion="Radiografía", persona=person.id,
               content_type="image/jpeg")
    assert r.status_code == 201, r.text
    item = r.json()
    assert item["etiqueta"] == "estudios"
    assert item["persona_id"] == person.id and item["persona_name"] == "Ana Ejemplo"
    assert item["tipo"] == "imagen" and item["mime"] == "image/png"
    assert item["descripcion"] == "Radiografía" and item["bytes"] == len(PNG)
    assert item["url"] == f"{PANEL}/{item['id']}/content"
    assert item["created_by"] == "ana@example.com"
    assert item["created_at"].endswith("Z")

    video = upload(client, MP4, etiqueta="fotos", descripcion="Video").json()
    assert (video["tipo"], video["mime"]) == ("video", "video/mp4")

    listed = client.get(PANEL).json()["items"]
    assert [x["id"] for x in listed] == [video["id"], item["id"]]  # más nuevos primero
    assert [x["id"] for x in client.get(PANEL, params={"etiqueta": "ESTUDIOS"}).json()["items"]] == [item["id"]]
    assert [x["id"] for x in client.get(PANEL, params={"persona": person.id}).json()["items"]] == [item["id"]]
    assert [x["id"] for x in client.get(PANEL, params={"persona": "3515551234"}).json()["items"]] == [item["id"]]
    assert client.get(PANEL, params={"etiqueta": "no-existe"}).json()["items"] == []

    content = client.get(f"{PANEL}/{item['id']}/content")
    assert content.status_code == 200 and content.content == PNG
    assert content.headers["content-type"] == "image/png"
    assert content.headers["x-content-type-options"] == "nosniff"
    assert content.headers["content-security-policy"] == "sandbox"

    r = client.put(f"{PANEL}/{item['id']}", json={"descripcion": "  Nueva descripción  "})
    assert r.status_code == 200 and r.json()["descripcion"] == "Nueva descripción"
    assert client.get(PANEL).json()["items"][-1]["descripcion"] == "Nueva descripción"

    assert client.delete(f"{PANEL}/{item['id']}").status_code == 204
    assert client.get(f"{PANEL}/{item['id']}/content").status_code == 404
    assert client.put(f"{PANEL}/{item['id']}", json={"descripcion": "x"}).status_code == 404
    assert client.delete(f"{PANEL}/{item['id']}").status_code == 404
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 1


@pytest.mark.parametrize("data, mime, tipo", [
    (JPEG, "image/jpeg", "imagen"),
    (PNG, "image/png", "imagen"),
    (WEBP, "image/webp", "imagen"),
    (MP4, "video/mp4", "video"),
])
def test_tipo_por_bytes_magicos_sin_confiar_en_el_content_type(panel, uno, data, mime, tipo):
    r = upload(panel(uno), data, content_type="text/html")
    assert r.status_code == 201, r.text
    assert (r.json()["mime"], r.json()["tipo"]) == (mime, tipo)


@pytest.mark.parametrize("brand", [b"isom", b"mp41", b"mp42", b"avc1"])
def test_mp4_marcas_aceptadas(panel, uno, brand):
    data = mp4_ftyp(brand)
    r = upload(panel(uno), data)
    assert r.status_code == 201, r.text
    assert (r.json()["mime"], r.json()["tipo"]) == ("video/mp4", "video")


@pytest.mark.parametrize("brand", [b"isom", b"mp41", b"mp42", b"avc1"])
def test_mp4_marcas_compatibles_aceptadas(panel, uno, brand):
    data = mp4_ftyp(b"mmp4", b"hvc1", brand)
    r = upload(panel(uno), data)
    assert r.status_code == 201, r.text
    assert (r.json()["mime"], r.json()["tipo"]) == ("video/mp4", "video")


@pytest.mark.parametrize("brand", [b"heic", b"hvc1", b"hev1", b"qt  ", b"3gp4", b"3gp5", b"mp71"])
def test_mp4_marcas_de_otros_formatos_se_rechazan(panel, uno, session, brand):
    data = mp4_ftyp(brand)
    r = upload(panel(uno), data)
    assert r.status_code == 422
    assert "MP4 (isom, mp41, mp42, avc1)" in r.json()["detail"]
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 0
    assert _audits(session) == []


@pytest.mark.parametrize("brand", [b"heic", b"hvc1", b"hev1", b"qt  ", b"3gp4", b"3gp5", b"mp71"])
def test_mp4_marcas_compatibles_de_otros_formatos_se_rechazan(panel, uno, session, brand):
    data = mp4_ftyp(b"mmp4", brand)
    r = upload(panel(uno), data)
    assert r.status_code == 422
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 0
    assert _audits(session) == []


def test_mp4_no_lee_marcas_fuera_del_box_ftyp(panel, uno, session):
    # Box de 16 bytes: solo caben cabecera, marca principal y versión; `avc1` queda afuera.
    data = b"\x00\x00\x00\x10ftypmmp4" + b"\x00" * 4 + b"avc1"
    r = upload(panel(uno), data)
    assert r.status_code == 422
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 0


def test_mp4_la_version_no_cuenta_como_marca(panel, uno, session):
    data = b"\x00\x00\x00\x18ftypmmp4mp42" + b"\x00" * 4
    r = upload(panel(uno), data)
    assert r.status_code == 422
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 0


@pytest.mark.parametrize("data", [
    b"",
    b"<html><script>alert(1)</script></html>",
    b"GIF89a" + b"\x00" * 20,
    b"%PDF-1.7",
    b"RIFF\x10\x00\x00\x00AVI " + b"\x00" * 8,
    b"xxxxftyqisom" + b"\x00" * 20,
    b"ftyp" + b"\x00" * 20,
])
def test_tipos_falsos_se_rechazan(panel, uno, session, data):
    r = upload(panel(uno), data, content_type="image/jpeg")
    assert r.status_code == 422
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 0
    assert _audits(session) == []


def test_validaciones_de_etiqueta_descripcion_y_ficha(panel, uno, dos, make_person, session):
    client = panel(uno)
    assert upload(client, PNG, etiqueta="").status_code == 422
    assert upload(client, PNG, etiqueta="   ").status_code == 422
    assert upload(client, PNG, etiqueta="x" * 81).status_code == 422
    assert upload(client, PNG, descripcion="x" * 501).status_code == 422
    ajena = make_person(dos, "Ajena")
    baja = make_person(uno, "Baja", active=False)
    assert upload(client, PNG, persona=ajena.id).status_code == 404
    assert upload(client, PNG, persona=baja.id).status_code == 404
    assert upload(client, PNG, persona="no-es-id").status_code == 404
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 0

    created = upload(client, PNG).json()
    assert client.put(f"{PANEL}/{created['id']}", json={"descripcion": "x" * 501}).status_code == 422


def test_topes_por_archivo(panel, uno, session, monkeypatch):
    assert (media.IMAGE_MAX_BYTES, media.VIDEO_MAX_BYTES) == (5 * 1024 * 1024, 16 * 1024 * 1024)
    client = panel(uno)
    monkeypatch.setattr(media, "IMAGE_MAX_BYTES", 24)
    assert upload(client, PNG).status_code == 201
    r = upload(client, PNG + b"\x00" * 5)
    assert r.status_code == 413 and "5 MB" in r.json()["detail"]
    monkeypatch.setattr(media, "VIDEO_MAX_BYTES", 24)
    assert upload(client, MP4).status_code == 201
    r = upload(client, MP4 + b"\x00" * 5)
    assert r.status_code == 413 and "16 MB" in r.json()["detail"]
    # Corte de lectura: no se acumula un cuerpo que pasa el tope máximo de archivo.
    monkeypatch.setattr(media, "MAX_FILE_BYTES", 10)
    assert upload(client, PNG).status_code == 413
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 2


def test_cuota_por_tenant_y_liberacion_al_borrar(panel, uno, dos, session, monkeypatch):
    monkeypatch.setattr(media.settings, "media_max_mb", 7)
    assert media.quota_bytes() == 7 * 1024 * 1024
    monkeypatch.setattr(media, "quota_bytes", lambda: 25)
    client, other = panel(uno), panel(dos)
    first = upload(client, PNG)
    assert first.status_code == 201
    blocked = upload(client, PNG)
    assert blocked.status_code == 413 and "espacio" in blocked.json()["detail"]
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 1
    # Otro tenant tiene su propia cuota.
    assert upload(other, PNG).status_code == 201
    assert client.delete(f"{PANEL}/{first.json()['id']}").status_code == 204
    assert upload(client, PNG).status_code == 201


def test_cuota_simultanea_no_se_pasa(panel, uno, monkeypatch):
    monkeypatch.setattr(media, "quota_bytes", lambda: 25)
    clients = [panel(uno) for _ in range(4)]
    barrier = threading.Barrier(4)

    def call(client):
        barrier.wait()
        return upload(client, PNG).status_code

    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(call, clients))
    assert codes == [201, 413, 413, 413]


def test_panel_aislamiento_y_ids_raros(panel, uno, dos, make_person, session):
    person = make_person(uno, "Ana")
    item = upload(panel(uno), PNG, persona=person.id).json()
    other = panel(dos)
    assert other.get(PANEL).json()["items"] == []
    assert other.get(f"{PANEL}/{item['id']}/content").status_code == 404
    assert other.put(f"{PANEL}/{item['id']}", json={"descripcion": "x"}).status_code == 404
    assert other.delete(f"{PANEL}/{item['id']}").status_code == 404
    assert upload(other, PNG, persona=person.id).status_code == 404
    for bad in ("no-es-id", "a" * 200, "x%00y", "00000000-0000-0000-0000-000000000000"):
        assert other.get(f"{PANEL}/{bad}/content").status_code == 404
        assert other.delete(f"{PANEL}/{bad}").status_code == 404
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(MediaFile)) == 1


def test_auditoria_de_archivos(panel, uno, make_person, session):
    person = make_person(uno, "Ana")
    client = panel(uno)
    item = upload(client, PNG, persona=person.id, descripcion="dato secreto").json()
    client.put(f"{PANEL}/{item['id']}", json={"descripcion": "otro secreto"})
    client.put(f"{PANEL}/{item['id']}", json={"descripcion": "otro secreto"})  # sin cambio
    client.get(PANEL)
    client.get(f"{PANEL}/{item['id']}/content")
    client.delete(f"{PANEL}/{item['id']}")
    rows = _audits(session)
    assert [row.action for row in rows] == ["media_create", "media_update", "media_delete"]
    assert all(row.tenant_id == uno.id and row.user_id and row.person_id == person.id for row in rows)
    assert all(row.detail["media_id"] == item["id"] for row in rows)
    assert all("secreto" not in str(row.detail).lower() for row in rows)
    assert "PNG" not in str(rows[0].detail)


def test_la_base_rechaza_media_de_una_ficha_ajena(uno, dos, make_person, session):
    ajena = make_person(uno)
    session.add(MediaFile(
        id=new_id(), tenant_id=dos.id, etiqueta="x", person_id=ajena.id, descripcion="", mime="image/png",
        bytes=len(PNG), data=PNG, created_at=utcnow(),
    ))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


# --- API /v1 ---


def test_api_lista_filtra_y_baja_contenido(client, uno, make_tenant, make_key, make_person, session):
    person = make_person(uno, "Ana", celular="+5493515551234")
    key = make_key(uno, "read")
    base = utcnow() - datetime.timedelta(hours=1)
    rows = []
    for i in range(25):
        rows.append(add_media(
            session, uno, etiqueta="fotos" if i % 2 == 0 else "estudios",
            persona=person if i == 24 else None, descripcion=f"archivo {i}",
            mime="image/png" if i % 2 == 0 else "video/mp4", data=PNG if i % 2 == 0 else MP4,
            created_at=base + datetime.timedelta(seconds=i),
        ))
    r = client.get(API, headers=bearer(key))
    assert r.status_code == 200, r.text
    fotos = r.json()["fotos"]
    assert len(fotos) == 20  # tope 20
    assert [f["id"] for f in fotos] == [row.id for row in reversed(rows[5:])]
    assert set(fotos[0]) == {"id", "url", "tipo", "descripcion"}
    assert fotos[0] == {
        "id": rows[24].id,
        "url": f"http://registros.test/v1/media/{rows[24].id}/content",
        "tipo": "imagen",
        "descripcion": "archivo 24",
    }
    assert any(f["tipo"] == "video" for f in fotos)
    # Filtros por etiqueta (sin distinguir mayúsculas) y por ficha (id o teléfono).
    estudios = client.get(API, headers=bearer(key), params={"etiqueta": "ESTUDIOS"}).json()["fotos"]
    assert len(estudios) == 12 and all(f["id"] in {row.id for i, row in enumerate(rows) if i % 2 == 1}
                                       for f in estudios)
    assert [f["id"] for f in client.get(API, headers=bearer(key), params={"persona": person.id}).json()["fotos"]] \
        == [rows[24].id]
    assert [f["id"] for f in client.get(API, headers=bearer(key), params={"persona": "3515551234"}).json()["fotos"]] \
        == [rows[24].id]
    assert client.get(API, headers=bearer(key), params={"persona": "no-existe"}).json()["fotos"] == []
    assert client.get(API, headers=bearer(key), params={"etiqueta": "no"}).json()["fotos"] == []

    content = client.get(f"{API}/{rows[24].id}/content", headers=bearer(key))
    assert content.status_code == 200 and content.content == PNG
    assert content.headers["content-type"] == "image/png"
    assert content.headers["x-content-type-options"] == "nosniff"
    assert content.headers["content-security-policy"] == "sandbox"

    video = client.get(f"{API}/{rows[23].id}/content", headers=bearer(key))
    assert video.headers["content-type"] == "video/mp4" and video.content == MP4

    # Otro tenant no ve ni baja archivos ajenos.
    otro = make_tenant("otro")
    other_key = make_key(otro, "read")
    assert client.get(API, headers=bearer(other_key)).json()["fotos"] == []
    assert client.get(f"{API}/{rows[24].id}/content", headers=bearer(other_key)).status_code == 404
    assert client.get(f"{API}/no-es-id/content", headers=bearer(key)).status_code == 404
    assert client.get(API).status_code == 401
    assert client.get(f"{API}/{rows[24].id}/content").status_code == 401


def test_api_clave_charge_tambien_lee(client, uno, make_key, session):
    row = add_media(session, uno)
    charge = make_key(uno, "charge")
    assert [f["id"] for f in client.get(API, headers=bearer(charge)).json()["fotos"]] == [row.id]
    assert client.get(f"{API}/{row.id}/content", headers=bearer(charge)).content == JPEG
