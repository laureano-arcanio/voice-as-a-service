"""Catalogo de inferencia de Atentina: servidores y modelos del admin (docs/features/LLM_CONEXIONES.md,
"Modelos de Atentina"). Solo agrega.

Revision ID: 0069
Revises: 0068
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

JSONDoc = sa.JSON().with_variant(JSONB(), "postgresql")

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inference_servers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("base_url", sa.String(255), nullable=False),
        sa.Column("api_key_enc", sa.Text(), nullable=True),
        sa.Column("last4", sa.String(8), nullable=False, server_default=""),
        sa.Column("affinity", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("retries", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("timeout", sa.Float(), nullable=False, server_default="30"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "inference_models",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("server_id", sa.String(36),
                  sa.ForeignKey("inference_servers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("provider", JSONDoc, nullable=True),
        sa.Column("reasoning", sa.String(16), nullable=False, server_default="none"),
        sa.Column("params", JSONDoc, nullable=False),
        sa.Column("defaults", JSONDoc, nullable=False),
        sa.Column("thinking_defaults", JSONDoc, nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_test_at", sa.DateTime(), nullable=True),
        sa.Column("last_test_ok", sa.Boolean(), nullable=True),
        sa.Column("last_test_detail", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_inference_models_server_id", "inference_models", ["server_id"])
    op.create_index("uq_inference_models_default", "inference_models", ["is_default"], unique=True,
                    postgresql_where=sa.text("is_default"), sqlite_where=sa.text("is_default"))


def downgrade() -> None:
    op.drop_index("uq_inference_models_default", table_name="inference_models")
    op.drop_index("ix_inference_models_server_id", table_name="inference_models")
    op.drop_table("inference_models")
    op.drop_table("inference_servers")
