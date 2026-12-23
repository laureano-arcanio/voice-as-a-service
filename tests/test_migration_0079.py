"""Migracion 0079 (base de conocimiento): las cinco tablas, tiers.max_knowledge_entries con seed por nombre y
sin `tsv` en SQLite. Ida y vuelta; el esquema coincide con los modelos."""
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from app.db import Base

from .test_migration_0005 import _run

NOW = "2026-12-22 00:00:00"
TIER = "INSERT INTO tiers (id, name, description, created_at, updated_at) VALUES " \
       "('tf', 'Free', '', :now, :now), ('tm', 'Mostrador', '', :now, :now), " \
       "('ts', 'Sucursal', '', :now, :now), ('tc', 'Central', '', :now, :now), " \
       "('ti', 'Interno', '', :now, :now), ('to', 'Otro', '', :now, :now)"

TABLES = {"knowledge_bases", "knowledge_entries", "knowledge_media", "knowledge_gaps",
          "knowledge_gap_conversations"}


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _seed(conn):
    conn.execute(sa.text(TIER), {"now": NOW})
    conn.execute(sa.text(f"INSERT INTO clients (id, name, slug, tier_id, active, created_at, updated_at) "
                         f"VALUES ('c1', 'Acme', 'acme', 'tm', 1, '{NOW}', '{NOW}')"))
    conn.execute(sa.text(f"INSERT INTO agents (id, client_id, name, slug, description, definition, version, "
                         f"created_at, updated_at) VALUES ('ag1', 'c1', 'A', 'a', '', '{{}}', 1, '{NOW}', '{NOW}')"))
    conn.execute(sa.text(
        "INSERT INTO conversations (id, client_id, agent_id, agent_version, channel, status, fields, messages, "
        "created_at, updated_at) VALUES ('cv1', 'c1', 'ag1', 1, 'whatsapp', 'open', '{}', '[]', :now, :now)"),
        {"now": NOW})


def test_0079_tablas_de_conocimiento_y_tope_por_plan(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0078")
    insp = sa.inspect(engine)
    assert not (TABLES & set(insp.get_table_names()))
    assert "max_knowledge_entries" not in _columns(engine, "tiers")
    with engine.begin() as conn:
        _seed(conn)

    _run(engine, command.upgrade, "0079")
    insp = sa.inspect(engine)
    assert TABLES <= set(insp.get_table_names())
    assert _columns(engine, "knowledge_bases") == {
        "id", "created_at", "updated_at", "client_id", "slug", "name", "description", "revision"}
    assert _columns(engine, "knowledge_entries") == {
        "id", "created_at", "updated_at", "base_id", "client_id", "title", "content", "enabled", "source",
        "media_text", "embedding", "embedding_model", "updated_by"}
    assert _columns(engine, "knowledge_media") == {
        "id", "created_at", "updated_at", "client_id", "entry_id", "sha256", "mime", "bytes", "width", "height",
        "duration_ms", "description", "position"}
    assert _columns(engine, "knowledge_gaps") == {
        "id", "created_at", "updated_at", "client_id", "agent_id", "base_id", "question", "question_norm",
        "team_answer", "occurrences", "last_seen_at", "status", "entry_id", "similar_entry_id", "embedding",
        "embedding_model"}
    assert _columns(engine, "knowledge_gap_conversations") == {
        "id", "gap_id", "conversation_id", "excerpt", "created_at"}
    assert set(insp.get_pk_constraint("knowledge_bases")["constrained_columns"]) == {"id"}
    assert {i["name"] for i in insp.get_indexes("knowledge_media")} >= {
        "ix_knowledge_media_client_id", "ix_knowledge_media_client_sha256", "ix_knowledge_media_entry_id"}
    assert "uq_knowledge_bases_client_slug" in {c["name"] for c in insp.get_unique_constraints("knowledge_bases")}

    with engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO knowledge_bases (id, client_id, slug, name, description, revision, created_at, updated_at) "
            "VALUES ('b1', 'c1', 'precios', 'Precios', 'Lista de precios', 1, :now, :now)"), {"now": NOW})
        conn.execute(sa.text(
            "INSERT INTO knowledge_entries (id, base_id, client_id, title, content, enabled, source, media_text, "
            "embedding, embedding_model, updated_by, created_at, updated_at) "
            "VALUES ('e1', 'b1', 'c1', 'Horario', 'De 9 a 18', 1, 'manual', '', :emb, 'bge-m3', NULL, :now, :now)"),
            {"emb": b"\x00\x00\x80\x3f", "now": NOW})
        conn.execute(sa.text(
            "INSERT INTO knowledge_media (id, client_id, entry_id, sha256, mime, bytes, width, height, duration_ms, "
            "description, position, created_at, updated_at) "
            "VALUES ('m1', 'c1', 'e1', :sha, 'image/jpeg', 100, 10, 20, NULL, 'Fachada', 0, :now, :now)"),
            {"sha": "a" * 64, "now": NOW})
        conn.execute(sa.text(
            "INSERT INTO knowledge_gaps (id, client_id, agent_id, base_id, question, question_norm, team_answer, "
            "occurrences, last_seen_at, status, entry_id, similar_entry_id, embedding, embedding_model, created_at, "
            "updated_at) VALUES ('g1', 'c1', 'ag1', 'b1', '¿Abren el 24?', 'abren el 24', 'No', 2, :now, 'pending', "
            "'e1', NULL, NULL, NULL, :now, :now)"), {"now": NOW})
        conn.execute(sa.text(
            "INSERT INTO knowledge_gap_conversations (id, gap_id, conversation_id, excerpt, created_at) "
            "VALUES ('gc1', 'g1', 'cv1', '¿Abren el 24?', :now)"), {"now": NOW})
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT embedding FROM knowledge_entries WHERE id = 'e1'")).scalar() == b"\x00\x00\x80\x3f"
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'tf'")).scalar() == 0
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'tm'")).scalar() == 10
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'ts'")).scalar() == 50
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'tc'")).scalar() == 100
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'ti'")).scalar() is None
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'to'")).scalar() == 0
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    touched = [d for d in diff if any(t in repr(d) for t in TABLES) or "max_knowledge_entries" in repr(d)
               or "ck_tiers_knowledge_entries" in repr(d)]
    # 0080 agrega answered_at (huecos), knowledge_search_minutes y alarga embedding_model a 255.
    touched = [d for d in touched if "answered_at" not in repr(d) and "knowledge_search_minutes" not in repr(d)
               and not ("modify_type" in repr(d) and "'embedding_model'" in repr(d))]
    assert touched == []

    for sql in ("UPDATE tiers SET max_knowledge_entries = -1 WHERE id = 'tm'",
                "UPDATE knowledge_entries SET source = 'otro' WHERE id = 'e1'",
                "UPDATE knowledge_gaps SET status = 'otro' WHERE id = 'g1'"):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(sa.text(sql))

    _run(engine, command.downgrade, "0078")
    insp = sa.inspect(engine)
    assert not (TABLES & set(insp.get_table_names()))
    assert "max_knowledge_entries" not in _columns(engine, "tiers")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT id FROM tiers WHERE id = 'tf'")).scalar() == "tf"

    _run(engine, command.upgrade, "0079")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'tm'")).scalar() == 10

    # El esquema de create_all (tests) da el mismo default: un tier nuevo sin el campo queda en 0.
    created = sa.create_engine(f"sqlite:///{tmp_path}/create_all.db")
    Base.metadata.create_all(created)
    with created.begin() as conn:
        conn.execute(sa.text("INSERT INTO tiers (id, name, description, created_at, updated_at) "
                             "VALUES ('nuevo', 'Nuevo', '', :now, :now)"), {"now": NOW})
    with created.connect() as conn:
        assert conn.execute(sa.text("SELECT max_knowledge_entries FROM tiers WHERE id = 'nuevo'")).scalar() == 0
