"""Teléfonos IP del equipo (docs/features/TELEFONOS_IP.md): team_members.ip_phone_user, ip_phone_md5 y
handoff_legs.ip_phone.

Solo agrega. `ip_phone_user` es el usuario SIP que genera la plataforma (`tel` + 12 hex), único parcial; `ip_phone_md5`
es el `md5_cred` de PJSIP (`md5("<user>:atentina:<clave>")`); `handoff_legs.ip_phone` marca los tramos que van a un
teléfono IP (no ocupan canal de Anura).

Revision ID: 0074
Revises: 0073
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None

INDEX = "uq_team_members_ip_phone_user"


def upgrade() -> None:
    with op.batch_alter_table("team_members") as t:
        t.add_column(sa.Column("ip_phone_user", sa.String(16), nullable=True))
        t.add_column(sa.Column("ip_phone_md5", sa.String(32), nullable=True))
    op.create_index(INDEX, "team_members", ["ip_phone_user"], unique=True,
                    postgresql_where=sa.text("ip_phone_user IS NOT NULL"),
                    sqlite_where=sa.text("ip_phone_user IS NOT NULL"))
    with op.batch_alter_table("handoff_legs") as t:
        t.add_column(sa.Column("ip_phone", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("handoff_legs") as t:
        t.drop_column("ip_phone")
    op.drop_index(INDEX, table_name="team_members")
    with op.batch_alter_table("team_members") as t:
        t.drop_column("ip_phone_md5")
        t.drop_column("ip_phone_user")
