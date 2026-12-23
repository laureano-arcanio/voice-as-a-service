"""Catalogo de inferencia de Atentina, administrado por el admin (docs/features/LLM_CONEXIONES.md, "Modelos
de Atentina"): servidores y modelos, sus reglas de seguridad y sus pruebas.

Un servidor es `openai_compatible` (el propio, en la red interna) u `openrouter`. Su URL tiene que apuntar a
un host de `INFERENCE_INTERNAL_HOSTS` (o al de `VLLM_LLM_BASE_URL`) o pasar la regla publica de las BYOK
(`check_base_url`: https y host publico). Un servidor es **restringido** (`app/llm/catalog.py`): no puede tener
el modelo default, y sus modelos solo los usan los clientes con fila en `inference_server_clients`, con la key
global del servidor o una propia. La key del servidor se cifra con `WA_TOKEN_KEY`; NULL usa la clave interna
del .env. Nunca se devuelve: solo `last4`.
"""
import asyncio
import re
import time
from urllib.parse import urlparse

import anthropic
import httpx
import openai
from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from ..db import utcnow
from ..llm import checks
from ..llm import embeddings
from ..llm import openrouter
from ..llm import params as llm_params
from ..llm.catalog import internal_hosts, restricted, server_key, server_spec
from ..llm.client import LLMClient
from ..llm.openrouter import OpenRouterProvider, provider_body
from ..llm.spec import NONE, OPENROUTER_HEADERS, OPENROUTER_URL
from ..models import (
    Agent,
    Client,
    InferenceModel,
    InferenceServer,
    InferenceServerClient,
    KnowledgeEntry,
    KnowledgeGap,
)
from ..whatsapp import crypto
from .errors import Conflict, Invalid, NotFound
from .llm_connections import check_base_url

KINDS = ("openai_compatible", "openrouter")
TASKS = ("chat", "embedding")
REASONING = ("template", "effort", "none")
SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MAX_QUERY_PREFIX = 500


def _check_kind(kind: str) -> str:
    if kind not in KINDS:
        raise Invalid(f"kind: {', '.join(KINDS)}", "invalid_kind")
    return kind


def _check_task(task: str) -> str:
    if task not in TASKS:
        raise Invalid(f"task: {', '.join(TASKS)}", "invalid_task")
    return task


def _check_query_prefix(query_prefix: str | None) -> str:
    value = query_prefix or ""
    if len(value) > MAX_QUERY_PREFIX:
        raise Invalid(f"query_prefix: hasta {MAX_QUERY_PREFIX} caracteres", "invalid_query_prefix")
    return value


def _check_embedding_fields(task: str, *, params, defaults, thinking_defaults, provider, reasoning) -> None:
    """Un modelo de embeddings no lleva parametros de chat, defaults, razonamiento ni enrutado de proveedores."""
    if task != "embedding":
        return
    if params or defaults or thinking_defaults or provider is not None or (reasoning or "none") != "none":
        raise Invalid("Un modelo de embeddings no lleva params, defaults, thinking_defaults, provider ni "
                      "razonamiento", "invalid_embedding")


def check_server_url(kind: str, base_url: str | None) -> str:
    """La URL del servidor: OpenRouter la fija; un compatible tiene que ser un host interno o pasar la regla
    publica de las BYOK (https y host publico, SSRF)."""
    if kind == "openrouter":
        return OPENROUTER_URL
    if not base_url or not base_url.strip():
        raise Invalid("base_url: obligatoria en un servidor OpenAI compatible", "invalid_base_url")
    url = base_url.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise Invalid("base_url: tiene que ser una URL http(s) completa", "invalid_base_url")
    if parsed.username or parsed.password:
        raise Invalid("base_url: sin usuario ni clave en la URL", "invalid_base_url")
    if parsed.hostname.lower() in internal_hosts():
        return url
    return check_base_url(url)


def _check_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise Invalid("name: no puede estar vacio")
    return name


def _check_label(label: str) -> str:
    label = label.strip()
    if not label:
        raise Invalid("label: no puede estar vacio")
    return label


def _model_server(s: Session, server_id: str) -> InferenceServer:
    host = s.get(InferenceServer, server_id)
    if host is None:
        raise Invalid("server_id: no existe ese servidor", "invalid_server")
    return host


def _accepted(kind: str) -> set[str]:
    kinds = (llm_params.OPENROUTER,) if kind == "openrouter" else (llm_params.OPENAI, llm_params.VLLM)
    return {p.name for k in kinds for p in llm_params.for_provider(k)}


def _validate_params_names(raw, kind: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise Invalid("params: tiene que ser una lista de parametros")
    accepted = _accepted(kind)
    out: list[str] = []
    for name in raw:
        if not isinstance(name, str) or name not in llm_params.CATALOG:
            raise Invalid(f"params: {name!r} no es un parametro conocido")
        if name not in accepted:
            raise Invalid(f"params: {name} no lo acepta un servidor {kind}")
        if name not in out:
            out.append(name)
    return out


def _validate_defaults(raw, params: list[str], field: str) -> dict:
    try:
        values = llm_params.validate_params(raw or {})
    except ValueError as e:
        raise Invalid(f"{field}: {e}") from None
    outside = set(values) - set(params)
    if outside:
        raise Invalid(f"{field}: {', '.join(sorted(outside))} no esta en params")
    return values


def _provider(raw) -> dict | None:
    if raw is None:
        return None
    try:
        provider = raw if isinstance(raw, OpenRouterProvider) else OpenRouterProvider.model_validate(raw)
    except ValidationError as e:
        raise Invalid(f"provider: {e.errors()[0]['msg']}", "invalid_provider") from None
    return provider_body(provider)


def _key(api_key: str | None) -> tuple[str | None, str]:
    """(cifrado, last4) de la key recibida; None = la clave interna del .env."""
    key = (api_key or "").strip()
    return (crypto.encrypt(key) if key else None), (key[-4:] if key else "")


# ---------- servidores ----------


def server(s: Session, server_id: str) -> InferenceServer:
    row = s.get(InferenceServer, server_id)
    if row is None:
        raise NotFound("Servidor de inferencia inexistente", "inference_server_not_found")
    return row


def servers(s: Session) -> list[InferenceServer]:
    return list(s.scalars(select(InferenceServer).order_by(InferenceServer.created_at)))


def create_server(s: Session, *, name: str, kind: str, base_url: str | None, api_key: str | None,
                  affinity: bool, retries: int, timeout: float, user_id: str | None) -> InferenceServer:
    kind = _check_kind(kind)
    if kind == "openrouter" and not (api_key or "").strip():
        raise Invalid("api_key: obligatoria en un servidor OpenRouter", "api_key_required")
    api_key_enc, last4 = _key(api_key)
    row = InferenceServer(name=_check_name(name), kind=kind, base_url=check_server_url(kind, base_url),
                          api_key_enc=api_key_enc, last4=last4, affinity=affinity, retries=retries,
                          timeout=timeout, enabled=True, created_by=user_id)
    s.add(row)
    s.flush()
    return row


def _default_of_server(s: Session, server_id: str, task: str = "chat") -> InferenceModel | None:
    return s.scalar(select(InferenceModel).where(InferenceModel.server_id == server_id,
                                                 InferenceModel.task == task,
                                                 InferenceModel.is_default.is_(True)))


def update_server(s: Session, row: InferenceServer, changes: dict) -> InferenceServer:
    if "name" in changes and changes["name"] is not None:
        row.name = _check_name(changes["name"])
    if "base_url" in changes:
        row.base_url = check_server_url(row.kind, changes["base_url"])
    if "api_key" in changes:
        if row.kind == "openrouter" and not (changes["api_key"] or "").strip():
            raise Invalid("api_key: obligatoria en un servidor OpenRouter", "api_key_required")
        row.api_key_enc, row.last4 = _key(changes["api_key"])
    if "api_key" in changes or "base_url" in changes:
        # La prueba de los modelos dependia de la key o de la URL: vuelve a pendiente.
        s.execute(update(InferenceModel).where(InferenceModel.server_id == row.id)
                  .values(last_test_at=None, last_test_ok=None, last_test_detail=""))
    for field in ("affinity", "retries", "timeout", "enabled"):
        if field in changes and changes[field] is not None:
            setattr(row, field, changes[field])
    if (row.kind == "openrouter" or restricted(row)) and _default_of_server(s, row.id, "chat") is not None:
        raise Invalid("El modelo default no puede quedar en un servidor restringido", "default_restricted")
    if not row.enabled and (_default_of_server(s, row.id, "chat") is not None
                            or _default_of_server(s, row.id, "embedding") is not None):
        raise Invalid("El servidor del modelo default no se puede deshabilitar", "default_server_disabled")
    s.flush()
    return row


def test_server(row: InferenceServer) -> tuple[bool, str, list[str]]:
    """Prueba de un servidor: lee los modelos que sirve. No guarda nada."""
    model = InferenceModel(slug="", label="", model="", params=[], reasoning=NONE, defaults={},
                           thinking_defaults={}, provider=None)
    try:
        client = LLMClient(server_spec(row, model))
    except crypto.TokenKeyMissing as e:
        return False, e.message, []
    try:
        models = asyncio.run(checks.list_models(client))
    except checks.AUTH_ERRORS:
        return False, "clave inválida o sin permiso", []
    except checks.NOT_FOUND_ERRORS:
        return False, "URL incorrecta: no hay /models", []
    except checks.NETWORK_ERRORS as e:
        return False, f"sin conexión con el servidor: {type(e).__name__}", []
    except (openai.OpenAIError, anthropic.AnthropicError) as e:
        return False, f"No se pudo leer la lista de modelos: {type(e).__name__}", []
    return True, f"{len(models)} modelos", models


# ---------- clientes habilitados (servidores restringidos) ----------


def _client(s: Session, client_id: str) -> Client:
    row = s.get(Client, client_id)
    if row is None:
        raise NotFound("Cliente inexistente", "client_not_found")
    return row


def server_clients(s: Session, server_id: str) -> list[tuple[InferenceServerClient, str]]:
    """Los clientes habilitados en el servidor, con su nombre (para las respuestas del admin)."""
    return list(s.execute(select(InferenceServerClient, Client.name)
                          .join(Client, Client.id == InferenceServerClient.client_id)
                          .where(InferenceServerClient.server_id == server_id)
                          .order_by(Client.name)).all())


def put_server_client(s: Session, server_id: str, client_id: str, api_key: str | None,
                      user_id: str | None) -> tuple[InferenceServerClient, str]:
    """Habilita al cliente en el servidor con su key propia o, sin key, con la global del servidor. Rotar la key
    es otro PUT."""
    server(s, server_id)
    name = _client(s, client_id).name
    row = s.get(InferenceServerClient, (server_id, client_id))
    if row is None:
        row = InferenceServerClient(server_id=server_id, client_id=client_id, created_by=user_id)
        s.add(row)
    row.api_key_enc, row.last4 = _key(api_key)
    s.flush()
    return row, name


def delete_server_client(s: Session, server_id: str, client_id: str) -> None:
    row = s.get(InferenceServerClient, (server_id, client_id))
    if row is None:
        raise NotFound("El cliente no esta habilitado en ese servidor", "inference_server_client_not_found")
    s.delete(row)
    s.flush()


# ---------- modelos ----------


def model(s: Session, model_id: str) -> InferenceModel:
    row = s.get(InferenceModel, model_id)
    if row is None:
        raise NotFound("Modelo de inferencia inexistente", "inference_model_not_found")
    return row


def models(s: Session) -> list[InferenceModel]:
    return list(s.scalars(select(InferenceModel)
                          .order_by(InferenceModel.is_default.desc(), InferenceModel.label,
                                    InferenceModel.slug)))


def used_by(s: Session) -> dict[str, int]:
    """Agentes vigentes (no archivados) que usan cada slug en una etapa sin conexion o en `analysis.llm`."""
    count: dict[str, int] = {}
    for definition in s.scalars(select(Agent.definition).where(Agent.archived_at.is_(None))):
        slugs: set[str] = set()
        for stage in ((definition.get("llm") or {}).get("stages") or []):
            if not stage.get("connection") and stage.get("model"):
                slugs.add(stage["model"])
        analysis = (definition.get("analysis") or {}).get("llm") or {}
        if not analysis.get("connection") and analysis.get("model"):
            slugs.add(analysis["model"])
        for slug in slugs:
            count[slug] = count.get(slug, 0) + 1
    return count


def _validate_default(server: InferenceServer, enabled: bool, task: str = "chat") -> None:
    if not enabled:
        raise Invalid("El modelo default no se puede deshabilitar", "default_disabled")
    if not server.enabled:
        raise Invalid("El servidor del modelo default tiene que estar habilitado", "default_disabled")
    if task == "chat":
        # El default de chat va en un servidor propio; el de embeddings puede estar en OpenRouter (restringido).
        if server.kind != "openai_compatible":
            raise Invalid("El modelo default tiene que estar en un servidor openai_compatible",
                          "default_restricted")
        if restricted(server):
            raise Invalid("El modelo default tiene que estar en un servidor no restringido", "default_restricted")


def _set_default(s: Session, task: str, model_id: str) -> None:
    s.execute(update(InferenceModel).where(InferenceModel.is_default.is_(True),
                                           InferenceModel.task == task,
                                           InferenceModel.id != model_id).values(is_default=False))


def create_model(s: Session, *, slug: str, label: str, description: str, server_id: str, model: str,
                 provider: dict | None, reasoning: str, params: list[str], defaults: dict,
                 thinking_defaults: dict, is_default: bool, enabled: bool, task: str = "chat",
                 query_prefix: str = "") -> InferenceModel:
    if not SLUG.fullmatch(slug):
        raise Invalid("slug: minusculas, numeros, punto, guion y guion bajo; hasta 64, empieza con "
                      "letra o numero", "invalid_slug")
    if s.scalar(select(InferenceModel.id).where(InferenceModel.slug == slug)) is not None:
        raise Conflict(f"Ya hay un modelo con el slug {slug!r}", "slug_taken")
    task = _check_task(task)
    query_prefix = _check_query_prefix(query_prefix)
    host = _model_server(s, server_id)
    if not model.strip():
        raise Invalid("model: no puede estar vacio")
    _check_embedding_fields(task, params=params, defaults=defaults, thinking_defaults=thinking_defaults,
                            provider=provider, reasoning=reasoning)
    if reasoning not in REASONING:
        raise Invalid(f"reasoning: {', '.join(REASONING)}", "invalid_reasoning")
    params = _validate_params_names(params, host.kind)
    defaults = _validate_defaults(defaults, params, "defaults")
    thinking_defaults = _validate_defaults(thinking_defaults, params, "thinking_defaults")
    provider = _provider(provider)
    if provider is not None and host.kind != "openrouter":
        raise Invalid("provider: solo en un servidor OpenRouter", "provider_not_supported")
    if is_default:
        _validate_default(host, enabled, task)
        _set_default(s, task, "")
    row = InferenceModel(slug=slug, label=_check_label(label), description=description or "",
                         server_id=host.id, model=model.strip(), task=task, query_prefix=query_prefix,
                         provider=provider, reasoning=reasoning, params=params, defaults=defaults,
                         thinking_defaults=thinking_defaults, is_default=is_default, enabled=enabled)
    s.add(row)
    s.flush()
    return row


def update_model(s: Session, row: InferenceModel, changes: dict) -> InferenceModel:
    if "slug" in changes:
        raise Invalid("El slug de un modelo no se puede cambiar", "slug_immutable")
    if "task" in changes:
        raise Invalid("El tipo de un modelo no se puede cambiar", "task_immutable")
    values = {
        "label": changes.get("label") if changes.get("label") is not None else row.label,
        "description": (changes["description"] or "") if "description" in changes else row.description,
        "server_id": changes.get("server_id") or row.server_id,
        "model": (changes.get("model") or row.model).strip(),
        "provider": changes.get("provider", row.provider),
        "reasoning": changes.get("reasoning") or row.reasoning,
        "params": changes["params"] if "params" in changes else list(row.params or []),
        "defaults": changes["defaults"] if "defaults" in changes else dict(row.defaults or {}),
        "thinking_defaults": (changes["thinking_defaults"] if "thinking_defaults" in changes
                              else dict(row.thinking_defaults or {})),
        "query_prefix": (changes["query_prefix"] if "query_prefix" in changes else row.query_prefix),
        "is_default": (bool(changes["is_default"]) if changes.get("is_default") is not None
                       else row.is_default),
        "enabled": (bool(changes["enabled"]) if changes.get("enabled") is not None else row.enabled),
    }
    host = _model_server(s, values["server_id"])
    values["query_prefix"] = _check_query_prefix(values["query_prefix"])
    _check_embedding_fields(row.task, params=values["params"], defaults=values["defaults"],
                            thinking_defaults=values["thinking_defaults"], provider=values["provider"],
                            reasoning=values["reasoning"])
    if values["reasoning"] not in REASONING:
        raise Invalid(f"reasoning: {', '.join(REASONING)}", "invalid_reasoning")
    params = _validate_params_names(values["params"], host.kind)
    defaults = _validate_defaults(values["defaults"], params, "defaults")
    thinking_defaults = _validate_defaults(values["thinking_defaults"], params, "thinking_defaults")
    provider = _provider(values["provider"])
    if provider is not None and host.kind != "openrouter":
        raise Invalid("provider: solo en un servidor OpenRouter", "provider_not_supported")
    if values["is_default"]:
        _validate_default(host, bool(values["enabled"]), row.task)
    if row.is_default and "is_default" in changes and not values["is_default"]:
        raise Invalid("El modelo default no se des-marca: marcá otro modelo como default",
                      "default_unset")
    if row.is_default and not values["enabled"]:
        raise Invalid("El modelo default no se puede deshabilitar", "default_disabled")
    if values["is_default"] and not row.is_default:
        _set_default(s, row.task, row.id)
    if {"model", "server_id", "provider", "params", "reasoning"} & set(changes):
        row.last_test_at = row.last_test_ok = None
        row.last_test_detail = ""
    row.label, row.description = _check_label(values["label"]), values["description"]
    row.server_id, row.model, row.provider = host.id, values["model"], provider
    row.reasoning, row.params = values["reasoning"], params
    row.defaults, row.thinking_defaults = defaults, thinking_defaults
    row.query_prefix = values["query_prefix"]
    row.is_default, row.enabled = values["is_default"], values["enabled"]
    s.flush()
    return row


def _embedding_fingerprint(row: InferenceModel, model: str | None = None) -> str:
    return f"atentina:{row.slug}:{model if model is not None else row.model}"


def embedding_index(s: Session, row: InferenceModel) -> dict[str, int]:
    """Avance del reindexado de un default de embeddings: entradas y huecos con su huella sobre el total."""
    fingerprint = _embedding_fingerprint(row)
    total_entries = s.scalar(select(func.count()).select_from(KnowledgeEntry)) or 0
    total_gaps = s.scalar(select(func.count()).select_from(KnowledgeGap)) or 0
    done_entries = s.scalar(select(func.count()).select_from(KnowledgeEntry).where(
        KnowledgeEntry.embedding.isnot(None), KnowledgeEntry.embedding_model == fingerprint)) or 0
    done_gaps = s.scalar(select(func.count()).select_from(KnowledgeGap).where(
        KnowledgeGap.embedding.isnot(None), KnowledgeGap.embedding_model == fingerprint)) or 0
    return {"done": done_entries + done_gaps, "total": total_entries + total_gaps}


async def reindex_preview(s: Session, row: InferenceModel, model: str) -> dict:
    """Lo que se reindexaría si el modelo `model` quedara con la huella de `row`: filas (entradas y huecos) que
    quedarían con otra huella, tokens estimados (caracteres / 4) y costo con el precio de OpenRouter si el
    servidor del modelo es OpenRouter y trae precio; si no, `cost_usd` es None."""
    fingerprint = _embedding_fingerprint(row, model)
    cond_entries = or_(KnowledgeEntry.embedding.is_(None), KnowledgeEntry.embedding_model.is_(None),
                       KnowledgeEntry.embedding_model != fingerprint)
    cond_gaps = or_(KnowledgeGap.embedding.is_(None), KnowledgeGap.embedding_model.is_(None),
                    KnowledgeGap.embedding_model != fingerprint)
    entries = s.execute(select(KnowledgeEntry.title, KnowledgeEntry.content, KnowledgeEntry.media_text)
                        .where(cond_entries)).all()
    gaps = list(s.scalars(select(KnowledgeGap.question).where(cond_gaps)))
    chars = sum(len(f"{title}\n{content}\n{media}".strip()) for title, content, media in entries)
    chars += sum(len(question or "") for question in gaps)
    tokens = chars // 4
    host = server(s, row.server_id)
    price = await openrouter.model_price(model) if host.kind == llm_params.OPENROUTER else None
    return {"entries": len(entries), "gaps": len(gaps), "tokens": tokens,
            "cost_usd": tokens * price if price is not None else None}


def _probe_embedding(host: InferenceServer, row: InferenceModel) -> tuple[bool, str]:
    """La prueba de un modelo de embeddings: embebe dos textos y mide dimensión y tiempo."""
    emb = embeddings.Embedder(
        url=host.base_url.rstrip("/"), key=server_key(host), model=row.model, slug=row.slug,
        query_prefix=row.query_prefix or "",
        headers=OPENROUTER_HEADERS if host.kind == llm_params.OPENROUTER else None)
    started = time.perf_counter()
    try:
        vecs = embeddings.embed_sync(emb, ["prueba 1", "prueba 2"], timeout=host.timeout or 30)
    except embeddings.EmbedError as e:
        return False, str(e)[:255]
    except httpx.HTTPError as e:
        return False, f"sin conexión con el proveedor: {type(e).__name__}"
    except Exception as e:                      # noqa: BLE001  respuesta que no es JSON, etc.
        return False, f"error del proveedor: {type(e).__name__}"
    if len(vecs) != 2:
        return False, f"el proveedor devolvió {len(vecs)} vectores para 2 textos"
    dims = {len(v) for v in vecs}
    if len(dims) != 1:
        return False, "el proveedor devolvió dimensiones distintas"
    return True, f"{dims.pop()} dimensiones · {round((time.perf_counter() - started) * 1000)} ms"


def test_model(s: Session, row: InferenceModel) -> InferenceModel:
    """La prueba del modelo: chat, salida JSON guiada (la de las BYOK); embeddings, dos textos embebidos."""
    host = server(s, row.server_id)
    try:
        if row.task == "embedding":
            ok, detail = _probe_embedding(host, row)
        else:
            client = LLMClient(server_spec(host, row))
            ok, detail = asyncio.run(checks.probe(client))
    except crypto.TokenKeyMissing as e:
        raise Invalid(e.message, "wa_token_key_missing") from None
    row.last_test_at, row.last_test_ok, row.last_test_detail = utcnow(), ok, detail[:255]
    s.flush()
    return row
