"""Objetos de larga vida que comparten la API y el worker de voz."""
import threading

from .agents.definitions import DbDefinitions
from .conversation.engine import ConversationEngine
from .conversation.store import ConversationStore
from .db import get_sessionmaker
from .llm.catalog import get_catalog

_engine: ConversationEngine | None = None
_lock = threading.Lock()


def get_conversation_engine() -> ConversationEngine:
    """Uno por proceso. Con lock y no @cache: las dependencias sincronicas corren en el
    threadpool y @cache no impide que dos hilos lo creen a la vez (las extracciones
    en curso viven en el engine)."""
    global _engine
    with _lock:
        if _engine is None:
            sessions = get_sessionmaker()
            _engine = ConversationEngine(None, ConversationStore(sessions), DbDefinitions(sessions),
                                         catalog=get_catalog())
        return _engine
