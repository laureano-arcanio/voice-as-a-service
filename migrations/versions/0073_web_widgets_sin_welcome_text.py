"""Chat web: se quita `web_widgets.welcome_text` (docs/features/CHAT_WEB.md).

La apertura del chat ahora es el `first_message` del agente renderizado para `webchat`, el mismo que
guarda el motor en la conversacion: el texto propio del widget ya no existe. El downgrade recrea la
columna vacia (`server_default=""`); los textos guardados no se recuperan.

Revision ID: 0073
Revises: 0072
Create Date: 2026-12-11
"""
import sqlalchemy as sa
from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("web_widgets") as t:
        t.drop_column("welcome_text")


def downgrade() -> None:
    with op.batch_alter_table("web_widgets") as t:
        t.add_column(sa.Column("welcome_text", sa.String(500), nullable=False, server_default=""))
