"""Migracion 0076 (WhatsApp por QR): tabla wa_qr_auth y tiers.max_wa_qr_accounts. Ida y vuelta en SQLite; los
tiers existentes quedan en 0 y el esquema coincide con los modelos."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _run

TIER = "INSERT INTO tiers (id, name, description, created_at, updated_at) " \
       "VALUES ('t1', 'Plan', '', '2026-12-15 00:00:00', '2026-12-15 00:00:00')"


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_0076_crea_wa_qr_auth_y_tiers_max_wa_qr_accounts(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0075")
    assert "wa_qr_auth" not in sa.inspect(engine).get_table_names()
    assert "max_wa_qr_accounts" not in _columns(engine, "tiers")
    with engine.begin() as conn:
        conn.execute(sa.text(TIER))

    _run(engine, command.upgrade, "0076")
    insp = sa.inspect(engine)
    assert "wa_qr_auth" in insp.get_table_names()
    assert _columns(engine, "wa_qr_auth") == {"session_id", "kind", "key_id", "value", "updated_at"}
    assert set(insp.get_pk_constraint("wa_qr_auth")["constrained_columns"]) == {"session_id", "kind", "key_id"}
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO wa_qr_auth (session_id, kind, key_id, value, updated_at) "
                             "VALUES ('qr1', 'creds', 'k1', :v, '2026-12-15 00:00:00')"), {"v": b"\x00\xff"})
        conn.execute(sa.text("INSERT INTO tiers (id, name, description, created_at, updated_at) "
                             "VALUES ('nuevo', 'Nuevo', '', '2026-12-15 00:00:00', '2026-12-15 00:00:00')"))
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT value FROM wa_qr_auth WHERE kind = 'creds'")).scalar() == b"\x00\xff"
        assert conn.execute(sa.text("SELECT max_wa_qr_accounts FROM tiers WHERE id = 't1'")).scalar() == 0
        assert conn.execute(sa.text("SELECT max_wa_qr_accounts FROM tiers WHERE id = 'nuevo'")).scalar() == 0
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert [d for d in diff if "wa_qr_auth" in repr(d) or "max_wa_qr_accounts" in repr(d)] == []

    _run(engine, command.downgrade, "0075")
    assert "wa_qr_auth" not in sa.inspect(engine).get_table_names()
    assert "max_wa_qr_accounts" not in _columns(engine, "tiers")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT id FROM tiers WHERE id = 't1'")).scalar() == "t1"

    _run(engine, command.upgrade, "0076")
    assert "wa_qr_auth" in sa.inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT max_wa_qr_accounts FROM tiers WHERE id = 't1'")).scalar() == 0

    # El esquema de create_all (tests) da el mismo default: un tier nuevo sin el campo queda en 0.
    created = sa.create_engine(f"sqlite:///{tmp_path}/create_all.db")
    Base.metadata.create_all(created)
    with created.begin() as conn:
        conn.execute(sa.text("INSERT INTO tiers (id, name, description, created_at, updated_at) "
                             "VALUES ('nuevo', 'Nuevo', '', '2026-12-15 00:00:00', '2026-12-15 00:00:00')"))
    with created.connect() as conn:
        assert conn.execute(sa.text("SELECT max_wa_qr_accounts FROM tiers WHERE id = 'nuevo'")).scalar() == 0
