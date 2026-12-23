import hashlib
import json

import numpy as np

from app.conversation.engine import ConversationEngine
from app.conversation.models import AgentTurn, Extraction, KnowledgeGapMention, Message

BASE = {
    "contact_name": "Juan", "company_name": "Acme", "company_activity": "Logística",
    "employee_count": 80, "workforce_location": "Calle", "attendance_process": "Planillas",
    "main_problem": "Control horario", "desired_timeline": "Este mes", "decision_maker": "Él mismo",
}


class HashEmbeddings:
    """Embedder determinista para tests (sin HTTP): un vector normalizado por texto, derivado de un
    hash. Dos textos iguales dan el mismo vector (coseno 1). El fixture `hash_embeddings` reemplaza el POST
    de `app/llm/embeddings.py` por `payload` para fijar la semantica y el RRF."""

    def __init__(self, dim: int = 16):
        self.dim = dim
        self.calls: list[tuple[list[str], float, str]] = []

    def _vec(self, text: str) -> np.ndarray:
        seed = int(hashlib.sha256(text.encode()).hexdigest()[:16], 16)
        rng = np.random.default_rng(seed)
        v = rng.standard_normal(self.dim).astype(np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n else v

    def vectors(self, texts: list[str]) -> list[np.ndarray]:
        return [self._vec(t) for t in texts]

    def payload(self, texts: list[str]) -> dict:
        return {"data": [{"index": i, "embedding": v.tolist()}
                         for i, v in enumerate(self.vectors(texts))]}


class FakeLLM:
    """turns: salidas del LLM de conversacion; extractions: datos que devuelve
    cada extraccion, en orden (sin mas, no encuentra nada); gaps: listas de
    knowledge_gaps por extraccion (opcional). extract_calls: cuantos
    mensajes vio cada extraccion (ve toda la conversacion)."""

    def __init__(self, *turns: AgentTurn, extractions: list[dict] = (), gaps: list[list] = ()):
        self.turns = list(turns)
        self.extractions = list(extractions)
        self.gaps = list(gaps)
        self.calls = []
        self.extract_calls = []

    async def converse(self, workflow, state, user_message, on_message=None, tools=None):
        self.calls.append((user_message, dict(state.progress.rejected)))
        turn = self.turns.pop(0)
        turn.raw = json.dumps(turn.model_dump(), ensure_ascii=False)
        return turn

    async def extract(self, workflow, state):
        self.extract_calls.append(len(state.messages))
        fields = self.extractions.pop(0) if self.extractions else {}
        gap_list = self.gaps.pop(0) if self.gaps else []
        gap_list = [g if isinstance(g, KnowledgeGapMention) else KnowledgeGapMention.model_validate(g)
                    for g in gap_list]
        return Extraction(fields=fields, knowledge_gaps=gap_list, raw=json.dumps(fields, ensure_ascii=False))


def start_with(engine: ConversationEngine, last_question: str | None = None, agent_id="sales_discovery", **fields):
    state, _ = engine.start_conversation(agent_id)
    state.fields.update(fields)
    if last_question:
        state.messages += [Message(role="user", text="..."), Message(role="assistant", text=last_question)]
    engine.store.save(state)
    return state.conversation_id


async def turn_and_extract(engine: ConversationEngine, cid: str, message: str):
    """Un turno y su extraccion: el estado como queda para el turno siguiente."""
    _, turn = await engine.process_turn(cid, message)
    await engine.wait_extraction(cid)
    return engine.store.get(cid), turn
