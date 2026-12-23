"""Huecos de conocimiento: agrupación de las preguntas sin respuesta que devuelve el análisis
(docs/features/CONOCIMIENTO.md, Huecos).

- `record` corre después de guardar el análisis. Saca los vínculos de esta conversación de los huecos
  `pending` (y borra los que quedan en 0), así re-analizar reemplaza y no duplica.
- Agrupa por embedding (coseno >= KNOWLEDGE_GAP_SIMILARITY) o, sin embedding, por `question_norm`
  (minúsculas, sin tildes ni espacios de más). Una pregunta parecida a un `pending` suma vínculo y
  ocurrencia; a un `answered` suma el vínculo y la ocurrencia sin reabrirlo, salvo que la conversación
  haya empezado después de `answered_at`: ahí vuelve a `pending` conservando `entry_id` y `answered_at`;
  a un `dismissed` suma el vínculo sin reabrir; si no crea un `pending` con `similar_entry_id` (entrada
  de las bases del agente con coseno >= KNOWLEDGE_ENTRY_SIMILARITY).
- Los embeddings se calculan fuera de la transacción; dentro, en PostgreSQL se toma un advisory lock por
  cliente. Hasta 500 `pending` por cliente (reabrir no crea filas y no lo frena el tope).
"""
import logging
import unicodedata
from collections.abc import Sequence

import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..conversation.models import ConversationState, KnowledgeGapMention, Workflow
from ..db import utcnow
from ..llm import embeddings
from ..models import (
    ConversationRow,
    KnowledgeBase,
    KnowledgeEntry,
    KnowledgeGap,
    KnowledgeGapConversation,
)
from . import knowledge as knowledge_service
from .errors import Conflict, NotFound

logger = logging.getLogger(__name__)

MAX_PENDING_GAPS = 500
EMBED_TIMEOUT = 10.0


def norm_question(question: str) -> str:
    """Minúsculas, sin tildes ni espacios de más (para agrupar sin embedding)."""
    text = unicodedata.normalize("NFKD", question or "").encode("ascii", "ignore").decode().lower()
    return " ".join(text.split())[:300]


def _vector(raw: bytes | None) -> np.ndarray | None:
    if raw is None:
        return None
    try:
        return np.frombuffer(raw, dtype=np.float32)
    except Exception:
        return None


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return -1.0
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if not na or not nb:
        return -1.0
    return float(np.dot(a, b) / (na * nb))


async def _embed_questions(client_id: str, questions: list[str]) -> tuple[list[np.ndarray | None], str | None]:
    """Embeddings de las preguntas (`query=True`: con el prefijo del catálogo), fuera de la transacción; una
    falla o sin embedder deja None (se agrupa por texto). Devuelve también la huella del embedder usado."""
    if not questions:
        return [], None
    emb = embeddings.resolve(client_id, query=True)
    if isinstance(emb, embeddings.Unavailable):
        return [None] * len(questions), None
    try:
        vecs = await embeddings.embed(emb, questions, timeout=EMBED_TIMEOUT, query=True)
    except Exception:
        logger.warning("knowledge_gaps: no se pudieron embeber las preguntas")
        return [None] * len(questions), None
    if len(vecs) != len(questions):
        return [None] * len(questions), None
    return list(vecs), emb.fingerprint


def _similar_entry(s: Session, client_id: str, base_slugs: Sequence[str],
                   vec: np.ndarray | None, fingerprint: str | None) -> str | None:
    """La entrada enabled de las bases del agente más parecida (>= KNOWLEDGE_ENTRY_SIMILARITY) de la huella
    actual, o None."""
    if vec is None or fingerprint is None or not base_slugs:
        return None
    base_ids = list(s.scalars(select(KnowledgeBase.id).where(
        KnowledgeBase.client_id == client_id, KnowledgeBase.slug.in_(list(base_slugs)))))
    if not base_ids:
        return None
    rows = s.scalars(select(KnowledgeEntry).where(
        KnowledgeEntry.client_id == client_id, KnowledgeEntry.base_id.in_(base_ids),
        KnowledgeEntry.enabled.is_(True), KnowledgeEntry.embedding.isnot(None),
        KnowledgeEntry.embedding_model == fingerprint))
    best: tuple[float, str] | None = None
    for row in rows:
        other = _vector(row.embedding)
        if other is None:
            continue
        score = _cosine(vec, other)
        if score >= settings.knowledge_entry_similarity and (best is None or score > best[0]):
            best = (score, row.id)
    return best[1] if best else None


def _suggested_base_id(s: Session, client_id: str, workflow: Workflow | None) -> str | None:
    knowledge = workflow.knowledge if workflow is not None else None
    if knowledge is None:
        return None
    slug = (knowledge.gaps.base or (knowledge.bases[0] if knowledge.bases else None))
    if not slug:
        return None
    return s.scalar(select(KnowledgeBase.id).where(
        KnowledgeBase.client_id == client_id, KnowledgeBase.slug == slug))


def _base_slugs(workflow: Workflow | None) -> list[str]:
    knowledge = workflow.knowledge if workflow is not None else None
    return list(knowledge.bases) if knowledge is not None else []


def _match(candidates: list[KnowledgeGap], norm: str, vec: np.ndarray | None,
           fingerprint: str | None) -> KnowledgeGap | None:
    best: KnowledgeGap | None = None
    best_key: tuple[float, int] | None = None
    threshold = settings.knowledge_gap_similarity
    for gap in candidates:
        score: float | None = None
        if gap.question_norm == norm:
            score = 1.0
        if vec is not None and fingerprint is not None and gap.embedding is not None \
                and gap.embedding_model == fingerprint:
            other = _vector(gap.embedding)
            if other is not None:
                cos = _cosine(vec, other)
                if cos >= threshold and (score is None or cos > score):
                    score = cos
        if score is None:
            continue
        key = (score, 1 if gap.status == "pending" else 0)
        if best_key is None or key > best_key:
            best, best_key = gap, key
    return best


async def record(sessions: sessionmaker[Session], state: ConversationState, workflow: Workflow | None,
                 gaps: Sequence[KnowledgeGapMention]) -> int:
    """Registra (o reemplaza) los huecos de esta conversación. No lanza hacia afuera cuando lo llama el
    análisis: el motor lo envuelve en try/except. Devuelve cuántas menciones válidas procesó."""
    client_id = state.client_id
    if not client_id:
        return 0
    # Dedupe dentro de la misma extracción y validación de texto.
    seen_norms: set[str] = set()
    mentions: list[KnowledgeGapMention] = []
    for item in gaps:
        question = (item.question or "").strip()[:300]
        norm = norm_question(question)
        if not norm or norm in seen_norms:
            continue
        seen_norms.add(norm)
        team = (item.team_answer or "").strip()[:2000] or None
        mentions.append(KnowledgeGapMention(question=question, kind=item.kind, team_answer=team))

    vecs, fingerprint = await _embed_questions(client_id, [m.question for m in mentions])
    base_slugs = _base_slugs(workflow)
    now = utcnow()

    with sessions() as s:
        if s.get_bind().dialect.name == "postgresql":
            s.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"knowledge_gaps:{client_id}"))))
        conversation = s.get(ConversationRow, state.conversation_id)
        conversation_started = conversation.created_at if conversation is not None else None

        # Reemplazo: los vínculos de esta conversación con huecos pending salen (y el hueco si queda en 0).
        links = list(s.scalars(select(KnowledgeGapConversation).join(
            KnowledgeGap, KnowledgeGap.id == KnowledgeGapConversation.gap_id).where(
            KnowledgeGapConversation.conversation_id == state.conversation_id,
            KnowledgeGap.client_id == client_id, KnowledgeGap.status == "pending")))
        decrements: dict[str, int] = {}
        for link in links:
            s.delete(link)
            decrements[link.gap_id] = decrements.get(link.gap_id, 0) + 1
        s.flush()
        for gap_id, n in decrements.items():
            gap = s.get(KnowledgeGap, gap_id)
            if gap is None:
                continue
            gap.occurrences = max(0, gap.occurrences - n)
            if gap.occurrences == 0:
                s.execute(delete(KnowledgeGapConversation).where(
                    KnowledgeGapConversation.gap_id == gap.id))
                s.delete(gap)
        s.flush()

        linked = {link.gap_id for link in s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.conversation_id == state.conversation_id))}
        candidates = list(s.scalars(select(KnowledgeGap).where(
            KnowledgeGap.client_id == client_id,
            KnowledgeGap.status.in_(("pending", "answered", "dismissed")))))
        pending_count = s.scalar(select(func.count()).select_from(KnowledgeGap).where(
            KnowledgeGap.client_id == client_id, KnowledgeGap.status == "pending")) or 0
        suggested_base_id = _suggested_base_id(s, client_id, workflow)

        for mention, vec in zip(mentions, vecs):
            norm = norm_question(mention.question)
            match = _match(candidates, norm, vec, fingerprint)
            if match is not None:
                if match.id not in linked:
                    s.add(KnowledgeGapConversation(gap_id=match.id, conversation_id=state.conversation_id,
                                                   excerpt=mention.question))
                    linked.add(match.id)
                    # Un answered vuelve a pending si esta conversacion empezo despues de la respuesta;
                    # re-analizar una conversacion anterior no lo reabre (C3). Conserva entry_id y answered_at.
                    if (match.status == "answered" and match.answered_at is not None
                            and conversation_started is not None
                            and conversation_started > match.answered_at):
                        match.status = "pending"
                        pending_count += 1
                    # Un respondido suma la ocurrencia sin reabrirse, igual que un pending; un descartado no.
                    if match.status in ("pending", "answered"):
                        match.occurrences += 1
                        match.last_seen_at = now
                if match.status == "pending":
                    if mention.team_answer:
                        match.team_answer = mention.team_answer
                    if match.similar_entry_id is None and vec is not None:
                        match.similar_entry_id = _similar_entry(s, client_id, base_slugs, vec, fingerprint)
                continue
            if pending_count >= MAX_PENDING_GAPS:
                logger.warning("knowledge_gaps: %s ya tiene %d huecos pendientes", client_id, pending_count)
                continue
            gap = KnowledgeGap(
                client_id=client_id, agent_id=state.agent_id or None, base_id=suggested_base_id,
                question=mention.question, question_norm=norm, team_answer=mention.team_answer,
                occurrences=1, last_seen_at=now, status="pending",
                embedding=vec.astype(np.float32).tobytes() if vec is not None else None,
                embedding_model=fingerprint if vec is not None else None,
                similar_entry_id=_similar_entry(s, client_id, base_slugs, vec, fingerprint))
            s.add(gap)
            s.flush()
            s.add(KnowledgeGapConversation(gap_id=gap.id, conversation_id=state.conversation_id,
                                           excerpt=mention.question))
            linked.add(gap.id)
            candidates.append(gap)
            pending_count += 1
        s.commit()
    return len(mentions)


# ---------- revisión del equipo (API y MCP) ----------

def get_gap(s: Session, client_id: str, gap_id: str) -> KnowledgeGap:
    row = s.scalar(select(KnowledgeGap).where(KnowledgeGap.id == gap_id,
                                              KnowledgeGap.client_id == client_id))
    if row is None:
        raise NotFound(f"Hueco inexistente: {gap_id}")
    return row


def get_entry(s: Session, client_id: str, entry_id: str) -> KnowledgeEntry:
    row = s.scalar(select(KnowledgeEntry).where(KnowledgeEntry.id == entry_id,
                                                KnowledgeEntry.client_id == client_id))
    if row is None:
        raise NotFound(f"Entrada inexistente: {entry_id}")
    return row


def list_gaps(s: Session, client_id: str, status: str = "pending") -> list[KnowledgeGap]:
    """Huecos del cliente, primero los de más ocurrencias y después los vistos más recientemente.
    status='all' devuelve todos."""
    q = select(KnowledgeGap).where(KnowledgeGap.client_id == client_id)
    if status != "all":
        q = q.where(KnowledgeGap.status == status)
    return list(s.scalars(q.order_by(KnowledgeGap.occurrences.desc(),
                                     KnowledgeGap.last_seen_at.desc(),
                                     KnowledgeGap.id)))


def pending_count(s: Session, client_id: str) -> int:
    return s.scalar(select(func.count()).select_from(KnowledgeGap).where(
        KnowledgeGap.client_id == client_id, KnowledgeGap.status == "pending")) or 0


def _check_pending(gap: KnowledgeGap) -> None:
    if gap.status != "pending":
        raise Conflict("El hueco ya fue respondido o descartado", "knowledge_gap_not_pending")


def answer_gap(s: Session, gap: KnowledgeGap, base: KnowledgeBase, *, title: str, content: str,
               user_id: str | None = None) -> KnowledgeEntry:
    """Crea la entrada (source=gap) en la base con las reglas de knowledge.create_entry y marca el hueco
    responded. No commitea: lo hace la ruta."""
    _check_pending(gap)
    entry = knowledge_service.create_entry(s, base, title=title, content=content, source="gap",
                                           user_id=user_id)
    gap.status = "answered"
    gap.entry_id = entry.id
    gap.answered_at = utcnow()
    s.flush()
    return entry


def merge_gap(s: Session, gap: KnowledgeGap, entry: KnowledgeEntry, *, content: str | None = None,
              user_id: str | None = None) -> KnowledgeEntry:
    """Fusiona el hueco con una entrada existente; si viene `content`, actualiza el contenido de la entrada."""
    _check_pending(gap)
    if content is not None:
        entry = knowledge_service.update_entry(s, entry, title=entry.title, content=content, user_id=user_id)
    gap.status = "answered"
    gap.entry_id = entry.id
    gap.answered_at = utcnow()
    s.flush()
    return entry


def dismiss_gap(s: Session, gap: KnowledgeGap) -> KnowledgeGap:
    """Marca el hueco descartado. Los vínculos quedan: una pregunta parecida no lo reabre."""
    _check_pending(gap)
    gap.status = "dismissed"
    s.flush()
    return gap
