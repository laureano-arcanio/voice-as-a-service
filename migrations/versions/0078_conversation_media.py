"""Imagenes y videos que devuelven las herramientas (docs/features/HERRAMIENTAS.md).

- `conversation_media`: una fila por medio de un turno (rechazados incluidos, sin archivo).
- `wa_media_uploads`: cache del media_id de Meta por cuenta y sha256.
- `tiers.media_storage_mb`: espacio para imagenes y videos por cliente en MB (NULL = sin tope, 0 = no
  incluido). Default 200: las filas existentes quedan en 200.

Solo agrega. El downgrade borra las tablas, los indices, el CHECK y la columna (SQLite y Postgres).

Revision ID: 0078
Revises: 0077
Create Date: 2026-12-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversation_media",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(36),
                  sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("tool_slug", sa.String(64), nullable=False),
        sa.Column("tool_revision", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("mime", sa.String(32), nullable=True),
        sa.Column("bytes", sa.Integer(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("caption", sa.String(1024), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(64), nullable=True),
        sa.Column("source_host", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_conversation_media_client_sha256", "conversation_media", ["client_id", "sha256"])
    op.create_index("ix_conversation_media_expires_at", "conversation_media", ["expires_at"])
    op.create_index("ix_conversation_media_conversation_id", "conversation_media", ["conversation_id"])

    op.create_table(
        "wa_media_uploads",
        sa.Column("account_id", sa.String(36),
                  sa.ForeignKey("wa_accounts.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("sha256", sa.String(64), primary_key=True),
        sa.Column("media_id", sa.String(128), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
    )

    with op.batch_alter_table("tiers") as batch:
        batch.add_column(sa.Column("media_storage_mb", sa.Integer(), nullable=True, server_default="200"))
        batch.create_check_constraint("ck_tiers_media_storage", "media_storage_mb IS NULL OR media_storage_mb >= 0")


def downgrade() -> None:
    with op.batch_alter_table("tiers") as batch:
        batch.drop_constraint("ck_tiers_media_storage", type_="check")
        batch.drop_column("media_storage_mb")
    op.drop_index("ix_conversation_media_conversation_id", table_name="conversation_media")
    op.drop_index("ix_conversation_media_expires_at", table_name="conversation_media")
    op.drop_index("ix_conversation_media_client_sha256", table_name="conversation_media")
    op.drop_table("conversation_media")
    op.drop_table("wa_media_uploads")
