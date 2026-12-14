"""Derivacion a personas del cliente (docs/features/EQUIPO_TELEFONIA.md) y registro de eventos.

- team_members: el equipo del cliente (telefono para transferir llamadas y, con whatsapp_notify, para avisarle
  por WhatsApp; usuario para el softphone web; telefono IP registrado en nuestro Asterisk). Las mismas personas
  sirven para llamadas y WhatsApp.
- handoff_areas: un area ("Ventas", "Posventa") con sus miembros en orden, horario, timbre, codigo de
  vuelta a la IA, que hacer si la persona corta, los mensajes (services/handoff.py tiene los defaults), a que
  area pasa fuera de horario o si nadie acepta, y si avisa por WhatsApp.
- handoff_legs: cada llamada a una persona en una derivacion (fase 2): resultado, tiempos y segundos que se
  descuentan como salientes; tambien cuenta para el tope de canales de Anura.
- events: la linea de tiempo de una llamada o un hilo (timbre, espera, cada intento de derivacion, quien
  atendio); la leen el panel del cliente y el webhook.
"""
import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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


class TeamMember(IdMixin, TimestampMixin, Base):
    __tablename__ = "team_members"
    # Un usuario de cliente tiene exactamente una persona (docs/features/EQUIPO_TELEFONIA.md); el usuario SIP del
    # telefono IP tambien es unico (services/ip_phones.py).
    __table_args__ = (Index("uq_team_members_user_id", "user_id", unique=True,
                            sqlite_where=text("user_id IS NOT NULL"),
                            postgresql_where=text("user_id IS NOT NULL")),
                      Index("uq_team_members_ip_phone_user", "ip_phone_user", unique=True,
                            sqlite_where=text("ip_phone_user IS NOT NULL"),
                            postgresql_where=text("ip_phone_user IS NOT NULL")),)
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)      # E.164 argentino (services/phones.py)
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)   # softphone web (fase 6)
    # Telefono IP registrado en nuestro Asterisk (docs/features/TELEFONOS_IP.md): usuario SIP (`tel` + 12 hex) y
    # md5_cred de PJSIP. La clave no se guarda: se muestra una vez al crearla o regenerarla.
    ip_phone_user: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ip_phone_md5: Mapped[str | None] = mapped_column(String(32), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Le llegan por WhatsApp, al mismo phone, los avisos y la rotacion de sus areas.
    whatsapp_notify: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class HandoffArea(IdMixin, TimestampMixin, Base):
    __tablename__ = "handoff_areas"
    __table_args__ = (UniqueConstraint("client_id", "name", name="uq_handoff_areas_client_name"),)
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    # Que atiende, en lenguaje natural: lo lee el LLM para elegir el area.
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    strategy: Mapped[str] = mapped_column(String(16), default="sequential", server_default="sequential")
    # Timbre por miembro: el buzon de Claro atiende a los ~33 s (spike, plan 11.1); con 20 se corta antes.
    ring_seconds: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    # Horario: {"tz": ..., "week": {"mon": [["09:00", "18:00"]], ...}, "closed": ["2026-12-25"]}; NULL = siempre.
    schedule: Mapped[dict | None] = mapped_column(JSONDoc, nullable=True)
    # Fuera de horario o si nadie atiende: take_message (el agente toma el mensaje y deja la ficha).
    fallback: Mapped[str] = mapped_column(String(16), default="take_message", server_default="take_message")
    # La persona corta estando conectada: resume (el agente vuelve) o end (se despide y corta).
    on_person_hangup: Mapped[str] = mapped_column(String(8), default="resume", server_default="resume")
    # Tecla de la persona para devolverle la llamada a la IA. Nunca con *: Anura toma * + digito (plan 11.2).
    return_digits: Mapped[str] = mapped_column(String(4), default="2", server_default="2")
    # Textos que cambian los defaults (services/handoff.DEFAULT_MESSAGES), por clave.
    messages: Mapped[dict] = mapped_column(JSONDoc, default=dict, server_default="{}")
    # Round robin: el ultimo miembro al que se le paso (se rota a partir del siguiente).
    last_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("team_members.id", ondelete="SET NULL"), nullable=True)
    # A que area pasa fuera de horario, y si nadie acepta o no se puede llamar. Del mismo cliente; no a si misma.
    after_hours_area_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("handoff_areas.id", ondelete="SET NULL"), nullable=True)
    no_answer_area_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("handoff_areas.id", ondelete="SET NULL"), nullable=True)
    # Persona a la que se llama si nadie del area acepta (no entra en la rotacion). Excluyente con no_answer_area_id.
    no_answer_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("team_members.id", ondelete="SET NULL"), nullable=True)
    # call: se llama a la persona. whatsapp: solo aviso por plantilla, a una persona, sin aceptacion.
    delivery: Mapped[str] = mapped_column(String(16), default="call", server_default="call")
    # Conectar al atender, para una centralita o IVR: los miembros del area se conectan apenas atienden, sin
    # whisper, deteccion de contestador ni tecla 1; el pasajero escucha el mensaje de la central y marca el interno.
    # La persona de «Si nadie atiende» mantiene el whisper y el 1 (es una persona, no la central).
    connect_on_answer: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # {"account_id", "template": {"name", "language", "params"}, "call_template": {...}, "accept_template": {...}
    # (a la persona que acepta la derivacion), "wait_seconds"}
    whatsapp: Mapped[dict | None] = mapped_column(JSONDoc, nullable=True)


class HandoffAreaMember(Base):
    __tablename__ = "handoff_area_members"
    area_id: Mapped[str] = mapped_column(String(36), ForeignKey("handoff_areas.id", ondelete="CASCADE"),
                                         primary_key=True)
    member_id: Mapped[str] = mapped_column(String(36), ForeignKey("team_members.id", ondelete="CASCADE"),
                                           primary_key=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class PhoneNumberMember(Base):
    """Las personas que atienden un numero con answer_mode=team, en orden (docs/features/EQUIPO_TELEFONIA.md)."""
    __tablename__ = "phone_number_members"
    phone_number_id: Mapped[str] = mapped_column(String(36), ForeignKey("phone_numbers.id", ondelete="CASCADE"),
                                                 primary_key=True)
    member_id: Mapped[str] = mapped_column(String(36), ForeignKey("team_members.id", ondelete="CASCADE"),
                                           primary_key=True, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class HandoffLeg(IdMixin, Base):
    """Un intento de derivacion: la llamada a una persona del area desde una llamada en curso."""
    __tablename__ = "handoff_legs"
    __table_args__ = (Index("ix_handoff_legs_client_created", "client_id", "created_at"),)
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    area_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("handoff_areas.id", ondelete="SET NULL"), nullable=True)
    team_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("team_members.id", ondelete="SET NULL"), nullable=True)
    phone: Mapped[str] = mapped_column(String(20))
    # dialing, connected, no_answer, busy, machine, not_confirmed, failed (voice/handoff.py), whatsapp_sent,
    # interrupted (el envio de la plantilla se corto sin saber si llego a Meta: esa persona se vuelve a intentar)
    result: Mapped[str] = mapped_column(String(16), default="dialing", server_default="dialing")
    sip_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)   # empieza a sonar
    answered_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    connected_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # El tramo de la rotacion por WhatsApp: la plantilla enviada a la persona.
    wamid: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    # Salientes que se descuentan: segundos desde que atiende hasta el cierre, redondeados hacia arriba, acepte o
    # no (sin confirmar, contestador detectado), como los cobra Anura. Sin atender, 0.
    billed_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # El tramo fue a un telefono IP del equipo (no ocupa canal de Anura).
    ip_phone: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_client_at", "client_id", "at"),
        Index("ix_events_conversation_at", "conversation_id", "at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"))
    at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    type: Mapped[str] = mapped_column(String(48))            # services/events.TYPES
    actor: Mapped[str] = mapped_column(String(16), default="system", server_default="system")
    # La llamada (call_logs) o el hilo de WhatsApp (wa_threads) tienen de clave la conversacion.
    conversation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True)
    area_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("handoff_areas.id", ondelete="SET NULL"), nullable=True)
    team_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("team_members.id", ondelete="SET NULL"), nullable=True)
    data: Mapped[dict] = mapped_column(JSONDoc, default=dict, server_default="{}")
