"""Migracion 0034 (marca blanca): ida y vuelta en SQLite, el esquema coincide con el modelo y solo Central e Interno
incluyen la marca blanca."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _run


def test_0034_upgrade_downgrade_upgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0033")
    with engine.begin() as conn:
        for name in ("Free", "Mostrador", "Sucursal", "Central", "Interno"):
            conn.execute(sa.text("INSERT INTO tiers (id, name, description, campaign_channels, created_at, updated_at) "
                                 "VALUES (:n, :n, '', '[]', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"), {"n": name})
    _run(engine, command.upgrade, "0034")
    with engine.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT name, white_label FROM tiers")).all())
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert [d for d in diff if ("tiers" in repr(d) or "client_branding" in repr(d))
            and "'advanced_reports'" not in repr(d) and "'internal'" not in repr(d)
            and "'direct_calls'" not in repr(d)
            and "'call_minutes'" not in repr(d) and "'unified_minutes'" not in repr(d)
            and "'max_web_widgets'" not in repr(d) and "'web_chat_conversations_month'" not in repr(d)
            and "'web_chat_max_concurrent'" not in repr(d) and "'web_chat_turns_month'" not in repr(d)
            and "ck_tiers_web_" not in repr(d)
            and "'max_wa_qr_accounts'" not in repr(d) and "ck_tiers_wa_qr" not in repr(d)
            and "'media_storage_mb'" not in repr(d) and "ck_tiers_media_storage" not in repr(d)
            and "'max_knowledge_entries'" not in repr(d) and "ck_tiers_knowledge_entries" not in repr(d)] == []   # 0036, 0037, 0039, 0062, 0071, 0076, 0078 y 0079
    assert rows == {"Free": 0, "Mostrador": 0, "Sucursal": 0, "Central": 1, "Interno": 1}
    _run(engine, command.downgrade, "0033")
    assert "white_label" not in {c["name"] for c in sa.inspect(engine).get_columns("tiers")}
    assert "client_branding" not in sa.inspect(engine).get_table_names()
    _run(engine, command.upgrade, "0034")
