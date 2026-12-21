"""Filtro de las listas de conversaciones por los datos del análisis (docs/features/FILTRO_ANALISIS.md).

El dato vive en `conversations.fields` (JSONB en Postgres, texto JSON en SQLite), una clave por dato. El filtro es
`field=<nombre>:<op>[:<valor>]`, repetible (AND). El nombre y el tipo salen del catálogo del agente: la unión de los
datos de todas sus versiones."""
import re
from dataclasses import dataclass

from sqlalchemy import Numeric, String, and_, bindparam, case, cast, func, literal, or_, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.sql.functions import FunctionElement

from ..conversation.models import AnalysisField
from ..models import AgentVersion, ConversationRow
from .errors import Invalid

MAX_CONDITIONS = 5
MAX_VALUE = 200
_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")

TEXT_OPS = ("contains", "eq", "present", "empty")
OPS = {
    "string": TEXT_OPS, "email": TEXT_OPS, "email_or_phone": TEXT_OPS,
    "phone": ("contains", "present", "empty"),
    "integer": ("eq", "gte", "lte", "present", "empty"),
    "boolean": ("eq", "present", "empty"),
    "choice": ("eq", "present", "empty"),
}


@dataclass(frozen=True)
class FieldCondition:
    name: str
    type: str
    op: str
    value: str | None = None


# ---------- SQL por dialecto ----------

class _JsonText(FunctionElement):
    """El valor de `fields[nombre]` como texto (NULL si falta o es null); true/false como 'true'/'false'."""
    type = String()
    inherit_cache = True

    def __init__(self, col, name: str):
        super().__init__(col, literal(name, String()))


class _JsonKind(FunctionElement):
    """El tipo JSON de `fields[nombre]`: number, boolean, string, null, object o array (NULL si falta)."""
    type = String()
    inherit_cache = True

    def __init__(self, col, name: str):
        super().__init__(col, literal(name, String()))


@compiles(_JsonText, "postgresql")
def _text_pg(el, compiler, **kw):
    col, name = el.clauses.clauses
    return f"({compiler.process(col, **kw)} ->> CAST({compiler.process(name, **kw)} AS TEXT))"


@compiles(_JsonKind, "postgresql")
def _kind_pg(el, compiler, **kw):
    col, name = el.clauses.clauses
    return f"jsonb_typeof({compiler.process(col, **kw)} -> CAST({compiler.process(name, **kw)} AS TEXT))"


def _path(el, compiler, **kw) -> str:
    # La ruta se arma en SQL con el nombre ligado (ya validado contra [a-z][a-z0-9_]*): el SQL compilado se
    # cachea por forma, no puede llevar el nombre adentro.
    return f"('$.\"' || {compiler.process(el.clauses.clauses[1], **kw)} || '\"')"


@compiles(_JsonText)
def _text_default(el, compiler, **kw):
    col = el.clauses.clauses[0]
    c, p = compiler.process(col, **kw), _path(el, compiler, **kw)
    return (f"(CASE json_type({c}, {p}) WHEN 'true' THEN 'true' WHEN 'false' THEN 'false' "
            f"WHEN 'null' THEN NULL ELSE CAST(json_extract({c}, {p}) AS TEXT) END)")


@compiles(_JsonKind)
def _kind_default(el, compiler, **kw):
    col = el.clauses.clauses[0]
    c, p = compiler.process(col, **kw), _path(el, compiler, **kw)
    return (f"(CASE json_type({c}, {p}) WHEN 'integer' THEN 'number' WHEN 'real' THEN 'number' "
            f"WHEN 'true' THEN 'boolean' WHEN 'false' THEN 'boolean' ELSE json_type({c}, {p}) END)")


# ---------- catálogo ----------

def catalog(s: Session, agent_id: str) -> list[dict]:
    """Los datos del análisis de todas las versiones del agente: primero los de la versión vigente (en su orden),
    después los que solo están en versiones anteriores (`current: false`). Label y tipo, de la versión más nueva
    que lo declara; las opciones de un choice, la unión de las versiones (vigentes primero)."""
    rows = s.execute(select(AgentVersion.version, AgentVersion.definition["analysis"]["fields"])
                     .where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.version.desc())).all()
    out: dict[str, dict] = {}
    for index, (_, raw) in enumerate(rows):
        for item in raw if isinstance(raw, list) else []:
            try:
                f = AnalysisField.model_validate(item)
            except ValueError:
                continue
            entry = out.get(f.name)
            if entry is None:
                entry = out[f.name] = {"name": f.name, "label": f.label or f.name, "type": f.type, "options": [],
                                       "current": index == 0}
            for option in f.options or []:
                if option not in entry["options"]:
                    entry["options"].append(option)
    return sorted(out.values(), key=lambda e: not e["current"])   # estable: respeta el orden de aparición


# ---------- parseo ----------

def _bad(raw: str, why: str) -> Invalid:
    return Invalid(f"Filtro de dato inválido ({raw[:60]!r}): {why}", "invalid_field_filter")


def parse(s: Session, agent_id: str, raws: list[str] | None) -> list[FieldCondition]:
    """Valida cada `nombre:op[:valor]` contra el catálogo del agente. 422 `invalid_field_filter`."""
    if not raws:
        return []
    if len(raws) > MAX_CONDITIONS:
        raise Invalid(f"Hasta {MAX_CONDITIONS} filtros de dato", "invalid_field_filter")
    types = {f["name"]: f for f in catalog(s, agent_id)}
    out = []
    for raw in raws:
        parts = raw.split(":", 2)
        name, op = parts[0], parts[1] if len(parts) > 1 else ""
        value = parts[2] if len(parts) > 2 else None
        if not op:
            raise _bad(raw, "el formato es nombre:operador[:valor]")
        if not _NAME.match(name) or name not in types:
            raise _bad(raw, f"el agente no tiene el dato «{name[:40]}»")
        ftype = types[name]["type"]
        if op not in OPS[ftype]:
            raise _bad(raw, f"un dato {ftype} admite {', '.join(OPS[ftype])}")
        if op in ("present", "empty"):
            value = None
        else:
            if value is None or value == "":
                raise _bad(raw, "falta el valor")
            if len(value) > MAX_VALUE:
                raise _bad(raw, f"el valor llega a {MAX_VALUE} caracteres")
            value = _normalize(raw, ftype, op, value)
        out.append(FieldCondition(name, ftype, op, value))
    return out


def _normalize(raw: str, ftype: str, op: str, value: str) -> str:
    if ftype == "integer":
        if not value.isascii() or not value.isdigit():
            raise _bad(raw, "el valor es un entero >= 0")
        return str(int(value))
    if ftype == "boolean":
        if value.lower() not in ("true", "false"):
            raise _bad(raw, "el valor es true o false")
        return value.lower()
    if ftype == "phone":
        digits = "".join(c for c in value if c.isdigit())
        if not digits:
            raise _bad(raw, "el valor no tiene dígitos")
        return digits
    return value


# ---------- SQL ----------

def _condition(c: FieldCondition) -> ColumnElement:
    col = ConversationRow.fields
    text = _JsonText(col, c.name)
    if c.op == "present":
        return and_(text.is_not(None), text != "")
    if c.op == "empty":
        return or_(text.is_(None), text == "")
    if c.type == "integer":
        number = case((_JsonKind(col, c.name) == "number", cast(text, Numeric)), else_=None)
        bound = int(c.value)
        return {"eq": number == bound, "gte": number >= bound, "lte": number <= bound}[c.op]
    if c.type == "boolean":
        return and_(_JsonKind(col, c.name) == "boolean", text == c.value)
    if c.op == "contains":
        return text.icontains(c.value, autoescape=True)
    return func.lower(text) == c.value.lower()


def conditions(conds: list[FieldCondition]) -> list[ColumnElement]:
    return [_condition(c) for c in conds]
