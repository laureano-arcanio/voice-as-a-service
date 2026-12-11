"""Chat web embebible (docs/features/CHAT_WEB.md).

- `web_widgets`: el chat de un agente en el sitio del cliente, con su token, dominios permitidos,
  apariencia y estado. Un widget activo por agente (indice unico parcial sobre `revoked_at IS NULL`).
- `web_chats`: una fila por conversacion que abre un visitante (turnos, ultimo mensaje, cierre).
  El canal nuevo vive en `conversations.channel` (String(16) sin CHECK): no necesita migracion.
- `tiers`: `max_web_widgets`, `web_chat_conversations_month`, `web_chat_max_concurrent` y
  `web_chat_turns_month`. `UPDATE` por nombre con los valores del plan; los tiers fuera de la
  tabla (no internos, salvo Free/Mostrador/Sucursal) quedan sin chat web (`max_web_widgets = 0`).
Solo agrega: las columnas nuevas nacen nulas, asi el codigo viejo sigue funcionando.

Revision ID: 0071
Revises: 0070
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None

JSONDoc = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "web_widgets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token", sa.String(32), nullable=False, unique=True),
        sa.Column("allowed_origins", JSONDoc, nullable=False, server_default=sa.text("'[]'")),
        sa.Column("title", sa.String(64), nullable=False, server_default=""),
        sa.Column("subtitle", sa.String(120), nullable=False, server_default=""),
        sa.Column("image", sa.String(64), nullable=True),
        sa.Column("color", sa.String(7), nullable=False, server_default=""),
        sa.Column("position", sa.String(8), nullable=False, server_default="right"),
        sa.Column("welcome_text", sa.String(500), nullable=False, server_default=""),
        sa.Column("privacy_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("hide_branding", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("last_seen_host", sa.String(255), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("position IN ('right', 'left')", name="ck_web_widgets_position"),
    )
    op.create_index("ix_web_widgets_client_id", "web_widgets", ["client_id"])
    op.create_index("ix_web_widgets_agent_id", "web_widgets", ["agent_id"])
    op.create_index("uq_web_widgets_agent_active", "web_widgets", ["agent_id"], unique=True,
                    postgresql_where=sa.text("revoked_at IS NULL"), sqlite_where=sa.text("revoked_at IS NULL"))

    op.create_table(
        "web_chats",
        sa.Column("conversation_id", sa.String(36),
                  sa.ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("widget_id", sa.String(36), sa.ForeignKey("web_widgets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("site_host", sa.String(255), nullable=True),
        sa.Column("page_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("turns", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_user_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("close_reason", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("close_reason IS NULL OR close_reason IN ('idle', 'limit', 'widget_off')",
                           name="ck_web_chats_close_reason"),
    )
    op.create_index("ix_web_chats_client_created", "web_chats", ["client_id", "created_at"])
    op.create_index("ix_web_chats_active", "web_chats", ["closed_at", "last_user_at"])

    with op.batch_alter_table("tiers") as batch:
        batch.add_column(sa.Column("max_web_widgets", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("web_chat_conversations_month", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("web_chat_max_concurrent", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("web_chat_turns_month", sa.Integer(), nullable=True))
        batch.create_check_constraint("ck_tiers_web_widgets", "max_web_widgets IS NULL OR max_web_widgets >= 0")
        batch.create_check_constraint("ck_tiers_web_chat_conversations",
                                      "web_chat_conversations_month IS NULL OR web_chat_conversations_month >= 0")
        batch.create_check_constraint("ck_tiers_web_chat_concurrent",
                                      "web_chat_max_concurrent IS NULL OR web_chat_max_concurrent >= 0")
        batch.create_check_constraint("ck_tiers_web_chat_turns",
                                      "web_chat_turns_month IS NULL OR web_chat_turns_month >= 0")

    op.execute("UPDATE tiers SET max_web_widgets = 1, web_chat_conversations_month = 30, "
               "web_chat_max_concurrent = 1, web_chat_turns_month = 150 WHERE name = 'Free'")
    op.execute("UPDATE tiers SET max_web_widgets = NULL, web_chat_conversations_month = 300, "
               "web_chat_max_concurrent = 2, web_chat_turns_month = 3000 WHERE name = 'Mostrador'")
    op.execute("UPDATE tiers SET max_web_widgets = NULL, web_chat_conversations_month = 1200, "
               "web_chat_max_concurrent = 5, web_chat_turns_month = 12000 WHERE name = 'Sucursal'")
    op.execute("UPDATE tiers SET max_web_widgets = NULL, web_chat_conversations_month = NULL, "
               "web_chat_max_concurrent = NULL, web_chat_turns_month = NULL WHERE name = 'Interno'")
    # Tiers fuera de la tabla: sin chat web. Los internos conservan lo suyo.
    op.execute("UPDATE tiers SET max_web_widgets = 0 WHERE internal = false "
               "AND name NOT IN ('Free', 'Mostrador', 'Sucursal', 'Interno')")


def downgrade() -> None:
    with op.batch_alter_table("tiers") as batch:
        batch.drop_constraint("ck_tiers_web_chat_turns", type_="check")
        batch.drop_constraint("ck_tiers_web_chat_concurrent", type_="check")
        batch.drop_constraint("ck_tiers_web_chat_conversations", type_="check")
        batch.drop_constraint("ck_tiers_web_widgets", type_="check")
        batch.drop_column("web_chat_turns_month")
        batch.drop_column("web_chat_max_concurrent")
        batch.drop_column("web_chat_conversations_month")
        batch.drop_column("max_web_widgets")
    op.drop_index("ix_web_chats_active", table_name="web_chats")
    op.drop_index("ix_web_chats_client_created", table_name="web_chats")
    op.drop_table("web_chats")
    op.drop_index("uq_web_widgets_agent_active", table_name="web_widgets")
    op.drop_index("ix_web_widgets_agent_id", table_name="web_widgets")
    op.drop_index("ix_web_widgets_client_id", table_name="web_widgets")
    op.drop_table("web_widgets")
