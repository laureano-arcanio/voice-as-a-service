"""Los modelos de Atentina: que `ModelSpec` (app/llm/spec.py) atiende cuando el agente no usa una conexion propia.

`ModelCatalog` es la interfaz que leen el resolver del turno, la API de inferencia, el editor del agente y el
worker: `default()` (el modelo de la plataforma: contesta sin plan y es el respaldo de los externos),
`get(slug)`, `entries()` (los metadatos que lista el editor), `available(slug, client_id)` (si un cliente lo
puede usar) y `stamp`, que cambia cuando cambia algun modelo (invalida los clientes cacheados).

Un servidor es **restringido** (`restricted`) si es OpenRouter o su host no esta en `INFERENCE_INTERNAL_HOSTS`:
sus modelos son solo para los clientes con fila en `inference_server_clients`. `access(slug, client_id)` dice
si el cliente puede usar el modelo y con que key (la de su fila o la global del servidor); `available` es su
`allowed`.

`DbCatalog` los lee de `inference_servers`, `inference_models` e `inference_server_clients`
(docs/features/LLM_CONEXIONES.md, "Modelos de Atentina"): carga en un hilo al arrancar y refresca cada 30 s,
fuera del turno, sirviendo lo ultimo cargado. Tambien descifra ahi las keys por cliente: una fila sin
`WA_TOKEN_KEY` o con una key ilegible no sirve (no cae a la global). Mientras no cargo (o si la base falla al
arrancar), responde el `EnvCatalog`; sin default en la base, tambien. `EnvCatalog` tiene un solo modelo, el del
.env (`env_spec`); lo usan los tests y el respaldo.
"""
import logging
import threading
from abc import ABC, abstractmethod
from collections.abc import Hashable
from dataclasses import dataclass
from urllib.parse import urlparse

from sqlalchemy import select

from ..config import settings
from ..db import get_sessionmaker
from ..models import InferenceModel, InferenceServer, InferenceServerClient
from ..whatsapp import crypto
from . import params as llm_params
from .spec import NONE, OPENROUTER_HEADERS, Dialect, ModelSpec, Server, env_spec

logger = logging.getLogger(__name__)

DEFAULT_SLUG = "atentina-conversational-v1"
OPENROUTER = llm_params.OPENROUTER


def internal_hosts() -> set[str]:
    """Los hosts internos permitidos: INFERENCE_INTERNAL_HOSTS y el de VLLM_LLM_BASE_URL."""
    hosts = {h.strip().lower() for h in settings.inference_internal_hosts.split(",") if h.strip()}
    host = urlparse(settings.vllm_llm_base_url).hostname
    if host:
        hosts.add(host.lower())
    return hosts


def restricted(server: InferenceServer) -> bool:
    """Un servidor externo (OpenRouter o un host publico): sus modelos son solo para clientes habilitados."""
    if server.kind == OPENROUTER:
        return True
    return (urlparse(server.base_url).hostname or "").lower() not in internal_hosts()


@dataclass(frozen=True)
class Access:
    """Si el cliente puede usar el modelo y con que key. `key=None` es la key global del servidor; `reason`, por
    que no (si `allowed` es False)."""
    allowed: bool
    key: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class CatalogEntry:
    """Los metadatos de un modelo, sin su conexion ni su key."""
    slug: str
    label: str
    description: str
    enabled: bool
    is_default: bool
    server_id: str | None = None


class ModelCatalog(ABC):
    @abstractmethod
    def default(self) -> ModelSpec:
        """El modelo de la plataforma."""

    @abstractmethod
    def get(self, slug: str) -> ModelSpec | None:
        """El modelo con ese slug, o None si no existe o esta deshabilitado."""

    @property
    @abstractmethod
    def stamp(self) -> Hashable:
        """Cambia cuando cambia algun modelo del catalogo."""

    def entries(self) -> dict[str, CatalogEntry]:
        """Los modelos con sus metadatos, por slug (para el editor y el admin)."""
        return {}

    def available(self, slug: str, client_id: str | None = None) -> bool:
        """Si el cliente puede usar el modelo: existe y esta habilitado (las reglas de los servidores externos y
        las keys por cliente son de `DbCatalog.access`)."""
        return self.get(slug) is not None

    def access(self, slug: str, client_id: str | None = None) -> Access:
        """La habilitacion del cliente y la key con la que se le habla al modelo. Por defecto, la de `available`
        y la key global del servidor."""
        return Access(self.available(slug, client_id))


class EnvCatalog(ModelCatalog):
    """Un solo modelo, `DEFAULT_SLUG`, armado del .env en cada lectura (es barato): si la configuracion cambia
    (los tests la pisan), el stamp cambia y el resolver arma clientes nuevos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._spec: ModelSpec | None = None
        self._stamp = 0

    def _current(self) -> tuple[int, ModelSpec]:
        spec = env_spec()
        with self._lock:
            if spec != self._spec:
                self._spec, self._stamp = spec, self._stamp + 1
            return self._stamp, self._spec

    def default(self) -> ModelSpec:
        return self._current()[1]

    def get(self, slug: str) -> ModelSpec | None:
        return self.default() if slug == DEFAULT_SLUG else None

    @property
    def stamp(self) -> int:
        return self._current()[0]

    def entries(self) -> dict[str, CatalogEntry]:
        spec = self.default()
        return {DEFAULT_SLUG: CatalogEntry(DEFAULT_SLUG, spec.label, "", True, True)}


def server_key(server: InferenceServer) -> str:
    """La key con la que se le habla al servidor: la cifrada o, si es NULL, la interna del .env."""
    if server.api_key_enc is None:
        return settings.vllm_api_key
    key = crypto.decrypt(server.api_key_enc)
    if not key:
        raise crypto.TokenKeyMissing("La API key del servidor no se puede descifrar (WA_TOKEN_KEY)")
    return key


def server_spec(server: InferenceServer, model: InferenceModel) -> ModelSpec:
    """La fila del modelo como `ModelSpec`: servidor, dialecto (capacidades declaradas) y defaults."""
    dialect = Dialect(
        params=frozenset(model.params or ()),
        reasoning=model.reasoning or NONE,
        affinity=bool(server.affinity),
        retries=int(server.retries or 0),
        provider=server.kind == OPENROUTER,
        tokens_field="max_completion_tokens" if "api.openai.com" in server.base_url else "max_tokens",
    )
    headers = OPENROUTER_HEADERS if server.kind == OPENROUTER else None
    return ModelSpec(
        Server(server.base_url, server_key(server), headers, server.timeout),
        model.model, dialect,
        defaults=dict(model.defaults or {}),
        thinking_defaults=dict(model.thinking_defaults or {}),
        provider=model.provider if dialect.provider else None,
        label=model.label,
    )


def client_access(row: InferenceServerClient) -> Access:
    """La fila de un cliente en un servidor: habilitado con su key, con la global (sin key) o no sirve (key
    ilegible). Se descifra en el refresco, fuera del turno."""
    if row.api_key_enc is None:
        return Access(True)
    try:
        key = crypto.decrypt(row.api_key_enc)
    except crypto.TokenKeyMissing:
        return Access(False, reason="la key del cliente no se puede descifrar (WA_TOKEN_KEY)")
    if not key:
        return Access(False, reason="la key del cliente no se puede descifrar (WA_TOKEN_KEY)")
    return Access(True, key=key)


class DbCatalog(ModelCatalog):
    """El catalogo de la base. Un hilo lo refresca cada `refresh_seconds`; las lecturas del turno nunca van a
    la base. Si el refresco falla, sigue sirviendo lo ultimo cargado."""

    def __init__(self, sessions=None, *, refresh_seconds: float = 30, start: bool = True) -> None:
        self._sessions = sessions or get_sessionmaker()
        self._refresh_seconds = refresh_seconds
        self._lock = threading.Lock()
        self._env = EnvCatalog()
        self._specs: dict[str, ModelSpec] = {}
        self._entries: dict[str, CatalogEntry] = {}
        # Por slug, los clientes habilitados: solo en los modelos de un servidor restringido.
        self._access: dict[str, dict[str, Access]] = {}
        self._default_slug: str | None = None
        self._loaded = False
        self._version = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._warned_no_default = False
        if start:
            self.start()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="inference-catalog", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.refresh()
            if self._stop.wait(self._refresh_seconds):
                return

    def refresh(self) -> bool:
        """Trae servidores, modelos y clientes habilitados. Devuelve si cambio algo. Sin base, conserva lo ultimo
        cargado."""
        try:
            specs, entries, access, default_slug = self._load()
        except Exception as e:                      # noqa: BLE001  base caida o esquema sin migrar: sigue lo ultimo
            logger.warning("catalogo de inferencia: no se pudo refrescar (%s); sigue lo ultimo cargado",
                           type(e).__name__)
            return False
        with self._lock:
            changed = (not self._loaded or specs != self._specs or entries != self._entries
                       or access != self._access or default_slug != self._default_slug)
            if changed:
                self._specs, self._entries, self._access = specs, entries, access
                self._default_slug = default_slug
                self._loaded = True
                self._version += 1
        if default_slug is None and entries and not self._warned_no_default:
            self._warned_no_default = True
            logger.warning("catalogo de inferencia: no hay modelo default en la base; se usa el del .env")
        elif default_slug is not None:
            self._warned_no_default = False
        return changed

    def _load(self) -> tuple[dict[str, ModelSpec], dict[str, CatalogEntry], dict[str, dict[str, Access]],
                             str | None]:
        specs: dict[str, ModelSpec] = {}
        entries: dict[str, CatalogEntry] = {}
        access: dict[str, dict[str, Access]] = {}
        default_slug: str | None = None
        with self._sessions() as s:
            servers = {row.id: row for row in s.scalars(select(InferenceServer))}
            by_server: dict[str, dict[str, Access]] = {}
            for client_row in s.scalars(select(InferenceServerClient)):
                if client_row.server_id not in servers:
                    continue
                granted = client_access(client_row)
                by_server.setdefault(client_row.server_id, {})[client_row.client_id] = granted
                if not granted.allowed:
                    logger.warning("catalogo de inferencia: el cliente %s no puede usar el servidor %s: %s",
                                   client_row.client_id, client_row.server_id, granted.reason)
            for model in s.scalars(select(InferenceModel)):
                server = servers.get(model.server_id)
                if server is None:
                    continue
                enabled = bool(server.enabled and model.enabled)
                entries[model.slug] = CatalogEntry(
                    slug=model.slug, label=model.label, description=model.description or "",
                    enabled=enabled, is_default=bool(model.is_default), server_id=model.server_id)
                if not enabled:
                    continue
                try:
                    specs[model.slug] = server_spec(server, model)
                except crypto.TokenKeyMissing:
                    logger.warning("catalogo de inferencia: la key del servidor %s no se descifra; sus modelos "
                                   "quedan fuera hasta corregirla", server.id)
                    continue
                if restricted(server):
                    access[model.slug] = by_server.get(server.id, {})
                if model.is_default:
                    default_slug = model.slug
        return specs, entries, access, default_slug

    def default(self) -> ModelSpec:
        with self._lock:
            loaded, default_slug = self._loaded, self._default_slug
            spec = self._specs.get(default_slug) if default_slug else None
        if not loaded or spec is None:
            return self._env.default()
        return spec

    def get(self, slug: str) -> ModelSpec | None:
        with self._lock:
            if not self._loaded or self._default_slug is None:
                return self._env.get(slug)
            return self._specs.get(slug)

    @property
    def stamp(self) -> Hashable:
        with self._lock:
            if not self._loaded or self._default_slug is None:
                return ("env", self._env.stamp)
            return ("db", self._version)

    def entries(self) -> dict[str, CatalogEntry]:
        with self._lock:
            if not self._loaded or self._default_slug is None:
                return self._env.entries()
            return dict(self._entries)

    def available(self, slug: str, client_id: str | None = None) -> bool:
        return self.access(slug, client_id).allowed

    def access(self, slug: str, client_id: str | None = None) -> Access:
        """Un modelo de un servidor restringido, solo para los clientes con fila; con `client_id=None` (el admin
        de la plataforma) no se restringe. En los demas servidores, para todos."""
        with self._lock:
            if not self._loaded or self._default_slug is None:
                return self._env.access(slug, client_id)
            if slug not in self._specs:
                return Access(False, reason="modelo inexistente o deshabilitado")
            rows = self._access.get(slug)
            if rows is None or client_id is None:
                return Access(True)
            return rows.get(client_id) or Access(False, reason="modelo no disponible para el cliente")


_catalog: ModelCatalog | None = None
_catalog_lock = threading.Lock()


def get_catalog() -> ModelCatalog:
    """El catalogo del proceso: lo comparten el motor (app/runtime.py) y la API. En produccion es el de la
    base; en los tests, un fixture lo fija en `EnvCatalog` y no arranca ningun hilo."""
    global _catalog
    with _catalog_lock:
        if _catalog is None:
            _catalog = DbCatalog(get_sessionmaker())
        return _catalog


def set_catalog(catalog: ModelCatalog | None) -> None:
    """Fija el catalogo del proceso (tests) o lo vuelve a crear al proximo `get_catalog`."""
    global _catalog
    with _catalog_lock:
        previous, _catalog = _catalog, catalog
    if isinstance(previous, DbCatalog) and previous is not catalog:
        previous.close()
