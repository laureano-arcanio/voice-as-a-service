"""Migracion 0073 (chat web sin `welcome_text`): ida y vuelta en SQLite, la fila queda y el esquema
coincide con el modelo despues de borrar la columna."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _run

WIDGET = "INSERT INTO web_widgets (id, created_at, updated_at, client_id, agent_id, token, welcome_text) " \
         "VALUES ('w1', '2026-12-10 00:00:00', '2026-12-10 00:00:00', 'c1', 'a1', 'tok123456789', 'Hola')"


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_0073_borra_welcome_text_y_la_recrea_vacia(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0072")
    assert "welcome_text" in _columns(engine, "web_widgets") and "hide_branding" not in _columns(
        engine, "web_widgets")
    with engine.begin() as conn:
        conn.execute(sa.text(WIDGET))

    _run(engine, command.upgrade, "0073")
    assert "welcome_text" not in _columns(engine, "web_widgets")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT id, token FROM web_widgets")).one() == ("w1", "tok123456789")
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert [d for d in diff if "web_widgets" in repr(d)] == []

    _run(engine, command.downgrade, "0072")
    assert "welcome_text" in _columns(engine, "web_widgets") and "hide_branding" not in _columns(
        engine, "web_widgets")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT welcome_text FROM web_widgets WHERE id = 'w1'")).scalar() == ""

    _run(engine, command.upgrade, "0073")
    assert "welcome_text" not in _columns(engine, "web_widgets")
