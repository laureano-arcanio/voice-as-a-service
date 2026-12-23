"""Base de conocimiento: bases, entradas, búsqueda híbrida y embeddings (docs/features/CONOCIMIENTO.md).

- Bases y entradas del cliente, con tope del plan (`tiers.max_knowledge_entries`, 0 = no incluido, techo global de
  2.000) y `revision` de la base que sube con cualquier cambio de entradas (invalida el caché de matrices).
- Búsqueda híbrida sin respaldo: en paralelo el embedding de la consulta (default de embeddings del catálogo, 800 ms)
  y, en `asyncio.to_thread`, la léxica y las matrices del caché (solo la huella actual); RRF (k=60) combina las dos.
  Sin embedder (sin modelo, key ilegible, circuito abierto, timeout o error): `ok=False`, sin resultados y sin léxica.
- Un solo barredor (`knowledge_embed_loop`) completa y recalcula embeddings pendientes (NULL, sin huella u otra
  huella): una tanda por cliente por ronda (huecos primero, cada cliente con su key), ritmo entre pedidos, despierta
  con `kick()` o cada `KNOWLEDGE_EMBED_TICK_SECONDS`, espera 30 s ante error (tres seguidos, al tick) y limpia
  `knowledge_search_minutes` de más de un día. `embed_pending` hace una ronda; `embed_until_done` la repite para la
  CLI.
"""
import asyncio
import csv
import datetime
import io
import logging
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import numpy as np
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..db import utcnow
from ..llm import embeddings
from ..models import (
    Agent,
    Client,
    KnowledgeBase,
    KnowledgeEntry,
    KnowledgeGap,
    KnowledgeMedia,
    KnowledgeSearchMinute,
)
from ..tools import schema as S
from . import limits as limits_service
from . import media_store
from .errors import Conflict, Forbidden, Invalid, NotFound, QuotaExceeded

logger = logging.getLogger(__name__)

MAX_BASES_PER_CLIENT = 20
MAX_ENTRIES_CEILING = 2_000
MAX_IMPORT_ROWS = 2_000
MAX_TITLE = 300
MAX_CONTENT = 4_000
MAX_DESCRIPTION = 500
# Tope de tiempo de la embed de guardar (la de la consulta usa KNOWLEDGE_EMBED_TIMEOUT_MS).
EMBED_TIMEOUT = 10.0
# RRF: k=60, las `max_results` mejores de la fusión semántica + léxica.
RRF_K = 60
EMBED_BATCH = 100
# Espera tras un error del barrido y cuántos seguidos pasan a esperar el tick.
EMBED_ERROR_SECONDS = 30.0
EMBED_ERRORS_TO_TICK = 3
# Retención de los contadores de búsquedas por minuto.
SEARCH_MINUTES_RETENTION = datetime.timedelta(days=1)


@dataclass
class SearchOutcome:
    """El resultado de `search`, listo para la API y para el motor. `ok=False`: no se pudo embeber la consulta,
    `results` vacío y `reason` con el motivo."""
    results: list[dict]
    ok: bool
    reason: str | None


def _entry_text(row: KnowledgeEntry) -> str:
    return f"{row.title}\n{row.content}\n{row.media_text}".strip()


# ---------- validacion ----------

def _check_slug(slug: str) -> str:
    if not S.SLUG_RE.fullmatch(slug):
        raise Invalid("slug: minúsculas, números y _ (ej. precios), de 2 a 64", "invalid_knowledge",
                      [{"path": "slug", "message": "minúsculas, números y _ (ej. precios), de 2 a 64"}])
    return slug


def _check_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > 100:
        raise Invalid("name: entre 1 y 100 caracteres", "invalid_knowledge",
                      [{"path": "name", "message": "entre 1 y 100 caracteres"}])
    return name


def _check_description(description: str) -> str:
    description = (description or "").strip()
    if len(description) > MAX_DESCRIPTION:
        raise Invalid(f"description: hasta {MAX_DESCRIPTION} caracteres", "invalid_knowledge",
                      [{"path": "description", "message": f"hasta {MAX_DESCRIPTION} caracteres"}])
    return description


def _check_title(title: str) -> str:
    title = title.strip()
    if not title or len(title) > MAX_TITLE:
        raise Invalid(f"title: entre 1 y {MAX_TITLE} caracteres", "invalid_knowledge",
                      [{"path": "title", "message": f"entre 1 y {MAX_TITLE} caracteres"}])
    return title


def _check_content(content: str) -> str:
    content = (content or "").strip()
    if len(content) > MAX_CONTENT:
        raise Invalid(f"content: hasta {MAX_CONTENT} caracteres", "invalid_knowledge",
                      [{"path": "content", "message": f"hasta {MAX_CONTENT} caracteres"}])
    return content


# ---------- plan y topes ----------

def entries_count(s: Session, client_id: str) -> int:
    return s.scalar(select(func.count()).select_from(KnowledgeEntry)
                    .where(KnowledgeEntry.client_id == client_id)) or 0


def check_plan(s: Session, client_id: str, *, adding: bool = False) -> limits_service.Limits:
    """0 -> Forbidden `knowledge_not_in_plan`; tope del plan (o el techo de 2.000) -> `knowledge_limit`."""
    client = s.get(Client, client_id)
    if client is None:
        raise NotFound("Cliente inexistente")
    lim = limits_service.effective_limits(s, client)
    if lim.max_knowledge_entries == 0:
        raise Forbidden("Tu plan no incluye la base de conocimiento.", "knowledge_not_in_plan")
    cap = MAX_ENTRIES_CEILING if lim.max_knowledge_entries is None \
        else min(lim.max_knowledge_entries, MAX_ENTRIES_CEILING)
    if adding and entries_count(s, client_id) >= cap:
        raise QuotaExceeded(f"Tu plan incluye hasta {cap} entradas de conocimiento.", "knowledge_limit")
    return lim


# ---------- bases ----------

def list_bases(s: Session, client_id: str) -> list[KnowledgeBase]:
    return list(s.scalars(select(KnowledgeBase).where(KnowledgeBase.client_id == client_id)
                          .order_by(KnowledgeBase.slug)))


def get_base(s: Session, client_id: str, slug: str) -> KnowledgeBase:
    row = s.scalar(select(KnowledgeBase).where(KnowledgeBase.client_id == client_id,
                                               KnowledgeBase.slug == slug))
    if row is None:
        raise NotFound(f"Base inexistente: {slug}")
    return row


def agent_bases(s: Session, client_id: str, slugs: list[str]) -> list[dict]:
    """Las bases del agente ({slug, name, description}) en el orden de `slugs`. Las que no existen (borradas) o
    son de otro cliente no entran: la usa el motor para ofrecer search_knowledge (app/tools/conversation.py)."""
    rows = {r.slug: r for r in s.scalars(select(KnowledgeBase).where(
        KnowledgeBase.client_id == client_id, KnowledgeBase.slug.in_(list(slugs))))}
    return [{"slug": slug, "name": rows[slug].name, "description": rows[slug].description}
            for slug in slugs if slug in rows]


def bases_have_media(s: Session, client_id: str, slugs: list[str]) -> bool:
    """True si alguna de esas bases del cliente tiene medios en entradas habilitadas (las que puede mostrar
    search_knowledge): decide si el agente ofrece send_media en el primer turno."""
    if not slugs:
        return False
    return s.scalar(select(KnowledgeMedia.id).join(KnowledgeEntry, KnowledgeEntry.id == KnowledgeMedia.entry_id)
                    .join(KnowledgeBase, KnowledgeBase.id == KnowledgeEntry.base_id).where(
                        KnowledgeMedia.client_id == client_id, KnowledgeEntry.client_id == client_id,
                        KnowledgeBase.client_id == client_id, KnowledgeBase.slug.in_(list(slugs)),
                        KnowledgeEntry.enabled.is_(True)).limit(1)) is not None


def base_used_by(s: Session, client_id: str) -> dict[str, list[dict]]:
    """slug -> agentes vigentes (no archivados) del cliente que la usan: [{id, slug, name}]."""
    out: dict[str, list[dict]] = {}
    for agent in s.scalars(select(Agent).where(Agent.client_id == client_id, Agent.archived_at.is_(None))):
        bases = (agent.definition.get("knowledge") or {}).get("bases") or []
        for slug in bases:
            if slug:
                out.setdefault(slug, []).append({"id": agent.id, "slug": agent.slug, "name": agent.name})
    return out


def create_base(s: Session, client_id: str, slug: str, name: str, description: str = "") -> KnowledgeBase:
    _check_slug(slug)
    check_plan(s, client_id)
    if s.scalar(select(KnowledgeBase.id).where(KnowledgeBase.client_id == client_id,
                                               KnowledgeBase.slug == slug)):
        raise Conflict(f"Ya hay una base {slug!r}", "knowledge_base_slug_taken")
    if len(list_bases(s, client_id)) >= MAX_BASES_PER_CLIENT:
        raise Invalid(f"Un cliente puede tener hasta {MAX_BASES_PER_CLIENT} bases", "invalid_knowledge",
                      [{"path": "slug", "message": f"hasta {MAX_BASES_PER_CLIENT} bases por cliente"}])
    row = KnowledgeBase(client_id=client_id, slug=slug, name=_check_name(name),
                        description=_check_description(description))
    s.add(row)
    s.flush()
    return row


def update_base(s: Session, row: KnowledgeBase, name: str, description: str | None) -> KnowledgeBase:
    row.name = _check_name(name)
    if description is not None:
        row.description = _check_description(description)
    return row


def delete_base(s: Session, row: KnowledgeBase) -> None:
    if agents := base_used_by(s, row.client_id).get(row.slug):
        raise Conflict("La usan los agentes: " + ", ".join(a["name"] for a in agents)
                       + ". Sacala de cada uno antes.", "knowledge_base_in_use")
    s.delete(row)


# ---------- entradas ----------

def _bump_revision(base: KnowledgeBase) -> None:
    """Cualquier cambio de entradas sube la revision de la base (invalida el cache de matrices)."""
    base.revision += 1


def _embed_entry(row: KnowledgeEntry, *, embed: bool = True, timeout: float = EMBED_TIMEOUT) -> None:
    """El embedding de titulo + contenido + media_text al guardar, con caida a NULL (lo completa el barrido).
    Guarda la huella del embedder que genero el vector; sin embedder disponible, NULL."""
    if not embed:
        row.embedding = None
        row.embedding_model = None
        return
    emb = embeddings.resolve(row.client_id)
    if isinstance(emb, embeddings.Unavailable):
        row.embedding = None
        row.embedding_model = None
        return
    try:
        vec = embeddings.embed_sync(emb, [_entry_text(row)], timeout=timeout)[0]
        row.embedding = vec.astype(np.float32).tobytes()
        row.embedding_model = emb.fingerprint
    except Exception:
        logger.warning("knowledge: no se pudo embeder la entrada %s", row.id)
        row.embedding = None
        row.embedding_model = None


def list_entries(s: Session, client_id: str, base: KnowledgeBase, *, q: str | None = None,
                 offset: int = 0, limit: int = 50) -> tuple[list[KnowledgeEntry], int]:
    where = [KnowledgeEntry.client_id == client_id, KnowledgeEntry.base_id == base.id]
    if q:
        like = f"%{q.strip()}%"
        where.append(or_(KnowledgeEntry.title.ilike(like), KnowledgeEntry.content.ilike(like),
                         KnowledgeEntry.media_text.ilike(like)))
    total = s.scalar(select(func.count()).select_from(KnowledgeEntry).where(*where)) or 0
    rows = list(s.scalars(select(KnowledgeEntry).where(*where).order_by(KnowledgeEntry.created_at.desc())
                          .offset(offset).limit(limit)))
    return rows, total


def get_entry(s: Session, client_id: str, base: KnowledgeBase, entry_id: str) -> KnowledgeEntry:
    row = s.scalar(select(KnowledgeEntry).where(KnowledgeEntry.id == entry_id,
                                                KnowledgeEntry.client_id == client_id,
                                                KnowledgeEntry.base_id == base.id))
    if row is None:
        raise NotFound(f"Entrada inexistente: {entry_id}")
    return row


def create_entry(s: Session, base: KnowledgeBase, *, title: str, content: str, source: str = "manual",
                 media_text: str = "", user_id: str | None = None, embed: bool = True) -> KnowledgeEntry:
    _check_title(title)
    _check_content(content)
    check_plan(s, base.client_id, adding=True)
    row = KnowledgeEntry(base_id=base.id, client_id=base.client_id, title=title, content=content,
                         source=source, media_text=(media_text or "").strip(), updated_by=user_id)
    s.add(row)
    _bump_revision(base)
    s.flush()
    _embed_entry(row, embed=embed)
    return row


def update_entry(s: Session, entry: KnowledgeEntry, *, title: str, content: str,
                 media_text: str | None = None, user_id: str | None = None,
                 embed: bool = True) -> KnowledgeEntry:
    entry.title = _check_title(title)
    entry.content = _check_content(content)
    if media_text is not None:
        entry.media_text = media_text.strip()
    entry.updated_by = user_id
    base = s.get(KnowledgeBase, entry.base_id)
    _bump_revision(base)
    s.flush()
    _embed_entry(entry, embed=embed)
    return entry


def set_enabled(s: Session, entry: KnowledgeEntry, enabled: bool, *, embed: bool = True) -> KnowledgeEntry:
    entry.enabled = enabled
    base = s.get(KnowledgeBase, entry.base_id)
    _bump_revision(base)
    if enabled and entry.embedding is None:
        s.flush()
        _embed_entry(entry, embed=embed)
    return entry


def delete_entry(s: Session, entry: KnowledgeEntry) -> None:
    base = s.get(KnowledgeBase, entry.base_id)
    s.delete(entry)
    _bump_revision(base)


def refresh_media(s: Session, entry: KnowledgeEntry, *, user_id: str | None = None,
                  embed: bool = False) -> KnowledgeEntry:
    """Rehace `media_text` desde las descripciones de los medios de la entrada (en su orden), sube la
    revision de la base y recalcula el embedding si `embed` (por defecto NO: los cambios de medios no
    llaman al proveedor dentro del lock; la entrada queda con `embedding` NULL y la embebe el barrido o
    una tarea en segundo plano después de responder). Lo usan los cambios de medios
    (app/services/knowledge_media.py)."""
    textos = list(s.scalars(select(KnowledgeMedia.description).where(
        KnowledgeMedia.entry_id == entry.id).order_by(KnowledgeMedia.position, KnowledgeMedia.id)))
    entry.media_text = " ".join(t for t in textos if t).strip()
    entry.updated_by = user_id
    base = s.get(KnowledgeBase, entry.base_id)
    _bump_revision(base)
    s.flush()
    _embed_entry(entry, embed=embed)
    return entry


# ---------- import CSV ----------

_HEADER_WORDS = {"base", "pregunta", "respuesta", "question", "answer", "titulo", "title",
                 "contenido", "content"}


def decode_csv(data: bytes) -> str:
    """El texto del CSV: UTF-8 (con o sin BOM) y, si no decodifica, cp1252 (Excel en español guarda así).
    Si ninguna de las dos sirve, 422: no es un CSV de texto."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise Invalid("El CSV tiene que estar en UTF-8", "invalid_knowledge")


def parse_csv(texto: str) -> tuple[list[dict], list[dict]]:
    """CSV (UTF-8 con o sin BOM, coma o punto y coma, encabezado opcional, hasta 2.000 filas).

    Columnas: `base,pregunta,respuesta` o `pregunta,respuesta` (la base puede venir en cada fila o
    tomarla la ruta). Pasa el texto entero a `csv.reader` (sin filtrar líneas antes: una respuesta entre
    comillas con una línea en blanco conserva el párrafo) y saltea los registros vacíos después de
    parsear. Devuelve (filas, errores): filas [{row, base, title, content}] y errores [{row, message}],
    con `row` el número de línea original del archivo (`reader.line_num`; 1 = primer registro).
    """
    texto = texto.lstrip("\ufeff")
    primera = (texto.splitlines() or [""])[0]
    delim = ";" if primera.count(";") > primera.count(",") else ","
    if not texto.strip():
        return [], [{"row": 1, "message": "CSV vacío"}]
    crudas: list[tuple[int, list[str]]] = []
    try:
        reader = csv.reader(io.StringIO(texto), delimiter=delim)
        for fila in reader:
            if any(c.strip() for c in fila):
                crudas.append((reader.line_num, fila))
                if len(crudas) > MAX_IMPORT_ROWS + 1:
                    return [], [{"row": 1, "message": f"Hasta {MAX_IMPORT_ROWS} filas por import"}]
    except csv.Error as e:
        return [], [{"row": 1, "message": f"CSV inválido: {e}"}]
    if not crudas:
        return [], [{"row": 1, "message": "CSV vacío"}]

    inicio = 0
    if any((c.strip().lower() in _HEADER_WORDS) for c in crudas[0][1]):
        inicio = 1
    filas: list[dict] = []
    errores: list[dict] = []
    for line_num, fila in crudas[inicio:]:
        celdas = [c.strip() for c in fila]
        if len(celdas) >= 3:
            base, title, content = celdas[0], celdas[1], celdas[2]
        elif len(celdas) == 2:
            base, title, content = None, celdas[0], celdas[1]
        else:
            errores.append({"row": line_num,
                            "message": "Cada fila lleva 2 o 3 columnas (pregunta,respuesta[ y base])"})
            continue
        if not title:
            errores.append({"row": line_num, "message": "La pregunta (título) no puede estar vacía"})
            continue
        if len(title) > MAX_TITLE:
            errores.append({"row": line_num, "message": f"La pregunta supera {MAX_TITLE} caracteres"})
            continue
        if len(content) > MAX_CONTENT:
            errores.append({"row": line_num, "message": f"La respuesta supera {MAX_CONTENT} caracteres"})
            continue
        filas.append({"row": line_num, "base": base, "title": title, "content": content})
    return filas, errores


def import_entries(s: Session, base: KnowledgeBase, filas: list[dict], *,
                   bases: dict[str, KnowledgeBase] | None = None,
                   user_id: str | None = None, embed: bool = True) -> int:
    """Crea las filas ya validadas por `parse_csv`, todo o nada (el commit lo hace la ruta). El tope del
    plan se chequea contra el total que va a quedar. Si la fila trae `base`, se resuelve con `bases`
    (slug -> base del cliente); sin ella va a `base`. Un solo `flush` y un solo `_bump_revision` por base
    tocada, no uno por fila."""
    if not filas:
        raise Invalid("No hay filas para importar", "invalid_knowledge")
    targets: list[KnowledgeBase] = []
    for f in filas:
        _check_title(f["title"])
        _check_content(f["content"])
        target = base
        if f.get("base"):
            _check_slug(f["base"])
            if bases is not None:
                target = bases.get(f["base"])
                if target is None:
                    raise Invalid(f"Base inexistente: {f['base']}", "invalid_knowledge",
                                  [{"path": "base", "message": f"Base inexistente: {f['base']}"}])
        targets.append(target)
    lim = check_plan(s, base.client_id, adding=False)
    cap = MAX_ENTRIES_CEILING if lim.max_knowledge_entries is None \
        else min(lim.max_knowledge_entries, MAX_ENTRIES_CEILING)
    if entries_count(s, base.client_id) + len(filas) > cap:
        raise QuotaExceeded(f"Tu plan incluye hasta {cap} entradas de conocimiento.", "knowledge_limit")
    rows: list[KnowledgeEntry] = []
    tocadas: dict[str, KnowledgeBase] = {}
    for f, target in zip(filas, targets):
        row = KnowledgeEntry(base_id=target.id, client_id=base.client_id, title=f["title"],
                             content=f["content"], source="import", updated_by=user_id)
        s.add(row)
        rows.append(row)
        tocadas[target.id] = target
    s.flush()
    for target in tocadas.values():
        _bump_revision(target)
    for row in rows:
        _embed_entry(row, embed=embed)
    return len(filas)


# ---------- búsqueda híbrida ----------

@dataclass
class _Matrix:
    base_slug: str
    matrix: np.ndarray
    entries: list[tuple[str, str, str]]  # (entry_id, title, content)


_cache: OrderedDict[tuple[str, int, str], _Matrix] = OrderedDict()
_cache_lock = threading.Lock()


def _evict() -> None:
    budget = settings.knowledge_cache_mb * 1024 * 1024
    total = sum(m.matrix.nbytes for m in _cache.values())
    while total > budget and _cache:
        _, old = _cache.popitem(last=False)
        total -= old.matrix.nbytes


def _matrix_for(s: Session, base: KnowledgeBase, fingerprint: str) -> _Matrix:
    """La matriz de una base del cache, o la carga: entradas `enabled` con embedding de esa huella, solo la
    dimension mas comun (las mezcladas se ignoran)."""
    key = (base.id, base.revision, fingerprint)
    with _cache_lock:
        m = _cache.get(key)
        if m is not None:
            _cache.move_to_end(key)
            return m
    rows = s.scalars(select(KnowledgeEntry).where(
        KnowledgeEntry.client_id == base.client_id, KnowledgeEntry.base_id == base.id,
        KnowledgeEntry.enabled.is_(True), KnowledgeEntry.embedding.isnot(None),
        KnowledgeEntry.embedding_model == fingerprint)).all()
    by_dim: dict[int, tuple[list[np.ndarray], list[tuple[str, str, str]]]] = {}
    for r in rows:
        try:
            v = np.frombuffer(r.embedding, dtype=np.float32)
        except Exception:
            continue
        if not v.size:
            continue
        vectors, entries = by_dim.setdefault(int(v.size), ([], []))
        vectors.append(v)
        entries.append((r.id, r.title, r.content))
    if by_dim:
        dim = max(by_dim, key=lambda d: (len(by_dim[d][0]), -d))
        vectors, entries = by_dim[dim]
        matrix = np.stack(vectors).astype(np.float32)
    else:
        entries, matrix = [], np.zeros((0, 0), dtype=np.float32)
    m = _Matrix(base_slug=base.slug, matrix=matrix, entries=entries)
    with _cache_lock:
        _cache[key] = m
        _cache.move_to_end(key)
        _evict()
    return m


def _bases_for_search(s: Session, client_id: str, bases: list[str] | None) -> list[KnowledgeBase]:
    """Las bases del cliente en `bases` (obligatorio y no vacio: sin bases no se busca nada)."""
    if not bases:
        return []
    q = select(KnowledgeBase).where(KnowledgeBase.client_id == client_id,
                                    KnowledgeBase.slug.in_(list(bases)))
    return list(s.scalars(q))


def _norm_word(w: str) -> str:
    return unicodedata.normalize("NFKD", w).encode("ascii", "ignore").decode().lower()


def _lexical(s: Session, client_id: str, base_by_id: dict[str, KnowledgeBase],
             query: str) -> list[dict]:
    dialect = s.get_bind().dialect.name
    if dialect == "postgresql":
        return _lexical_pg(s, client_id, base_by_id, query)
    return _lexical_sqlite(s, client_id, base_by_id, query)


def _tsquery_terms(query: str) -> str:
    return " | ".join(re.findall(r"\w+", query, flags=re.UNICODE))


def _lexical_pg(s: Session, client_id: str, base_by_id: dict[str, KnowledgeBase],
                query: str) -> list[dict]:
    terms = _tsquery_terms(query)
    if not terms:
        return []
    rows = s.execute(text(
        "SELECT e.id, e.base_id, e.title, e.content, "
        "ts_rank(e.tsv, to_tsquery('spanish', knowledge_unaccent(:q))) AS rank "
        "FROM knowledge_entries e "
        "WHERE e.client_id = :cid AND e.enabled AND e.base_id = ANY(:bases) "
        "AND e.tsv @@ to_tsquery('spanish', knowledge_unaccent(:q))"),
        {"cid": client_id, "bases": list(base_by_id), "q": terms}).all()
    out = []
    for entry_id, base_id, title, content, rank in rows:
        base = base_by_id.get(base_id)
        out.append({"entry_id": entry_id, "base": base.slug if base else "",
                    "title": title, "content": content, "score": float(rank or 0.0)})
    out.sort(key=lambda r: -r["score"])
    return out


def _lexical_sqlite(s: Session, client_id: str, base_by_id: dict[str, KnowledgeBase],
                    query: str) -> list[dict]:
    words = [w for w in (_norm_word(x) for x in re.findall(r"\w+", query)) if w]
    if not words:
        return []
    conds = []
    for w in words:
        like = f"%{w}%"
        conds.append(or_(KnowledgeEntry.title.ilike(like), KnowledgeEntry.content.ilike(like),
                         KnowledgeEntry.media_text.ilike(like)))
    rows = s.scalars(select(KnowledgeEntry).where(
        KnowledgeEntry.client_id == client_id, KnowledgeEntry.enabled.is_(True),
        KnowledgeEntry.base_id.in_(list(base_by_id)), or_(*conds))).all()
    out = []
    for r in rows:
        cuerpo = _norm_word(f"{r.title} {r.content} {r.media_text}")
        score = sum(1 for w in words if w in cuerpo)
        base = base_by_id.get(r.base_id)
        out.append({"entry_id": r.id, "base": base.slug if base else "",
                    "title": r.title, "content": r.content, "score": float(score)})
    out.sort(key=lambda r: -r["score"])
    return out


def _semantic(matrices: list[_Matrix], query_vec: np.ndarray) -> list[tuple[str, str, str, str, float]]:
    out = []
    for m in matrices:
        if m.matrix.shape[0] == 0 or m.matrix.shape[1] != query_vec.shape[0]:
            continue
        sims = m.matrix @ query_vec
        for (entry_id, title, content), sim in zip(m.entries, sims):
            s_val = float(sim)
            if s_val >= settings.knowledge_min_similarity:
                out.append((entry_id, m.base_slug, title, content, s_val))
    out.sort(key=lambda r: -r[4])
    return out


def _rrf(semantic: list[tuple[str, str, str, str, float]], lexical: list[dict],
         max_results: int) -> list[dict]:
    scores: dict[str, float] = {}
    meta: dict[str, dict] = {}
    for rank, (entry_id, base, title, content, sim) in enumerate(semantic):
        scores[entry_id] = 1.0 / (RRF_K + rank + 1)
        meta[entry_id] = {"entry_id": entry_id, "base": base, "title": title, "content": content,
                          "semantic_score": sim, "lexical_score": None}
    for rank, row in enumerate(lexical):
        entry_id = row["entry_id"]
        scores[entry_id] = scores.get(entry_id, 0.0) + 1.0 / (RRF_K + rank + 1)
        if entry_id in meta:
            meta[entry_id]["lexical_score"] = row["score"]
        else:
            meta[entry_id] = {"entry_id": entry_id, "base": row["base"], "title": row["title"],
                              "content": row["content"], "semantic_score": None,
                              "lexical_score": row["score"]}
    out = []
    for entry_id, rrf in sorted(scores.items(), key=lambda kv: -kv[1])[:max_results]:
        out.append({**meta[entry_id], "score": rrf})
    return out


def _reason(e: Exception) -> str:
    # Sin el tipo concreto ni la key: el motivo va a la traza de la búsqueda.
    return "embedding: timeout" if "timeout" in type(e).__name__.lower() else "embedding: error"


_minute_tasks: set[asyncio.Task] = set()


def _record_search_minute(sessions: sessionmaker[Session], source: str, ok: bool) -> None:
    """Suma 1 a `ok` o `failed` del minuto actual y origen (upsert en Postgres y SQLite)."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    minute = utcnow().replace(second=0, microsecond=0)
    with sessions() as s:
        insert = pg_insert if s.get_bind().dialect.name == "postgresql" else sqlite_insert
        stmt = insert(KnowledgeSearchMinute).values(
            minute=minute, source=source, ok=1 if ok else 0, failed=0 if ok else 1)
        stmt = stmt.on_conflict_do_update(
            index_elements=["minute", "source"],
            set_={"ok": KnowledgeSearchMinute.ok + (1 if ok else 0),
                  "failed": KnowledgeSearchMinute.failed + (0 if ok else 1)})
        s.execute(stmt)
        s.commit()


def _schedule_search_minute(sessions: sessionmaker[Session], source: str, ok: bool) -> None:
    """Registra la búsqueda del minuto en un hilo, sin esperar: un error se loguea y no toca la búsqueda."""
    async def run() -> None:
        try:
            await asyncio.to_thread(_record_search_minute, sessions, source, ok)
        except Exception:
            logger.exception("knowledge: no se pudo registrar la busqueda del minuto")

    task = asyncio.create_task(run())
    _minute_tasks.add(task)
    task.add_done_callback(_minute_tasks.discard)


async def search(sessions: sessionmaker[Session], client_id: str, query: str, *,
                 bases: list[str], max_results: int = 3,
                 channel: str | None = None) -> SearchOutcome:
    """Búsqueda híbrida sin respaldo. En paralelo el embedding de la consulta (default de embeddings del
    catálogo, 800 ms) y, en un hilo, la léxica y las matrices (el worker no puede trabar el loop del audio).
    Sin embedder o si falla: `ok=False`, sin resultados y sin léxica, con el motivo. `bases` es obligatorio y
    no vacío: solo busca en esas bases del cliente. Con un `channel` que muestra medios
    (`S.channel_shows_media`), cada resultado suma `media: [{id, tipo, descripcion}]` en una consulta.
    Al final suma a `knowledge_search_minutes` en un hilo, sin esperar."""
    emb = embeddings.resolve(client_id, query=True)
    if isinstance(emb, embeddings.Unavailable):
        _schedule_search_minute(sessions, emb.source, False)
        return SearchOutcome(results=[], ok=False, reason=emb.reason)
    embed_task = asyncio.create_task(
        embeddings.embed(emb, [query], timeout=settings.knowledge_embed_timeout_ms / 1000, query=True))

    def _db() -> tuple[list[_Matrix], list[dict]]:
        with sessions() as s:
            base_rows = _bases_for_search(s, client_id, bases)
            by_id = {b.id: b for b in base_rows}
            matrices = [_matrix_for(s, b, emb.fingerprint) for b in base_rows]
            lexical = _lexical(s, client_id, by_id, query)
        return matrices, lexical

    try:
        matrices, lexical = await asyncio.to_thread(_db)
    except Exception:
        embed_task.cancel()
        raise
    try:
        query_vec = (await embed_task)[0]
    except Exception as e:
        reason = _reason(e)
        _schedule_search_minute(sessions, emb.source, False)
        return SearchOutcome(results=[], ok=False, reason=reason)
    _schedule_search_minute(sessions, emb.source, True)
    semantic = _semantic(matrices, query_vec)
    results = _rrf(semantic, lexical, max_results)
    if S.channel_shows_media(channel):
        media = await asyncio.to_thread(
            _media_by_entry, sessions, client_id, [r["entry_id"] for r in results])
        for r in results:
            r["media"] = media.get(r["entry_id"], [])
    return SearchOutcome(results=results, ok=True, reason=None)


def _media_by_entry(sessions: sessionmaker[Session], client_id: str, entry_ids: list[str]) \
        -> dict[str, list[dict]]:
    """{entry_id: [{id, tipo, descripcion}]} de los medios de las entradas, en su orden, en una consulta."""
    if not entry_ids:
        return {}
    with sessions() as s:
        rows = list(s.scalars(select(KnowledgeMedia).where(
            KnowledgeMedia.client_id == client_id,
            KnowledgeMedia.entry_id.in_(entry_ids)).order_by(KnowledgeMedia.position, KnowledgeMedia.id)))
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r.entry_id, []).append(
            {"id": r.id, "tipo": media_store.media_type(r.mime), "descripcion": r.description})
    return out


# ---------- embeddings pendientes: barrido y reindexado ----------

def _pending_condition(model, fingerprint: str | None):
    """Filas pendientes: embedding NULL, huella NULL u otra huella."""
    if fingerprint is None:
        return or_(model.embedding.is_(None), model.embedding_model.is_(None))
    return or_(model.embedding.is_(None), model.embedding_model.is_(None),
               model.embedding_model != fingerprint)


def _pending_clients(s: Session, fingerprint: str | None) -> list[str]:
    """Los clientes con algo pendiente (entradas o huecos), en orden estable."""
    stmt = (select(KnowledgeEntry.client_id).where(_pending_condition(KnowledgeEntry, fingerprint))
            .union(select(KnowledgeGap.client_id).where(_pending_condition(KnowledgeGap, fingerprint))))
    return sorted(s.scalars(stmt).all())


def has_pending(sessions: sessionmaker[Session]) -> bool:
    """Si queda algo por embeber o recalcular con el default de embeddings actual."""
    base = embeddings.resolve(None)
    fingerprint = None if isinstance(base, embeddings.Unavailable) else base.fingerprint
    with sessions() as s:
        if s.scalar(select(KnowledgeEntry.id).where(_pending_condition(KnowledgeEntry, fingerprint))
                    .limit(1)) is not None:
            return True
        return s.scalar(select(KnowledgeGap.id).where(_pending_condition(KnowledgeGap, fingerprint))
                        .limit(1)) is not None


def _store_vectors(s: Session, rows: list[KnowledgeEntry], vecs: list[np.ndarray], *,
                   fingerprint: str, commit: bool = True) -> int:
    """Guarda los vectores y la huella del embedder que los genero, solo si la entrada no cambió desde que
    se leyó para embeber (`updated_at` igual al visto, en un UPDATE condicional): si la editaron mientras el
    proveedor respondía, el vector viejo no pisa el texto nuevo y el barrido siguiente la vuelve a tomar."""
    n = 0
    bases: dict[str, KnowledgeBase] = {}
    for row, vec in zip(rows, vecs):
        visto = row.updated_at
        res = s.execute(
            update(KnowledgeEntry)
            .where(KnowledgeEntry.id == row.id, KnowledgeEntry.updated_at == visto)
            .values(embedding=vec.astype(np.float32).tobytes(), embedding_model=fingerprint)
            .execution_options(synchronize_session=False))
        if not res.rowcount:
            continue
        bases.setdefault(row.base_id, None)
        n += 1
    # Reembedar cambia lo que busca la matriz: sube la revision para invalidar el cache.
    for base_id in bases:
        base = s.get(KnowledgeBase, base_id)
        if base is not None:
            base.revision += 1
    if commit:
        s.commit()
    return n


def _store_gap_vectors(s: Session, rows: list[KnowledgeGap], vecs: list[np.ndarray], *,
                       fingerprint: str, commit: bool = True) -> int:
    n = 0
    for row, vec in zip(rows, vecs):
        gap = s.get(KnowledgeGap, row.id)
        if gap is None:
            continue
        gap.embedding = vec.astype(np.float32).tobytes()
        gap.embedding_model = fingerprint
        n += 1
    if commit:
        s.commit()
    return n


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


async def _wait_kick(event: asyncio.Event, timeout: float) -> None:
    """Espera un `kick()` o el timeout (el tick, o la espera tras error)."""
    if event.is_set():
        event.clear()
        return
    if timeout <= 0:
        return
    try:
        await asyncio.wait_for(event.wait(), timeout)
    except asyncio.TimeoutError:
        return
    event.clear()


_kick_lock = threading.Lock()
_kick_loop: asyncio.AbstractEventLoop | None = None
_kick_event: asyncio.Event | None = None
_kick_pending = False


def kick() -> None:
    """Despierta al barredor de embeddings para que arranque una ronda ya (seguro desde otro hilo)."""
    global _kick_pending
    with _kick_lock:
        loop, event = _kick_loop, _kick_event
        if loop is None or event is None or loop.is_closed():
            _kick_pending = True
            return
    try:
        loop.call_soon_threadsafe(event.set)
    except RuntimeError:
        pass


def _default_fingerprint() -> str | None:
    base = embeddings.resolve(None)
    return None if isinstance(base, embeddings.Unavailable) else base.fingerprint


async def embed_pending(sessions: sessionmaker[Session], limit: int | None = None, *,
                        pace: Callable[[float], Awaitable[None]] | None = None) -> tuple[int, bool]:
    """Una ronda del barrido: por cada cliente con pendientes, hasta `limit` filas (primero huecos y después
    entradas), cada cliente con `resolve(client_id)` (su key propia si tiene). Huecos con `query=True`, entradas
    con `query=False`. `pace`, si viene, se llama entre tandas de clientes distintos. Devuelve (cuántos, hubo
    error); un cliente sin embedder o que falla se loguea (sin la key) y se sigue con el próximo."""
    limit = EMBED_BATCH if limit is None else limit
    base = embeddings.resolve(None)
    fingerprint = None if isinstance(base, embeddings.Unavailable) else base.fingerprint
    with sessions() as s:
        client_ids = _pending_clients(s, fingerprint)
    if not client_ids:
        return 0, False
    if fingerprint is None:
        logger.warning("knowledge: barrido sin modelo de embeddings (%s)", base.reason)
        return 0, True
    if limit <= 0:
        return 0, False
    total = 0
    error = False
    made_request = False
    for client_id in client_ids:
        emb = embeddings.resolve(client_id, base=base)
        if isinstance(emb, embeddings.Unavailable):
            logger.warning("knowledge: barrido del cliente %s no disponible (%s)", client_id, emb.reason)
            error = True
            continue
        with sessions() as s:
            gaps = list(s.scalars(
                select(KnowledgeGap).where(
                    KnowledgeGap.client_id == client_id,
                    _pending_condition(KnowledgeGap, emb.fingerprint))
                .order_by(KnowledgeGap.created_at, KnowledgeGap.id).limit(limit)))
            rest = limit - len(gaps)
            rows = list(s.scalars(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.client_id == client_id,
                    _pending_condition(KnowledgeEntry, emb.fingerprint))
                .order_by(KnowledgeEntry.created_at, KnowledgeEntry.id).limit(rest))) if rest > 0 else []
        if not gaps and not rows:
            continue
        if made_request and pace is not None:
            await pace(settings.knowledge_embed_pace_seconds)
        made_request = True
        try:
            if gaps:
                vecs = await embeddings.embed(emb, [g.question for g in gaps], timeout=EMBED_TIMEOUT,
                                              query=True)
                with sessions() as s:
                    total += _store_gap_vectors(s, gaps, vecs, fingerprint=emb.fingerprint)
            if rows:
                vecs = await embeddings.embed(emb, [_entry_text(r) for r in rows],
                                              timeout=EMBED_TIMEOUT)
                with sessions() as s:
                    total += _store_vectors(s, rows, vecs, fingerprint=emb.fingerprint)
        except Exception as e:
            logger.warning("knowledge: barrido fallo para el cliente %s (%s)", client_id, type(e).__name__)
            error = True
            continue
    return total, error


async def embed_until_done(sessions: sessionmaker[Session], *,
                           pace: Callable[[float], Awaitable[None]] | None = None) -> int:
    """Rondas seguidas de `embed_pending` hasta que no haya pendientes o tres rondas sin avance (CLI)."""
    sleep = pace or _sleep
    total = 0
    stale = 0
    while True:
        n, error = await embed_pending(sessions, pace=sleep)
        total += n
        if n > 0:
            stale = 0
            await sleep(settings.knowledge_embed_pace_seconds)
            continue
        if not error and not await asyncio.to_thread(has_pending, sessions):
            break
        stale += 1
        if stale >= EMBED_ERRORS_TO_TICK:
            break
        await sleep(settings.knowledge_embed_pace_seconds)
    return total


def _cleanup_search_minutes(sessions: sessionmaker[Session], *, now=None) -> int:
    """Borra los contadores de `knowledge_search_minutes` de más de un día."""
    cutoff = (now or utcnow()) - SEARCH_MINUTES_RETENTION
    with sessions() as s:
        res = s.execute(delete(KnowledgeSearchMinute).where(KnowledgeSearchMinute.minute < cutoff))
        s.commit()
        return res.rowcount or 0


async def knowledge_embed_loop(interval: float | None = None) -> None:
    """El único barredor de embeddings de la app (lifespan): despierta con `kick()` o cada tick; mientras haya
    pendientes sigue ronda tras ronda con el ritmo de `KNOWLEDGE_EMBED_PACE_SECONDS`; un error espera 30 s y tres
    seguidos pasan al tick. Limpia los contadores de búsquedas viejos en cada tick."""
    from ..db import get_sessionmaker
    global _kick_loop, _kick_event, _kick_pending

    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    with _kick_lock:
        _kick_loop, _kick_event = loop, event
        if _kick_pending:
            event.set()
            _kick_pending = False
    sessions = get_sessionmaker()
    tick = interval or settings.knowledge_embed_tick_seconds
    errors = 0
    last_cleanup = float("-inf")
    try:
        while True:
            now_mono = time.monotonic()
            if now_mono - last_cleanup >= tick:
                try:
                    await asyncio.to_thread(_cleanup_search_minutes, sessions)
                except Exception:
                    logger.exception("knowledge: fallo la limpieza de knowledge_search_minutes")
                last_cleanup = now_mono
            try:
                n, error = await embed_pending(sessions, pace=_sleep)
            except Exception:
                logger.exception("knowledge: fallo el barrido de embeddings")
                n, error = 0, True
            if error:
                errors += 1
                wait = tick if errors >= EMBED_ERRORS_TO_TICK else EMBED_ERROR_SECONDS
                await _wait_kick(event, wait)
                continue
            errors = 0
            if n > 0 or await asyncio.to_thread(has_pending, sessions):
                event.clear()
                await _sleep(settings.knowledge_embed_pace_seconds)
            else:
                await _wait_kick(event, tick)
    finally:
        with _kick_lock:
            if _kick_event is event:
                _kick_loop, _kick_event = None, None
