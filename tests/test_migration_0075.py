"""Migracion 0075 (herramientas sin `confirm`): ida y vuelta en SQLite sobre `tools` y `tool_versions`, la descripcion
que recibe el modelo igual a la de antes y el aborto por largo."""
import json

import pytest
import sqlalchemy as sa
from alembic import command

from app.tools import schema as S

from .test_migration_0005 import _run
from .test_migration_0057 import _client, _insert, _value

FRASE = "Antes de usarla, confirmá con la persona lo que vas a hacer."
HTTP = {"method": "POST", "url": "https://api.example.com/reservas", "path": {}, "query": {}, "headers": {},
        "content_type": "application/json", "auth": {"type": "none"}, "timeout_ms": 8000, "retries": 0, "sign": False}
CON = {"description": "Reserva y cobra la estadía.  ", "confirm": True, "messages": {}, "response": {}, "assign": [],
       "http": HTTP}
SIN = {"description": "Consulta disponibilidad.", "confirm": False, "messages": {}, "response": {}, "assign": [],
       "http": HTTP}
VIEJA = {"description": "Sin la clave.", "http": HTTP}
RESULT_NOTE = 'Devuelve {"ok": true, "data": ...} o {"ok": false, "error": ...}.'


def _tool(engine, definition, tool_id, slug, revisions=1):
    _insert(engine, "INSERT INTO tools (id, client_id, slug, type, definition, revision, created_by, last_test_at, "
                    "last_test_ok, last_test_detail, created_at, updated_at) VALUES (:id, 'c', :slug, 'http', "
                    ":definition, :revision, NULL, NULL, NULL, '', '2026-01-01', '2026-01-01')",
            id=tool_id, slug=slug, revision=revisions, definition=json.dumps(definition, ensure_ascii=False))
    for r in range(1, revisions + 1):
        _insert(engine, "INSERT INTO tool_versions (id, tool_id, revision, type, definition, created_by, created_at) "
                        "VALUES (:vid, :id, :revision, 'http', :definition, NULL, '2026-01-01')",
                vid=f"tv-{tool_id}-{r}", id=tool_id, revision=r, definition=json.dumps(definition, ensure_ascii=False))


def _definition(engine, table, row_id):
    return _value(engine, f"SELECT definition FROM {table} WHERE id = :id", id=row_id)


def test_0075_ida_y_vuelta(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0074")
    _client(engine)
    _tool(engine, CON, "t1", "reservar_y_pagar", revisions=2)
    _tool(engine, SIN, "t2", "consultar")
    _tool(engine, VIEJA, "t3", "vieja")

    _run(engine, command.upgrade, "0075")
    con = _definition(engine, "tools", "t1")
    assert con == {k: v for k, v in CON.items() if k != "confirm"} | {
        "description": "Reserva y cobra la estadía. " + FRASE}
    for r in (1, 2):
        assert _definition(engine, "tool_versions", f"tv-t1-{r}") == con
    assert _definition(engine, "tools", "t2") == {k: v for k, v in SIN.items() if k != "confirm"}
    assert _definition(engine, "tool_versions", "tv-t2-1") == _definition(engine, "tools", "t2")
    assert _definition(engine, "tools", "t3") == VIEJA
    # No toca la revision ni definition_legacy.
    assert _value(engine, "SELECT revision FROM tools WHERE id = 't1'") == 2
    assert _value(engine, "SELECT definition_legacy FROM tools WHERE id = 't1'") is None
    # Lo que recibe el modelo, caracter por caracter igual que con confirm: true.
    assert S.openai_tool("reservar_y_pagar", S.parse("http", con))["function"]["description"] == \
        f"Reserva y cobra la estadía. {FRASE} {RESULT_NOTE}"

    _run(engine, command.downgrade, "0074")
    assert _definition(engine, "tools", "t1") == CON | {"description": "Reserva y cobra la estadía."}
    assert _definition(engine, "tool_versions", "tv-t1-2") == CON | {"description": "Reserva y cobra la estadía."}
    assert _definition(engine, "tools", "t2") == SIN
    assert _definition(engine, "tools", "t3") == VIEJA | {"confirm": False}

    _run(engine, command.upgrade, "0075")
    assert _definition(engine, "tools", "t1") == con
    assert _definition(engine, "tool_versions", "tv-t1-1") == con


def test_0075_aborta_si_la_descripcion_pasa_el_tope(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0074")
    _client(engine)
    _tool(engine, SIN, "t2", "consultar")
    _tool(engine, CON | {"description": "x" * 950}, "t9", "larga")

    with pytest.raises(RuntimeError, match=r"tools t9, tool_versions tv-t9-1"):
        _run(engine, command.upgrade, "0075")
    # No escribio nada: sigue en la 0074 y con confirm.
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == "0074"
    assert _definition(engine, "tools", "t2") == SIN
    assert _definition(engine, "tools", "t9")["confirm"] is True
