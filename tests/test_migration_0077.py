"""Migracion 0077 (archivar una cuenta de WhatsApp): wa_accounts.archived_at y phone_number_id unico solo entre las
no archivadas. Ida y vuelta en SQLite: dos filas con el mismo numero (una archivada) y el downgrade que renombra la
archivada; el esquema coincide con los modelos."""
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from app.db import Base

from .test_migration_0005 import _run

NOW = "2026-12-19 00:00:00"


def _seed(conn):
    conn.execute(sa.text(f"INSERT INTO tiers (id, name, description, created_at, updated_at) "
                         f"VALUES ('t1', 'Plan', '', '{NOW}', '{NOW}')"))
    conn.execute(sa.text(f"INSERT INTO clients (id, name, slug, tier_id, active, created_at, updated_at) "
                         f"VALUES ('c1', 'Acme', 'acme', 't1', 1, '{NOW}', '{NOW}')"))
    conn.execute(sa.text(f"INSERT INTO agents (id, client_id, name, slug, description, definition, version, "
                         f"created_at, updated_at) VALUES ('ag1', 'c1', 'A', 'a', '', '{{}}', 1, '{NOW}', '{NOW}')"))


def _account(conn, id_, pnid, archived_at=None):
    conn.execute(sa.text(
        "INSERT INTO wa_accounts (id, client_id, agent_id, phone_number_id, waba_id, display_phone_number, name, "
        "active, attendance, show_owner_messages, status, source, created_at, updated_at) "
        "VALUES (:id, 'c1', 'ag1', :p, 'w', '+1', '', 0, 'agent', 0, 'connected', 'manual', :now, :now)"),
        {"id": id_, "p": pnid, "now": NOW})
    if archived_at:
        conn.execute(sa.text("UPDATE wa_accounts SET archived_at = :a WHERE id = :id"), {"a": archived_at, "id": id_})


def _pnids(engine):
    with engine.connect() as conn:
        return dict(conn.execute(sa.text("SELECT id, phone_number_id FROM wa_accounts")).all())


def test_0077_archived_at_y_numero_unico_entre_las_vivas(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0076")
    with engine.begin() as conn:
        _seed(conn)
    _run(engine, command.upgrade, "0077")
    with engine.begin() as conn:
        _account(conn, "a1", "111", archived_at="2026-12-01 00:00:00")
        _account(conn, "a2", "111", archived_at="2026-12-02 00:00:00")
        _account(conn, "a3", "111")
        _account(conn, "b1", "222", archived_at="2026-12-01 00:00:00")
        _account(conn, "b2", "222", archived_at="2026-12-03 00:00:00")
        _account(conn, "c", "333")
    # Dos vivas con el mismo numero, no.
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _account(conn, "dup", "111")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    # 0081 agrega wa_accounts.answer_calls y call_logs.wa_account_id.
    assert [d for d in diff if "wa_accounts" in repr(d) and "wa_media_uploads" not in repr(d)
            and "wa_account_id" not in repr(d) and "answer_calls" not in repr(d)] == []

    _run(engine, command.downgrade, "0076")
    pnids = _pnids(engine)
    # Queda la viva; sin viva, la archivada mas nueva. Las otras, x + 31 hex.
    assert (pnids["a3"], pnids["b2"], pnids["c"]) == ("111", "222", "333")
    for renamed in ("a1", "a2", "b1"):
        assert pnids[renamed].startswith("x") and len(pnids[renamed]) == 32
    assert len(set(pnids.values())) == len(pnids)
    assert "archived_at" not in {c["name"] for c in sa.inspect(engine).get_columns("wa_accounts")}
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _account(conn, "dup", "333")

    _run(engine, command.upgrade, "0077")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT archived_at FROM wa_accounts WHERE id = 'c'")).scalar() is None
