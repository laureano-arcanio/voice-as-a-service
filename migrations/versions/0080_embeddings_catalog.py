"""Embeddings con el catálogo de Atentina (docs/features/CONOCIMIENTO.md, docs/features/LLM_CONEXIONES.md): 0080.

Solo agrega (no se edita 0079: las bases de dev ya la corrieron):
- `inference_models.task` (`chat` | `embedding`, NOT NULL default `chat`, check) y `query_prefix` (Text NOT NULL
  default `''`, hasta 500); el índice único parcial `uq_inference_models_default` pasa a ser por `task`.
- `knowledge_gaps.answered_at` (DateTime NULL; los `answered` que ya haya toman su `updated_at`).
- `embedding_model` de `knowledge_entries` y `knowledge_gaps` de 100 a 255 (la huella llega a 202).
- `knowledge_search_minutes` (`minute`, `source` `atentina|cliente`, `ok`, `failed`; PK `minute, source`).

Downgrade: borra los modelos `embedding`, saca columnas y tabla, vuelve el índice y los largos de 0079.

Revision ID: 0080
Revises: 0079
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from alembic import op

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("inference_models") as batch:
        batch.add_column(sa.Column("task", sa.String(10), nullable=False, server_default="chat"))
        batch.add_column(sa.Column("query_prefix", sa.Text(), nullable=False, server_default=""))
        batch.create_check_constraint("ck_inference_models_task", "task IN ('chat', 'embedding')")
        batch.create_check_constraint("ck_inference_models_query_prefix", "length(query_prefix) <= 500")
    op.drop_index("uq_inference_models_default", table_name="inference_models")
    op.create_index("uq_inference_models_default", "inference_models", ["task"], unique=True,
                    postgresql_where=sa.text("is_default"), sqlite_where=sa.text("is_default"))

    with op.batch_alter_table("knowledge_entries") as batch:
        batch.alter_column("embedding_model", existing_type=sa.String(100), type_=sa.String(255),
                           existing_nullable=True)
    with op.batch_alter_table("knowledge_gaps") as batch:
        batch.alter_column("embedding_model", existing_type=sa.String(100), type_=sa.String(255),
                           existing_nullable=True)
        batch.add_column(sa.Column("answered_at", sa.DateTime(), nullable=True))
    op.execute("UPDATE knowledge_gaps SET answered_at = updated_at WHERE status = 'answered'")

    op.create_table(
        "knowledge_search_minutes",
        sa.Column("minute", sa.DateTime(), nullable=False),
        sa.Column("source", sa.String(9), nullable=False),
        sa.Column("ok", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("minute", "source"),
        sa.CheckConstraint("source IN ('atentina', 'cliente')", name="ck_knowledge_search_minutes_source"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_search_minutes")

    with op.batch_alter_table("knowledge_gaps") as batch:
        batch.alter_column("embedding_model", existing_type=sa.String(255), type_=sa.String(100),
                           existing_nullable=True, postgresql_using="left(embedding_model, 100)")
        batch.drop_column("answered_at")
    with op.batch_alter_table("knowledge_entries") as batch:
        batch.alter_column("embedding_model", existing_type=sa.String(255), type_=sa.String(100),
                           existing_nullable=True, postgresql_using="left(embedding_model, 100)")

    op.execute("DELETE FROM inference_models WHERE task = 'embedding'")
    op.drop_index("uq_inference_models_default", table_name="inference_models")
    op.create_index("uq_inference_models_default", "inference_models", ["is_default"], unique=True,
                    postgresql_where=sa.text("is_default"), sqlite_where=sa.text("is_default"))
    with op.batch_alter_table("inference_models") as batch:
        batch.drop_constraint("ck_inference_models_query_prefix", type_="check")
        batch.drop_constraint("ck_inference_models_task", type_="check")
        batch.drop_column("query_prefix")
        batch.drop_column("task")
