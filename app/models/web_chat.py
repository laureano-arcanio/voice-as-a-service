"""Chat web embebible (docs/features/CHAT_WEB.md): un widget por agente que el cliente pega en su
sitio con una burbuja, y una fila por cada conversacion que abre un visitante. No se guarda la IP
del visitante."""
import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, JSONDoc, utcnow
from ._common import IdMixin, TimestampMixin


class WebWidget(IdMixin, TimestampMixin, Base):
    """El chat de un agente en el sitio del cliente. Lo que va en la URL es `token`; regenerar es
    revocar el actual y crear otro."""
    __tablename__ = "web_widgets"
    __table_args__ = (
        # Un widget activo por agente (revocado = 404 para siempre).
        Index("uq_web_widgets_agent_active", "agent_id", unique=True,
              postgresql_where=text("revoked_at IS NULL"), sqlite_where=text("revoked_at IS NULL")),
        CheckConstraint("position IN ('right', 'left')", name="ck_web_widgets_position"),
    )
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(32), unique=True)
    # Dominios donde se puede mostrar (frame-ancestors): los normaliza el servicio de widgets.
    allowed_origins: Mapped[list] = mapped_column(JSONDoc, default=list, server_default=text("'[]'"))
    # Apariencia. Vacio: el nombre del agente y los colores del panel.
    title: Mapped[str] = mapped_column(String(64), default="", server_default="")
    subtitle: Mapped[str] = mapped_column(String(120), default="", server_default="")
    # Imagen redonda del encabezado: archivo en CALL_LINK_IMAGES_DIR con prefijo w-.
    image: Mapped[str | None] = mapped_column(String(64), nullable=True)
    color: Mapped[str] = mapped_column(String(7), default="", server_default="")
    position: Mapped[str] = mapped_column(String(8), default="right", server_default="right")
    welcome_text: Mapped[str] = mapped_column(String(500), default="", server_default="")
    privacy_url: Mapped[str] = mapped_column(String(500), default="", server_default="")
    hide_branding: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Pausado: la burbuja no aparece y los chats en curso se cierran; el widget se conserva.
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Revocado: 404 para siempre.
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Ultimo sitio donde se mostro (para saber si el snippet esta bien pegado).
    last_seen_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_seen_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class WebChat(Base):
    """Una fila por conversacion del chat web (lo que `wa_threads` a WhatsApp). El texto esta en
    `conversations.messages`; aca va lo que cuentan los limites y el cierre."""
    __tablename__ = "web_chats"
    __table_args__ = (
        Index("ix_web_chats_client_created", "client_id", "created_at"),
        # Chats a la vez: abiertos con un mensaje del visitante en la ventana de 5 min.
        Index("ix_web_chats_active", "closed_at", "last_user_at"),
        CheckConstraint("close_reason IS NULL OR close_reason IN ('idle', 'limit', 'widget_off')",
                        name="ck_web_chats_close_reason"),
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True)
    widget_id: Mapped[str] = mapped_column(String(36), ForeignKey("web_widgets.id", ondelete="RESTRICT"))
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="RESTRICT"))
    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="RESTRICT"))
    site_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    page_url: Mapped[str] = mapped_column(String(500), default="", server_default="")
    # Turnos completados (los fallidos no se cuentan). Suma los turnos del mes.
    turns: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_user_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    closed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # idle (30 min sin mensajes), limit (turnos o conversaciones del mes) o widget_off (pausado, regenerado o borrado).
    close_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
