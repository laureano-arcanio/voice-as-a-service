"""Migracion 0071 (chat web): tablas, columnas del tier con los valores por nombre y downgrade."""
import sqlalchemy as sa
from alembic import command

from .test_migration_0005 import _run

TIER_COLUMNS = {"max_web_widgets", "web_chat_conversations_month", "web_chat_max_concurrent", "web_chat_turns_month"}


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_0071_upgrade_downgrade_upgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0070")
    with engine.begin() as conn:
        for name, internal in (("Free", 0), ("Mostrador", 0), ("Sucursal", 0), ("Interno", 1), ("Central", 0)):
            conn.execute(sa.text("INSERT INTO tiers (id, name, description, internal, campaign_channels, "
                                 "created_at, updated_at) VALUES (:id, :name, '', :internal, '[]', "
                                 "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"),
                         {"id": name, "name": name, "internal": internal})

    _run(engine, command.upgrade, "0071")
    assert {"web_widgets", "web_chats"} <= set(sa.inspect(engine).get_table_names())
    assert TIER_COLUMNS <= _columns(engine, "tiers")
    assert {"id", "token", "allowed_origins", "position", "paused", "revoked_at", "last_seen_host"} <= _columns(
        engine, "web_widgets")
    assert {"conversation_id", "widget_id", "client_id", "agent_id", "site_host", "page_url", "turns",
            "last_user_at", "closed_at", "close_reason", "created_at"} <= _columns(engine, "web_chats")
    indexes = {i["name"] for i in sa.inspect(engine).get_indexes("web_widgets")}
    assert "uq_web_widgets_agent_active" in indexes

    with engine.connect() as conn:
        rows = {name: tuple(v) for name, *v in conn.execute(sa.text(
            "SELECT name, max_web_widgets, web_chat_conversations_month, web_chat_max_concurrent, "
            "web_chat_turns_month FROM tiers")).all()}
    assert rows == {
        "Free": (1, 30, 1, 150),
        "Mostrador": (None, 300, 2, 3000),
        "Sucursal": (None, 1200, 5, 12000),
        "Interno": (None, None, None, None),
        "Central": (0, None, None, None),        # fuera de la tabla: sin chat web
    }

    _run(engine, command.downgrade, "0070")
    names = set(sa.inspect(engine).get_table_names())
    assert not {"web_widgets", "web_chats"} & names
    assert not TIER_COLUMNS & _columns(engine, "tiers")
    with engine.connect() as conn:      # los tiers quedan; solo se fueron las columnas
        assert conn.execute(sa.text("SELECT count(*) FROM tiers")).scalar() == 5

    _run(engine, command.upgrade, "0071")
    assert TIER_COLUMNS <= _columns(engine, "tiers")
    assert {"web_widgets", "web_chats"} <= set(sa.inspect(engine).get_table_names())
