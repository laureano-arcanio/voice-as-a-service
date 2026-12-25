"""Llamadas de WhatsApp por QR atendidas por el agente (docs/features/WHATSAPP_QR.md, "Llamadas"): 0081.

Solo agrega:
- `wa_accounts.answer_calls` (bool, default false): la cuenta QR atiende las llamadas de voz con su agente.
- `call_logs.wa_account_id` (FK `wa_accounts`, SET NULL, con índice): la cuenta QR por la que entró la llamada.

Downgrade: saca las dos columnas.

Revision ID: 0081
Revises: 0080
Create Date: 2026-12-24
"""
import sqlalchemy as sa
from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("wa_accounts") as batch:
        batch.add_column(sa.Column("answer_calls", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("call_logs") as batch:
        batch.add_column(sa.Column("wa_account_id", sa.String(36), nullable=True))
        batch.create_foreign_key("fk_call_logs_wa_account_id", "wa_accounts", ["wa_account_id"], ["id"],
                                 ondelete="SET NULL")
        batch.create_index("ix_call_logs_wa_account_id", ["wa_account_id"])


def downgrade() -> None:
    with op.batch_alter_table("call_logs") as batch:
        batch.drop_index("ix_call_logs_wa_account_id")
        batch.drop_constraint("fk_call_logs_wa_account_id", type_="foreignkey")
        batch.drop_column("wa_account_id")
    with op.batch_alter_table("wa_accounts") as batch:
        batch.drop_column("answer_calls")
