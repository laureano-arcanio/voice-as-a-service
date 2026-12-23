"""Base de conocimiento de los agentes (docs/features/CONOCIMIENTO.md): bases, entradas, medios y huecos.

Las bases son del cliente y los agentes las referencian por slug; una entrada es titulo + contenido (o vacia si
tiene medios) con su embedding float32 normalizado en `embedding` (bytea). `tsv` (Postgres, generada) no se declara
aqui: los tests corren en SQLite (migracion 0079)."""
import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, utcnow
from ._common import IdMixin, TimestampMixin


class KnowledgeBase(IdMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_bases"
    __table_args__ = (UniqueConstraint("client_id", "slug", name="uq_knowledge_bases_client_slug"),)

    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(100))
    # La lee el modelo para elegir la base.
    description: Mapped[str] = mapped_column(String(500), default="")
    # Sube con cualquier cambio de entradas; invalida el cache de matrices (app/services/knowledge.py).
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class KnowledgeEntry(IdMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_entries"
    __table_args__ = (
        CheckConstraint("source IN ('manual', 'gap', 'import')", name="ck_knowledge_entries_source"),
    )

    base_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    # Vacio si la entrada tiene medios (su texto sale de media_text).
    content: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    source: Mapped[str] = mapped_column(String(8), default="manual")
    # Texto de las descripciones de los medios, para la busqueda y el embedding.
    media_text: Mapped[str] = mapped_column(Text, default="")
    # float32 normalizado en little-endian (np.frombuffer); NULL = pendiente de embedding.
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # La huella del modelo que genero el vector (atentina:<slug>:<model>), hasta 255 (0080).
    embedding_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class KnowledgeMedia(IdMixin, TimestampMixin, Base):
    """Foto o video de una entrada (hasta 5). El archivo va en RECORDINGS_DIR/knowledge/<client_id>/<sha256>.<ext>."""
    __tablename__ = "knowledge_media"
    __table_args__ = (
        Index("ix_knowledge_media_client_sha256", "client_id", "sha256"),
    )

    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    entry_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_entries.id", ondelete="CASCADE"), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    mime: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(Integer)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class KnowledgeGap(IdMixin, TimestampMixin, Base):
    """Pregunta que el agente no supo responder o derivo (docs/features/CONOCIMIENTO.md, Huecos)."""
    __tablename__ = "knowledge_gaps"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'answered', 'dismissed')", name="ck_knowledge_gaps_status"),
        Index("ix_knowledge_gaps_client_question_norm", "client_id", "question_norm"),
    )

    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True)
    base_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("knowledge_bases.id", ondelete="SET NULL"), nullable=True)
    question: Mapped[str] = mapped_column(String(300))
    # Minusculas, sin tildes ni espacios de mas: para agrupar sin embedding.
    question_norm: Mapped[str] = mapped_column(String(300))
    # Lo que contesto una persona del equipo (respondida_por_equipo), como borrador para el revisor.
    team_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurrences: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")
    # Cuando se respondio o fusiono (0080): E6 compara el inicio de la conversacion con esta hora.
    answered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # La entrada creada al responder o con la que se fusiono.
    entry_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("knowledge_entries.id", ondelete="SET NULL"), nullable=True)
    similar_entry_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("knowledge_entries.id", ondelete="SET NULL"), nullable=True)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(255), nullable=True)


class KnowledgeGapConversation(IdMixin, Base):
    """De que conversaciones vino un hueco, con el extracto (la pregunta) de cada una."""
    __tablename__ = "knowledge_gap_conversations"

    gap_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_gaps.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    excerpt: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)


class KnowledgeSearchMinute(Base):
    """Búsquedas de conocimiento por minuto y origen (`atentina` o `cliente`), para la métrica de la alerta
    (E2/E4): el único proceso que Prometheus lee es la app y la voz busca en el worker. PK (minute, source)."""
    __tablename__ = "knowledge_search_minutes"
    __table_args__ = (
        CheckConstraint("source IN ('atentina', 'cliente')", name="ck_knowledge_search_minutes_source"),
    )

    minute: Mapped[datetime.datetime] = mapped_column(DateTime, primary_key=True)
    source: Mapped[str] = mapped_column(String(9), primary_key=True)
    ok: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
