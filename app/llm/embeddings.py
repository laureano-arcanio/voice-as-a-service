"""Embeddings de texto para la base de conocimiento (docs/features/CONOCIMIENTO.md, "Búsqueda").

Un solo modelo para todos los clientes: el default de embeddings del catálogo de Atentina (`app/llm/catalog.py`),
con la key de Atentina o la propia del cliente en ese servidor (`inference_server_clients`). Sin respaldo: sin
modelo default, key ilegible, circuito abierto, timeout o error, no hay vectores (la búsqueda devuelve error, sin
búsqueda léxica).
- La huella `atentina:<slug>:<model>` identifica al modelo que generó cada vector; se guarda en `embedding_model`.
- `query_prefix` del catálogo se antepone solo con `query=True` (la consulta y las preguntas de los huecos).
- Respuesta: un vector por texto, misma dimensión, hasta 8192; salen normalizados a float32.
- En la consulta (`query=True`) el cliente HTTP se comparte por (loop, url, sha256 de la key), hasta 64, y un
  circuito por huella y key corta las consultas seguidas que fallan (`resolver.Breaker`); guardar y barrido usan
  un cliente por llamada. La key nunca va en mensajes de error, logs ni repr.
"""
import asyncio
import hashlib
import logging
import threading
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field

import httpx
import numpy as np

from .catalog import DEFAULT_EMBEDDING_SLUG, get_catalog
from .resolver import Breaker, counts_for_breaker

logger = logging.getLogger(__name__)

# Lotes del POST /embeddings y tope de dimensión del vector.
BATCH = 64
MAX_DIM = 8192
# Clientes keep-alive de la consulta por loop (LRU por url y key).
MAX_POOL_CLIENTS = 64

_breaker = Breaker()
_pool: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_pool_lock = threading.Lock()


class EmbedError(Exception):
    """El proveedor falló o respondió algo que no es un embedding válido. `status_code` si hubo HTTP. Sin la key."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Unavailable:
    """No se puede embeber (resolve): el motivo fijo y el origen de la key (`atentina` o `cliente`)."""
    reason: str
    source: str = "atentina"


@dataclass(frozen=True)
class Embedder:
    """El embedder resuelto del catálogo: servidor, key (no se imprime), modelo, slug, prefijo de consulta,
    headers de OpenRouter (si es OpenRouter), origen de la key, cliente y llave del circuito."""
    url: str
    key: str = field(repr=False)
    model: str = ""
    slug: str = DEFAULT_EMBEDDING_SLUG
    query_prefix: str = ""
    headers: dict | None = None
    source: str = "atentina"
    client_id: str | None = None
    breaker_key: str = ""

    @property
    def fingerprint(self) -> str:
        """La huella del modelo que generó el vector: `atentina:<slug>:<model>` (sin prefijo ni key)."""
        return f"atentina:{self.slug}:{self.model}"


def resolve(client_id: str | None, *, query: bool = False,
            base: Embedder | None = None) -> Embedder | Unavailable:
    """El embedder del default de embeddings del catálogo para el cliente (en memoria, sin DB ni hilo).
    Motivos: `sin modelo de embeddings`, `key ilegible (WA_TOKEN_KEY)` y, con `query=True`, `circuito abierto`.
    `source` es `cliente` si usa la key propia de su fila en el servidor o si su fila está ilegible; si no,
    `atentina` (key global). Con `base`, reutiliza su servidor/modelo/huella y solo cambia la key del cliente
    (para que una misma ronda del barrido use un solo spec aunque el catálogo se refresque en el medio)."""
    catalog = get_catalog()
    spec = base
    if spec is None:
        spec = catalog.embedding_default()
        if spec is None:
            return Unavailable("sin modelo de embeddings", "atentina")
    access = catalog.embedding_access(client_id)
    if not access.allowed:
        source = "cliente" if "cliente" in (access.reason or "") else "atentina"
        return Unavailable("key ilegible (WA_TOKEN_KEY)", source)
    own = access.key
    source = "cliente" if own else "atentina"
    key = own or spec.key
    fingerprint = f"atentina:{spec.slug}:{spec.model}"
    who = f"client:{client_id}" if own else "global"
    breaker_key = f"{fingerprint}|{who}"
    emb = Embedder(url=spec.url, key=key, model=spec.model, slug=spec.slug,
                   query_prefix=spec.query_prefix or "", headers=spec.headers, source=source,
                   client_id=client_id, breaker_key=breaker_key)
    if query and _breaker.is_open(breaker_key):
        return Unavailable("circuito abierto", source)
    return emb


def _headers(emb: Embedder) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {emb.key}"}
    if emb.headers:
        headers.update(emb.headers)
    return headers


def _body(emb: Embedder, batch: list[str]) -> dict:
    return {"model": emb.model, "input": batch}


def _inputs(emb: Embedder, texts: list[str], query: bool) -> list[str]:
    prefix = emb.query_prefix if query else ""
    return [f"{prefix}{t}" for t in texts] if prefix else list(texts)


def _normalize(row) -> np.ndarray:
    v = np.asarray(row, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n else v


def _parse(payload: dict, expected: int) -> list[np.ndarray]:
    """Los vectores del cuerpo, por `index`, normalizados: uno por texto, misma dimensión, hasta MAX_DIM."""
    data = payload.get("data") if isinstance(payload, dict) else None
    count = len(data) if isinstance(data, list) else 0
    if not isinstance(data, list) or count != expected:
        raise EmbedError(f"embeddings: el proveedor devolvió {count} vectores para {expected} textos")
    try:
        rows = sorted(data, key=lambda d: d.get("index", 0) if isinstance(d, dict) else 0)
        raw = [r["embedding"] for r in rows]
    except (TypeError, KeyError):
        raise EmbedError("embeddings: el proveedor no devolvió vectores") from None
    if any(not isinstance(v, list) or not v for v in raw):
        raise EmbedError("embeddings: el proveedor no devolvió vectores")
    dims = {len(v) for v in raw}
    if len(dims) != 1:
        raise EmbedError("embeddings: el proveedor devolvió dimensiones distintas")
    dim = dims.pop()
    if dim > MAX_DIM:
        raise EmbedError(f"embeddings: dimensión {dim} mayor que {MAX_DIM}")
    return [_normalize(v) for v in raw]


def _same_dim(vectors: list[np.ndarray], expected: int) -> list[np.ndarray]:
    if len(vectors) != expected:
        raise EmbedError(f"embeddings: el proveedor devolvió {len(vectors)} vectores para {expected} textos")
    if len({v.shape[0] for v in vectors}) > 1:
        raise EmbedError("embeddings: el proveedor devolvió dimensiones distintas")
    return vectors


def _payload(r: httpx.Response) -> dict:
    if r.status_code != 200:
        raise EmbedError(f"embeddings: HTTP {r.status_code}", status_code=r.status_code)
    try:
        payload = r.json()
    except ValueError:
        raise EmbedError("embeddings: la respuesta no es JSON") from None
    if not isinstance(payload, dict):
        raise EmbedError("embeddings: la respuesta no es un objeto")
    return payload


async def _post(emb: Embedder, batch: list[str], timeout: float, client: httpx.AsyncClient) -> dict:
    """El POST de un lote a /embeddings. Los tests lo reemplazan por `HashEmbeddings`."""
    r = await client.post(f"{emb.url}/embeddings", json=_body(emb, batch), headers=_headers(emb), timeout=timeout)
    return _payload(r)


def _post_sync(emb: Embedder, batch: list[str], timeout: float) -> dict:
    """Como `_post`, para las rutas `def` (guardar y barrido sincrónico): cliente por llamada."""
    with httpx.Client(timeout=timeout) as client:
        r = client.post(f"{emb.url}/embeddings", json=_body(emb, batch), headers=_headers(emb))
    return _payload(r)


async def _query_client(emb: Embedder) -> httpx.AsyncClient:
    """El cliente keep-alive de la consulta, por (loop, url, sha256 de la key), hasta MAX_POOL_CLIENTS: una key
    propia no comparte conexiones ni cookies con la global."""
    loop = asyncio.get_running_loop()
    key = (emb.url, hashlib.sha256(emb.key.encode()).hexdigest())
    stale: list[httpx.AsyncClient] = []
    with _pool_lock:
        clients = _pool.get(loop)
        if clients is None:
            clients = OrderedDict()
            _pool[loop] = clients
        client = clients.get(key)
        if client is not None and not client.is_closed:
            clients.move_to_end(key)
            return client
        while len(clients) >= MAX_POOL_CLIENTS:
            _, old = clients.popitem(last=False)
            stale.append(old)
        client = httpx.AsyncClient()
        clients[key] = client
    for old in stale:
        try:
            await old.aclose()
        except Exception:                       # noqa: BLE001  cerrar un cliente viejo no corta la consulta
            pass
    return client


def _breaker_key(emb: Embedder) -> str:
    return emb.breaker_key or f"{emb.fingerprint}|global"


def _trip(emb: Embedder, e: Exception) -> None:
    if counts_for_breaker(e):
        _breaker.failed(_breaker_key(emb))


async def embed(emb: Embedder, texts: list[str], timeout: float, *, query: bool = False) -> list[np.ndarray]:
    """Los embeddings de `texts`, en lotes de BATCH, normalizados a float32. Con `query=True` antepone
    `query_prefix`, usa el cliente keep-alive del pool y cuenta los errores del servicio en el circuito."""
    if not texts:
        return []
    inputs = _inputs(emb, texts, query)
    try:
        out: list[np.ndarray] = []
        if query:
            client = await _query_client(emb)
            for i in range(0, len(inputs), BATCH):
                batch = inputs[i:i + BATCH]
                out += _parse(await _post(emb, batch, timeout, client), len(batch))
        else:
            async with httpx.AsyncClient(timeout=timeout) as client:
                for i in range(0, len(inputs), BATCH):
                    batch = inputs[i:i + BATCH]
                    out += _parse(await _post(emb, batch, timeout, client), len(batch))
    except Exception as e:
        if query:
            _trip(emb, e)
        raise
    if query:
        _breaker.ok(_breaker_key(emb))
    return _same_dim(out, len(texts))


def embed_sync(emb: Embedder, texts: list[str], timeout: float, *, query: bool = False) -> list[np.ndarray]:
    """Como `embed`, para las rutas `def` (guardar y reindexar): cliente HTTP por llamada."""
    if not texts:
        return []
    inputs = _inputs(emb, texts, query)
    try:
        out: list[np.ndarray] = []
        for i in range(0, len(inputs), BATCH):
            batch = inputs[i:i + BATCH]
            out += _parse(_post_sync(emb, batch, timeout), len(batch))
    except Exception as e:
        if query:
            _trip(emb, e)
        raise
    if query:
        _breaker.ok(_breaker_key(emb))
    return _same_dim(out, len(texts))
