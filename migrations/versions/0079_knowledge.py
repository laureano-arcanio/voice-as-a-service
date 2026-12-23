"""Base de conocimiento (docs/features/CONOCIMIENTO.md): bases, entradas, medios y huecos; tope por plan.

- `knowledge_bases`, `knowledge_entries`, `knowledge_media`, `knowledge_gaps`, `knowledge_gap_conversations`.
- `tiers.max_knowledge_entries`: entradas por cliente (NULL = sin tope, 0 = no incluido). Nace en 0 y se
  siembra por nombre: Free 0, Mostrador 10, Sucursal 50, Central 100, Interno NULL; cualquier otro queda en 0.
- Solo Postgres: extension `unaccent`, funcion IMMUTABLE `knowledge_unaccent`, columna generada
  `knowledge_entries.tsv` (`to_tsvector('spanish', knowledge_unaccent(title || ' ' || content || ' ' ||
  media_text))`) e indice GIN.
Solo agrega. El downgrade borra todo.

Revision ID: 0079
Revises: 0078
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
        op.execute(
            "CREATE OR REPLACE FUNCTION public.knowledge_unaccent(text) RETURNS text "
            "LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$ "
            "SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$")

    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("client_id", "slug", name="uq_knowledge_bases_client_slug"),
    )
    op.create_index("ix_knowledge_bases_client_id", "knowledge_bases", ["client_id"])

    op.create_table(
        "knowledge_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("base_id", sa.String(36),
                  sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("source", sa.String(8), nullable=False, server_default="manual"),
        sa.Column("media_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("embedding", sa.LargeBinary(), nullable=True),
        sa.Column("embedding_model", sa.String(100), nullable=True),
        sa.Column("updated_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("source IN ('manual', 'gap', 'import')", name="ck_knowledge_entries_source"),
    )
    op.create_index("ix_knowledge_entries_base_id", "knowledge_entries", ["base_id"])
    op.create_index("ix_knowledge_entries_client_id", "knowledge_entries", ["client_id"])

    op.create_table(
        "knowledge_media",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entry_id", sa.String(36),
                  sa.ForeignKey("knowledge_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("mime", sa.String(64), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_knowledge_media_client_id", "knowledge_media", ["client_id"])
    op.create_index("ix_knowledge_media_entry_id", "knowledge_media", ["entry_id"])
    op.create_index("ix_knowledge_media_client_sha256", "knowledge_media", ["client_id", "sha256"])

    op.create_table(
        "knowledge_gaps",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("client_id", sa.String(36), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("base_id", sa.String(36),
                  sa.ForeignKey("knowledge_bases.id", ondelete="SET NULL"), nullable=True),
        sa.Column("question", sa.String(300), nullable=False),
        sa.Column("question_norm", sa.String(300), nullable=False),
        sa.Column("team_answer", sa.Text(), nullable=True),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("entry_id", sa.String(36),
                  sa.ForeignKey("knowledge_entries.id", ondelete="SET NULL"), nullable=True),
        sa.Column("similar_entry_id", sa.String(36),
                  sa.ForeignKey("knowledge_entries.id", ondelete="SET NULL"), nullable=True),
        sa.Column("embedding", sa.LargeBinary(), nullable=True),
        sa.Column("embedding_model", sa.String(100), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'answered', 'dismissed')", name="ck_knowledge_gaps_status"),
    )
    op.create_index("ix_knowledge_gaps_client_id", "knowledge_gaps", ["client_id"])
    op.create_index("ix_knowledge_gaps_client_question_norm", "knowledge_gaps", ["client_id", "question_norm"])

    op.create_table(
        "knowledge_gap_conversations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("gap_id", sa.String(36),
                  sa.ForeignKey("knowledge_gaps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(36),
                  sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("excerpt", sa.String(300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_knowledge_gap_conversations_gap_id", "knowledge_gap_conversations", ["gap_id"])
    op.create_index("ix_knowledge_gap_conversations_conversation_id", "knowledge_gap_conversations",
                    ["conversation_id"])

    with op.batch_alter_table("tiers") as batch:
        batch.add_column(sa.Column("max_knowledge_entries", sa.Integer(), nullable=True, server_default="0"))
        batch.create_check_constraint(
            "ck_tiers_knowledge_entries", "max_knowledge_entries IS NULL OR max_knowledge_entries >= 0")

    op.execute("UPDATE tiers SET max_knowledge_entries = 0 WHERE name = 'Free'")
    op.execute("UPDATE tiers SET max_knowledge_entries = 10 WHERE name = 'Mostrador'")
    op.execute("UPDATE tiers SET max_knowledge_entries = 50 WHERE name = 'Sucursal'")
    op.execute("UPDATE tiers SET max_knowledge_entries = 100 WHERE name = 'Central'")
    op.execute("UPDATE tiers SET max_knowledge_entries = NULL WHERE name = 'Interno'")

    if postgres:
        op.execute(
            "ALTER TABLE knowledge_entries ADD COLUMN tsv tsvector GENERATED ALWAYS AS "
            "(to_tsvector('spanish', public.knowledge_unaccent(title || ' ' || content || ' ' || media_text))) "
            "STORED")
        op.execute("CREATE INDEX ix_knowledge_entries_tsv ON knowledge_entries USING gin (tsv)")


def downgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        op.execute("DROP INDEX IF EXISTS ix_knowledge_entries_tsv")
        op.execute("ALTER TABLE knowledge_entries DROP COLUMN IF EXISTS tsv")

    op.drop_index("ix_knowledge_gap_conversations_conversation_id", table_name="knowledge_gap_conversations")
    op.drop_index("ix_knowledge_gap_conversations_gap_id", table_name="knowledge_gap_conversations")
    op.drop_table("knowledge_gap_conversations")
    op.drop_index("ix_knowledge_gaps_client_question_norm", table_name="knowledge_gaps")
    op.drop_index("ix_knowledge_gaps_client_id", table_name="knowledge_gaps")
    op.drop_table("knowledge_gaps")
    op.drop_index("ix_knowledge_media_client_sha256", table_name="knowledge_media")
    op.drop_index("ix_knowledge_media_entry_id", table_name="knowledge_media")
    op.drop_index("ix_knowledge_media_client_id", table_name="knowledge_media")
    op.drop_table("knowledge_media")
    op.drop_index("ix_knowledge_entries_client_id", table_name="knowledge_entries")
    op.drop_index("ix_knowledge_entries_base_id", table_name="knowledge_entries")
    op.drop_table("knowledge_entries")
    op.drop_index("ix_knowledge_bases_client_id", table_name="knowledge_bases")
    op.drop_table("knowledge_bases")

    with op.batch_alter_table("tiers") as batch:
        batch.drop_constraint("ck_tiers_knowledge_entries", type_="check")
        batch.drop_column("max_knowledge_entries")

    if postgres:
        op.execute("DROP FUNCTION IF EXISTS public.knowledge_unaccent(text)")
        op.execute("DROP EXTENSION IF EXISTS unaccent")
