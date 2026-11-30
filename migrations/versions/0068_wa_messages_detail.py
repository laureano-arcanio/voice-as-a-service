"""wa_messages: `client_id` y `detail` (qué se mandó y por qué) para la pantalla Mensajes
(docs/features/WHATSAPP.md). Backfill del cliente desde la cuenta; del detalle, de los avisos al equipo (evento
handoff.whatsapp_sent con el mismo wamid) y de las plantillas de campañas. Solo agrega.

Revision ID: 0068
Revises: 0067
Create Date: 2026-11-30
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None

VALUE_MAX = 1024


def _clip(detail: dict) -> str:
    # Mismo recorte que app/whatsapp/store.clip_detail; copiado para que la migración no dependa del código.
    out = {k: (v[:VALUE_MAX] if isinstance(v, str) else v) for k, v in detail.items()}
    return json.dumps(out)


def upgrade() -> None:
    with op.batch_alter_table("wa_messages") as t:
        t.add_column(sa.Column("client_id", sa.String(36), nullable=True))
        t.add_column(sa.Column("detail", sa.JSON(), nullable=True))
        t.create_foreign_key("fk_wa_messages_client_id_clients", "clients", ["client_id"], ["id"], ondelete="RESTRICT")
    with op.batch_alter_table("wa_accounts") as t:
        t.add_column(sa.Column("show_owner_messages", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_index("ix_wa_messages_client_created", "wa_messages", ["client_id", "created_at"])

    conn = op.get_bind()
    conn.execute(sa.text(
        "UPDATE wa_messages SET client_id = (SELECT a.client_id FROM wa_accounts a WHERE a.id = wa_messages.account_id) "
        "WHERE client_id IS NULL AND account_id IS NOT NULL"))

    def put(wamid: str, detail: dict) -> None:
        conn.execute(sa.text("UPDATE wa_messages SET detail = :d WHERE wamid = :w AND detail IS NULL"),
                     {"d": _clip(detail), "w": wamid})

    # Avisos al equipo enviados: el evento trae área, persona y plantilla.
    areas = dict(conn.execute(sa.text("SELECT id, name FROM handoff_areas")).all())
    members = dict(conn.execute(sa.text("SELECT id, name FROM team_members")).all())
    events = conn.execute(sa.text(
        "SELECT area_id, team_member_id, data FROM events WHERE type = 'handoff.whatsapp_sent'")).all()
    for area_id, member_id, data in events:
        data = json.loads(data) if isinstance(data, str) else (data or {})
        wamid = data.get("wamid")
        if not wamid:
            continue
        detail = {"purpose": "aviso", "area_id": area_id, "area_name": areas.get(area_id),
                  "team_member_id": member_id, "person_name": members.get(member_id),
                  "template": {"name": data.get("template"), "language": None, "params": []}}
        put(wamid, {k: v for k, v in detail.items() if v is not None})

    # Plantillas de campañas (y su seguimiento).
    for col, purpose in (("wamid", "campana"), ("followup_wamid", "seguimiento")):
        for wamid, campaign_id, contact_id in conn.execute(sa.text(
                f"SELECT {col}, campaign_id, id FROM campaign_contacts WHERE {col} IS NOT NULL")).all():
            put(wamid, {"purpose": purpose, "campaign_id": campaign_id, "campaign_contact_id": contact_id})


def downgrade() -> None:
    with op.batch_alter_table("wa_accounts") as t:
        t.drop_column("show_owner_messages")
    op.get_bind().execute(sa.text("DELETE FROM wa_messages WHERE status = 'not_sent'"))
    op.drop_index("ix_wa_messages_client_created", table_name="wa_messages")
    with op.batch_alter_table("wa_messages") as t:
        t.drop_constraint("fk_wa_messages_client_id_clients", type_="foreignkey")
        t.drop_column("detail")
        t.drop_column("client_id")
