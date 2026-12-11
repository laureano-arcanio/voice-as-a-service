"""Chat web: se quita `web_widgets.hide_branding` (docs/features/CHAT_WEB.md).

La marca "con Atentina" se saca para todos: el campo deja de existir en la tabla, la API, el MCP y
la pagina del iframe. El downgrade la recrea en `false` (los `true` guardados no se recuperan: la
funcion se quita).

Revision ID: 0072
Revises: 0071
Create Date: 2026-12-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("web_widgets") as t:
        t.drop_column("hide_branding")


def downgrade() -> None:
    with op.batch_alter_table("web_widgets") as t:
        t.add_column(sa.Column("hide_branding", sa.Boolean(), nullable=False, server_default=sa.false()))
