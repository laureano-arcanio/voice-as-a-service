"""Los modelos de Atentina: que `ModelSpec` (app/llm/spec.py) atiende cuando el agente no usa una conexion propia.

`ModelCatalog` es la interfaz que leen el resolver del turno, la API de inferencia, el editor del agente y el
worker: `default()` (el modelo de la plataforma: contesta sin plan y es el respaldo de los externos),
`get(slug)` y `stamp`, que cambia cuando cambia algun modelo (invalida los clientes cacheados).

`EnvCatalog` tiene un solo modelo, el del .env (`env_spec`).
"""
import threading
from abc import ABC, abstractmethod
from collections.abc import Hashable

from .spec import ModelSpec, env_spec

DEFAULT_SLUG = "atentina-conversational-v1"


class ModelCatalog(ABC):
    @abstractmethod
    def default(self) -> ModelSpec:
        """El modelo de la plataforma."""

    @abstractmethod
    def get(self, slug: str) -> ModelSpec | None:
        """El modelo con ese slug, o None si no existe."""

    @property
    @abstractmethod
    def stamp(self) -> Hashable:
        """Cambia cuando cambia algun modelo del catalogo."""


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


_catalog: ModelCatalog | None = None
_catalog_lock = threading.Lock()


def get_catalog() -> ModelCatalog:
    """El catalogo del proceso: lo comparten el motor (app/runtime.py) y la API."""
    global _catalog
    with _catalog_lock:
        if _catalog is None:
            _catalog = EnvCatalog()
        return _catalog
