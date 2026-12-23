"""Clientes (tenants), sus tiers, numeros, usuarios y API keys."""
import datetime
import enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    false,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base, JSONDoc, utcnow
from ._common import IdMixin, TimestampMixin


class Tier(IdMixin, TimestampMixin, Base):
    """Plan con limites mensuales. Un limite en NULL es ilimitado."""
    __tablename__ = "tiers"
    __table_args__ = (
        CheckConstraint("max_concurrent_calls IS NULL OR max_concurrent_calls >= 0", name="ck_tiers_concurrency"),
        CheckConstraint("inbound_minutes IS NULL OR inbound_minutes >= 0", name="ck_tiers_inbound"),
        CheckConstraint("outbound_minutes IS NULL OR outbound_minutes >= 0", name="ck_tiers_outbound"),
        CheckConstraint("call_minutes IS NULL OR call_minutes >= 0", name="ck_tiers_call_minutes"),
        CheckConstraint("max_phone_numbers IS NULL OR max_phone_numbers >= 0", name="ck_tiers_phone_numbers"),
        CheckConstraint("max_calls_per_hour IS NULL OR max_calls_per_hour >= 0", name="ck_tiers_calls_hour"),
        CheckConstraint("max_calls_per_day IS NULL OR max_calls_per_day >= 0", name="ck_tiers_calls_day"),
        CheckConstraint("max_calls_per_month IS NULL OR max_calls_per_month >= 0", name="ck_tiers_calls_month"),
        CheckConstraint("api_llm_input_tokens IS NULL OR api_llm_input_tokens >= 0", name="ck_tiers_api_llm_in"),
        CheckConstraint("api_llm_output_tokens IS NULL OR api_llm_output_tokens >= 0", name="ck_tiers_api_llm_out"),
        CheckConstraint("api_tts_minutes IS NULL OR api_tts_minutes >= 0", name="ck_tiers_api_tts"),
        CheckConstraint("api_stt_minutes IS NULL OR api_stt_minutes >= 0", name="ck_tiers_api_stt"),
        CheckConstraint("api_rate_limit IS NULL OR api_rate_limit >= 0", name="ck_tiers_api_rate"),
        CheckConstraint("price_ars IS NULL OR price_ars >= 0", name="ck_tiers_price"),
        CheckConstraint("max_campaigns_per_month IS NULL OR max_campaigns_per_month >= 0", name="ck_tiers_campaigns_month"),
        CheckConstraint("max_campaign_contacts IS NULL OR max_campaign_contacts >= 0", name="ck_tiers_campaign_contacts"),
        CheckConstraint("max_campaign_concurrency IS NULL OR max_campaign_concurrency >= 0",
                        name="ck_tiers_campaign_concurrency"),
        CheckConstraint("max_contacts IS NULL OR max_contacts >= 0", name="ck_tiers_contacts"),
        CheckConstraint("max_call_links IS NULL OR max_call_links >= 0", name="ck_tiers_call_links"),
        CheckConstraint("max_team_members IS NULL OR max_team_members >= 0", name="ck_tiers_team_members"),
        CheckConstraint("max_wa_qr_accounts IS NULL OR max_wa_qr_accounts >= 0", name="ck_tiers_wa_qr_accounts"),
        CheckConstraint("max_tools IS NULL OR max_tools >= 0", name="ck_tiers_tools"),
        CheckConstraint("max_knowledge_entries IS NULL OR max_knowledge_entries >= 0",
                        name="ck_tiers_knowledge_entries"),
        CheckConstraint("media_storage_mb IS NULL OR media_storage_mb >= 0", name="ck_tiers_media_storage"),
        CheckConstraint("max_web_widgets IS NULL OR max_web_widgets >= 0", name="ck_tiers_web_widgets"),
        CheckConstraint("web_chat_conversations_month IS NULL OR web_chat_conversations_month >= 0",
                        name="ck_tiers_web_chat_conversations"),
        CheckConstraint("web_chat_max_concurrent IS NULL OR web_chat_max_concurrent >= 0",
                        name="ck_tiers_web_chat_concurrent"),
        CheckConstraint("web_chat_turns_month IS NULL OR web_chat_turns_month >= 0", name="ck_tiers_web_chat_turns"),
    )
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    max_concurrent_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Minutos por mes calendario (settings.billing_timezone). `call_minutes` es la bolsa unificada
    # (entrantes y salientes juntas); NULL = ilimitado, 0 = no incluido. Se ignora en modo separado.
    call_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # true: una bolsa (`call_minutes`); false: dos, `inbound_minutes` y `outbound_minutes`.
    unified_minutes: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    inbound_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outbound_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Numeros de telefono que puede tener asignados el cliente.
    max_phone_numbers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Llamadas (entrantes y salientes) que puede empezar por hora, dia y mes calendario
    # (settings.billing_timezone). Ver services/quota.py.
    max_calls_per_hour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_calls_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_calls_per_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # API de inferencia (/api/v1/inference: LLM, STT y TTS con una API key). Solo cuenta ese uso,
    # no los agentes integrados (llamadas, WhatsApp). Mensuales como los minutos; NULL = ilimitado
    # y 0 = no incluido. Ver services/api_usage.py.
    api_llm_input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    api_llm_output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    api_tts_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)   # audio sintetizado
    api_stt_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)   # audio transcripto
    # Pedidos por minuto a la API de inferencia, sumando las tres y todas las keys del cliente.
    api_rate_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Campañas salientes y agenda de contactos (docs/features/CAMPANAS.md). NULL = sin
    # limite y 0 = no incluido, como el resto. campaign_channels: los canales habilitados ([],
    # ["whatsapp"], ["voice"] o los dos).
    campaign_channels: Mapped[list] = mapped_column(JSONDoc, default=list, server_default=text("'[]'"))
    max_campaigns_per_month: Mapped[int | None] = mapped_column(Integer, nullable=True)   # iniciadas por mes calendario
    max_campaign_contacts: Mapped[int | None] = mapped_column(Integer, nullable=True)     # contactos por campaña
    max_campaign_concurrency: Mapped[int | None] = mapped_column(Integer, nullable=True)  # llamadas simultaneas de una de voz
    max_contacts: Mapped[int | None] = mapped_column(Integer, nullable=True)              # contactos activos en la agenda
    campaign_followup: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())   # seguimiento por WhatsApp
    # Links publicos para llamar a un agente desde el navegador (docs/features/LINK_LLAMADA.md). NULL = sin
    # limite, 0 = no incluido.
    max_call_links: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Personas del equipo para derivar llamadas y WhatsApp (docs/features/EQUIPO_TELEFONIA.md). NULL = sin
    # limite, 0 = no incluido.
    max_team_members: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # WhatsApp: cuentas, mensajes y llamadas (docs/ARQUITECTURA.md).
    whatsapp: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # WhatsApp por QR (no oficial, docs/features/WHATSAPP_QR.md): cuentas QR activas del cliente (NULL = sin tope,
    # 0 = no incluido). Default 0, igual que la migracion 0076: ningun plan lo incluye hasta que el admin lo habilite.
    max_wa_qr_accounts: Mapped[int | None] = mapped_column(Integer, nullable=True, server_default="0")
    # Motor external: el agente del cliente detras de su endpoint (docs/features/LLM_CONEXIONES.md).
    external_agent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Herramientas del cliente (docs/features/HERRAMIENTAS.md): cuantas puede tener (NULL = sin limite, 0 = no
    # incluido) y si pueden ser codigo (JavaScript en el sandbox).
    max_tools: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Base de conocimiento (docs/features/CONOCIMIENTO.md): entradas por cliente (NULL = sin tope, 0 = no
    # incluido). Default 0, igual que la migracion 0079: ningun plan lo incluye hasta que el admin lo habilite.
    max_knowledge_entries: Mapped[int | None] = mapped_column(Integer, nullable=True, server_default="0")
    # Espacio para imagenes y videos que devuelven las herramientas (docs/features/HERRAMIENTAS.md), en MB:
    # NULL = sin tope, 0 = no incluido. Default 200, igual que la migracion 0078.
    media_storage_mb: Mapped[int | None] = mapped_column(Integer, nullable=True, server_default="200")
    code_tools: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Chat web embebible (docs/features/CHAT_WEB.md): cuantos widgets puede tener (NULL = sin tope,
    # 0 = no incluido), conversaciones y turnos por mes y chats a la vez.
    max_web_widgets: Mapped[int | None] = mapped_column(Integer, nullable=True)
    web_chat_conversations_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    web_chat_max_concurrent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    web_chat_turns_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Marca blanca del panel: logo y colores del cliente en vez de los de Atentina (docs/ARQUITECTURA.md).
    white_label: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Reportes completos (docs/features/REPORTES.md): Resultados, Mensajes, Transferencias, Reparto y Campañas. Sin
    # esto, solo Resumen y Llamadas.
    advanced_reports: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Tier de Atentina (nosotros): no se ofrece como plan ni cuenta en las estadisticas de la plataforma.
    internal: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Llamadas directas: el equipo llama y atiende desde el panel sin el agente (docs/features/EQUIPO_TELEFONIA.md).
    # La saliente pide ademas outbound_calls.
    direct_calls: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Autoservicio (docs/features/COBROS.md): precio mensual en pesos, lo que se cobra (NULL = no
    # se vende por el dashboard; 0 = gratis). `public`: se ofrece en el registro y en /plan. El tier
    # publico con precio 0 es el del registro.
    price_ars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Client(IdMixin, TimestampMixin, Base):
    __tablename__ = "clients"
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    # RESTRICT: un tier en uso no se borra.
    tier_id: Mapped[str] = mapped_column(String(36), ForeignKey("tiers.id", ondelete="RESTRICT"), index=True)
    # Inactivo: no puede hacer ni recibir llamadas; sus datos quedan.
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # admin (lo creo un admin) o signup (registro desde la landing).
    created_via: Mapped[str] = mapped_column(String(16), default="admin", server_default="admin")
    # Datos para la factura (la emite Atentina a mano). tax_condition: ri, monotributo, exento o cf.
    legal_name: Mapped[str] = mapped_column(String(128), default="", server_default="")
    tax_id: Mapped[str] = mapped_column(String(13), default="", server_default="")
    tax_condition: Mapped[str] = mapped_column(String(16), default="", server_default="")
    # Sin uso desde que se quitó el resumen por email por llamada: quedan para poder volver atrás.
    call_emails: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    call_emails_to: Mapped[list] = mapped_column(JSONDoc, default=list, server_default=text("'[]'"))
    # Aviso "Esta llamada está siendo grabada" en las llamadas directas (siempre se graban).
    direct_recording_notice: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Rubro y sitio que eligio en el asistente de primera vez (docs/features/PRIMERA_VEZ.md); "" = no dijo.
    industry: Mapped[str] = mapped_column(String(24), default="", server_default="")
    website: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # Contenido de la API de inferencia y de las pruebas de voz en disco (app/services/api_content.py):
    # si se guarda y cuantos dias (None = indefinido).
    store_api_content: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    api_content_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True, default=30,
                                                                   server_default="30")

    tier: Mapped[Tier] = relationship(lazy="joined", innerjoin=True)


class ClientBranding(Base):
    """Marca blanca del panel (docs/ARQUITECTURA.md): el logo y los tres colores con los que los usuarios
    del cliente ven el dashboard. 1:1 con el cliente (sin fila = sin marca); se aplica solo si `enabled` y el
    tier incluye `white_label`. Lo configura un admin (services/branding.py)."""
    __tablename__ = "client_branding"
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Archivo en storage/branding/<client_id>/ (BRANDING_DIR); NULL = el nombre del cliente en texto.
    logo: Mapped[str | None] = mapped_column(String(80), nullable=True)
    logo_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    # #rrggbb en minuscula. Primario: la accion (botones, links, seleccion); encabezado: fondo de la barra;
    # acento: segunda serie de los graficos.
    color_primary: Mapped[str] = mapped_column(String(7), default="#2456e6", server_default="#2456e6")
    color_header: Mapped[str] = mapped_column(String(7), default="#ffffff", server_default="#ffffff")
    color_accent: Mapped[str] = mapped_column(String(7), default="#b45309", server_default="#b45309")
    # "Con tecnologia de Atentina" al pie del menu.
    powered_by: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ClientLimitAdjustment(IdMixin, TimestampMixin, Base):
    """Ajuste de un limite del tier para un cliente en particular (mas minutos, una linea mas,
    un tope propio). `add` suma al valor del tier; `set` lo reemplaza (value NULL = ilimitado).
    Vigente entre `starts_on` y `ends_on` (inclusive, en billing_timezone); sin fechas, permanente.
    Se resuelve en services/limits.py."""
    __tablename__ = "client_limit_adjustments"
    __table_args__ = (
        CheckConstraint("mode IN ('add', 'set')", name="ck_limit_adj_mode"),
        CheckConstraint("value IS NULL OR value >= 0", name="ck_limit_adj_value"),
        CheckConstraint("mode = 'set' OR value IS NOT NULL", name="ck_limit_adj_add_value"),
        CheckConstraint("starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on", name="ck_limit_adj_dates"),
        Index("ix_limit_adj_client_field", "client_id", "field"),
    )
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"))
    # Un campo numerico de Tier (services/limits.LIMIT_FIELDS).
    field: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(8))
    value: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    starts_on: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class PhoneNumber(IdMixin, TimestampMixin, Base):
    """Numero del inventario (los que provee Anura). Libre (sin cliente) o asignado a
    un cliente, hasta el tope de su tier. Las entrantes a este numero las atiende
    `agent`, un agente del cliente, o el equipo (answer_mode, docs/features/EQUIPO_TELEFONIA.md);
    las salientes pueden usarlo como caller ID."""
    __tablename__ = "phone_numbers"
    __table_args__ = (
        CheckConstraint("agent_id IS NULL OR client_id IS NOT NULL", name="ck_phone_numbers_agent_needs_client"),
    )
    # SET NULL: si se borra el cliente, el numero vuelve al inventario.
    client_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True)
    # E.164 (+5491155551234). Unico en todo el sistema: define a que cliente va la entrante.
    e164: Mapped[str] = mapped_column(String(16), unique=True)
    label: Mapped[str] = mapped_column(String(64), default="")
    provider: Mapped[str] = mapped_column(String(32), default="anura")
    assigned_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True, index=True)
    # Suspendido: el cliente bajo a un plan con menos numeros por falta de pago. Sigue asignado
    # pero no atiende; a los BILLING_NUMBER_HOLD_DAYS vuelve al inventario (app/billing/service.py).
    suspended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Quien atiende las entrantes: agent (el default: atiende apenas el numero tiene agente) o team (las
    # personas del numero, phone_number_members).
    answer_mode: Mapped[str] = mapped_column(String(8), default="agent", server_default="agent")
    # Con team: donde suena primero (phone: el celular de cada uno en orden; panel: a los Disponibles a la vez)
    # y, si nadie atiende, en el otro. Timbre por persona y horario (el formato de handoff_areas.schedule).
    ring_first: Mapped[str] = mapped_column(String(8), default="phone", server_default="phone")
    ring_seconds: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    schedule: Mapped[dict | None] = mapped_column(JSONDoc, nullable=True)
    # Si nadie atiende o fuera de horario: agent (el agente del numero), member (team_fallback_member_id, una vez
    # en su celular; si no atiende, buzon), voicemail (mensaje y graba) o hangup.
    team_fallback: Mapped[str] = mapped_column(String(16), default="voicemail", server_default="voicemail")
    team_fallback_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("team_members.id", ondelete="SET NULL"), nullable=True)
    team_fallback_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Con team, el orden de los celulares (como handoff_areas): sequential, siempre desde la primera; round_robin,
    # desde la siguiente a la ultima que atendio en su celular (last_member_id; el panel no cuenta).
    strategy: Mapped[str] = mapped_column(String(16), default="sequential", server_default="sequential")
    last_member_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("team_members.id", ondelete="SET NULL"), nullable=True)
    # Con team, en los telefonos: conecta apenas atienden, sin mensaje ni tecla para aceptar. Tampoco detecta
    # contestadores: es para destinos que siempre atienden (una central telefonica).
    team_connect_on_answer: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Con team: musica mientras suena (True, como siempre) o silencio.
    team_hold_music: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Con team: etapa de reintentos antes del respaldo. Si nadie atiende (ocupado o sin atender), se avisa, suena la
    # musica y se vuelve a llamar cada team_retry_interval_seconds hasta team_retry_seconds (0, sin reintentos).
    # team_retry_message vacio usa el aviso por defecto.
    team_retry_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    team_retry_interval_seconds: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    team_retry_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Con team: lo que se dice apenas una persona da ocupado o no atiende, antes de seguir con la siguiente.
    # Vacio usa el mensaje por defecto (app/voice/direct.py). Se dice una vez por motivo en toda la llamada.
    team_busy_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    team_no_answer_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Graba la llamada entera por telefono (Asterisk MixMonitor): el marcador del spool lo escribe la app
    # (services/line_spool.py). Se apaga al asignar o liberar el numero.
    record_full_call: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Reparto agente/equipo de la entrante (docs/features/EQUIPO_TELEFONIA.md): con team, porcentaje de las
    # entrantes que sortea al agente del numero (sorteo independiente por llamada; 0, todas al equipo).
    agent_percent: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    # Etiqueta del experimento vigente (solo agrupa llamadas; la genera pasar de 0 a >0 o "experimento nuevo")
    # y desde cuando corre. Limpiar (liberar o reasignar) no toca las call_logs ya registradas.
    split_experiment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    split_started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Tope de seguridad: entrantes activas del brazo agente a la vez; NULL, sin tope.
    split_max_agent_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Role(enum.StrEnum):
    admin = "admin"     # opera la plataforma: ve y administra todo
    client = "client"   # usuario de un cliente: ve lo suyo y hace llamadas


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("(role = 'admin' AND client_id IS NULL) OR (role = 'client' AND client_id IS NOT NULL)",
                        name="ck_users_role_client"),
    )
    email: Mapped[str] = mapped_column(String(254), unique=True)  # en minusculas
    name: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    # Dentro de un cliente: admin (maneja el panel y sus accesos) o user (atiende y usa las funciones). Nulo
    # cuenta como Usuario; solo los usuarios `client` lo tienen.
    client_role: Mapped[str | None] = mapped_column(String(8), nullable=True)
    client_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("clients.id", ondelete="CASCADE"), nullable=True, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Va en el token (claim sv). Logout, cambio de clave o desactivacion lo suben: invalida
    # todas las sesiones abiertas del usuario.
    session_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Cuando cerro el pop-up de bienvenida del panel (solo usuarios de cliente); None = mostrarlo.
    welcomed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Celular (E.164) del registro y cuando lo verifico con el codigo por WhatsApp: la llamada de prueba
    # al celular va solo a un numero verificado (docs/features/PRIMERA_VEZ.md).
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phone_verified_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)



class ApiKey(IdMixin, Base):
    """Acceso por API de un cliente (sus sistemas disparan llamadas). Se guarda el
    SHA-256 de la clave; la clave se muestra una sola vez al crearla."""
    __tablename__ = "api_keys"
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    prefix: Mapped[str] = mapped_column(String(16))     # para reconocerla en la UI
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Que puede hacer, separado por comas: `calls` (API de llamadas, agentes y reportes) y/o
    # `llm`, `stt`, `tts` (API de inferencia). Una key de un tipo no sirve para el otro.
    scopes: Mapped[str] = mapped_column(String(64), default="calls", server_default="calls")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    last_used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class ApiUsageDaily(Base):
    """Consumo de la API de inferencia por cliente, key y dia (en BILLING_TIMEZONE): la base del
    control de limites del tier. Un dia por fila (no un registro por pedido): el consumo del mes
    suma a lo sumo ~31 filas por key."""
    __tablename__ = "api_usage_daily"
    __table_args__ = (Index("ix_api_usage_daily_client_day", "client_id", "day"),)
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    api_key_id: Mapped[str] = mapped_column(String(36), ForeignKey("api_keys.id", ondelete="CASCADE"),
                                            primary_key=True)
    day: Mapped[datetime.date] = mapped_column(Date, primary_key=True)
    llm_requests: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    llm_input_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    llm_output_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    stt_requests: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    stt_seconds: Mapped[float] = mapped_column(Float, default=0, server_default="0")
    tts_requests: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    tts_seconds: Mapped[float] = mapped_column(Float, default=0, server_default="0")


class ApiRequest(IdMixin, Base):
    """Un pedido a la API de inferencia (para la lista de pedidos del admin y del cliente). Solo
    metadatos y consumo; el contenido (prompts, audios, textos) va a disco si el cliente lo guarda
    (content_bytes, app/services/api_content.py). Se anotan los que pasan el tope de
    pedidos por minuto (los rechazados antes, como rate_limited, no tienen tope y no se guardan).
    status: ok, cut (stream cortado: se cobra lo entregado), error (el motor o el pedido) o
    rejected (cupo del mes agotado o motor fuera del plan)."""
    __tablename__ = "api_requests"
    __table_args__ = (Index("ix_api_requests_client_created", "client_id", "created_at"),
                      Index("ix_api_requests_created", "created_at"))
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"))
    api_key_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("api_keys.id", ondelete="SET NULL"),
                                                   nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    kind: Mapped[str] = mapped_column(String(8))           # llm, stt, tts
    stream: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    status: Mapped[str] = mapped_column(String(16))
    http_status: Mapped[int] = mapped_column(Integer, default=200, server_default="200")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ttfb_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)   # primer byte (stream y TTS)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    characters: Mapped[int | None] = mapped_column(Integer, nullable=True)   # texto del TTS
    voice: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # api (la de inferencia) o una prueba de voz: voice_test_panel, voice_test_api (key o MCP),
    # voice_test_landing (en el cliente de la demo). Las pruebas no suman al cupo del plan.
    source: Mapped[str] = mapped_column(String(24), default="api", server_default="api")
    # Bytes del contenido guardado en disco; None = no hay.
    content_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class StudioItem(IdMixin, Base):
    """Lo que un cliente sintetiza o transcribe en el Estudio (docs/features/ESTUDIO.md). `billed_seconds` es lo que
    descuenta de api_tts_minutes o api_stt_minutes: la reserva mientras esta en cola o en proceso, los segundos reales
    al terminar y 0 si fallo. Borrar saca el contenido y deja la fila, para no devolver minutos. Las filas con origin
    `voice_test` (pruebas de voz) no descuentan nada."""
    __tablename__ = "studio_items"
    __table_args__ = (Index("ix_studio_items_client_created", "client_id", "created_at"),
                      Index("ix_studio_items_status_created", "status", "created_at"))
    client_id: Mapped[str] = mapped_column(String(36), ForeignKey("clients.id", ondelete="CASCADE"))
    created_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(8))                # tts, stt
    origin: Mapped[str] = mapped_column(String(16), default="studio", server_default="studio")   # studio, voice_test
    status: Mapped[str] = mapped_column(String(16))             # queued, processing, done, failed
    title: Mapped[str] = mapped_column(String(200))
    voice: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)   # entrada del TTS o resultado del STT
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    audio_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    billed_seconds: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    file_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
