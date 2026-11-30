"""Migración 0068: wa_messages.client_id y detail con su backfill, ida y vuelta."""
import json
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parent.parent


def _run(engine, fn, revision):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        fn(cfg, revision)


def _insert(conn, table, **values):
    """Inserta completando con valores neutros las columnas NOT NULL sin default (SQLite no exige las FK)."""
    for col in sa.inspect(conn).get_columns(table):
        if col["name"] in values or col["nullable"] or col.get("default") is not None:
            continue
        t = col["type"]
        values[col["name"]] = (0 if isinstance(t, (sa.Integer, sa.Boolean)) else
                               "2026-01-01 00:00:00" if isinstance(t, sa.DateTime) else
                               "{}" if isinstance(t, sa.JSON) else "x")
    cols = ", ".join(values)
    marks = ", ".join(f":{k}" for k in values)
    conn.execute(sa.text(f"INSERT INTO {table} ({cols}) VALUES ({marks})"), values)


def test_0068_backfill_y_downgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0067")
    with engine.begin() as c:
        _insert(c, "wa_accounts", id="acc", client_id="c1")
        _insert(c, "handoff_areas", id="ar", name="Ventas")
        _insert(c, "team_members", id="tm", name="Ana")
        _insert(c, "events", client_id="c1", type="handoff.whatsapp_sent", area_id="ar", team_member_id="tm",
                data=json.dumps({"template": "aviso_v1", "wamid": "w1"}))
        _insert(c, "campaign_contacts", id="cc", campaign_id="camp", contact_id="ct", wamid="w2",
                followup_wamid="w3")
        for wamid, acc in (("w1", "acc"), ("w2", "acc"), ("w3", "acc"), ("w4", None)):
            _insert(c, "wa_messages", id=f"m-{wamid}", wamid=wamid, account_id=acc, direction="out")
        _insert(c, "wa_messages", id="m-ns", wamid=None, account_id="acc", direction="out")
        c.execute(sa.text("UPDATE wa_messages SET status = 'sent'"))

    _run(engine, command.upgrade, "0068")
    with engine.begin() as c:
        rows = {r[0]: r[1:] for r in c.execute(sa.text("SELECT id, client_id, detail FROM wa_messages"))}
        assert c.execute(sa.text("SELECT show_owner_messages FROM wa_accounts WHERE id = 'acc'")).scalar() == 0
        assert rows["m-w1"][0] == "c1" and rows["m-w4"][0] is None
        d1 = json.loads(rows["m-w1"][1])
        assert (d1["purpose"], d1["area_name"], d1["person_name"], d1["template"]["name"]) == (
            "aviso", "Ventas", "Ana", "aviso_v1")
        assert json.loads(rows["m-w2"][1]) == {"purpose": "campana", "campaign_id": "camp", "campaign_contact_id": "cc"}
        assert json.loads(rows["m-w3"][1])["purpose"] == "seguimiento"
        assert rows["m-w4"][1] is None
        c.execute(sa.text("UPDATE wa_messages SET status = 'not_sent' WHERE id = 'm-ns'"))

    _run(engine, command.downgrade, "0067")
    cols = {c["name"] for c in sa.inspect(engine).get_columns("wa_messages")}
    assert not {"client_id", "detail"} & cols
    assert "show_owner_messages" not in {c["name"] for c in sa.inspect(engine).get_columns("wa_accounts")}
    with engine.begin() as c:
        assert c.execute(sa.text("SELECT count(*) FROM wa_messages")).scalar() == 4
    _run(engine, command.upgrade, "0068")
