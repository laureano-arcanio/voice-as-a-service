"""Clientes habilitados en un servidor de inferencia restringido, con su key propia opcional
(docs/features/LLM_CONEXIONES.md, "Modelos de Atentina"). Solo agrega.

Revision ID: 0070
Revises: 0069
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inference_server_clients",
        sa.Column("server_id", sa.String(36),
                  sa.ForeignKey("inference_servers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("client_id", sa.String(36),
                  sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        # NULL: la key global del servidor.
        sa.Column("api_key_enc", sa.Text(), nullable=True),
        sa.Column("last4", sa.String(8), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("inference_server_clients")
