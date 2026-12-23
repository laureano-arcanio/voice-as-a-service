"""Catalogo de inferencia de Atentina, solo para el admin (docs/features/LLM_CONEXIONES.md, "Modelos de
Atentina"): servidores y modelos, sus pruebas, los defaults de generacion y los clientes habilitados en un
servidor restringido con su key propia. En "ver como cliente" el principal es del cliente y da 403
(`AdminPrincipal`). Las keys nunca se devuelven: solo `last4`.
"""
from fastapi import APIRouter, Query, Response

from ...llm.catalog import get_catalog, restricted
from ...services import inference_catalog as svc
from ...services import knowledge
from ...services.errors import Invalid
from ..deps import DB, AdminPrincipal
from ..schemas import (
    InferenceCatalogModelIn,
    InferenceCatalogModelOut,
    InferenceCatalogModelPatch,
    InferenceIndexOut,
    InferenceReindexPreviewOut,
    InferenceServerClientIn,
    InferenceServerClientOut,
    InferenceServerIn,
    InferenceServerOut,
    InferenceServerPatch,
    InferenceServerTestOut,
)

router = APIRouter(prefix="/admin", tags=["admin-llm"])


def _server_out(row) -> InferenceServerOut:
    return InferenceServerOut.model_validate(row).model_copy(update={"restricted": restricted(row)})


def _server_client_out(pair) -> InferenceServerClientOut:
    row, name = pair
    return InferenceServerClientOut(client_id=row.client_id, name=name, last4=row.last4 or "",
                                    has_own_key=row.has_own_key, created_at=row.created_at,
                                    updated_at=row.updated_at)


def _model_out(db, row, used: dict[str, int] | None = None) -> InferenceCatalogModelOut:
    if used is None:
        used = svc.used_by(db)
    index = svc.embedding_index(db, row) if row.task == "embedding" and row.is_default else None
    return InferenceCatalogModelOut.model_validate(row).model_copy(
        update={"used_by": used.get(row.slug, 0) if row.task == "chat" else 0,
                "index": InferenceIndexOut(**index) if index is not None else None})


def _refresh_catalog_and_kick_embeddings() -> None:
    """Después de cambiar el default/model/servidor de un modelo de embeddings: el catálogo ve la huella nueva
    sin esperar los 30 s del refresco y el barredor arranca una ronda ya."""
    catalog = get_catalog()
    refresh = getattr(catalog, "refresh", None)
    if callable(refresh):
        refresh()
    knowledge.kick()


# ---------- servidores ----------


@router.get("/llm-servers", response_model=list[InferenceServerOut])
def list_servers(_: AdminPrincipal, db: DB):
    return [_server_out(row) for row in svc.servers(db)]


@router.post("/llm-servers", response_model=InferenceServerOut, status_code=201)
def create_server(body: InferenceServerIn, p: AdminPrincipal, db: DB):
    row = svc.create_server(db, name=body.name, kind=body.kind, base_url=body.base_url,
                            api_key=body.api_key, affinity=body.affinity, retries=body.retries,
                            timeout=body.timeout, user_id=p.id if p.kind == "user" else None)
    db.commit()
    return _server_out(row)


@router.patch("/llm-servers/{server_id}", response_model=InferenceServerOut)
def update_server(server_id: str, body: InferenceServerPatch, _: AdminPrincipal, db: DB):
    row = svc.update_server(db, svc.server(db, server_id), body.model_dump(exclude_unset=True))
    db.commit()
    return _server_out(row)


@router.post("/llm-servers/{server_id}/test", response_model=InferenceServerTestOut)
def test_server(server_id: str, _: AdminPrincipal, db: DB):
    """Lee los modelos que sirve el servidor (no guarda nada)."""
    ok, detail, models = svc.test_server(svc.server(db, server_id))
    return InferenceServerTestOut(ok=ok, detail=detail, models=models)


# ---------- clientes habilitados en un servidor restringido ----------


@router.get("/llm-servers/{server_id}/clients", response_model=list[InferenceServerClientOut])
def list_server_clients(server_id: str, _: AdminPrincipal, db: DB):
    """Los clientes habilitados, con su nombre y solo `last4` de su key."""
    svc.server(db, server_id)
    return [_server_client_out(pair) for pair in svc.server_clients(db, server_id)]


@router.put("/llm-servers/{server_id}/clients/{client_id}", response_model=InferenceServerClientOut)
def put_server_client(server_id: str, client_id: str, body: InferenceServerClientIn, p: AdminPrincipal,
                      db: DB):
    """Habilita al cliente, con su key (`api_key`) o con la global del servidor. Rotar la key es otro PUT."""
    pair = svc.put_server_client(db, server_id, client_id, body.api_key, p.id if p.kind == "user" else None)
    db.commit()
    return _server_client_out(pair)


@router.delete("/llm-servers/{server_id}/clients/{client_id}", status_code=204)
def delete_server_client(server_id: str, client_id: str, _: AdminPrincipal, db: DB):
    """Le quita el cliente al servidor: sus agentes con esos modelos pasan al default en el turno siguiente."""
    svc.delete_server_client(db, server_id, client_id)
    db.commit()
    return Response(status_code=204)


# ---------- modelos ----------


@router.get("/llm-models", response_model=list[InferenceCatalogModelOut])
def list_models(_: AdminPrincipal, db: DB):
    used = svc.used_by(db)
    return [_model_out(db, row, used) for row in svc.models(db)]


@router.post("/llm-models", response_model=InferenceCatalogModelOut, status_code=201)
def create_model(body: InferenceCatalogModelIn, _: AdminPrincipal, db: DB):
    row = svc.create_model(
        db, slug=body.slug, label=body.label, description=body.description, server_id=body.server_id,
        model=body.model, provider=body.provider.model_dump() if body.provider else None,
        reasoning=body.reasoning, params=body.params, defaults=body.defaults,
        thinking_defaults=body.thinking_defaults, is_default=body.is_default, enabled=body.enabled,
        task=body.task, query_prefix=body.query_prefix)
    db.commit()
    if row.task == "embedding" and row.is_default:
        _refresh_catalog_and_kick_embeddings()
    return _model_out(db, row, svc.used_by(db))


@router.patch("/llm-models/{model_id}", response_model=InferenceCatalogModelOut)
def update_model(model_id: str, body: InferenceCatalogModelPatch, _: AdminPrincipal, db: DB):
    row = svc.model(db, model_id)
    was_default, old_model, old_server = row.is_default, row.model, row.server_id
    row = svc.update_model(db, row, body.model_dump(exclude_unset=True))
    db.commit()
    if row.task == "embedding" and (
            (row.is_default and not was_default)
            or (was_default and (row.model != old_model or row.server_id != old_server))):
        _refresh_catalog_and_kick_embeddings()
    return _model_out(db, row, svc.used_by(db))


@router.post("/llm-models/{model_id}/test", response_model=InferenceCatalogModelOut)
def test_model(model_id: str, _: AdminPrincipal, db: DB):
    """La prueba del modelo y guarda el resultado: en chat, la salida JSON guiada de las BYOK (`json_schema`);
    en embeddings, dos textos embebidos («N dimensiones · M ms»)."""
    row = svc.test_model(db, svc.model(db, model_id))
    db.commit()
    return _model_out(db, row, svc.used_by(db))


@router.get("/llm-models/{model_id}/reindex-preview", response_model=InferenceReindexPreviewOut)
async def reindex_preview(model_id: str, _: AdminPrincipal, db: DB,
                          model: str | None = Query(default=None, min_length=1, max_length=128,
                                                    description="El modelo que se va a poner; sin él, el actual")):
    """Lo que se reindexaría al cambiar el modelo de un modelo de embeddings: filas, tokens estimados y costo."""
    row = svc.model(db, model_id)
    if row.task != "embedding":
        raise Invalid("Solo un modelo de embeddings tiene reindexado", "invalid_embedding")
    new_model = (model if model is not None else row.model).strip()
    if not new_model:
        raise Invalid("model: no puede estar vacio", "invalid_model")
    return await svc.reindex_preview(db, row, new_model)
