"""Migracion 0081 (llamadas de WhatsApp por QR): `wa_accounts.answer_calls` y `call_logs.wa_account_id`.
Ida y vuelta en SQLite; el esquema coincide con los modelos."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _run


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def _diff(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    return [d for d in diff if any(n in repr(d) for n in ("wa_accounts", "call_logs"))]


def test_0081_llamadas_qr(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0080")
    assert "answer_calls" not in _columns(engine, "wa_accounts")
    assert "wa_account_id" not in _columns(engine, "call_logs")

    _run(engine, command.upgrade, "0081")
    assert "answer_calls" in _columns(engine, "wa_accounts")
    assert "wa_account_id" in _columns(engine, "call_logs")
    insp = sa.inspect(engine)
    assert any(i["column_names"] == ["wa_account_id"] for i in insp.get_indexes("call_logs"))
    fk = [f for f in insp.get_foreign_keys("call_logs") if f["constrained_columns"] == ["wa_account_id"]]
    assert fk and fk[0]["options"].get("ondelete") == "SET NULL"
    assert _diff(engine) == []

    _run(engine, command.downgrade, "0080")
    assert "answer_calls" not in _columns(engine, "wa_accounts")
    assert "wa_account_id" not in _columns(engine, "call_logs")
    _run(engine, command.upgrade, "0081")
    assert _diff(engine) == []
