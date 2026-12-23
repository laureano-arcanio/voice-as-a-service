"""Guardado, cuota, vencimiento y barrido de los medios de las herramientas (app/services/media_store.py):
dedupe por sha256, cuota 0/NULL y ajuste por cliente, sin disco, aislamiento entre clientes, dos escritores
del mismo sha y barrido con gracia de mtime."""
import asyncio
import datetime
import hashlib
import logging
import os
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker

from app.db import utcnow
from app.models import (
    Client,
    ClientLimitAdjustment,
    ConversationMedia,
    ConversationRow,
    Tier,
    WaMediaUpload,
)
from app.services import media_store
from app.tools import media as M
from app.services.media_store import StoreSink

SPEC = SimpleNamespace(slug="fotos", revision=3)


def setup_client(sessions, slug="acme", media_storage_mb=200):
    with sessions() as s:
        tier = Tier(name=f"tier-{slug}", unified_minutes=False, media_storage_mb=media_storage_mb)
        s.add(tier)
        s.flush()
        client = Client(name=slug.title(), slug=slug, tier_id=tier.id)
        s.add(client)
        s.flush()
        conv = ConversationRow(id=str(uuid.uuid4()), client_id=client.id, status="active",
                               fields={}, messages=[], progress={})
        s.add(conv)
        s.commit()
        return client.id, conv.id


def good_item(data: bytes, caption: str = "Una foto", **extra) -> M.MediaItem:
    return M.MediaItem(tipo=M.IMAGE, tipo_declarado=M.IMAGE, descripcion=caption[:200], caption=caption,
                       host="cdn.example.com", data=data, mime=extra.pop("mime", "image/jpeg"),
                       ext=extra.pop("ext", "jpg"), sha256=hashlib.sha256(data).hexdigest(),
                       width=10, height=20, **extra)


async def test_save_writes_file_and_row_and_isolates_clients(sessions, monkeypatch):
    client_id, conv_id = setup_client(sessions, slug="a")
    other_id, _ = setup_client(sessions, slug="b")
    sink = StoreSink(sessions, client_id, conv_id, turn=2)
    data = b"\xff\xd8\xff" + b"foto" * 100

    state = await sink.save(SPEC, good_item(data, caption="La fachada"))

    assert state == M.STATE_SENT and len(sink.media_ids) == 1
    with sessions() as s:
        row = media_store.get(s, client_id, sink.media_ids[0])
        assert row is not None
        assert (row.client_id, row.conversation_id, row.turn) == (client_id, conv_id, 2)
        assert (row.tool_slug, row.tool_revision) == ("fotos", 3)
        assert (row.sha256, row.mime, row.bytes, row.width, row.height) == (
            hashlib.sha256(data).hexdigest(), "image/jpeg", len(data), 10, 20)
        assert (row.caption, row.status, row.reason, row.source_host) == ("La fachada", "ok", None, "cdn.example.com")
        assert row.expires_at - row.created_at == datetime.timedelta(days=media_store.EXPIRES_DAYS)
        path = media_store.path_of(row)
        # Aislamiento: el otro cliente no ve ni puede cambiar la fila.
        assert media_store.get(s, other_id, row.id) is None
        assert media_store.set_status(s, other_id, row.id, "enviado") is None
        s.commit()
        assert media_store.get(s, client_id, row.id).status == "ok"
        assert media_store.live(row) and path.read_bytes() == data
        # Estado para el envio (T5): sin commit en set_status.
        media_store.set_status(s, client_id, row.id, "fallido", reason="error de Meta")
        s.commit()
        changed = media_store.get(s, client_id, row.id)
    assert (changed.status, changed.reason) == ("fallido", "error de Meta")
    assert path.parent == media_store.media_root() / client_id


async def test_rejected_item_has_row_without_file(sessions):
    client_id, conv_id = setup_client(sessions)
    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    item = M.MediaItem(tipo_declarado=M.IMAGE, descripcion="Mala", caption="Mala", host="cdn.example.com",
                       reason=M.REASON_INVALID)

    state = await sink.save(SPEC, item)

    assert state == M.failed(M.REASON_INVALID) and sink.media_ids == []
    with sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert len(rows) == 1
    row = rows[0]
    assert (row.status, row.reason, row.sha256, row.mime, row.bytes) == ("rechazado", M.REASON_INVALID, None,
                                                                        None, None)
    with pytest.raises(ValueError):
        media_store.path_of(row)
    assert not media_store.media_root().exists()


async def test_quota_dedupes_by_sha256_and_rewrites_file(sessions):
    client_id, conv_id = setup_client(sessions, media_storage_mb=1)     # 1 MB
    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    data_a = b"a" * 600_000
    data_b = b"b" * 600_000

    assert await sink.save(SPEC, good_item(data_a)) == M.STATE_SENT
    # El segundo sha no entra: se registra rechazado y no deja archivo.
    assert await sink.save(SPEC, good_item(data_b)) == M.failed(M.REASON_NO_SPACE)
    with sessions() as s:
        assert media_store.used_bytes(s, client_id) == 600_000
        first = media_store.get(s, client_id, sink.media_ids[0])
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert sorted(r.status for r in rows) == ["ok", "rechazado"]
    rejected = next(r for r in rows if r.status == "rechazado")
    assert rejected.reason == M.REASON_NO_SPACE and rejected.sha256 is None
    assert [p.name for p in (media_store.media_root() / client_id).iterdir()] == [media_store.path_of(first).name]

    # El mismo sha en otro turno no suma cuota y renueva el mtime del archivo (por temporal + os.replace).
    path = media_store.path_of(first)
    old = path.stat().st_mtime - 7200
    os.utime(path, (old, old))
    sink2 = StoreSink(sessions, client_id, conv_id, turn=2)
    assert await sink2.save(SPEC, good_item(data_a)) == M.STATE_SENT
    with sessions() as s:
        assert media_store.used_bytes(s, client_id) == 600_000
    assert path.stat().st_mtime > old


async def test_full_quota_without_carry_cuts_before_download(sessions):
    """Con la cuota llena y sin carry_media, `admit` corta antes de descargar."""
    client_id, conv_id = setup_client(sessions, media_storage_mb=1)
    saved = b"a" * media_store.MB      # llena la cuota exacta
    first = StoreSink(sessions, client_id, conv_id, turn=1)
    assert first.admit(1) == (1, None)
    assert await first.save(SPEC, good_item(saved)) == M.STATE_SENT

    second = StoreSink(sessions, client_id, conv_id, turn=2)
    assert second.admit(2) == (0, M.REASON_NO_SPACE)


async def test_full_quota_with_carry_admits_and_reuses_only_carried(sessions):
    """Con la cuota llena y carry_media, `admit` deja descargar para deduplicar por sha256; `save` reutiliza
    el medio llevado sin reservar ni sumar fila y rechaza lo nuevo sin espacio."""
    client_id, conv_id = setup_client(sessions, media_storage_mb=1)
    saved = b"a" * media_store.MB
    first = StoreSink(sessions, client_id, conv_id, turn=1)
    assert await first.save(SPEC, good_item(saved)) == M.STATE_SENT
    carried = carried_for(sessions, client_id, first.media_ids)

    second = StoreSink(sessions, client_id, conv_id, turn=2, carried=carried)
    assert second.admit(2) == (2, None)
    assert await second.save(SPEC, good_item(saved)) == M.STATE_SENT
    assert await second.save(SPEC, good_item(b"b" * 1000)) == M.failed(M.REASON_NO_SPACE)
    assert second.media_ids == first.media_ids

    with sessions() as s:
        assert media_store.used_bytes(s, client_id) == media_store.MB
        rows = list(s.scalars(select(ConversationMedia).order_by(ConversationMedia.created_at)).all())
    assert [r.status for r in rows] == ["ok", "rechazado"]
    assert rows[-1].reason == M.REASON_NO_SPACE and rows[-1].sha256 is None


async def test_batch_respects_quota_bytes(sessions):
    """Un lote admitido entero no pasa el tope de bytes: entran los que caben y el resto queda sin espacio."""
    client_id, conv_id = setup_client(sessions, media_storage_mb=1)
    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    assert sink.admit(3) == (3, None)
    assert await sink.save(SPEC, good_item(b"a" * 600_000)) == M.STATE_SENT
    assert await sink.save(SPEC, good_item(b"b" * 600_000)) == M.failed(M.REASON_NO_SPACE)
    assert await sink.save(SPEC, good_item(b"c" * 500_000)) == M.failed(M.REASON_NO_SPACE)
    with sessions() as s:
        assert media_store.used_bytes(s, client_id) == 600_000
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert sorted(r.status for r in rows) == ["ok", "rechazado", "rechazado"]
    assert len(sink.media_ids) == 1


def carried_for(sessions, client_id: str, ids: list[str]) -> dict[str, str]:
    with sessions() as s:
        rows = s.execute(select(ConversationMedia.id, ConversationMedia.sha256).where(
            ConversationMedia.client_id == client_id, ConversationMedia.id.in_(ids))).all()
    return {sha: media_id for media_id, sha in rows}


async def test_carry_media_reuses_carried_ids_and_only_reserves_new(sessions):
    """El turno rehecho con carry [A,B,C] que devuelve [A,B,C,D,E]: A,B,C reutilizan su id sin reservar; D y E
    reservan los dos cupos libres. El modelo recibe "se envía" en los cinco y no se duplican filas."""
    client_id, conv_id = setup_client(sessions)
    first = StoreSink(sessions, client_id, conv_id, turn=1)
    data = {k: k.encode() * 100 for k in "ABC"}
    assert [await first.save(SPEC, good_item(data[k])) for k in "ABC"] == [M.STATE_SENT] * 3
    carried = carried_for(sessions, client_id, first.media_ids)

    second = StoreSink(sessions, client_id, conv_id, turn=2, carried=carried)
    all_data = {**data, "D": b"D" * 100, "E": b"E" * 100}
    assert second.admit(5) == (5, None)
    states = [await second.save(SPEC, good_item(all_data[k])) for k in "ABCDE"]

    assert states == [M.STATE_SENT] * 5
    assert second.media_ids[:3] == first.media_ids
    assert len(second.media_ids) == 5 and len(set(second.media_ids)) == 5
    with sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert len(rows) == 5 and {r.status for r in rows} == {"ok"}
    assert {r.sha256 for r in rows} == {hashlib.sha256(d).hexdigest() for d in all_data.values()}


async def test_carry_of_five_with_same_list_sends_all_without_limit(sessions):
    """Con 5 medios llevados y la herramienta devolviendo los mismos 5, ninguno queda con tope de 5."""
    client_id, conv_id = setup_client(sessions)
    first = StoreSink(sessions, client_id, conv_id, turn=1)
    data = {k: k.encode() * 100 for k in "ABCDE"}
    assert [await first.save(SPEC, good_item(data[k])) for k in "ABCDE"] == [M.STATE_SENT] * 5
    carried = carried_for(sessions, client_id, first.media_ids)

    second = StoreSink(sessions, client_id, conv_id, turn=2, carried=carried)
    assert second.admit(5) == (5, None)
    states = [await second.save(SPEC, good_item(data[k])) for k in "ABCDE"]

    assert states == [M.STATE_SENT] * 5
    assert second.media_ids == first.media_ids
    with sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert len(rows) == 5 and {r.status for r in rows} == {"ok"}


async def test_quota_zero_is_not_included_and_null_is_unlimited(sessions):
    zero_id, zero_conv = setup_client(sessions, slug="zero", media_storage_mb=0)
    sink = StoreSink(sessions, zero_id, zero_conv, turn=1)
    assert sink.admit(2) == (0, M.REASON_PLAN)
    item = good_item(b"z" * 100)
    item.reason = M.REASON_PLAN       # media.apply marca asi los no admitidos
    assert await sink.save(SPEC, item) == M.failed(M.REASON_PLAN)
    assert not media_store.media_root().exists() or not any(media_store.media_root().rglob("*.jpg"))

    free_id, free_conv = setup_client(sessions, slug="free", media_storage_mb=None)
    sink2 = StoreSink(sessions, free_id, free_conv, turn=1)
    assert sink2.admit(2) == (2, None)
    assert await sink2.save(SPEC, good_item(b"x" * 2_000_000)) == M.STATE_SENT


async def test_client_adjustment_applies_to_quota(sessions):
    client_id, conv_id = setup_client(sessions, media_storage_mb=0)
    with sessions() as s:
        s.add(ClientLimitAdjustment(id=str(uuid.uuid4()), client_id=client_id, field="media_storage_mb",
                                    mode="set", value=1, created_at=utcnow()))
        s.commit()
    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    assert sink.admit(2) == (2, None)
    assert await sink.save(SPEC, good_item(b"a" * 600_000)) == M.STATE_SENT
    assert await sink.save(SPEC, good_item(b"b" * 600_000)) == M.failed(M.REASON_NO_SPACE)


async def test_no_disk_space_rejects_before_download(sessions, monkeypatch):
    client_id, conv_id = setup_client(sessions)
    monkeypatch.setattr(media_store.api_content, "has_room", lambda: False)
    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    assert sink.admit(2) == (0, M.REASON_NO_SPACE)
    item = good_item(b"a" * 100)
    item.reason = M.REASON_NO_SPACE
    assert await sink.save(SPEC, item) == M.failed(M.REASON_NO_SPACE)
    assert not media_store.media_root().exists()


def test_turn_cap_is_five_reserved_without_await(sessions):
    client_id, conv_id = setup_client(sessions)
    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    assert sink.admit(4) == (4, None)
    assert sink.admit(3) == (1, M.REASON_LIMIT)     # otra llamada en paralelo: solo queda 1 lugar
    assert sink.admit(2) == (0, M.REASON_LIMIT)


async def test_two_writers_of_the_same_sha(sessions):
    client_id, conv_id = setup_client(sessions)
    data = b"mismo" * 100
    sink1 = StoreSink(sessions, client_id, conv_id, turn=1)
    sink2 = StoreSink(sessions, client_id, conv_id, turn=1)

    states = await asyncio.gather(sink1.save(SPEC, good_item(data)), sink2.save(SPEC, good_item(data)))

    assert states == [M.STATE_SENT, M.STATE_SENT]
    with sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
        assert len(rows) == 2 and media_store.used_bytes(s, client_id) == len(data)
        path = media_store.path_of(rows[0])
    assert path.read_bytes() == data
    assert [p.name for p in path.parent.iterdir()] == [path.name]     # sin temporales


def test_sweep_removes_expired_orphans_and_empty_folders(sessions):
    now = utcnow()
    client_id, conv_id = setup_client(sessions, slug="a")
    gone_id, _ = setup_client(sessions, slug="gone")
    root = media_store.media_root()

    def old_epoch(hours: float) -> float:
        return (now - datetime.timedelta(hours=hours)).replace(tzinfo=datetime.UTC).timestamp()

    def add_row(client, conv, data, *, expires_at, mtime_hours, status="ok"):
        sha = hashlib.sha256(data).hexdigest()
        path = media_store._write_file(media_store.media_root(), client, sha, "jpg", data)
        os.utime(path, (old_epoch(mtime_hours), old_epoch(mtime_hours)))
        with sessions() as s:
            s.add(ConversationMedia(id=str(uuid.uuid4()), client_id=client, conversation_id=conv, turn=1,
                                    tool_slug="fotos", tool_revision=1, sha256=sha, mime="image/jpeg",
                                    bytes=len(data), status=status, reason=None, source_host="h",
                                    created_at=now - datetime.timedelta(days=31), expires_at=expires_at))
            s.commit()
        return path

    live_path = add_row(client_id, conv_id, b"viva", expires_at=now + datetime.timedelta(days=5), mtime_hours=2)
    expired_old = add_row(client_id, conv_id, b"vencida-vieja", expires_at=now - datetime.timedelta(minutes=1),
                          mtime_hours=2)
    expired_fresh = add_row(client_id, conv_id, b"vencida-nueva", expires_at=now - datetime.timedelta(minutes=1),
                            mtime_hours=0.1)       # gracia de 1 h: el archivo queda hasta el proximo barrido
    orphan_old = media_store._write_file(media_store.media_root(), client_id, hashlib.sha256(b"huerfano-viejo").hexdigest(), "jpg",
                                         b"huerfano-viejo")
    os.utime(orphan_old, (old_epoch(2), old_epoch(2)))
    orphan_fresh = media_store._write_file(media_store.media_root(), client_id, hashlib.sha256(b"huerfano-nuevo").hexdigest(), "jpg",
                                           b"huerfano-nuevo")
    os.utime(orphan_fresh, (old_epoch(0.1), old_epoch(0.1)))
    gone_path = media_store._write_file(media_store.media_root(), gone_id, hashlib.sha256(b"sin-filas").hexdigest(), "jpg", b"sin-filas")
    os.utime(gone_path, (old_epoch(2), old_epoch(2)))

    expired, uploads, files = media_store.sweep(sessions, now=now)

    assert (expired, uploads, files) == (2, 0, 3)
    assert live_path.exists() and expired_fresh.exists() and orphan_fresh.exists()
    assert not expired_old.exists() and not orphan_old.exists()
    assert not (root / gone_id).exists()            # carpeta sin filas, vacia: se saca
    assert (root / client_id).is_dir()
    with sessions() as s:
        left = list(s.scalars(select(ConversationMedia)).all())
    assert [r.sha256 for r in left] == [hashlib.sha256(b"viva").hexdigest()]


def test_sweep_does_not_delete_a_file_saved_during_the_race(sessions, monkeypatch):
    client_id, conv_id = setup_client(sessions)
    now = utcnow()
    data = b"nuevo" * 100
    sha = hashlib.sha256(data).hexdigest()
    target = media_store._write_file(media_store.media_root(), client_id, sha, "jpg", b"viejo-huerfano")
    old_epoch = (now - datetime.timedelta(hours=2)).replace(tzinfo=datetime.UTC).timestamp()
    os.utime(target, (old_epoch, old_epoch))

    sink = StoreSink(sessions, client_id, conv_id, turn=1)
    original_is_file, original_stat = Path.is_file, Path.stat
    armed = fired = False

    def is_file(self, *args, **kwargs):
        nonlocal armed
        result = original_is_file(self, *args, **kwargs)
        if self == target and result:
            armed = True
        return result

    def stat(self, *args, **kwargs):
        nonlocal fired
        result = original_stat(self, *args, **kwargs)
        if armed and not fired and self == target:
            # Simula el guardado que entra justo despues del stat y antes del unlink.
            fired = True
            assert sink._save(SPEC, good_item(data)) == M.STATE_SENT
        return result

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(Path, "stat", stat)

    expired, uploads, files = media_store.sweep(sessions, now=now)

    assert (expired, uploads, files) == (0, 0, 0)
    assert target.exists() and target.read_bytes() == data
    with sessions() as s:
        live = media_store.get(s, client_id, sink.media_ids[0])
        assert media_store.live(live) and live.sha256 == sha


def test_sweep_purges_old_wa_media_uploads(sessions):
    _, _ = setup_client(sessions)
    now = utcnow()
    with sessions() as s:
        s.add_all([
            WaMediaUpload(account_id="acc-1", sha256="a" * 64, media_id="vieja",
                          uploaded_at=now - datetime.timedelta(days=26)),
            WaMediaUpload(account_id="acc-1", sha256="b" * 64, media_id="limite",
                          uploaded_at=now - datetime.timedelta(days=25)),
            WaMediaUpload(account_id="acc-1", sha256="c" * 64, media_id="nueva",
                          uploaded_at=now - datetime.timedelta(days=24)),
        ])
        s.commit()

    expirados, uploads, files = media_store.sweep(sessions, now=now)

    assert (expirados, uploads, files) == (0, 2, 0)
    with sessions() as s:
        left = list(s.scalars(select(WaMediaUpload)).all())
    assert [r.media_id for r in left] == ["nueva"]


async def test_sweep_loop_logs_expired_media_and_uploads_separately(monkeypatch, caplog):
    calls = {"n": 0}

    async def stop(_interval):
        calls["n"] += 1
        if calls["n"] > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(media_store.asyncio, "sleep", stop)
    monkeypatch.setattr(media_store, "sweep", lambda: (1, 2, 3))
    with caplog.at_level(logging.INFO):
        with pytest.raises(asyncio.CancelledError):
            await media_store.media_sweep_loop()
    assert "1 medios vencidos" in caplog.text
    assert "2 filas de wa_media_uploads" in caplog.text
    assert "3 archivos" in caplog.text


def test_write_file_retries_once_when_the_directory_disappears(sessions, monkeypatch):
    """Si el barrido borra la carpeta entre el mkdir y el open, _write_file la recrea y escribe."""
    client_id, _ = setup_client(sessions)
    original_mkdir = Path.mkdir
    removed = {"done": False}

    def mkdir(self, *args, **kwargs):
        original_mkdir(self, *args, **kwargs)
        if not removed["done"] and self.parent == media_store.media_root():
            removed["done"] = True
            self.rmdir()

    monkeypatch.setattr(Path, "mkdir", mkdir)
    sha = hashlib.sha256(b"foto").hexdigest()
    path = media_store._write_file(media_store.media_root(), client_id, sha, "jpg", b"foto")
    assert path.read_bytes() == b"foto" and path.parent.is_dir()


def test_sweep_removes_empty_directory_inside_lock_before_commit(sessions, monkeypatch):
    """La carpeta vacia se saca con el advisory lock tomado y antes del commit."""
    client_id, _ = setup_client(sessions)
    directory = media_store.client_dir(client_id)
    directory.mkdir(parents=True)
    events: list[str] = []
    original_lock = media_store._lock_client
    original_rmdir = Path.rmdir

    def lock(s, key):
        events.append("lock")
        original_lock(s, key)

    def rmdir(self, *args, **kwargs):
        events.append("rmdir")
        return original_rmdir(self, *args, **kwargs)

    class TrackedSession(OrmSession):
        def commit(self):
            events.append("commit")
            return super().commit()

    spy = sessionmaker(bind=sessions.kw["bind"], expire_on_commit=False, class_=TrackedSession)
    monkeypatch.setattr(media_store, "_lock_client", lock)
    monkeypatch.setattr(Path, "rmdir", rmdir)

    media_store.sweep(spy, now=utcnow())

    assert events == ["commit", "lock", "rmdir", "commit"]
    assert not directory.exists()


def test_path_validation_and_live():
    good = SimpleNamespace(client_id=str(uuid.uuid4()), sha256="a" * 64, mime="image/jpeg")
    assert media_store.path_of(good).name == "a" * 64 + ".jpg"
    for bad in (
        SimpleNamespace(client_id="../etc", sha256="a" * 64, mime="image/jpeg"),
        SimpleNamespace(client_id=str(uuid.uuid4()), sha256="z" * 64, mime="image/jpeg"),
        SimpleNamespace(client_id=str(uuid.uuid4()), sha256="a" * 64, mime="application/pdf"),
        SimpleNamespace(client_id=str(uuid.uuid4()), sha256=None, mime="image/jpeg"),
    ):
        with pytest.raises(ValueError):
            media_store.path_of(bad)
    with pytest.raises(ValueError):
        media_store.client_dir("../otro")
    row = SimpleNamespace(status="rechazado", expires_at=utcnow() + datetime.timedelta(days=1))
    assert not media_store.live(row)
    row = SimpleNamespace(status="enviado", expires_at=utcnow() - datetime.timedelta(minutes=1))
    assert not media_store.live(row)
    row = SimpleNamespace(status="enviado", expires_at=utcnow() + datetime.timedelta(days=1))
    assert media_store.live(row)
