"""Migracion 0078 (imagenes y videos de las herramientas): tablas conversation_media y wa_media_uploads y
tiers.media_storage_mb (default 200 en las filas existentes). Ida y vuelta en SQLite; los indices, CHECK y
esquema coinciden con los modelos."""
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from app.db import Base

from .test_migration_0005 import _run

NOW = "2026-12-21 00:00:00"
TIER = "INSERT INTO tiers (id, name, description, created_at, updated_at) " \
       "VALUES ('t1', 'Plan', '', '2026-12-21 00:00:00', '2026-12-21 00:00:00')"


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _seed(conn):
    conn.execute(sa.text(TIER))
    conn.execute(sa.text(f"INSERT INTO clients (id, name, slug, tier_id, active, created_at, updated_at) "
                         f"VALUES ('c1', 'Acme', 'acme', 't1', 1, '{NOW}', '{NOW}')"))
    conn.execute(sa.text(f"INSERT INTO agents (id, client_id, name, slug, description, definition, version, "
                         f"created_at, updated_at) VALUES ('ag1', 'c1', 'A', 'a', '', '{{}}', 1, '{NOW}', '{NOW}')"))
    conn.execute(sa.text(
        "INSERT INTO wa_accounts (id, client_id, agent_id, phone_number_id, waba_id, display_phone_number, name, "
        "active, attendance, show_owner_messages, status, source, created_at, updated_at) "
        "VALUES ('wa1', 'c1', 'ag1', '111', 'w', '+1', '', 0, 'agent', 0, 'connected', 'manual', :now, :now)"),
        {"now": NOW})
    conn.execute(sa.text(
        "INSERT INTO conversations (id, client_id, agent_id, agent_version, channel, status, fields, messages, "
        "created_at, updated_at) VALUES ('cv1', 'c1', 'ag1', 1, 'whatsapp', 'open', '{}', '[]', :now, :now)"),
        {"now": NOW})


def test_0078_tablas_de_medios_y_media_storage_mb(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0077")
    insp = sa.inspect(engine)
    assert "conversation_media" not in insp.get_table_names()
    assert "wa_media_uploads" not in insp.get_table_names()
    assert "media_storage_mb" not in _columns(engine, "tiers")
    with engine.begin() as conn:
        _seed(conn)

    _run(engine, command.upgrade, "0078")
    insp = sa.inspect(engine)
    assert {"conversation_media", "wa_media_uploads"} <= set(insp.get_table_names())
    assert _columns(engine, "conversation_media") == {
        "id", "client_id", "conversation_id", "turn", "tool_slug", "tool_revision", "sha256", "mime", "bytes",
        "width", "height", "duration_ms", "caption", "status", "reason", "source_host", "created_at", "expires_at"}
    assert set(insp.get_pk_constraint("conversation_media")["constrained_columns"]) == {"id"}
    assert {i["name"] for i in insp.get_indexes("conversation_media")} >= {
        "ix_conversation_media_client_sha256", "ix_conversation_media_expires_at",
        "ix_conversation_media_conversation_id"}
    assert _columns(engine, "wa_media_uploads") == {"account_id", "sha256", "media_id", "uploaded_at"}
    assert set(insp.get_pk_constraint("wa_media_uploads")["constrained_columns"]) == {"account_id", "sha256"}

    with engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO conversation_media (id, client_id, conversation_id, turn, tool_slug, tool_revision, sha256, "
            "mime, bytes, width, height, duration_ms, caption, status, reason, source_host, created_at, expires_at) "
            "VALUES ('m1', 'c1', 'cv1', 1, 'fotos', 2, :sha, 'image/jpeg', 100, 10, 20, NULL, 'Foto', 'ok', NULL, "
            "'api.ejemplo.com', :now, :now)"), {"sha": "a" * 64, "now": NOW})
        conn.execute(sa.text(
            "INSERT INTO wa_media_uploads (account_id, sha256, media_id, uploaded_at) "
            "VALUES ('wa1', :sha, 'mid1', :now)"), {"sha": "a" * 64, "now": NOW})
        conn.execute(sa.text("INSERT INTO tiers (id, name, description, created_at, updated_at) "
                             "VALUES ('nuevo', 'Nuevo', '', :now, :now)"), {"now": NOW})
    # El CHECK rechaza un negativo.
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(sa.text("UPDATE tiers SET media_storage_mb = -1 WHERE id = 't1'"))
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT media_storage_mb FROM tiers WHERE id = 't1'")).scalar() == 200
        assert conn.execute(sa.text("SELECT media_storage_mb FROM tiers WHERE id = 'nuevo'")).scalar() == 200
        assert conn.execute(sa.text("SELECT COUNT(*) FROM conversation_media")).scalar() == 1
        assert conn.execute(sa.text("SELECT media_id FROM wa_media_uploads")).scalar() == "mid1"
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert [d for d in diff if "conversation_media" in repr(d) or "wa_media_uploads" in repr(d)
            or "media_storage_mb" in repr(d) or "ck_tiers_media_storage" in repr(d)] == []

    _run(engine, command.downgrade, "0077")
    insp = sa.inspect(engine)
    assert "conversation_media" not in insp.get_table_names()
    assert "wa_media_uploads" not in insp.get_table_names()
    assert "media_storage_mb" not in _columns(engine, "tiers")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT id FROM tiers WHERE id = 't1'")).scalar() == "t1"

    _run(engine, command.upgrade, "0078")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT media_storage_mb FROM tiers WHERE id = 't1'")).scalar() == 200

    # El esquema de create_all (tests) da el mismo default: un tier nuevo sin el campo queda en 200.
    created = sa.create_engine(f"sqlite:///{tmp_path}/create_all.db")
    Base.metadata.create_all(created)
    with created.begin() as conn:
        conn.execute(sa.text("INSERT INTO tiers (id, name, description, created_at, updated_at) "
                             "VALUES ('nuevo', 'Nuevo', '', :now, :now)"), {"now": NOW})
    with created.connect() as conn:
        assert conn.execute(sa.text("SELECT media_storage_mb FROM tiers WHERE id = 'nuevo'")).scalar() == 200
