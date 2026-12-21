"""Archivos (imágenes y videos) por tenant y sus datos.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("etiqueta", sa.String(80), nullable=False),
        sa.Column("person_id", sa.String(36)),
        sa.Column("descripcion", sa.String(500), nullable=False),
        sa.Column("mime", sa.String(32), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.ForeignKeyConstraint(["tenant_id", "person_id"], ["persons.tenant_id", "persons.id"],
                                name="fk_media_files_person"),
    )
    op.create_index("ix_media_files_tenant_created", "media_files", ["tenant_id", "created_at"])
    op.create_index("ix_media_files_tenant_etiqueta", "media_files", ["tenant_id", "etiqueta"])
    op.create_index("ix_media_files_tenant_person", "media_files", ["tenant_id", "person_id"])


def downgrade() -> None:
    op.drop_table("media_files")
