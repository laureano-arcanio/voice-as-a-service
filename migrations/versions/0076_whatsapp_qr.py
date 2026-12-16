"""WhatsApp por QR (docs/features/WHATSAPP_QR.md): store cifrado del sidecar y cupo por plan.

- `wa_qr_auth`: estado de autenticacion de Baileys y mapa de contactos (`kind=contact`) por sesion
  (`session_id` = phone_number_id `qr` + 30 hex), cifrados con AES-256-GCM en el sidecar. PK de
  `session_id`, `kind` y `key_id`.
- `tiers.max_wa_qr_accounts`: cuentas QR activas por cliente (NULL = sin tope, 0 = no incluido). Nace en
  0: ningun plan lo incluye hasta que el admin lo habilite.

Solo agrega.

Revision ID: 0076
Revises: 0075
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wa_qr_auth",
        sa.Column("session_id", sa.String(32), primary_key=True),
        sa.Column("kind", sa.String(32), primary_key=True),
        sa.Column("key_id", sa.String(255), primary_key=True),
        sa.Column("value", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    with op.batch_alter_table("tiers") as batch:
        batch.add_column(sa.Column("max_wa_qr_accounts", sa.Integer(), nullable=True, server_default="0"))
        batch.create_check_constraint(
            "ck_tiers_wa_qr_accounts", "max_wa_qr_accounts IS NULL OR max_wa_qr_accounts >= 0")


def downgrade() -> None:
    with op.batch_alter_table("tiers") as batch:
        batch.drop_constraint("ck_tiers_wa_qr_accounts", type_="check")
        batch.drop_column("max_wa_qr_accounts")
    op.drop_table("wa_qr_auth")
