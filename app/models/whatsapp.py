"""WhatsApp (Cloud API de Meta, docs/features/WHATSAPP.md): numeros conectados, el hilo
de cada conversacion (lo que call_logs es a la telefonia) y los mensajes por wamid
(dedupe y estados de entrega). El texto no se guarda aca: esta en conversations.messages.
"""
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
    false,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, JSONDoc, utcnow
from ._common import IdMixin, TimestampMixin


class WaAccount(IdMixin, TimestampMixin, Base):
    """Un numero de WhatsApp conectado: lo atiende `agent`, un agente del cliente.

    Alta manual (admin, numeros de nuestro portafolio) o por Embedded Signup (el cliente
    conecta el suyo, app/whatsapp/signup.py). Secretos cifrados (app/whatsapp/crypto.py)."""
    __tablename__ = "wa_accounts"
    __table_args__ = (
        CheckConstraint("status IN ('connected', 'pending', 'disconnected')", name="ck_wa_accounts_status"),
        CheckConstraint("attendance IN ('agent', 'owner')", name="ck_wa_accounts_attendance"),
        Index("ix_wa_accounts_waba_id", "waba_id"),
        # El numero es unico entre las no archivadas: uno archivado se vuelve a conectar en una fila nueva.
        Index("uq_wa_accounts_phone_number_id_live", "phone_number_id", unique=True,
              postgresql_where=text("archived_at IS NULL"), sqlite_where=text("archived_at IS NULL")),
    )
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="RESTRICT"), index=True)
    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="RESTRICT"), index=True)
    phone_number_id: Mapped[str] = mapped_column(String(32))   # ID de Meta (sesion qr+30 hex en QR)
    waba_id: Mapped[str] = mapped_column(String(32))
    display_phone_number: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(128), default="", server_default="")
    # NULL: se usa settings.wa_access_token (system user de nuestro portafolio).
    # Si no, "fernet:<token>" (business token del cliente); sin prefijo, legado en claro.
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Quien atiende el numero (independiente de como se conecto): agent = el agente responde; owner = lo atiende
    # el dueno desde su app o su telefono y la IA no contesta (coexistencia, docs/features/WHATSAPP.md).
    attendance: Mapped[str] = mapped_column(String(8), default="agent", server_default="agent")
    # Coexistencia: el numero sigue en la app de WhatsApp Business del dueno (is_on_biz_app de Meta). NULL: no se leyo.
    on_biz_app: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Ecos del dueño (coexistencia) visibles en Mensajes.
    show_owner_messages: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # connected: atiende. pending: falta suscribir o registrar (reintento desde la UI).
    # disconnected: Meta rechazo el token (190) o el cliente nos quito el acceso; no se usa mas.
    status: Mapped[str] = mapped_column(String(16), default="connected", server_default="connected")
    status_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status_changed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    quality_rating: Mapped[str | None] = mapped_column(String(16), nullable=True)   # GREEN, YELLOW, RED...
    messaging_limit: Mapped[str | None] = mapped_column(String(32), nullable=True)  # current_limit de Meta
    business_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")  # manual, embedded_signup, coexistence, own_app
    # own_app (la app de Meta del cliente): firma de sus webhooks y challenge, cifrados, y la clave de su URL
    # de webhook (/wa/webhook/<clave>). NULL en las demas: usan WA_APP_SECRET y WA_VERIFY_TOKEN.
    app_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    verify_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_key: Mapped[str | None] = mapped_column(String(48), unique=True, index=True, nullable=True)
    pin_enc: Mapped[str | None] = mapped_column(Text, nullable=True)   # PIN de dos pasos, cifrado
    connected_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL", name="fk_wa_accounts_connected_by_users"),
        nullable=True)
    # Cuenta QR: el agente atiende las llamadas de voz de WhatsApp (docs/features/WHATSAPP_QR.md, "Llamadas").
    answer_calls: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Archivada (POST /archive): no atiende, no se lista ni se edita (store la ignora) y conserva el historial.
    archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class WaQrAuth(Base):
    """Store cifrado del sidecar de WhatsApp por QR (docs/features/WHATSAPP_QR.md): credenciales de Baileys y mapa
    de contactos (`kind=contact`) por sesion (`session_id` = phone_number_id), cifrados con AES-256-GCM en el
    sidecar con `WA_QR_STORE_KEY`. `key_id` identifica la clave usada y permite rotarla."""
    __tablename__ = "wa_qr_auth"
    session_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    key_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    value: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class WaRoute(IdMixin, TimestampMixin, Base):
    """Ruteo por contacto de un numero de WhatsApp: los contactos de `contacts` (como los
    manda Meta, 549351...) los atiende `agent` en vez del agente por defecto de la cuenta,
    en los mensajes y las llamadas de WhatsApp (docs/features/WHATSAPP.md)."""
    __tablename__ = "wa_routes"
    __table_args__ = (UniqueConstraint("account_id", "agent_id", name="uq_wa_routes_account_agent"),)
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wa_accounts.id", ondelete="CASCADE"), index=True)
    # RESTRICT como wa_accounts.agent_id: un agente en uso no se borra (services/agents.py).
    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="RESTRICT"))
    contacts: Mapped[list] = mapped_column(JSONDoc)     # wa_id, como los manda Meta


class WaThread(Base):
    """Una fila por conversacion de WhatsApp: con quien y por que numero."""
    __tablename__ = "wa_threads"
    __table_args__ = (
        Index("ix_wa_threads_account_waid_created", "account_id", "wa_id", "created_at"),
        Index("ix_wa_threads_handoff", "handoff_status", "handoff_deadline"),
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("wa_accounts.id", ondelete="RESTRICT"))
    client_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("clients.id", ondelete="RESTRICT"), nullable=True)
    wa_id: Mapped[str] = mapped_column(String(32))          # tal cual llega (549351...)
    contact_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_user_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    # Cerrada desde el dashboard: el proximo mensaje del contacto empieza otra conversacion.
    closed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    # Derivacion por WhatsApp de texto: la rotacion y, con el operador que la tomo, el reenvio.
    handoff_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    handoff_area_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("handoff_areas.id", ondelete="SET NULL"), nullable=True)
    handoff_leg_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("handoff_legs.id", ondelete="SET NULL"), nullable=True)
    handoff_started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    handoff_closed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    handoff_deadline: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    handoff_voice_note: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    handoff_delivery_tries: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Retomas seguidas de un paso abandonado (sending o delivering): el tope cierra la rotacion y libera al contacto.
    handoff_retakes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class WaMessage(IdMixin, Base):
    __tablename__ = "wa_messages"
    __table_args__ = (
        Index("ix_wa_messages_account_created", "account_id", "created_at"),
        Index("ix_wa_messages_client_created", "client_id", "created_at"),
    )
    # NULL: un envio que fallo antes de que Meta le diera un wamid.
    wamid: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    account_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("wa_accounts.id", ondelete="RESTRICT"), nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True)
    # Cliente del mensaje (lectura: coalesce con la cuenta). NULL en filas viejas o escritas por un worker sin recrear.
    client_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("clients.id", ondelete="RESTRICT"), nullable=True)
    direction: Mapped[str] = mapped_column(String(3))        # in | out
    wa_id: Mapped[str] = mapped_column(String(32))
    # text, audio, image, document, sticker, video, location, template, other, team_notice, team_relay
    type: Mapped[str] = mapped_column(String(16))
    # 'app': el eco de un mensaje que el dueno mando desde la app de WhatsApp Business (coexistencia). NULL: resto.
    origin: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # in: received, answered, ignored, error. out: sent, delivered, read, failed (lo rechazo Meta) o
    # not_sent (fallo antes de llegar a Meta: sin wamid, error {reason}).
    status: Mapped[str] = mapped_column(String(16))
    # Que se mando y por que (purpose, area, persona, plantilla con valores, body, campana); ver app/whatsapp/store.clip_detail.
    detail: Mapped[dict | None] = mapped_column(JSONDoc, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSONDoc, nullable=True)   # {code, subcode, message}
    meta_ts: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class WaAccountStatusLog(IdMixin, Base):
    """Historial del estado, la calidad y el limite de mensajeria de una cuenta (lo que llega de Meta o del
    chequeo), para los reportes (docs/features/REPORTES.md). Una fila por cambio, no por chequeo."""
    __tablename__ = "wa_account_status_log"

    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("wa_accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quality_rating: Mapped[str | None] = mapped_column(String(16), nullable=True)
    messaging_limit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
