"""Base de conocimiento del cliente (docs/features/CONOCIMIENTO.md): bases, entradas, import CSV y
prueba de la búsqueda que usa el agente.

Permisos (Diseño 7): leer, entradas y búsqueda, Admin y Usuario; crear, editar y borrar bases, solo
Admin del cliente. El soporte (un admin entrando como el cliente) escribe igual que en agentes y
herramientas (D2): no hay `require_not_support`. Las reglas del plan y los topes viven en el servicio
(app/services/knowledge.py): las rutas solo resuelven el cliente y la base por `(client_id, slug)`.
"""
import asyncio

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import select

from ...models import Agent, KnowledgeBase, KnowledgeEntry, KnowledgeGapConversation
from ...services import knowledge as svc
from ...services import knowledge_gaps as gaps_svc
from ...services import knowledge_media
from ...services import media_store
from ...services.errors import Invalid, NotFound
from ..deps import DB, ClientAdminPrincipal, CurrentPrincipal, Engine, Limit, rate_limit
from ..schemas import (
    KnowledgeBaseIn,
    KnowledgeBaseOut,
    KnowledgeBaseUpdate,
    KnowledgeEntryIn,
    KnowledgeEntryOut,
    KnowledgeEntryPage,
    KnowledgeEntryUpdate,
    KnowledgeGapActionOut,
    KnowledgeGapAnsweredEntry,
    KnowledgeGapAnswerIn,
    KnowledgeGapConversationOut,
    KnowledgeGapEntryRef,
    KnowledgeGapMergeIn,
    KnowledgeGapOut,
    KnowledgeGapPage,
    KnowledgeImportIn,
    KnowledgeImportOut,
    KnowledgeMediaOut,
    KnowledgeMediaUpdate,
    KnowledgeMediaUploadIn,
    KnowledgeSearchIn,
    KnowledgeSearchMedia,
    KnowledgeSearchOut,
    KnowledgeSearchResult,
)
from .clients import get_client

router = APIRouter(tags=["knowledge"])

_search_limit = Depends(rate_limit("knowledge_search", Limit(30, 60), per="client",
                                   message="Demasiadas pruebas de búsqueda. Probá en un minuto."))


def _uid(p) -> str | None:
    return p.id if p.kind == "user" else None


def _base(db, client_id: str, slug: str) -> KnowledgeBase:
    return svc.get_base(db, client_id, slug)


def _base_out(db, base: KnowledgeBase) -> KnowledgeBaseOut:
    return KnowledgeBaseOut(id=base.id, slug=base.slug, name=base.name, description=base.description,
                            revision=base.revision, used_by=svc.base_used_by(db, base.client_id).get(base.slug, []),
                            has_media=svc.bases_have_media(db, base.client_id, [base.slug]),
                            created_at=base.created_at, updated_at=base.updated_at)


def _entry_out(base: KnowledgeBase, row: KnowledgeEntry) -> KnowledgeEntryOut:
    return KnowledgeEntryOut(id=row.id, base=base.slug, title=row.title, content=row.content,
                             enabled=row.enabled, source=row.source, media_text=row.media_text,
                             embedded=row.embedding is not None, created_at=row.created_at,
                             updated_at=row.updated_at)


# ---------- bases ----------

@router.get("/clients/{client_id}/knowledge-bases", response_model=list[KnowledgeBaseOut])
def list_bases(client_id: str, p: CurrentPrincipal, db: DB):
    client = get_client(db, p, client_id)
    return [_base_out(db, base) for base in svc.list_bases(db, client.id)]


@router.post("/clients/{client_id}/knowledge-bases", response_model=KnowledgeBaseOut, status_code=201)
def create_base(client_id: str, body: KnowledgeBaseIn, p: ClientAdminPrincipal, db: DB):
    client = get_client(db, p, client_id)
    row = svc.create_base(db, client.id, body.slug, body.name, body.description)
    db.commit()
    return _base_out(db, row)


@router.patch("/clients/{client_id}/knowledge-bases/{slug}", response_model=KnowledgeBaseOut)
def update_base(client_id: str, slug: str, body: KnowledgeBaseUpdate, p: ClientAdminPrincipal, db: DB):
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    row = svc.update_base(db, base, body.name if body.name is not None else base.name, body.description)
    db.commit()
    return _base_out(db, row)


@router.delete("/clients/{client_id}/knowledge-bases/{slug}", status_code=204)
def delete_base(client_id: str, slug: str, p: ClientAdminPrincipal, db: DB):
    """409 `knowledge_base_in_use` si un agente vigente la usa."""
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    paths = knowledge_media.base_paths(db, base.id)
    svc.delete_base(db, base)
    db.commit()
    knowledge_media.drop_files(db, client.id, paths)


# ---------- entradas ----------

@router.get("/clients/{client_id}/knowledge-bases/{slug}/entries", response_model=KnowledgeEntryPage)
def list_entries(client_id: str, slug: str, p: CurrentPrincipal, db: DB,
                 q: str | None = Query(default=None, description="Busca en pregunta, respuesta y medios"),
                 offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    rows, total = svc.list_entries(db, client.id, base, q=q, offset=offset, limit=limit)
    return KnowledgeEntryPage(items=[_entry_out(base, r) for r in rows], total=total)


@router.post("/clients/{client_id}/knowledge-bases/{slug}/entries", response_model=KnowledgeEntryOut,
             status_code=201)
def create_entry(client_id: str, slug: str, body: KnowledgeEntryIn, p: CurrentPrincipal, db: DB):
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    row = svc.create_entry(db, base, title=body.title, content=body.content, user_id=_uid(p))
    db.commit()
    svc.kick()
    return _entry_out(base, row)


@router.patch("/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}", response_model=KnowledgeEntryOut)
def update_entry(client_id: str, slug: str, entry_id: str, body: KnowledgeEntryUpdate, p: CurrentPrincipal,
                 db: DB):
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    entry = svc.get_entry(db, client.id, base, entry_id)
    if body.title is not None or body.content is not None:
        entry = svc.update_entry(db, entry,
                                 title=body.title if body.title is not None else entry.title,
                                 content=body.content if body.content is not None else entry.content,
                                 user_id=_uid(p))
    if body.enabled is not None:
        entry = svc.set_enabled(db, entry, body.enabled)
    db.commit()
    svc.kick()
    return _entry_out(base, entry)


@router.delete("/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}", status_code=204)
def delete_entry(client_id: str, slug: str, entry_id: str, p: CurrentPrincipal, db: DB):
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    entry = svc.get_entry(db, client.id, base, entry_id)
    paths = knowledge_media.entry_paths(db, entry.id)
    svc.delete_entry(db, entry)
    db.commit()
    knowledge_media.drop_files(db, client.id, paths)


# ---------- import CSV ----------

_IMPORT_REQUEST_BODY = {
    "content": {
        "application/json": {"schema": {"$ref": "#/components/schemas/KnowledgeImportIn"}},
        "multipart/form-data": {"schema": {
            "type": "object", "properties": {"file": {"type": "string", "format": "binary"}},
            "required": ["file"]}},
    },
}
# El body del import se lee a mano (JSON o multipart) y se documenta con `openapi_extra`; como FastAPI no
# registra un esquema que solo aparece en un `$ref` manual, main.py lo suma a `components.schemas`.
EXTRA_SCHEMAS = {"KnowledgeImportIn": KnowledgeImportIn.model_json_schema(
    ref_template="#/components/schemas/{model}"),
    "KnowledgeMediaUploadIn": KnowledgeMediaUploadIn.model_json_schema(
        ref_template="#/components/schemas/{model}")}


def _embed_in_background() -> None:
    """Despierta al barredor de embeddings (antes corría embed_pending en un hilo propio)."""
    svc.kick()


@router.post("/clients/{client_id}/knowledge-bases/{slug}/entries/import", response_model=KnowledgeImportOut,
             openapi_extra={"requestBody": _IMPORT_REQUEST_BODY})
async def import_entries(client_id: str, slug: str, p: CurrentPrincipal, db: DB,
                         request: Request, engine: Engine, background: BackgroundTasks):
    """CSV todo o nada (una transacción): `base,pregunta,respuesta` o `pregunta,respuesta`; la base puede
    venir por columna o tomarla la ruta. Acepta el texto en el cuerpo (MCP y API) o un archivo `file`
    (UTF-8 con o sin BOM, o cp1252 como lo guarda Excel). Las filas inválidas vuelven en `errors` con su
    número de línea; el parseo, la inserción y el commit corren en un hilo con su propia sesión y los
    embeddings después de responder."""
    client = get_client(db, p, client_id)
    _base(db, client.id, slug)
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        up = form.get("file")
        if up is None or not hasattr(up, "read"):
            raise Invalid("Falta el archivo CSV", "invalid_knowledge")
        texto = svc.decode_csv(await up.read())
    else:
        try:
            body = KnowledgeImportIn.model_validate(await request.json())
        except ValueError as e:
            # JSON inválido (JSONDecodeError) o campos fuera de rango (ValidationError de pydantic).
            errores = [{"path": ".".join(str(x) for x in err.get("loc", ())), "message": err.get("msg", "")}
                       for err in getattr(e, "errors", lambda: [])()]
            raise Invalid("Cuerpo inválido", "invalid_knowledge", errores or None) from None
        texto = body.csv
    cid, user_id = client.id, _uid(p)

    def _import() -> tuple[int, list[dict], int]:
        # Sesión propia (la del motor, `get_sessionmaker` en produccion), no la del pedido: corre en un hilo.
        with engine.store.sessions() as s:
            base = svc.get_base(s, cid, slug)
            bases = {b.slug: b for b in svc.list_bases(s, cid)}
            filas, errores = svc.parse_csv(texto)
            validas = []
            for f in filas:
                destino = f.get("base") or base.slug
                if destino not in bases:
                    errores.append({"row": f.get("row", 0), "message": f"Base inexistente: {destino}"})
                    continue
                validas.append(f)
            creadas = svc.import_entries(s, base, validas, bases=bases, user_id=user_id, embed=False) \
                if validas else 0
            s.commit()
            return creadas, errores, len(validas)

    creadas, errores, _ = await asyncio.to_thread(_import)
    background.add_task(_embed_in_background)
    return KnowledgeImportOut(created=creadas, errors=[{"row": e["row"], "message": e["message"]}
                                                       for e in errores])


# ---------- prueba de búsqueda ----------

@router.post("/clients/{client_id}/knowledge/search", response_model=KnowledgeSearchOut,
             dependencies=[_search_limit])
async def search_knowledge(client_id: str, body: KnowledgeSearchIn, p: CurrentPrincipal, db: DB,
                           engine: Engine):
    """Lo mismo que usa el agente (`search_knowledge`), con los puntajes de la fusión semántica + léxica.
    Sin `bases`, busca en todas las del cliente (explícitas: `search` exige la lista). Si no se pudo
    embeber la consulta, `ok` es false, `results` vacío y `reason` el motivo."""
    client = get_client(db, p, client_id)
    bases = body.bases or [b.slug for b in svc.list_bases(db, client.id)]
    outcome = await svc.search(engine.store.sessions, client.id, body.query, bases=bases,
                               max_results=body.max_results, channel=body.channel)
    return KnowledgeSearchOut(
        results=[KnowledgeSearchResult.model_validate(
            _media_urls(client.id, r)) for r in outcome.results],
        ok=outcome.ok, reason=outcome.reason)


def _media_urls(client_id: str, result: dict) -> dict:
    """La URL del panel para la miniatura de cada medio de la búsqueda (la cookie viaja sola)."""
    media = result.get("media")
    if not media:
        return result
    out = dict(result)
    out["media"] = [KnowledgeSearchMedia(
        id=m["id"], tipo=m["tipo"], descripcion=m["descripcion"],
        url=f"/api/v1/clients/{client_id}/knowledge-media/{m['id']}/file") for m in media]
    return out


# ---------- medios de una entrada ----------

_MEDIA_REQUEST_BODY = {
    "content": {
        "application/json": {"schema": {"$ref": "#/components/schemas/KnowledgeMediaUploadIn"}},
        "multipart/form-data": {"schema": {
            "type": "object", "properties": {"file": {"type": "string", "format": "binary"},
                                             "description": {"type": "string"}},
            "required": ["file", "description"]}},
    },
}


def _media_out(row) -> KnowledgeMediaOut:
    return KnowledgeMediaOut(
        id=row.id, entry_id=row.entry_id, tipo=media_store.media_type(row.mime), mime=row.mime,
        description=row.description, position=row.position, width=row.width, height=row.height,
        duration_ms=row.duration_ms, bytes=row.bytes, created_at=row.created_at)


async def _read_upload(request: Request) -> tuple[bytes, str]:
    """El archivo por multipart (panel) o el cuerpo JSON con `data_base64`/`url` (MCP)."""
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        up = form.get("file")
        if up is None or not hasattr(up, "read"):
            raise Invalid("Falta el archivo.", "invalid_knowledge_media")
        data = await up.read()
        return data, str(form.get("description") or "")
    try:
        body = KnowledgeMediaUploadIn.model_validate(await request.json())
    except ValueError as e:
        # JSON inválido o campos fuera de rango (Pydantic ValidationError es ValueError).
        errores = [{"path": ".".join(str(x) for x in err.get("loc", ())), "message": err.get("msg", "")}
                   for err in getattr(e, "errors", lambda: [])()]
        raise Invalid("Cuerpo inválido", "invalid_knowledge_media", errores or None) from None
    if body.data_base64 is not None:
        return knowledge_media.decode_base64(body.data_base64), body.description
    if body.url:
        return await knowledge_media.download(body.url), body.description
    raise Invalid("Mandá el archivo (`file`), `data_base64` o `url`.", "invalid_knowledge_media")


@router.get("/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}/media",
            response_model=list[KnowledgeMediaOut])
def list_media(client_id: str, slug: str, entry_id: str, p: CurrentPrincipal, db: DB):
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    entry = svc.get_entry(db, client.id, base, entry_id)
    return [_media_out(row) for row in knowledge_media.list_media(db, client.id, entry)]


@router.post("/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}/media",
             response_model=KnowledgeMediaOut, status_code=201, openapi_extra={"requestBody": _MEDIA_REQUEST_BODY})
async def upload_media(client_id: str, slug: str, entry_id: str, p: CurrentPrincipal, db: DB,
                       request: Request, background: BackgroundTasks):
    """Sube una foto o un video (hasta 5 por entrada; `media_storage_mb == 0`: 403). El archivo se normaliza
    en un hilo (`tool_media._normalize`); un video no H.264 + AAC da 422 con el motivo. El embedding de la
    entrada queda para después de responder (fuera del lock de medios)."""
    client = get_client(db, p, client_id)
    base = _base(db, client.id, slug)
    entry = svc.get_entry(db, client.id, base, entry_id)
    data, description = await _read_upload(request)
    row = await asyncio.to_thread(knowledge_media.upload, db, client.id, entry, data, description, _uid(p))
    db.commit()
    background.add_task(_embed_in_background)
    return _media_out(row)


@router.patch("/clients/{client_id}/knowledge-media/{media_id}", response_model=KnowledgeMediaOut)
def update_media(client_id: str, media_id: str, body: KnowledgeMediaUpdate, p: CurrentPrincipal, db: DB,
                 background: BackgroundTasks):
    """Edita la descripción o el orden (`position`) de un medio de la base; el embedding se recalcula después
    de responder."""
    client = get_client(db, p, client_id)
    row = knowledge_media.update_media(db, client.id, media_id, description=body.description,
                                       position=body.position, user_id=_uid(p))
    db.commit()
    background.add_task(_embed_in_background)
    return _media_out(row)


@router.delete("/clients/{client_id}/knowledge-media/{media_id}", status_code=204)
def delete_media(client_id: str, media_id: str, p: CurrentPrincipal, db: DB,
                 background: BackgroundTasks):
    client = get_client(db, p, client_id)
    path = knowledge_media.delete_media(db, client.id, media_id, user_id=_uid(p))
    db.commit()
    knowledge_media.drop_files(db, client.id, [path])
    background.add_task(_embed_in_background)


@router.get("/clients/{client_id}/knowledge-media/{media_id}/file")
def get_media_file(client_id: str, media_id: str, p: CurrentPrincipal, db: DB):
    """La foto o el video de la base para el panel (como `routers/calls.py`). 404 de otro cliente o sin archivo."""
    client = get_client(db, p, client_id)
    row = knowledge_media.get_media(db, client.id, media_id)
    path = knowledge_media.path_of(row)
    if not path.is_file():
        raise NotFound("Medio inexistente")
    return FileResponse(path, media_type=row.mime, headers={
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private",
    })


# ---------- huecos de conocimiento ----------

def _gaps_out(db, client_id: str, rows) -> list[KnowledgeGapOut]:
    ids = [g.id for g in rows]
    links: dict[str, list[KnowledgeGapConversationOut]] = {}
    if ids:
        for link in db.scalars(select(KnowledgeGapConversation)
                               .where(KnowledgeGapConversation.gap_id.in_(ids))
                               .order_by(KnowledgeGapConversation.created_at.desc(),
                                         KnowledgeGapConversation.id.desc())):
            links.setdefault(link.gap_id, []).append(KnowledgeGapConversationOut(
                conversation_id=link.conversation_id, excerpt=link.excerpt, created_at=link.created_at))
    entry_ids = {g.similar_entry_id for g in rows if g.similar_entry_id} \
        | {g.entry_id for g in rows if g.entry_id}
    entries = ({e.id: e for e in db.scalars(select(KnowledgeEntry).where(
        KnowledgeEntry.client_id == client_id, KnowledgeEntry.id.in_(entry_ids)))} if entry_ids else {})
    base_ids = {g.base_id for g in rows if g.base_id} | {e.base_id for e in entries.values()}
    bases = ({b.id: b.slug for b in db.scalars(select(KnowledgeBase).where(
        KnowledgeBase.client_id == client_id, KnowledgeBase.id.in_(base_ids)))} if base_ids else {})
    agent_ids = {g.agent_id for g in rows if g.agent_id}
    agents = ({a.id: a.definition for a in db.scalars(select(Agent).where(
        Agent.client_id == client_id, Agent.archived_at.is_(None), Agent.id.in_(agent_ids)))} if agent_ids else {})
    out = []
    for g in rows:
        similar = entries.get(g.similar_entry_id) if g.similar_entry_id else None
        answered = entries.get(g.entry_id) if g.entry_id else None
        answered_out = None
        if answered is not None:
            answered_base = bases.get(answered.base_id, "")
            definition = agents.get(g.agent_id) if g.agent_id else None
            knowledge = definition.get("knowledge") if isinstance(definition, dict) else None
            bases_of_agent = knowledge.get("bases") if isinstance(knowledge, dict) else None
            in_agent = isinstance(bases_of_agent, list) and answered_base in bases_of_agent
            answered_out = KnowledgeGapAnsweredEntry(
                id=answered.id, title=answered.title, base=answered_base,
                enabled=answered.enabled, in_agent=in_agent)
        out.append(KnowledgeGapOut(
            id=g.id, question=g.question, occurrences=g.occurrences, last_seen_at=g.last_seen_at,
            status=g.status, team_answer=g.team_answer, agent_id=g.agent_id,
            base=bases.get(g.base_id) if g.base_id else None, entry_id=g.entry_id,
            answered_at=g.answered_at, answered_entry=answered_out,
            similar_entry=KnowledgeGapEntryRef(id=similar.id, base=bases.get(similar.base_id, ""),
                                               title=similar.title) if similar else None,
            conversations=links.get(g.id, []), created_at=g.created_at))
    return out


@router.get("/clients/{client_id}/knowledge-gaps", response_model=KnowledgeGapPage)
def list_knowledge_gaps(client_id: str, p: CurrentPrincipal, db: DB,
                        status: str = Query(default="pending",
                                            pattern="^(pending|answered|dismissed|all)$",
                                            description="pending (default), answered, dismissed o all")):
    """Los huecos del cliente, por ocurrencias descendente. `pending` es el total pendiente (contador)."""
    client = get_client(db, p, client_id)
    rows = gaps_svc.list_gaps(db, client.id, status)
    return KnowledgeGapPage(items=_gaps_out(db, client.id, rows), total=len(rows),
                            pending=gaps_svc.pending_count(db, client.id))


@router.post("/clients/{client_id}/knowledge-gaps/{gap_id}/answer", response_model=KnowledgeGapActionOut)
def answer_knowledge_gap(client_id: str, gap_id: str, body: KnowledgeGapAnswerIn, p: CurrentPrincipal,
                         db: DB):
    """Crea la entrada en la base (source=gap) y marca el hueco respondido."""
    client = get_client(db, p, client_id)
    svc.check_plan(db, client.id, adding=True)
    gap = gaps_svc.get_gap(db, client.id, gap_id)
    base = svc.get_base(db, client.id, body.base)
    entry = gaps_svc.answer_gap(db, gap, base,
                               title=body.title if body.title is not None else gap.question,
                               content=body.content if body.content is not None else "",
                               user_id=_uid(p))
    db.commit()
    svc.kick()
    return KnowledgeGapActionOut(gap_id=gap.id, entry_id=entry.id, status=gap.status)


@router.post("/clients/{client_id}/knowledge-gaps/{gap_id}/merge", response_model=KnowledgeGapActionOut)
def merge_knowledge_gap(client_id: str, gap_id: str, body: KnowledgeGapMergeIn, p: CurrentPrincipal,
                        db: DB):
    """Fusiona el hueco con una entrada existente; si viene `content`, actualiza su respuesta."""
    client = get_client(db, p, client_id)
    gap = gaps_svc.get_gap(db, client.id, gap_id)
    entry = gaps_svc.get_entry(db, client.id, body.entry_id)
    entry = gaps_svc.merge_gap(db, gap, entry, content=body.content, user_id=_uid(p))
    db.commit()
    svc.kick()
    return KnowledgeGapActionOut(gap_id=gap.id, entry_id=entry.id, status=gap.status)


@router.post("/clients/{client_id}/knowledge-gaps/{gap_id}/dismiss", response_model=KnowledgeGapActionOut)
def dismiss_knowledge_gap(client_id: str, gap_id: str, p: CurrentPrincipal, db: DB):
    """Descarta el hueco: una pregunta parecida no lo reabre."""
    client = get_client(db, p, client_id)
    gap = gaps_svc.dismiss_gap(db, gaps_svc.get_gap(db, client.id, gap_id))
    db.commit()
    return KnowledgeGapActionOut(gap_id=gap.id, entry_id=gap.entry_id, status=gap.status)
