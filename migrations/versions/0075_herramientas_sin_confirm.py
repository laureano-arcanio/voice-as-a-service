"""Herramientas sin `confirm` (docs/features/HERRAMIENTAS.md): el pedido de confirmación va escrito en la descripción.

En `tools.definition` y `tool_versions.definition`, con `confirm: true` la descripción pasa a
`description.strip() + " " + FRASE`, la misma que sumaba `openai_tool`: el modelo recibe el mismo texto. Después se
quita la clave `confirm` en todas las filas. Si alguna descripción queda en más de 1.000 caracteres (el tope del
schema), aborta sin tocar nada y nombra los ids. No toca `revision` ni `definition_legacy`.

La frase está copiada acá y no se importa de `app/`: la migración no cambia aunque cambie el código.

Downgrade: donde la descripción termina en `" " + FRASE`, la saca y pone `confirm: true`; en el resto, `confirm: false`
(lo que escribía la versión anterior al guardar).

Revision ID: 0075
Revises: 0074
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None

FRASE = "Antes de usarla, confirmá con la persona lo que vas a hacer."
MAX_DESCRIPTION = 1000
BATCH = 200

JSONDoc = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TABLES = tuple(sa.table(name, sa.column("id", sa.String), sa.column("definition", JSONDoc))
               for name in ("tools", "tool_versions"))


def _by_id(bind, table):
    """Las filas de a lotes, por id creciente."""
    last = ""
    while rows := bind.execute(sa.select(table).where(table.c.id > last).order_by(table.c.id).limit(BATCH)).all():
        for row in rows:
            last = row.id
            yield row


def _upgraded(definition: dict) -> dict:
    out = dict(definition)
    if out.pop("confirm", None) is True and isinstance(out.get("description"), str):
        out["description"] = f"{out['description'].strip()} {FRASE}"
    return out


def _downgraded(definition: dict) -> dict:
    out = dict(definition)
    description = out.get("description")
    confirm = isinstance(description, str) and description.endswith(" " + FRASE)
    if confirm:
        out["description"] = description.removesuffix(" " + FRASE)
    out["confirm"] = confirm
    return out


def _rewrite(bind, change) -> None:
    for table in TABLES:
        for row in _by_id(bind, table):
            if isinstance(row.definition, dict) and (new := change(row.definition)) != row.definition:
                bind.execute(table.update().where(table.c.id == row.id).values(definition=new))


def upgrade() -> None:
    bind = op.get_bind()
    # Primero el chequeo: si alguna no entra en el tope, falla sin escribir nada.
    long = [f"{table.name} {row.id}" for table in TABLES for row in _by_id(bind, table)
            if isinstance(row.definition, dict)
            and len(_upgraded(row.definition).get("description") or "") > MAX_DESCRIPTION]
    if long:
        raise RuntimeError(f"La 0075 no puede seguir: con la frase de confirm, la descripción pasa de "
                           f"{MAX_DESCRIPTION} caracteres en {', '.join(long)}. Acortala y volvé a migrar.")
    _rewrite(bind, _upgraded)


def downgrade() -> None:
    _rewrite(op.get_bind(), _downgraded)
