"""Migracion 0080 (embeddings con el catalogo de Atentina): `inference_models.task` y `query_prefix`, indice
unico parcial por `task`, `knowledge_gaps.answered_at`, `embedding_model` a 255 y `knowledge_search_minutes`.
Ida y vuelta en SQLite; el esquema coincide con los modelos."""
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _run

SERVER = ("INSERT INTO inference_servers (id, name, kind, base_url, last4, affinity, retries, timeout, enabled, "
          "created_at, updated_at) VALUES ('s1', 'x', 'openai_compatible', 'http://x/v1', '', false, 0, 30, "
          "true, '2026-12-15 00:00:00', '2026-12-15 00:00:00')")
CHAT_MODEL = ("INSERT INTO inference_models (id, slug, label, description, server_id, model, reasoning, params, "
              "defaults, thinking_defaults, is_default, enabled, last_test_detail, created_at, updated_at) "
              "VALUES ('m1', 'chat', 'Chat', '', 's1', 'org/chat', 'none', '[]', '{}', '{}', 1, 1, '', "
              "'2026-12-15 00:00:00', '2026-12-15 00:00:00')")
EMBEDDING_MODEL = ("INSERT INTO inference_models (id, slug, label, description, server_id, model, task, "
                   "query_prefix, reasoning, params, defaults, thinking_defaults, is_default, enabled, "
                   "last_test_detail, created_at, updated_at) VALUES ('m2', 'emb', 'Emb', '', 's1', 'org/emb', "
                   "'embedding', 'Instr: x\\nQuery: ', 'none', '[]', '{}', '{}', 1, 1, '', "
                   "'2026-12-15 00:00:00', '2026-12-15 00:00:00')")
GAP = ("INSERT INTO knowledge_gaps (id, created_at, updated_at, client_id, question, question_norm, occurrences, "
       "last_seen_at, status) VALUES ('g1', '2026-12-19 00:00:00', '2026-12-20 10:00:00', 'c1', '¿Horario?', "
       "'horario', 1, '2026-12-20 10:00:00', '{}')")
LONG = "atentina:" + "x" * 180 + ":" + "y" * 13      # 202 caracteres: la huella no entra en 100


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _diff(engine):
    """Los cambios que tocan las tablas de 0080 (SQLite recrea tablas en batch y pierde FKs ajenas sin nombre)."""
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    names = ("inference_models", "knowledge_gaps", "knowledge_entries", "knowledge_search_minutes")
    return [d for d in diff if any(n in repr(d) for n in names)]


def test_0080_catalogo_de_embeddings(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0079")
    assert "task" not in _columns(engine, "inference_models")
    assert "answered_at" not in _columns(engine, "knowledge_gaps")
    assert "knowledge_search_minutes" not in sa.inspect(engine).get_table_names()
    with engine.begin() as conn:
        conn.execute(sa.text(SERVER))
        conn.execute(sa.text(CHAT_MODEL))
        conn.execute(sa.text(GAP.format("answered")))
        conn.execute(sa.text(GAP.format("pending").replace("'g1'", "'g2'")))

    _run(engine, command.upgrade, "0080")
    insp = sa.inspect(engine)
    assert {"task", "query_prefix"} <= _columns(engine, "inference_models")
    assert "answered_at" in _columns(engine, "knowledge_gaps")
    assert "knowledge_search_minutes" in insp.get_table_names()
    assert set(insp.get_pk_constraint("knowledge_search_minutes")["constrained_columns"]) == {"minute", "source"}
    with engine.connect() as conn:
        chat = conn.execute(sa.text("SELECT task, query_prefix FROM inference_models WHERE id = 'm1'")).one()
        assert tuple(chat) == ("chat", "")
        # Los `answered` que ya habia toman su updated_at; los pending quedan en NULL.
        answered = conn.execute(sa.text("SELECT answered_at FROM knowledge_gaps WHERE id = 'g1'")).scalar()
        assert str(answered).startswith("2026-12-20 10:00:00")
        assert conn.execute(sa.text("SELECT answered_at FROM knowledge_gaps WHERE id = 'g2'")).scalar() is None
    # Un default de cada tipo (el parcial es por task) y el largo nuevo de embedding_model (255).
    with engine.begin() as conn:
        conn.execute(sa.text(EMBEDDING_MODEL))
        conn.execute(sa.text(
            "INSERT INTO knowledge_entries (id, created_at, updated_at, base_id, client_id, title, "
            "embedding_model) VALUES ('e1', '2026-12-15 00:00:00', '2026-12-15 00:00:00', 'b1', 'c1', 'T', :m)"),
            {"m": LONG})
        conn.execute(sa.text("INSERT INTO knowledge_search_minutes (minute, source, ok, failed) "
                             "VALUES ('2026-12-15 00:00:00', 'atentina', 2, 1)"))
    # Otro default de embeddings en la misma task no entra; una task invalida o un source invalido tampoco.
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(sa.text(EMBEDDING_MODEL.replace("'m2'", "'m3'").replace("'emb'", "'emb3'")))
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(sa.text(EMBEDDING_MODEL.replace("'m2'", "'m4'").replace("'emb'", "'emb4'")
                                 .replace("'embedding'", "'otro'").replace(", 1, 1,", ", 0, 1,")))
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(sa.text("INSERT INTO knowledge_search_minutes (minute, source, ok, failed) "
                                 "VALUES ('2026-12-15 00:01:00', 'otro', 0, 0)"))
    assert _diff(engine) == []

    _run(engine, command.downgrade, "0079")
    insp = sa.inspect(engine)
    assert "task" not in _columns(engine, "inference_models")
    assert "query_prefix" not in _columns(engine, "inference_models")
    assert "answered_at" not in _columns(engine, "knowledge_gaps")
    assert "knowledge_search_minutes" not in insp.get_table_names()
    with engine.connect() as conn:
        # Los modelos de embeddings se borran; el de chat queda.
        assert conn.execute(sa.text("SELECT slug FROM inference_models")).scalars().all() == ["chat"]
        assert conn.execute(sa.text("SELECT id FROM knowledge_gaps")).scalars().all() == ["g1", "g2"]
    # La vuelta deja el indice viejo (un solo default en toda la tabla) y se puede volver a subir.
    with engine.begin() as conn:
        conn.execute(sa.text(CHAT_MODEL.replace("'m1'", "'m2'").replace("'chat'", "'chat2'")
                             .replace("', 1, 1,", "', 0, 1,")))
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(sa.text(CHAT_MODEL.replace("'m1'", "'m3'").replace("'chat'", "'chat3'")))
    _run(engine, command.upgrade, "0080")
    assert _diff(engine) == []
