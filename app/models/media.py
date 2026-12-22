"""Imagenes y videos que devuelven las herramientas (docs/features/HERRAMIENTAS.md)."""
import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, utcnow
from ._common import IdMixin


class ConversationMedia(IdMixin, Base):
    """Un medio de un turno (rechazados incluidos, sin archivo). El archivo y el barrido los maneja
    app/services/media_store.py."""
    __tablename__ = "conversation_media"
    __table_args__ = (
        Index("ix_conversation_media_client_sha256", "client_id", "sha256"),
        Index("ix_conversation_media_expires_at", "expires_at"),
        Index("ix_conversation_media_conversation_id", "conversation_id"),
    )
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"))
    turn: Mapped[int] = mapped_column(Integer)
    tool_slug: Mapped[str] = mapped_column(String(64))
    tool_revision: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mime: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    caption: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # ok (guardado), rechazado (sin archivo), enviado, fallido.
    status: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_host: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime)


class WaMediaUpload(Base):
    """Cache del media_id que devuelve Meta al subir un medio de WhatsApp Cloud: una fila por cuenta y
    sha256. Dura 25 dias; la vencida se renueva subiendo el medio de nuevo."""
    __tablename__ = "wa_media_uploads"
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wa_accounts.id", ondelete="RESTRICT"), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    media_id: Mapped[str] = mapped_column(String(128))
    uploaded_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
