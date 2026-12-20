"""Archivar una cuenta de WhatsApp (docs/features/WHATSAPP.md, "Archivar un número").

- `wa_accounts.archived_at`: la cuenta archivada no existe para la operación (no atiende, no se lista, no se edita)
  y conserva su historial. Nunca se borra la fila.
- `wa_accounts_phone_number_id_key` (0004) pasa a índice único parcial `WHERE archived_at IS NULL`: el mismo número
  se vuelve a conectar en una fila nueva, del mismo cliente o de otro.

Solo agrega. El downgrade renombra a `x` + 31 hex el phone_number_id de las archivadas que chocan con otra fila
(queda la viva o, si no hay, la archivada más nueva) y restaura la restricción única.

Revision ID: 0077
Revises: 0076
Create Date: 2026-12-19
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

INDEX = "uq_wa_accounts_phone_number_id_live"
PG_KEY = "wa_accounts_phone_number_id_key"
# En SQLite la UNIQUE de 0004 no tiene nombre: batch la refleja con este nombre.
SQLITE_NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
SQLITE_KEY = "uq_wa_accounts_phone_number_id"


def upgrade() -> None:
    postgres = op.get_bind().dialect.name == "postgresql"
    with op.batch_alter_table("wa_accounts", naming_convention=None if postgres else SQLITE_NAMING) as batch:
        batch.add_column(sa.Column("archived_at", sa.DateTime(), nullable=True))
        batch.drop_constraint(PG_KEY if postgres else SQLITE_KEY, type_="unique")
    op.create_index(INDEX, "wa_accounts", ["phone_number_id"], unique=True,
                    postgresql_where=sa.text("archived_at IS NULL"), sqlite_where=sa.text("archived_at IS NULL"))


def downgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    rows = bind.execute(sa.text(
        "SELECT id, phone_number_id, archived_at, created_at FROM wa_accounts ORDER BY phone_number_id")).all()
    by_pnid: dict[str, list] = {}
    for row in rows:
        by_pnid.setdefault(row.phone_number_id, []).append(row)
    for group in by_pnid.values():
        if len(group) < 2:
            continue
        # Se queda con el número la viva; si no hay, la archivada más nueva.
        keep = next((r for r in group if r.archived_at is None), None) or max(group, key=lambda r: r.archived_at)
        for row in group:
            if row.id != keep.id:
                bind.execute(sa.text("UPDATE wa_accounts SET phone_number_id = :p WHERE id = :id"),
                             {"p": "x" + uuid.uuid4().hex[:31], "id": row.id})
    op.drop_index(INDEX, table_name="wa_accounts")
    with op.batch_alter_table("wa_accounts") as batch:
        batch.drop_column("archived_at")
        batch.create_unique_constraint(PG_KEY if postgres else SQLITE_KEY, ["phone_number_id"])
