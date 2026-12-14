"""Migracion 0024 (tramos de la derivacion): ida y vuelta en SQLite y el esquema coincide con el modelo."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _run


def test_0024_upgrade_downgrade_upgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0024")
    assert "handoff_legs" in sa.inspect(engine).get_table_names()
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    # La 0048 agrega el wamid del tramo y wa_threads.handoff_leg_id, que referencia a esta tabla; la 0074, el
    # telefono IP del tramo.
    diff = [d for d in diff if not any(c in repr(d) for c in ("wamid", "handoff_leg_id", "fk_wa_threads_handoff_leg",
                                                              "ip_phone"))]
    assert [d for d in diff if "handoff_legs" in repr(d)] == []
    _run(engine, command.downgrade, "0023")
    assert "handoff_legs" not in sa.inspect(engine).get_table_names()
    _run(engine, command.upgrade, "0024")
