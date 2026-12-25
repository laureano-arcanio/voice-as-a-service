"""Contratos de la API (entrada y salida). La UI genera sus tipos del OpenAPI
que salen de aca (web/, `npm run gen:api`)."""
import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from ..config import settings
from ..llm.openrouter import OpenRouterProvider

# La base guarda UTC sin zona; la API la explicita (2026-09-29T13:57:52+00:00) para
# que el navegador no la tome como hora local.
UTCDateTime = Annotated[datetime.datetime,
                        AfterValidator(lambda d: d if d.tzinfo else d.replace(tzinfo=datetime.UTC))]

SLUG = r"^[a-z0-9][a-z0-9_]{0,63}$"
E164 = r"^\+\d{8,15}$"
CampaignChannel = Literal["whatsapp", "voice"]
CampaignStatus = Literal["draft", "scheduled", "running", "paused", "done", "cancelled"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ErrorOut(BaseModel):
    detail: str
    code: str | None = None
    errors: list[dict] = []


# ---------- auth ----------

class LoginIn(BaseModel):
    # Sin validar formato: el login solo compara contra lo guardado.
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class PasswordSetupCheckIn(BaseModel):
    token: str = Field(min_length=10, max_length=2048)


class PasswordSetupIn(PasswordSetupCheckIn):
    password: str = Field(min_length=10, max_length=256)


class PasswordSetupInfo(BaseModel):
    email: str
    name: str
    client_name: str | None


class PasswordResetIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class LegalVersionOut(BaseModel):
    document: Literal["terms", "privacy", "whatsapp_qr"]
    title: str
    version: str = Field(description="Fecha de publicacion, AAAA-MM-DD")
    sha256: str = Field(description="Huella del texto exacto de esa version")
    url: str = Field(description="Link permanente a esa version")


class LegalVersionAdminOut(LegalVersionOut):
    current: bool = Field(description="Es la version vigente")
    acceptances: int = Field(description="Aceptaciones registradas de esta version (registro y panel)")


class LegalVersionTextOut(LegalVersionAdminOut):
    text: str = Field(description="Texto exacto de la version, en Markdown (el que da la huella)")


HEX_COLOR = r"^#[0-9a-fA-F]{6}$"


class BrandingPublicOut(BaseModel):
    """La marca con la que los usuarios de un cliente ven el panel (docs/ARQUITECTURA.md)."""
    slug: str = Field(description="El `c=` del login: el panel recuerda la ultima marca que mostro")
    name: str = Field(description="Nombre del cliente: titulo de las pestañas y texto si no hay logo")
    logo_url: str | None = Field(description="Ruta del logo (publica, cacheable); null = el nombre en texto")
    logo_ratio: float | None = Field(description="Ancho / alto del logo, para reservar el lugar")
    color_primary: str = Field(description="La accion: botones, links, seleccion, primera serie de los graficos")
    color_header: str = Field(description="Fondo de la barra superior")
    color_accent: str = Field(description="Segunda serie de los graficos y detalles")
    header_fg: str = Field(description="Texto e iconos de la barra: #ffffff o la tinta, segun el contraste")
    powered_by: bool = Field(description='Mostrar "Con tecnologia de Atentina" al pie del menu')


class BrandingIn(BaseModel):
    enabled: bool = Field(description="Mostrar el panel con esta marca (si el plan la incluye)")
    color_primary: str = Field(pattern=HEX_COLOR, description="#rrggbb; tiene que dar 4,5:1 con blanco")
    color_header: str = Field(pattern=HEX_COLOR)
    color_accent: str = Field(pattern=HEX_COLOR)
    powered_by: bool = True


class BrandingOut(BrandingIn):
    logo_url: str | None
    logo_ratio: float | None
    header_fg: str
    available: bool = Field(description="El plan del cliente incluye la marca blanca")
    active: bool = Field(description="Se esta mostrando: enabled y el plan la incluye")


class MeOut(BaseModel):
    id: str
    email: str
    name: str
    role: Literal["admin", "client"]
    client_id: str | None
    client_name: str | None
    # Marca blanca resuelta del cliente del usuario (null: el panel de Atentina).
    branding: BrandingPublicOut | None = None
    # Usuario de cliente que todavia no cerro el pop-up de bienvenida.
    welcome_pending: bool = False
    # Versiones vigentes de las condiciones y la politica que el usuario no acepto: el panel pide aceptarlas.
    legal_pending: list[LegalVersionOut] = []
    # Un admin que entró como este cliente (header X-Atentina-Client): id, email y name son los del admin.
    support: bool = False
    # Rol dentro del cliente: admin o user. Null en un admin de la plataforma.
    client_role: Literal["admin", "user"] | None = None


class LegalAcceptIn(BaseModel):
    """Las versiones de `legal_pending`; la de un documento ya aceptado puede ir vacia."""
    terms_version: str = Field(default="", max_length=16)
    privacy_version: str = Field(default="", max_length=16)


class ProfileIn(BaseModel):
    name: str = Field(max_length=128)


class AccountCodeOut(BaseModel):
    """Desafio del codigo por mail: se manda de vuelta con el codigo."""
    challenge: str
    sent_to: str
    expires_at: datetime.datetime


class EmailCodeIn(BaseModel):
    email: EmailStr = Field(max_length=254, description="Email nuevo")


class AccountCodeIn(BaseModel):
    challenge: str = Field(min_length=10, max_length=4096)
    code: str = Field(pattern=r"^\d{6}$")


class PasswordChangeIn(AccountCodeIn):
    password: str = Field(min_length=10, max_length=256)


# ---------- tiers ----------

class TierIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    # None: ilimitado.
    max_concurrent_calls: int | None = Field(default=None, ge=0)
    unified_minutes: bool = Field(default=True, description="Una bolsa de minutos para entrantes y salientes; "
                                                           "false: dos, inbound_minutes y outbound_minutes")
    call_minutes: int | None = Field(default=None, ge=0,
                                     description="Minutos del plan por mes (bolsa unificada). null: ilimitado")
    inbound_minutes: int | None = Field(default=None, ge=0, description="Minutos entrantes por mes (modo separado)")
    outbound_minutes: int | None = Field(default=None, ge=0, description="Minutos salientes por mes (modo separado)")
    max_phone_numbers: int | None = Field(default=None, ge=0, description="Numeros que puede tener el cliente")
    max_calls_per_hour: int | None = Field(default=None, ge=0, description="Llamadas por hora calendario")
    max_calls_per_day: int | None = Field(default=None, ge=0, description="Llamadas por dia calendario")
    max_calls_per_month: int | None = Field(default=None, ge=0, description="Llamadas por mes calendario")
    # API de inferencia (solo uso por API key; no cuenta los agentes integrados). None: ilimitado; 0: no incluido.
    api_llm_input_tokens: int | None = Field(default=0, ge=0, description="Tokens de entrada del LLM por mes")
    api_llm_output_tokens: int | None = Field(default=0, ge=0, description="Tokens generados por el LLM por mes")
    api_tts_minutes: int | None = Field(default=0, ge=0, description="Minutos de audio sintetizado por mes")
    api_stt_minutes: int | None = Field(default=0, ge=0, description="Minutos de audio transcripto por mes")
    api_rate_limit: int | None = Field(default=60, ge=0, description="Pedidos por minuto a la API de inferencia")
    # Campañas y agenda de contactos (docs/features/CAMPANAS.md). None: ilimitado; 0: no incluido.
    campaign_channels: list[CampaignChannel] = Field(default=[], description="Canales de campañas del plan: whatsapp, voice")
    max_campaigns_per_month: int | None = Field(default=None, ge=0, description="Campañas iniciadas por mes calendario")
    max_campaign_contacts: int | None = Field(default=None, ge=0, description="Contactos por campaña")
    max_campaign_concurrency: int | None = Field(default=None, ge=0, description="Llamadas simultaneas de una campaña de voz")
    max_contacts: int | None = Field(default=None, ge=0, description="Contactos activos en la agenda (los archivados no cuentan)")
    max_call_links: int | None = Field(default=None, ge=0, description="Links publicos para llamar a un agente (uno por agente)")
    max_team_members: int | None = Field(default=None, ge=0, description="Personas del equipo para derivar llamadas y WhatsApp")
    max_wa_qr_accounts: int | None = Field(default=0, ge=0,
                                           description="Cuentas de WhatsApp por QR activas (no oficial). null: sin tope; 0: no incluido")
    campaign_followup: bool = Field(default=False, description="Puede activar el seguimiento por WhatsApp de las campañas de voz")
    whatsapp: bool = Field(default=True, description="Incluye WhatsApp: cuentas, mensajes y llamadas")
    external_agent: bool = Field(default=False, description="Incluye tu propio agente: el agente del cliente "
                                                            "detras de su endpoint, con la voz de la plataforma")
    max_tools: int | None = Field(default=0, ge=0, description="Herramientas del cliente (APIs y codigo). "
                                                               "null: sin tope; 0: no incluido")
    max_knowledge_entries: int | None = Field(default=0, ge=0,
                                              description="Entradas de la base de conocimiento por cliente. "
                                                          "null: sin tope; 0: no incluido")
    media_storage_mb: int | None = Field(default=200, ge=0, description="Espacio para imagenes y videos que "
                                                                        "devuelven las herramientas (MB). "
                                                                        "null: sin tope; 0: no incluido")
    code_tools: bool = Field(default=False, description="Las herramientas pueden ser codigo (JavaScript)")
    # Chat web embebible (docs/features/CHAT_WEB.md). None: sin tope; 0: no incluido.
    max_web_widgets: int | None = Field(default=0, ge=0, description="Widgets del chat web (uno por agente)")
    web_chat_conversations_month: int | None = Field(default=None, ge=0, description="Conversaciones del chat web por mes")
    web_chat_max_concurrent: int | None = Field(default=None, ge=0, description="Chats web a la vez")
    web_chat_turns_month: int | None = Field(default=None, ge=0, description="Turnos del chat web por mes")
    white_label: bool = Field(default=False, description="Marca blanca: el panel con el logo y los colores del cliente")
    advanced_reports: bool = Field(default=False, description="Reportes completos: Resultados, Mensajes, "
                                                              "Transferencias, Reparto y Campañas (sin esto, "
                                                              "Resumen y Llamadas)")
    internal: bool = Field(default=False, description="Tier de Atentina: no se ofrece como plan ni cuenta en "
                                                      "las estadisticas de la plataforma")
    direct_calls: bool = Field(default=False, description="Llamadas directas: el equipo llama y atiende desde el "
                                                          "panel, sin el agente (la saliente pide ademas salientes)")
    # Autoservicio (docs/features/COBROS.md).
    price_ars: int | None = Field(default=None, ge=0,
                                  description="Precio mensual en pesos, lo que se cobra. null: no se vende por el dashboard; 0: gratis")
    public: bool = Field(default=False, description="Se ofrece en el registro y en la pantalla Plan")
    sort: int = Field(default=0, description="Orden en la pantalla Plan (menor primero)")


class TierUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None
    max_concurrent_calls: int | None = Field(default=None, ge=0)
    unified_minutes: bool | None = None
    call_minutes: int | None = Field(default=None, ge=0)
    inbound_minutes: int | None = Field(default=None, ge=0)
    outbound_minutes: int | None = Field(default=None, ge=0)
    max_phone_numbers: int | None = Field(default=None, ge=0)
    max_calls_per_hour: int | None = Field(default=None, ge=0)
    max_calls_per_day: int | None = Field(default=None, ge=0)
    max_calls_per_month: int | None = Field(default=None, ge=0)
    api_llm_input_tokens: int | None = Field(default=None, ge=0)
    api_llm_output_tokens: int | None = Field(default=None, ge=0)
    api_tts_minutes: int | None = Field(default=None, ge=0)
    api_stt_minutes: int | None = Field(default=None, ge=0)
    api_rate_limit: int | None = Field(default=None, ge=0)
    campaign_channels: list[CampaignChannel] | None = None
    max_campaigns_per_month: int | None = Field(default=None, ge=0)
    max_campaign_contacts: int | None = Field(default=None, ge=0)
    max_campaign_concurrency: int | None = Field(default=None, ge=0)
    max_contacts: int | None = Field(default=None, ge=0)
    max_call_links: int | None = Field(default=None, ge=0)
    max_team_members: int | None = Field(default=None, ge=0)
    max_wa_qr_accounts: int | None = Field(default=None, ge=0)
    campaign_followup: bool | None = None
    whatsapp: bool | None = None
    external_agent: bool | None = None
    max_tools: int | None = Field(default=None, ge=0)
    max_knowledge_entries: int | None = Field(default=None, ge=0)
    media_storage_mb: int | None = Field(default=None, ge=0)
    code_tools: bool | None = None
    max_web_widgets: int | None = Field(default=None, ge=0)
    web_chat_conversations_month: int | None = Field(default=None, ge=0)
    web_chat_max_concurrent: int | None = Field(default=None, ge=0)
    web_chat_turns_month: int | None = Field(default=None, ge=0)
    white_label: bool | None = None
    advanced_reports: bool | None = None
    internal: bool | None = None
    direct_calls: bool | None = None
    price_ars: int | None = Field(default=None, ge=0)
    public: bool | None = None
    sort: int | None = None


class TierOut(ORM):
    id: str
    name: str
    description: str
    max_concurrent_calls: int | None
    unified_minutes: bool
    call_minutes: int | None
    inbound_minutes: int | None
    outbound_minutes: int | None
    max_phone_numbers: int | None
    max_calls_per_hour: int | None
    max_calls_per_day: int | None
    max_calls_per_month: int | None
    api_llm_input_tokens: int | None
    api_llm_output_tokens: int | None
    api_tts_minutes: int | None
    api_stt_minutes: int | None
    api_rate_limit: int | None
    campaign_channels: list[CampaignChannel]
    max_campaigns_per_month: int | None
    max_campaign_contacts: int | None
    max_campaign_concurrency: int | None
    max_contacts: int | None
    max_call_links: int | None
    max_team_members: int | None
    max_wa_qr_accounts: int | None
    campaign_followup: bool
    whatsapp: bool
    external_agent: bool
    max_tools: int | None
    max_knowledge_entries: int | None
    media_storage_mb: int | None
    code_tools: bool
    max_web_widgets: int | None
    web_chat_conversations_month: int | None
    web_chat_max_concurrent: int | None
    web_chat_turns_month: int | None
    white_label: bool
    advanced_reports: bool
    internal: bool
    direct_calls: bool
    price_ars: int | None
    public: bool
    sort: int
    created_at: UTCDateTime
    clients_count: int = 0


# ---------- clientes ----------

class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    slug: str = Field(pattern=SLUG)
    tier_id: str
    active: bool = True
    owner_email: EmailStr | None = Field(
        default=None,
        description="Si viene, se crea el usuario del cliente y se le manda un mail para crear su clave")
    owner_name: str = Field(default="", max_length=128, description="Nombre del usuario (saludo del mail)")


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    tier_id: str | None = None
    active: bool | None = None


class TierBrief(ORM):
    id: str
    name: str


class ClientOut(ORM):
    id: str
    name: str
    slug: str
    active: bool
    created_via: Literal["admin", "signup"] = "admin"
    industry: str = Field(default="", description="Rubro elegido en el asistente de primera vez; vacio = no dijo")
    website: str = Field(default="", description="Sitio dado en el asistente de primera vez; vacio = no dijo")
    tier: TierBrief
    created_at: UTCDateTime
    agents_count: int = 0
    numbers_count: int = 0
    adjustments_count: int = Field(default=0, description="Ajustes de limites vigentes hoy")
    paying: bool = Field(default=False, description="Tiene un plan pago activo o en gracia (suscripcion, no solo el tier)")


class ApiContentSettingsIn(BaseModel):
    """Guardar el contenido de la API de inferencia y de las pruebas de voz (app/services/api_content.py)."""
    enabled: bool
    retention_days: Literal[7, 30, 90, 180, 365] | None = Field(
        description="Dias hasta que se borra; null = indefinido. Obligatorio (null explicito)")


class ApiContentSettingsOut(BaseModel):
    enabled: bool
    retention_days: int | None
    stored_bytes: int = Field(description="Lo que ocupa el contenido guardado del cliente")
    stored_requests: int = Field(description="Pedidos con contenido guardado")


# ---------- ajustes de limites por cliente ----------

# Los campos de Tier que se pueden ajustar (igual a services/limits.LIMIT_FIELDS; un test lo verifica).
LimitField = Literal[
    "max_concurrent_calls", "max_calls_per_hour", "max_calls_per_day", "max_calls_per_month",
    "call_minutes", "inbound_minutes", "outbound_minutes", "max_phone_numbers",
    "api_llm_input_tokens", "api_llm_output_tokens", "api_tts_minutes", "api_stt_minutes", "api_rate_limit",
    "max_campaigns_per_month", "max_campaign_contacts", "max_campaign_concurrency", "max_contacts",
    "max_call_links", "max_team_members", "max_tools", "max_knowledge_entries", "media_storage_mb",
    "max_web_widgets", "web_chat_conversations_month", "web_chat_max_concurrent", "web_chat_turns_month",
    "max_wa_qr_accounts",
]


class LimitAdjustmentIn(BaseModel):
    """`add` suma `value` al limite del tier; `set` lo reemplaza (value null = ilimitado). Sin fechas
    es permanente; con ellas, vale entre `starts_on` y `ends_on`, ambos inclusive."""
    field: LimitField
    mode: Literal["add", "set"]
    value: int | None = Field(default=None, ge=0, description="Cantidad (minutos, numeros, llamadas, tokens)")
    starts_on: datetime.date | None = None
    ends_on: datetime.date | None = None
    note: str = Field(default="", max_length=255, description="Para que se dio (queda en el registro)")

    @model_validator(mode="after")
    def _coherent(self):
        if self.mode == "add" and not self.value:
            raise ValueError("Un ajuste de tipo add necesita una cantidad mayor que 0")
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("ends_on no puede ser anterior a starts_on")
        return self


class LimitAdjustmentOut(ORM):
    id: str
    field: LimitField
    mode: Literal["add", "set"]
    value: int | None
    starts_on: datetime.date | None
    ends_on: datetime.date | None
    note: str
    status: Literal["active", "scheduled", "expired"]
    created_at: UTCDateTime
    created_by_email: str | None = None


class LimitRowOut(BaseModel):
    field: LimitField
    tier: int | None = Field(description="Valor del tier (null = ilimitado)")
    effective: int | None = Field(description="Valor que rige hoy, con los ajustes vigentes")


class ClientLimitsOut(BaseModel):
    tier_name: str
    limits: list[LimitRowOut]
    adjustments: list[LimitAdjustmentOut]


class InviteOut(BaseModel):
    """Resultado del mail para crear la clave. disabled: el servidor no tiene RESEND_API_KEY."""
    email: str
    status: Literal["sent", "failed", "disabled"]
    error: str | None = None


class ClientCreatedOut(ClientOut):
    invite: InviteOut | None = None


class MinutesUsageOut(BaseModel):
    used_seconds: int = Field(description="Lo descontado en segundos: cada llamada por minuto iniciado")
    used_minutes: int
    limit_minutes: int | None
    remaining_minutes: int | None
    projected_minutes: int | None = Field(default=None, description="A fin de mes, al ritmo del mes en curso; "
                                                                      "None en un mes pasado")


class NumbersUsageOut(BaseModel):
    used: int
    limit: int | None


class CallsUsageOut(BaseModel):
    used: int
    limit: int | None


class UsageOut(BaseModel):
    month: str
    period_start: UTCDateTime
    period_end: UTCDateTime
    active_calls: int
    max_concurrent_calls: int | None
    unified_minutes: bool = Field(default=True, description="Una bolsa de minutos o dos (el desglose inbound/outbound)")
    # La bolsa unificada (None en modo separado). En unificado es la fuente de verdad del consumo.
    minutes: MinutesUsageOut | None = None
    inbound: MinutesUsageOut
    outbound: MinutesUsageOut
    phone_numbers: NumbersUsageOut
    calls_hour: CallsUsageOut = Field(description="Llamadas de la hora en curso")
    calls_day: CallsUsageOut = Field(description="Llamadas del dia en curso")
    calls_month: CallsUsageOut = Field(description="Llamadas del mes pedido")
    # Conversaciones y turnos del mes pedido; a la vez y widgets, de ahora (services/web_chat_usage.py).
    web_chat: "WebChatUsageOut" = Field(description="Consumo del chat web")


# ---------- numeros ----------

class PhoneNumberIn(BaseModel):
    e164: str = Field(pattern=E164, examples=["+541152630861"])
    label: str = Field(default="", max_length=64)
    provider: str = Field(default="anura", max_length=32)
    # Opcional: asignarlo en el mismo paso (con el tope del tier) y rutearlo.
    client_id: str | None = None
    agent_id: str | None = Field(default=None, description="Agente que atiende las entrantes")


class PhoneNumberBulkIn(BaseModel):
    """Carga al inventario: uno por elemento, en E.164 o con espacios y guiones."""
    numbers: list[str] = Field(min_length=1, max_length=1000)
    label: str = Field(default="", max_length=64)
    provider: str = Field(default="anura", max_length=32)


class PhoneNumberUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=64)
    agent_id: str | None = None
    # Quien atiende las entrantes (docs/features/EQUIPO_TELEFONIA.md).
    answer_mode: Literal["team", "agent"] | None = Field(
        default=None, description="team: las personas del número; agent: el agente (puede derivar con sus áreas)")
    member_ids: list[str] | None = Field(default=None, description="Personas del equipo, en el orden en que suenan; "
                                                                    "cada una con celular o usuario del panel")
    strategy: Literal["sequential", "round_robin"] | None = Field(
        default=None, description="Con el equipo: sequential, siempre desde la primera; round_robin, desde la "
                                  "siguiente a la última que atendió en su celular. El panel suena a todas a la vez")
    ring_first: Literal["phone", "panel"] | None = Field(
        default=None, description="Dónde suena primero: phone (el celular de cada uno, en orden) o panel (los "
                                  "Disponibles, a la vez); si nadie atiende, en el otro")
    ring_seconds: int | None = Field(default=None, ge=5, le=60, description="Timbre por persona")
    schedule: "HandoffSchedule | None" = Field(default=None, description="Horario; null = siempre")
    team_fallback: Literal["agent", "member", "voicemail", "hangup"] | None = Field(
        default=None, description="Si nadie atiende o fuera de horario: el agente del número, una persona "
                                  "(team_fallback_member_id; si no atiende, mensaje y graba), mensaje y graba, o "
                                  "mensaje y corta")
    team_fallback_member_id: str | None = Field(
        default=None, description="Con team_fallback member: la persona del equipo (con celular, que no sea del "
                                  "número) a la que se llama una vez")
    team_fallback_message: str | None = Field(default=None, max_length=500)
    team_connect_on_answer: bool | None = Field(
        default=None, description="Con el equipo, en los teléfonos: conecta apenas atienden, sin mensaje ni tecla; "
                                  "no detecta contestadores")
    team_hold_music: bool | None = Field(
        default=None, description="Con el equipo: música mientras suena; false, silencio")
    team_retry_seconds: int | None = Field(
        default=None, ge=0, le=300, description="Con el equipo: segundos que se vuelve a llamar si nadie atiende, "
                                                "con aviso y música (de a 15); 0, no reintenta")
    team_retry_interval_seconds: int | None = Field(
        default=None, ge=15, le=120, description="Espera entre un intento y el siguiente")
    team_retry_message: str | None = Field(
        default=None, max_length=500, description="Aviso al empezar a reintentar; vacío, el de siempre")
    team_busy_message: str | None = Field(
        default=None, max_length=500, description="Con el equipo: lo que se dice apenas una persona da ocupado, antes "
                                                  "de seguir con la siguiente; vacío, el de siempre")
    team_no_answer_message: str | None = Field(
        default=None, max_length=500, description="Con el equipo: lo que se dice apenas una persona no atiende, antes "
                                                  "de seguir con la siguiente; vacío, el de siempre")
    record_full_call: bool | None = Field(
        default=None, description="Graba el audio entero de las llamadas por teléfono del número (lo que dice quien "
                                  "llama y lo que oye), con el equipo o con el agente. No incluye el link para "
                                  "llamar, la prueba del panel ni WhatsApp")
    agent_percent: int | None = Field(
        default=None, ge=0, le=100, description="Con team: porcentaje de las entrantes que atiende el agente del "
                                                "número (sorteo independiente por llamada; 0, todas al equipo). "
                                                "Requiere agente; con answer_mode agent se guarda 0")
    split_max_agent_calls: int | None = Field(
        default=None, ge=1, le=50, description="Con reparto: tope de llamadas activas a la vez del brazo agente; "
                                               "pasado el tope, las nuevas van al equipo. null = sin tope")
    new_experiment: bool | None = Field(
        default=None, description="Arranca una etiqueta nueva de experimento (separa el análisis desde ahí; "
                                  "el sorteo no cambia)")


class AssignIn(BaseModel):
    client_id: str


class PhoneNumberMemberOut(BaseModel):
    id: str
    name: str
    phone: str | None
    user_id: str | None


class PhoneNumberOut(ORM):
    id: str
    e164: str
    label: str
    provider: str
    client_id: str | None
    client_name: str | None = None
    agent_id: str | None
    agent_name: str | None = None
    assigned_at: UTCDateTime | None
    created_at: UTCDateTime
    answer_mode: Literal["team", "agent"]
    strategy: Literal["sequential", "round_robin"]
    ring_first: Literal["phone", "panel"]
    ring_seconds: int
    schedule: "HandoffSchedule | None" = None
    team_fallback: Literal["agent", "member", "voicemail", "hangup"]
    team_fallback_member_id: str | None = None
    team_fallback_message: str
    team_connect_on_answer: bool
    team_hold_music: bool
    team_retry_seconds: int
    team_retry_interval_seconds: int
    team_retry_message: str
    team_busy_message: str
    team_no_answer_message: str
    record_full_call: bool
    agent_percent: int
    split_experiment: str | None = None
    split_started_at: UTCDateTime | None = None
    split_max_agent_calls: int | None = None
    members: list[PhoneNumberMemberOut] = Field(default_factory=list, description="Las personas del número, en orden")


class SkippedNumber(BaseModel):
    number: str
    reason: str


class PhoneNumberBulkOut(BaseModel):
    created: list[PhoneNumberOut]
    skipped: list[SkippedNumber]


# ---------- whatsapp ----------

class WaAccountIn(BaseModel):
    client_id: str = Field(default="", description="Admin: el cliente. Un admin que entró como el cliente: se ignora")
    agent_id: str = Field(description="Agente del cliente que atiende los mensajes")
    phone_number_id: str = Field(pattern=r"^\d{1,32}$", description="ID del numero en Meta")
    waba_id: str = Field(min_length=1, max_length=32)
    display_phone_number: str = Field(min_length=1, max_length=32, examples=["+1 555 145 6632"])
    name: str = Field(default="", max_length=128)
    access_token: str | None = Field(default=None, description="Sin token: el del system user (WA_ACCESS_TOKEN)")
    attendance: Literal["agent", "owner"] = Field(
        default="agent", description="Quién atiende el número: agent (responde el agente) u owner (lo atiende el "
                                     "dueño desde su app o su teléfono y el agente no contesta)")


class WaAccountPatch(BaseModel):
    """Usuario del cliente: solo agent_id, name, attendance y active. El resto, admin."""
    agent_id: str | None = None
    attendance: Literal["agent", "owner"] | None = Field(
        default=None, description="agent: responde el agente. owner: lo atiende el dueño y el agente no contesta")
    show_owner_messages: bool | None = Field(
        default=None, description="Mensajes muestra lo que el dueño escribe desde la app de WhatsApp Business")
    answer_calls: bool | None = Field(
        default=None, description="Cuenta QR: el agente atiende las llamadas de voz de WhatsApp (409 "
                                 "account_is_not_qr en otra cuenta; 409 calls_disabled si la plataforma no las habilita)")
    display_phone_number: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, max_length=128)
    access_token: str | None = Field(default=None, description="\"\" lo borra: vuelve al token global")
    active: bool | None = None


class WaRouteIn(BaseModel):
    """Una regla de ruteo por contacto: estos contactos los atiende este agente."""
    agent_id: str
    contacts: list[str] = Field(default_factory=list, max_length=500,
                                examples=[["5491155551234"]],
                                description="WhatsApp de cada contacto, con código de país")


class WaRouteOut(BaseModel):
    agent_id: str
    agent_name: str | None = None
    contacts: list[str]


class WaAccountOut(BaseModel):
    """El token y el PIN nunca salen: solo si la cuenta tiene uno propio."""
    id: str
    client_id: str
    client_name: str | None = None
    agent_id: str
    agent_name: str | None = None
    phone_number_id: str
    waba_id: str
    business_id: str | None = None
    display_phone_number: str
    name: str
    has_token: bool
    has_pin: bool = False
    active: bool
    attendance: Literal["agent", "owner"] = "agent"
    show_owner_messages: bool = False
    answer_calls: bool = Field(default=False, description="Cuenta QR: el agente atiende las llamadas de voz")
    on_biz_app: bool | None = Field(
        default=None, description="Coexistencia: el número sigue en la app de WhatsApp Business del dueño")
    status: Literal["connected", "pending", "disconnected"] = Field(
        description="connected: atiende. pending: falta suscribir o registrar (reintentar). "
                    "disconnected: Meta rechazo el token o el cliente quito el acceso")
    status_reason: str | None = None
    status_changed_at: UTCDateTime | None = None
    quality_rating: str | None = Field(default=None, description="GREEN, YELLOW, RED, NA o UNKNOWN (Meta)")
    messaging_limit: str | None = Field(default=None, description="current_limit de phone_number_quality_update")
    source: Literal["manual", "embedded_signup", "coexistence", "own_app", "qr"] = "manual"
    # own_app (la app de Meta del cliente): lo que pega en su app (Webhooks -> WhatsApp Business Account).
    webhook_url: str | None = None
    verify_token: str | None = None
    has_app_secret: bool = False
    routes: list[WaRouteOut] = Field(description="Ruteo por contacto: pisa al agente por defecto en mensajes y "
                                                  "llamadas de WhatsApp")
    created_at: UTCDateTime
    updated_at: UTCDateTime


class WaOwnAppIn(BaseModel):
    """Alta con la app de Meta propia del cliente. Con el mismo phone_number_id de una cuenta own_app del
    cliente, cambia el token y el secret (la URL de webhook y el verify token siguen iguales)."""
    agent_id: str = Field(description="Agente del cliente que atiende los mensajes")
    phone_number_id: str = Field(pattern=r"^\d{1,32}$", description="Identificador del número de teléfono (Meta)")
    waba_id: str = Field(pattern=r"^\d{1,32}$", description="Identificador de la cuenta de WhatsApp Business")
    access_token: str = Field(min_length=20, max_length=1024,
                              description="Token permanente de un usuario de sistema con whatsapp_business_messaging "
                                          "y whatsapp_business_management sobre la WABA")
    app_secret: str = Field(min_length=16, max_length=128, description="Clave secreta de la app (firma de los webhooks)")
    client_id: str | None = Field(default=None, description="Solo admin; a un usuario de cliente se le fuerza el suyo")
    attendance: Literal["agent", "owner"] = Field(
        default="agent", description="Quién atiende el número: agent (responde el agente) u owner (el dueño)")


class WaConfigOut(BaseModel):
    """Lo que necesita la UI para lanzar Embedded Signup. enabled=false: el boton va
    deshabilitado y se muestra reason."""
    enabled: bool
    reason: str | None = None
    app_id: str | None = None
    config_id: str | None = None
    graph_version: str
    sdk_locale: str
    coexistence: bool = Field(default=True, description="El alta ofrece conectar un número que ya está en la app")
    qr: bool = Field(default=False, description="WhatsApp por QR (no oficial) disponible")
    qr_calls: bool = Field(default=False, description="Las cuentas QR pueden atender llamadas de voz (answer_calls)")
    qr_risk_url: str | None = Field(default=None, description="Link a la versión vigente del aviso de riesgo de "
                                                              "WhatsApp por QR")
    qr_risk_statement: str | None = Field(default=None, description="Texto de la casilla que se acepta al crear una "
                                                                     "cuenta por QR")


class WaQrAccountIn(BaseModel):
    """Alta de una cuenta por QR (no oficial): el número se vincula después escaneando el QR o con un código."""
    client_id: str | None = Field(default=None, description="Solo admin; a un usuario de cliente se le fuerza el suyo")
    agent_id: str = Field(description="Agente del cliente que atiende los mensajes")
    name: str = Field(default="", max_length=128)
    accept_risk: bool = Field(default=False, description="Acepta el aviso de riesgo de WhatsApp por QR (obligatorio; "
                                                          "sin esto, 422 wa_qr_risk_required)")


class WaQrOut(BaseModel):
    """Estado de la sesión en el sidecar wa-qr."""
    status: Literal["starting", "qr", "connected", "disconnected"]
    qr_png: str | None = None
    pairing_code: str | None = None
    phone: str | None = None
    reason: str | None = None


class WaQrPairingCodeIn(BaseModel):
    phone: str = Field(min_length=8, max_length=24, examples=["5491155551234"])


class WaQrPairingCodeOut(BaseModel):
    code: str


class WaSignupIn(BaseModel):
    """Lo que devuelve el popup de Embedded Signup: el codigo de FB.login (vence a los
    30 s) y los IDs del mensaje WA_EMBEDDED_SIGNUP."""
    code: str = Field(min_length=1, max_length=2048)
    waba_id: str = Field(pattern=r"^\d{1,32}$")
    phone_number_id: str = Field(default="", pattern=r"^\d{0,32}$",
                                 description="Vacio con FINISH_ONLY_WABA (se rechaza) o en coexistencia "
                                             "(se toma el unico numero de la WABA)")
    business_id: str | None = Field(default=None, pattern=r"^\d{1,32}$")
    event: Literal["FINISH", "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING", "FINISH_ONLY_WABA"] = "FINISH"
    agent_id: str = Field(description="Agente del cliente que atiende los mensajes")
    client_id: str | None = Field(default=None, description="Solo admin; a un usuario de cliente se le fuerza el suyo")
    pin: str | None = Field(default=None, pattern=r"^\d{6}$",
                            description="PIN de dos pasos del numero; sin el, se genera uno y se guarda cifrado")
    attendance: Literal["agent", "owner"] = Field(
        default="agent", description="Quién atiende el número: agent (responde el agente) u owner (el dueño)")
    show_owner_messages: bool = Field(
        default=False, description="Mensajes muestra lo que el dueño escribe desde la app de WhatsApp Business (coexistencia)")


class WaRegisterIn(BaseModel):
    pin: str | None = Field(default=None, pattern=r"^\d{6}$")


class WaTemplateOut(BaseModel):
    id: str
    name: str
    language: str
    category: str
    status: str
    rejected_reason: str | None = None
    components: list[dict[str, Any]] = []


class WaTemplateButton(BaseModel):
    """URL: abre la pagina (url fija, https). QUICK_REPLY: respuesta rapida; su texto llega
    como mensaje del contacto ("No me interesa" da la baja de las campañas)."""
    type: Literal["URL", "QUICK_REPLY"]
    text: str = Field(min_length=1, max_length=25)
    url: str | None = Field(default=None, max_length=2000)


class WaTemplateIn(BaseModel):
    """Plantilla de texto. Variables posicionales {{1}}, {{2}}... en el cuerpo, con un
    ejemplo por variable (Meta los usa para revisarla). Botones opcionales."""
    name: str = Field(pattern=r"^[a-z0-9_]{1,512}$", description="Minusculas, numeros y _")
    language: str = Field(default="es_AR", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    category: Literal["UTILITY", "MARKETING", "AUTHENTICATION"]
    body: str = Field(min_length=1, max_length=1024)
    examples: list[Annotated[str, Field(max_length=200)]] = Field(default=[], max_length=20)
    header_text: str | None = Field(default=None, max_length=60)
    footer_text: str | None = Field(default=None, max_length=60)
    buttons: list[WaTemplateButton] = Field(default=[], max_length=10)


class WaTemplateEditIn(BaseModel):
    """Edición de una plantilla de texto: reemplaza TODOS los componentes, nunca parcial
    (los que falten se quitan). Nombre e idioma inmutables; categoría solo si no está
    APPROVED. Meta re-revisa: una aprobada editada queda REJECTED si falla (la versión
    anterior no vuelve) y las aprobadas se editan 1 vez por 24 h."""
    category: Literal["UTILITY", "MARKETING", "AUTHENTICATION"] | None = None
    body: str = Field(min_length=1, max_length=1024)
    examples: list[Annotated[str, Field(max_length=200)]] = Field(default=[], max_length=20)
    header_text: str | None = Field(default=None, max_length=60)
    footer_text: str | None = Field(default=None, max_length=60)
    buttons: list[WaTemplateButton] = Field(default=[], max_length=10)


class WaTemplateCreated(BaseModel):
    id: str
    status: str | None = None
    category: str | None = None


class WaSendIn(BaseModel):
    """Envío por API (docs/features/WHATSAPP.md): una plantilla UTILITY aprobada de la cuenta de Meta del cliente
    (`template`, `language` y `params`) o un texto en una cuenta de WhatsApp por QR (`text`, no oficial) a un número."""
    to: str = Field(min_length=1, max_length=32, description="Teléfono: +54 9 11 3671-6644, 11 3671 6644, +34...")
    template: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,512}$",
                                 description="Nombre de la plantilla (cuenta de Meta)")
    language: str = Field(default="es_AR", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    params: list[Annotated[str, Field(min_length=1, max_length=1024)]] = Field(
        default=[], max_length=20, description="Valores de {{1}}..{{n}} del cuerpo, en orden")
    text: str | None = Field(default=None, min_length=1, max_length=4096, description=(
        "Texto para una cuenta de WhatsApp por QR (no oficial): 1 a 4096 caracteres"))

    @model_validator(mode="after")
    def _single_form(self):
        if self.template is not None and self.text is not None:
            raise ValueError("mandá template (cuenta de Meta) o text (cuenta QR), no los dos")
        if self.template is None and self.text is None:
            raise ValueError("indicá template (cuenta de Meta) o text (cuenta QR)")
        return self


class WaSendOut(BaseModel):
    id: str = Field(description="Id del mensaje (GET /messages/{id})")
    wamid: str | None = None
    status: str = Field(description="sent, delivered, read o failed: el del mensaje al responder")
    to: str = Field(description="E.164")
    replayed: bool = Field(default=False, description="true: ya se había enviado con ese Idempotency-Key")


class WaRecipientIn(BaseModel):
    phone: str = Field(min_length=3, max_length=32, examples=["+54 9 351 555-1234", "3515551234"])
    name: str | None = Field(default=None, max_length=128)
    params: list[Annotated[str, Field(max_length=1024)]] = Field(
        default=[], max_length=20, description="Valores de {{1}}, {{2}}... del cuerpo de la plantilla")


class WaRecipientsIn(BaseModel):
    """Contactos por lista o por CSV (o los dos). CSV con encabezado: columna telefono (o
    celular, phone, whatsapp), nombre opcional, y las demas en orden son {{1}}, {{2}}..."""
    recipients: list[WaRecipientIn] = Field(default=[], max_length=10_000)
    csv: str | None = Field(default=None, max_length=900_000)


class WaCampaignIn(WaRecipientsIn):
    account_id: str = Field(description="Numero de WhatsApp que manda la campaña")
    name: str = Field(min_length=1, max_length=128)
    template_name: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,512}$",
                                      description="Plantilla aprobada de la WABA del numero (cuenta de Meta)")
    template_language: str = Field(default="es_AR", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    text: str | None = Field(default=None, min_length=1, max_length=1000, description=(
        "Texto para una cuenta de WhatsApp por QR (no oficial): 1 a 1000 caracteres, con {{1}}..{{n}} seguidas desde 1"))
    agent_id: str | None = Field(default=None, description="Agente que atiende las respuestas; sin el, el del numero")
    rate_per_minute: int = Field(default=20, ge=1, le=600)
    window_start: int = Field(default=9, ge=0, le=23, description="Hora local de inicio (BILLING_TIMEZONE)")
    window_end: int = Field(default=20, ge=1, le=24, description="Hora local de fin, sin incluir")
    param_names: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, max_length=20,
        description="Atributo del contacto que completa cada variable ({{1}} = el primero); un contacto "
                    "sin `params` los toma de ahi")

    @model_validator(mode="after")
    def _single_form(self):
        if self.text is not None and self.template_name is not None:
            raise ValueError("mandá text (cuenta QR) o template_name (cuenta de Meta), no los dos")
        if self.text is None and self.template_name is None:
            raise ValueError("indicá text (cuenta QR) o template_name (plantilla de Meta)")
        return self


class WaCampaignPatch(BaseModel):
    """En borrador o pausada. agent_id null: responde el agente del numero."""
    name: str | None = Field(default=None, min_length=1, max_length=128)
    agent_id: str | None = None
    rate_per_minute: int | None = Field(default=None, ge=1, le=600)
    window_start: int | None = Field(default=None, ge=0, le=23)
    window_end: int | None = Field(default=None, ge=1, le=24)


class WaCampaignStats(BaseModel):
    """sent, delivered y read son acumulativos (uno leido tambien fue entregado y enviado)."""
    total: int
    pending: int
    sent: int
    delivered: int
    read: int
    replied: int
    failed: int
    skipped: int
    opted_out: int = Field(description="Recibieron la campaña y despues pidieron la baja")


class WaCampaignOut(BaseModel):
    id: str
    client_id: str
    client_name: str | None = None
    account_id: str
    display_phone_number: str | None = None
    agent_id: str | None = None
    agent_name: str | None = Field(default=None, description="El de la campaña o, sin uno, el del numero")
    name: str
    template_name: str
    template_language: str
    template_category: str
    template_body: str
    template_params: int
    status: CampaignStatus
    status_reason: str | None = None
    rate_per_minute: int
    window_start: int
    window_end: int
    timezone: str
    stats: WaCampaignStats
    started_at: UTCDateTime | None = None
    finished_at: UTCDateTime | None = None
    created_at: UTCDateTime
    updated_at: UTCDateTime


class WaRecipientSkipped(BaseModel):
    phone: str
    reason: str
    line: int | None = Field(default=None, description="Fila del CSV (la 1 es el encabezado)")


class WaRecipientsAdded(BaseModel):
    added: int
    skipped: list[WaRecipientSkipped]


class WaCampaignCreated(WaRecipientsAdded):
    campaign: WaCampaignOut


class WaRecipientOut(BaseModel):
    id: str
    wa_id: str
    name: str | None = None
    params: list[str]
    status: Literal["pending", "sent", "delivered", "read", "replied", "failed", "skipped"]
    error: dict[str, Any] | None = None
    sent_at: UTCDateTime | None = None
    replied_at: UTCDateTime | None = None
    conversation_id: str | None = None


class WaRecipientPage(BaseModel):
    items: list[WaRecipientOut]
    total: int


class WaOptoutIn(BaseModel):
    phone: str = Field(min_length=3, max_length=32)
    client_id: str | None = Field(default=None, description="Solo admin")


class WaOptoutOut(BaseModel):
    client_id: str
    wa_id: str
    source: Literal["keyword", "manual"]
    created_at: UTCDateTime


# ---------- agentes ----------

class AgentCreate(BaseModel):
    client_id: str | None = Field(
        default=None, description="Obligatorio para un admin; un usuario o API key de cliente crea en el suyo")
    name: str = Field(min_length=1, max_length=128)
    slug: str | None = Field(default=None, pattern=SLUG, description="Sin slug, se arma del nombre")
    description: str = ""
    # La definicion (workflow JSON), la plantilla de partida (GET /agent-templates) o ninguna: en blanco.
    definition: dict[str, Any] | None = None
    template_id: str | None = None
    voice: str | None = Field(default=None, max_length=32,
                              description="Con template_id: la voz del agente (GET /voices); el agente toma su nombre")


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    archived: bool | None = None


class DefinitionIn(BaseModel):
    definition: dict[str, Any]


class ValidationOut(BaseModel):
    valid: bool
    errors: list[dict] = []
    warnings: list[dict] = Field(default_factory=list, description="Avisos del modelo de lenguaje: {path, code, message}")


class PromptIn(BaseModel):
    definition: dict[str, Any] = Field(description="La definición del agente (sin guardar)")
    channel: Literal["voice", "whatsapp", "webchat"] = Field(default="voice", description="Canal de la conversación")
    agent_id: str | None = Field(default=None, description=(
        "Agente al que pertenece la definición: suma las herramientas del cliente que la definición nombra "
        "(`tools`) y `transfer_call` con las áreas de derivación activas del agente. Sin él, solo las "
        "herramientas de la plataforma que no dependen de la cuenta."))


class ModelToolOut(BaseModel):
    """Una herramienta tal como la ve el modelo (function calling)."""
    name: str = Field(examples=["end_call"])
    origin: Literal["platform", "client"] = Field(description="platform: de la plataforma (end_call, "
                                                              "transfer_call, repeat_last_reply); client: del cliente")
    description: str
    parameters: dict[str, Any] = Field(description="JSON Schema de los argumentos")


class PromptOut(BaseModel):
    system: str = Field(description="Prompt de sistema")
    tools: list[ModelToolOut] = Field(default_factory=list, description=(
        "Herramientas que recibe el modelo, en orden: las de la plataforma primero. Con tu propio agente, solo "
        "las de la plataforma."))


class AgentPublished(BaseModel):
    """Donde esta publicado el agente: numeros, link para llamar y chat web (columna "Publicado en")."""
    phone_numbers: list[str] = Field(default_factory=list, description="Numeros que lo atienden (E.164)")
    whatsapp_numbers: list[str] = Field(default_factory=list, description="Numeros de WhatsApp")
    call_link_url: str | None = None
    web_chat: bool = False


class AgentOut(ORM):
    id: str
    client_id: str
    name: str
    slug: str
    description: str
    version: int
    archived: bool
    own_agent: bool = Field(default=False, description="Tu propio agente: contesta el endpoint del cliente "
                                                       "(definition.external)")
    voice: str | None
    # Primer parrafo de "# Objetivo" del prompt (agents/templates.prompt_objective), para elegir el agente en "Probar agentes".
    objective: str = ""
    # URL del link para llamar activo; solo en la lista (GET /agents).
    call_link_url: str | None = None
    # Todo lo que publica al agente (numeros, link y chat web); solo en la lista (GET /agents).
    published: AgentPublished | None = None
    created_at: UTCDateTime
    updated_at: UTCDateTime


class AgentDetail(AgentOut):
    definition: dict[str, Any]
    warnings: list[dict] = Field(default_factory=list,
                                 description="Avisos del modelo de lenguaje de la definición guardada: {path, code, message}")


class AnalysisFieldOut(BaseModel):
    """Un dato del análisis por el que se puede filtrar las conversaciones del agente."""
    name: str
    label: str
    type: Literal["string", "integer", "boolean", "email", "email_or_phone", "choice", "phone"]
    options: list[str]
    current: bool = Field(description="false: solo está en versiones anteriores del agente")


class AgentVersionOut(ORM):
    version: int
    created_at: UTCDateTime
    created_by: str | None
    created_by_email: str | None = None
    definition: dict[str, Any] | None = None


class TemplateOut(BaseModel):
    id: str
    agent: str
    voice: str | None
    objective: str


# ---------- usuarios y API keys ----------

class UserIn(BaseModel):
    email: EmailStr
    name: str = Field(default="", max_length=128)
    password: str = Field(min_length=10, max_length=256)
    role: Literal["admin", "client"]
    client_id: str | None = None
    client_role: Literal["admin", "user"] | None = Field(
        default=None, description="Dentro del cliente; en un usuario client, sin indicarlo, admin")


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, min_length=10, max_length=256)
    active: bool | None = None
    client_role: Literal["admin", "user"] | None = None


class UserOut(ORM):
    id: str
    email: str
    name: str
    role: str
    client_role: str | None = None
    client_id: str | None
    client_name: str | None = None
    phone: str | None = Field(default=None, description="Celular del registro (E.164)")
    phone_verified_at: UTCDateTime | None = Field(default=None, description="Cuando lo verifico por WhatsApp; null = sin verificar")
    active: bool
    created_at: UTCDateTime
    last_login_at: UTCDateTime | None


ApiScope = Literal["calls", "mcp", "mcp_read", "llm", "stt", "tts"]


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scopes: list[ApiScope] = Field(
        default=["calls"], min_length=1,
        description="calls: API de llamadas, agentes y reportes. mcp: servidor MCP (/mcp) para agentes de IA. "
                    "mcp_read: el mismo MCP, solo con las herramientas de lectura. "
                                  "llm, stt, tts: motores de la API de inferencia")


LlmConnectionKind = Literal["openai_compatible", "openrouter", "anthropic"]


class LlmConnectionIn(BaseModel):
    """Conexion a un proveedor de LLM con la clave del cliente (BYOK). La clave no se devuelve nunca."""
    name: str = Field(min_length=1, max_length=64)
    kind: LlmConnectionKind
    base_url: str | None = Field(
        default=None, max_length=255, description="Solo openai_compatible; openrouter y anthropic tienen la suya fija")
    api_key: str = Field(min_length=1, max_length=512)
    default_model: str = Field(default="", max_length=128)


class LlmConnectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=255)
    api_key: str | None = Field(default=None, max_length=512, description="Para rotar la clave")
    default_model: str | None = Field(default=None, max_length=128)


class LlmConnectionTestIn(BaseModel):
    model: str | None = Field(default=None, max_length=128, description="Sin modelo, el de la conexion")
    mode: Literal["llm", "external"] = Field(
        default="llm", description="llm: salida JSON (BYOK). external: el endpoint de un agente propio "
                                   "(un turno en streaming con end_call; docs/features/LLM_CONEXIONES.md)")


class LlmConnectionOut(ORM):
    id: str
    client_id: str
    name: str
    kind: LlmConnectionKind
    base_url: str
    last4: str
    default_model: str
    json_mode: Literal["json_schema", "json_object", "prompt"]
    created_by: str | None
    created_at: UTCDateTime
    last_test_at: UTCDateTime | None
    last_test_ok: bool | None
    last_test_detail: str
    used_by: int = Field(default=0, description="Agentes vigentes que la usan")


# ---------- catalogo de inferencia de Atentina (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina") ----------

InferenceServerKind = Literal["openai_compatible", "openrouter"]
InferenceReasoning = Literal["template", "effort", "none"]
InferenceTask = Literal["chat", "embedding"]
INFERENCE_SLUG = r"^[a-z0-9][a-z0-9._-]{0,63}$"


class InferenceServerIn(BaseModel):
    """Un servidor de inferencia del catalogo (admin). `api_key` no se devuelve nunca: solo sus ultimos 4."""
    name: str = Field(min_length=1, max_length=64)
    kind: InferenceServerKind
    base_url: str | None = Field(
        default=None, max_length=255,
        description="Solo openai_compatible: un host de INFERENCE_INTERNAL_HOSTS o una URL https publica")
    api_key: str | None = Field(
        default=None, max_length=512,
        description="Opcional: sin ella se usa la clave interna (VLLM_API_KEY). Obligatoria en openrouter")
    affinity: bool = Field(default=False, description="Header X-Atentina-Conversation-Id (balanceador propio)")
    retries: int = Field(default=0, ge=0, le=5, description="Reintentos del SDK")
    timeout: float = Field(default=30, gt=0, le=120)


class InferenceServerPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=255)
    api_key: str | None = Field(default=None, max_length=512,
                                description="Para rotarla o quitarla (null/'' vuelve a la clave interna)")
    affinity: bool | None = None
    retries: int | None = Field(default=None, ge=0, le=5)
    timeout: float | None = Field(default=None, gt=0, le=120)
    enabled: bool | None = None


class InferenceServerOut(ORM):
    id: str
    name: str
    kind: InferenceServerKind
    base_url: str
    last4: str
    has_key: bool = Field(description="False: usa la clave interna del .env")
    restricted: bool = Field(
        default=False,
        description="OpenRouter o un host fuera de INFERENCE_INTERNAL_HOSTS: sus modelos son solo para los "
                    "clientes habilitados")
    affinity: bool
    retries: int
    timeout: float
    enabled: bool
    created_at: UTCDateTime
    updated_at: UTCDateTime


class InferenceServerTestOut(BaseModel):
    """La prueba de un servidor: lee los modelos que sirve."""
    ok: bool
    detail: str
    models: list[str] = []


class InferenceServerClientIn(BaseModel):
    """Un cliente habilitado en un servidor restringido. La key del cliente no se devuelve nunca: solo `last4`."""
    api_key: str | None = Field(
        default=None, max_length=512,
        description="Opcional: sin ella usa la key global del servidor. Rotarla es otro PUT")


class InferenceServerClientOut(BaseModel):
    client_id: str
    name: str
    last4: str = Field(description="Los ultimos 4 de su key propia; vacio si usa la global del servidor")
    has_own_key: bool = Field(description="False: usa la key global del servidor")
    created_at: UTCDateTime
    updated_at: UTCDateTime


class InferenceCatalogModelIn(BaseModel):
    slug: str = Field(pattern=INFERENCE_SLUG, description="Inmutable: lo guarda la definicion del agente")
    label: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)
    server_id: str
    model: str = Field(min_length=1, max_length=128, description="El id del modelo en el servidor")
    task: InferenceTask = Field(default="chat",
                                description="chat (conversación) o embedding (base de conocimiento); inmutable")
    provider: OpenRouterProvider | None = Field(
        default=None, description="Enrutado a proveedores de OpenRouter (solo en un servidor openrouter)")
    reasoning: InferenceReasoning = "none"
    params: list[str] = Field(default_factory=list, description="Los parametros que acepta el servidor")
    defaults: dict[str, Any] = Field(default_factory=dict)
    thinking_defaults: dict[str, Any] = Field(default_factory=dict)
    query_prefix: str = Field(default="", max_length=500,
                              description="Prefijo que se antepone solo a la consulta (embeddings; Qwen3-Embedding "
                                          "lo pide)")
    is_default: bool = False
    enabled: bool = True


class InferenceCatalogModelPatch(BaseModel):
    slug: str | None = Field(default=None, description="Inmutable: no se puede cambiar")
    label: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    server_id: str | None = None
    model: str | None = Field(default=None, min_length=1, max_length=128)
    task: InferenceTask | None = Field(default=None, description="Inmutable: no se puede cambiar")
    provider: OpenRouterProvider | None = None
    reasoning: InferenceReasoning | None = None
    params: list[str] | None = None
    defaults: dict[str, Any] | None = None
    thinking_defaults: dict[str, Any] | None = None
    query_prefix: str | None = Field(default=None, max_length=500)
    is_default: bool | None = None
    enabled: bool | None = None


class InferenceIndexOut(BaseModel):
    done: int = Field(description="Entradas y huecos con la huella actual")
    total: int = Field(description="Total de entradas y huecos")


class InferenceReindexPreviewOut(BaseModel):
    entries: int = Field(description="Entradas que quedarían con otra huella")
    gaps: int = Field(description="Huecos que quedarían con otra huella")
    tokens: int = Field(description="Tokens estimados (caracteres / 4)")
    cost_usd: float | None = Field(
        description="Costo estimado con el precio público de OpenRouter; null si no es OpenRouter o no trae precio")


class InferenceCatalogModelOut(ORM):
    id: str
    slug: str
    label: str
    description: str
    server_id: str
    model: str
    task: InferenceTask
    provider: dict[str, Any] | None
    reasoning: InferenceReasoning
    params: list[str]
    defaults: dict[str, Any]
    thinking_defaults: dict[str, Any]
    query_prefix: str
    is_default: bool
    enabled: bool
    last_test_at: UTCDateTime | None
    last_test_ok: bool | None
    last_test_detail: str
    used_by: int = Field(default=0, description="Agentes vigentes que la usan")
    index: InferenceIndexOut | None = Field(
        default=None, description="Avance del reindexado; solo en el default de embeddings")
    created_at: UTCDateTime
    updated_at: UTCDateTime


# ---------- herramientas del cliente y secretos de los agentes (docs/features/HERRAMIENTAS.md) ----------

ToolType = Literal["http", "code"]


class ToolIn(BaseModel):
    """Una herramienta del cliente. El formato de `definition` segun `type` esta en GET /tools/schema y en
    docs/features/HERRAMIENTAS.md."""
    slug: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$",
                      description="Nombre con el que la ve el agente y la referencia la definicion (tools[].tool)")
    type: ToolType
    definition: dict[str, Any] = Field(description="description, messages, response, assign y, segun el "
                                                   "tipo, http {method, url, path, query, headers, body, auth, ...} o "
                                                   "parameters, code, secrets, allowed_hosts, timeout_ms")


class ToolUpdate(BaseModel):
    type: ToolType
    definition: dict[str, Any]


class ToolAgentRef(BaseModel):
    id: str
    slug: str
    name: str


class ToolOut(BaseModel):
    id: str
    slug: str
    type: ToolType
    definition: dict[str, Any]
    revision: int
    secrets: list[str] = Field(description="Secretos que usa (con su credencial): del cliente o de cada agente que "
                                           "la use")
    llm_tool: dict[str, Any] | None = Field(description="Lo que ve el modelo (formato de function calling de OpenAI) "
                                                       "sin la nota de medios")
    media_note: str | None = Field(default=None, description="Nota que se suma al final de la descripcion solo en los "
                                                             "canales que muestran imagenes y videos (WhatsApp y chat "
                                                             "web); null si la herramienta no trae media")
    used_by: list[ToolAgentRef]
    last_test_at: UTCDateTime | None
    last_test_ok: bool | None
    last_test_detail: str
    created_at: UTCDateTime
    updated_at: UTCDateTime


class ToolVersionOut(ORM):
    revision: int
    type: ToolType
    definition: dict[str, Any]
    created_by: str | None
    created_at: UTCDateTime


class ToolTestIn(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict, description="Los argumentos, como los mandaria el agente")
    agent_id: str | None = Field(default=None, description="Usa los secretos propios de ese agente (sin agente, los "
                                                           "del cliente)")
    secrets: dict[str, str] | None = Field(default=None, description="Secretos para esta prueba (no se guardan; "
                                                                     "pisan los del cliente y los del agente)")
    call: dict[str, Any] | None = Field(default=None, description="Datos de llamada de ejemplo: id, channel, mode, "
                                                                  "direction, from, to, phone, summary, messages "
                                                                  "(lista de {role, text, at, person})")
    variables: dict[str, Any] | None = Field(default=None, description="Valores de ejemplo de las variables ({{x}}), "
                                                                       "con las reglas de POST /calls")


class ToolDraftTestIn(ToolTestIn):
    type: ToolType
    definition: dict[str, Any]


class ToolTestMediaOut(BaseModel):
    """Un medio que devolvio la herramienta en la prueba (ToolResult.media): sin URL, solo host y estado."""
    tipo: str = Field(description="imagen o video")
    descripcion: str = ""
    host: str = ""
    bytes: int | None = Field(default=None, description="Tamano del archivo normalizado; null si no se obtuvo")
    estado: str = Field(description="se envía con tu respuesta, no se pudo obtener: <motivo> o estado del canal")


class ToolTestOut(BaseModel):
    ok: bool
    status: int | None = Field(description="HTTP de la API (herramientas http)")
    ms: int
    data: Any = Field(description="El resultado, con los secretos tachados")
    error: str | None
    llm: str = Field(description="Lo que recibe el agente")
    request: dict[str, Any] | None = Field(description="El pedido enviado, con los secretos tachados")
    logs: list[str] = Field(description="console.log del codigo")
    assigned: dict[str, Any]
    media: list[ToolTestMediaOut] = Field(default_factory=list, description=(
        "Imagenes y videos que extrajo la prueba (descargados y validados sin guardar)"))

    @classmethod
    def from_result(cls, result) -> "ToolTestOut":
        return cls(ok=result.ok, status=result.status, ms=result.ms, data=result.data, error=result.error,
                   llm=result.llm, request=result.request, logs=result.logs, assigned=result.assigned,
                   media=result.media)


class ToolTemplateOut(BaseModel):
    code: str
    parameters: dict[str, Any]


class AgentSecretIn(BaseModel):
    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,63}$", description="Mayusculas, numeros y _ (ej. CRM_TOKEN)")
    value: str = Field(min_length=1, max_length=10000, description="No se devuelve nunca")
    description: str = Field(default="", max_length=255)


class AgentSecretPatch(BaseModel):
    value: str | None = Field(default=None, min_length=1, max_length=10000, description="Para reemplazarlo")
    description: str | None = Field(default=None, max_length=255)


class AgentSecretOut(BaseModel):
    name: str
    description: str
    last4: str = Field(description="Ultimos 4 caracteres (vacio si el valor es corto)")
    used_by: list[str] = Field(description="Herramientas del agente que lo piden")
    missing: bool = Field(description="Lo pide una herramienta del agente y no esta ni en el agente ni en el cliente")
    source: Literal["agent", "client"] | None = Field(
        description="agent: propio del agente; client: lo usa del cliente; null: falta")
    overrides: bool = Field(description="Es propio del agente y pisa uno del cliente con el mismo nombre")
    created_at: UTCDateTime | None
    updated_at: UTCDateTime | None


class SecretPromoteOut(BaseModel):
    moved: int = Field(description="Agentes que dejaron de tener su propio valor (tenian el mismo)")


class SecretAgentRef(BaseModel):
    id: str
    name: str


class ClientSecretOut(BaseModel):
    name: str
    description: str
    last4: str = Field(description="Ultimos 4 caracteres (vacio si el valor es corto)")
    missing: bool = Field(description="Lo pide una herramienta o una credencial y no esta cargado")
    used_by: list[str] = Field(description="Herramientas que lo piden")
    credentials: list[str] = Field(description="Credenciales que guardan su valor en este secreto")
    agents: list[SecretAgentRef] = Field(description="Agentes con su propio valor (pisa al del cliente)")
    created_at: UTCDateTime | None
    updated_at: UTCDateTime | None


class CredentialIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$", description="Con el que la usa una herramienta "
                                                                       "(auth.credential)")
    name: str = Field(min_length=1, max_length=120, description="Para reconocerla (ej. API del CRM)")
    description: str = Field(default="", max_length=255)
    auth: dict[str, Any] = Field(description="Tipo (bearer, api_key, basic, oauth2_client_credentials) y sus datos, "
                                             "como `auth` de una herramienta (get_tool_schema); `secret` es el nombre "
                                             "del secreto del cliente con el valor")
    value: str | None = Field(default=None, min_length=1, max_length=10000,
                              description="El token, la key, la clave o el client secret: se guarda en el secreto "
                                          "`auth.secret` del cliente (lo crea o lo reemplaza). Sin value, el secreto "
                                          "ya tiene que existir. No se devuelve nunca")


class CredentialUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=255)
    auth: dict[str, Any]
    value: str | None = Field(default=None, min_length=1, max_length=10000,
                              description="Para reemplazar el valor; sin value queda el que esta")


class CredentialOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    type: str
    auth: dict[str, Any] = Field(description="Sin valores: `secret` es el nombre del secreto")
    secret: str
    secret_set: bool = Field(description="El cliente tiene cargado el secreto")
    used_by: list[str] = Field(description="Herramientas que la usan")
    created_at: UTCDateTime
    updated_at: UTCDateTime


class LlmParamSpec(BaseModel):
    """Un parametro de generacion que ofrece un proveedor (app/llm/params.py)."""
    name: str
    label: str
    type: Literal["number", "int", "bool", "choice"]
    minimum: float | None = None
    maximum: float | None = None
    choices: list[str] = []
    hint: str = ""


class LlmProviderSpec(BaseModel):
    kind: str
    label: str
    params: list[LlmParamSpec]


class LlmModelOut(BaseModel):
    """Un modelo de Atentina que puede usar el cliente (GET /llm/models y `models` de GET /llm/params):
    `llm.stages[].model` y `analysis.llm.model` de la definición. Sin servidor, key ni id del proveedor."""
    slug: str = Field(description="Lo que va en `model` (sin `connection`) y en `analysis.llm.model`")
    label: str
    description: str
    is_default: bool = Field(description="El modelo de la plataforma: contesta sin `llm` y es el respaldo")
    params: list[str] = Field(description="Los parámetros de generación que acepta el modelo (app/llm/params.py)")
    defaults: dict[str, Any] = Field(description="Su generación por defecto; vacío = la decide el servidor")
    thinking_defaults: dict[str, Any] = Field(
        default_factory=dict, description="Su generación por defecto con el razonamiento prendido")


class LlmParamsOut(BaseModel):
    """Catálogo de parámetros para el editor del agente: el de cada proveedor, los del LLM local (su
    configuración; lo que no aparece lo decide el servidor) y los modelos de Atentina que puede usar el cliente."""
    local_model: str
    local_defaults: dict[str, Any]
    providers: list[LlmProviderSpec]
    models: list[LlmModelOut] = Field(default_factory=list)


class OpenRouterProviderOut(BaseModel):
    """Un proveedor que atiende un modelo de OpenRouter (GET /llm/openrouter-providers): `tag` es lo
    que va en `llm.stages[].provider.only` de la definicion (docs/features/LLM_CONEXIONES.md)."""
    tag: str
    provider_name: str
    quantization: str | None = None
    supports_json_schema: bool = Field(description="El endpoint declara structured_outputs (json_schema)")
    supports_tools: bool = Field(description="El endpoint declara tools")


class ApiKeyOut(ORM):
    id: str
    client_id: str
    name: str
    prefix: str
    scopes: list[ApiScope]
    created_at: UTCDateTime
    last_used_at: UTCDateTime | None
    revoked_at: UTCDateTime | None

    @field_validator("scopes", mode="before")
    @classmethod
    def _split_scopes(cls, v):
        return [p for p in v.split(",") if p] if isinstance(v, str) else v


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="Se muestra una sola vez")


# ---------- llamadas ----------

# Pruebas del panel (docs/features/HERRAMIENTAS.md): solo con sesion del panel, ni API key ni MCP.
CALLER_PHONE_DESC = ("Solo pruebas desde el panel: el número de quien llama, simulado (E.164). No se marca; llega a "
                     "las herramientas como {{call.phone}}.")
TEST_WORKFLOWS_DESC = "Solo pruebas desde el panel: corre el pre-call y el post-call del agente."
VARIABLES_DESC = ("Variables de la conversación ({{nombre}} en el prompt, el primer mensaje y las herramientas): objeto "
                  "plano de texto, número o booleano; hasta 30, de hasta 2.000 caracteres. Pisan a los default del "
                  "agente y a los datos del contacto; el pre-call y las herramientas las pisan a ellas. Las del "
                  "sistema (GET /variables/catalog) no se pueden mandar. 422 invalid_variables con el `path` "
                  "variables.<nombre>; un null se ignora.")


class CallIn(BaseModel):
    agent_id: str
    phone: str | None = Field(default=None, description="E.164; sin telefono es una llamada de prueba")
    from_number_id: str | None = Field(default=None, description="Numero del cliente para el caller ID")
    voice: str | None = None
    loadtest: bool = False
    contact_id: str | None = Field(default=None, description="Contacto de la agenda: sin `phone`, marca el suyo, y "
                                                              "sus datos van a la conversacion como en una campaña")
    variables: dict[str, Any] | None = Field(default=None, description=VARIABLES_DESC,
                                             examples=[{"motivo": "Pidió presupuesto", "nombre": "Ana"}])
    caller_phone: str | None = Field(default=None, max_length=32, description=CALLER_PHONE_DESC)
    workflows: bool = Field(default=False, description=TEST_WORKFLOWS_DESC)


class CallStartedOut(BaseModel):
    conversation_id: str
    room: str
    mode: str
    join_url: str | None = None


class CallJoinOut(BaseModel):
    """Para conectarse a una llamada de prueba con el SDK de LiveKit (la pagina del panel)."""
    livekit_url: str
    token: str


class CallHangupOut(BaseModel):
    status: str
    ended_reason: str


class CallAnalyzeOut(BaseModel):
    """Volver a correr el analisis de una conversacion (POST /calls/{id}/analyze)."""
    pending: bool = Field(description="true si la extraccion sigue corriendo en el fondo: al vencer la espera "
                                      "no se cancela, deja su resultado en la conversacion")


# ---------- llamadas directas (docs/features/EQUIPO_TELEFONIA.md) ----------

class DirectCallIn(BaseModel):
    contact_id: str | None = Field(default=None, description="Contacto de la agenda (marca su teléfono)")
    phone: str | None = Field(default=None, description="E.164, sin contacto")
    from_number_id: str | None = Field(default=None, description="Número del cliente para el caller ID; sin él, "
                                                                  "el primero")
    confirm_opted_out: bool = Field(default=False, description="El contacto pidió no recibir llamadas y se llama "
                                                               "igual (queda registrado); sin esto, 409 opted_out")
    user_id: str | None = Field(default=None, description="Por API key o MCP: el usuario del cliente que va a "
                                                          "hablar (abre join_url con su sesión). Desde el panel, "
                                                          "el de la sesión")

    @model_validator(mode="after")
    def _contact_or_phone(self):
        if not self.contact_id and not self.phone:
            raise ValueError("Indicá contact_id o phone")
        return self


class DirectCallOut(BaseModel):
    conversation_id: str
    room: str
    status: str
    livekit_url: str
    token: str | None = Field(default=None, description="Con sesión: el token del usuario para entrar a la room")
    join_url: str | None = Field(default=None, description="Por API key o MCP: la página del panel que entra a "
                                                           "la llamada con la sesión del usuario")


class DirectJoinOut(BaseModel):
    livekit_url: str
    token: str


class PresenceIn(BaseModel):
    available: bool


class PresenceOut(BaseModel):
    available: bool
    last_seen: UTCDateTime | None


class RingingOut(BaseModel):
    conversation_id: str
    phone: str | None
    contact_id: str | None = None
    contact_name: str | None = None
    number_e164: str | None
    number_label: str | None
    started_at: UTCDateTime


class TeamPresenceOut(BaseModel):
    user_id: str
    team_member_id: str | None = None
    name: str
    available: bool = Field(description="Disponible en el panel para atender")
    busy: bool = Field(description="En una llamada")


class DirectCallSettings(BaseModel):
    recording_notice: bool = Field(description="Avisar \"Esta llamada está siendo grabada\" al empezar las "
                                               "llamadas directas (siempre se graban)")


class CallSummary(BaseModel):
    id: str
    client_id: str | None
    client_name: str | None
    agent_id: str | None
    agent_name: str | None
    agent_version: int | None
    workflow_status: str
    created_at: str | None
    contact_name: Any = None
    company: Any = None
    outcome: str | None
    captured: int
    total: int = Field(description="Datos del análisis de la versión con que corrió la conversación")
    mode: str
    phone: str | None
    status: str | None
    duration_seconds: int
    ended_reason: str
    latency_avg: float | None
    via: Literal["whatsapp_qr"] | None = Field(default=None, description="whatsapp_qr: llamada de voz de WhatsApp "
                                                                          "por QR; null, el resto")
    # Llamadas directas (docs/features/EQUIPO_TELEFONIA.md): quien llamo o atendio, quien atiende la entrante y si se
    # llamo a un contacto dado de baja con confirmacion.
    user_id: str | None = None
    user_name: str | None = None
    answered_by: Literal["agent", "team"] | None = None
    opted_out_confirmed: bool = False
    contact_id: str | None = Field(default=None, description="El contacto de la agenda con ese teléfono, si hay "
                                                             "(contact_name, si el agente no lo tomó, es el suyo)")
    # Re-analizarla (POST /calls/{id}/analyze): solo si el agente de esta conversación tiene análisis y no
    # es tu propio agente (external).
    has_analysis: bool = Field(default=False, description="true si se puede volver a correr su análisis "
                                                           "(POST /calls/{id}/analyze)")
    analysis_status: Literal["armed", "pending", "running", "done", "failed"] | None = Field(
        default=None, description="Extracción final de una llamada de voz en la cola de la app: pending o running, "
                                 "está corriendo y los datos todavía no están; failed, se puede volver a correr; "
                                 "null, no corresponde")


class CallPage(BaseModel):
    items: list[CallSummary]
    total: int


class MessageItem(BaseModel):
    id: str
    kind: Literal["chat", "message"] = Field(description="chat: conversación (id = conversation_id); message: saliente")
    direction: Literal["in", "out"]
    type: str = Field(description="chat, team_notice, team_relay, template, app (escrito desde la app) u otro")
    purpose: str | None = Field(description="aviso, complemento, rotacion, acuse, contacto, respuesta, reenvio, "
                                            "campana o seguimiento; null en chats y filas sin detalle")
    created_at: str | None
    client_id: str | None
    client_name: str | None
    wa_id: str
    name: str | None = Field(description="Contacto o persona del equipo")
    business_number: str | None
    status: str = Field(description="chat: active o closed; saliente: sent, delivered, read, failed o not_sent")
    error: dict | None = Field(description="code, subcode y message de Meta, o reason si no llegó a Meta")
    conversation_id: str | None
    agent_name: str | None
    area_name: str | None
    template_name: str | None
    # Re-analizar el chat (POST /calls/{id}/analyze); los salientes van en false/null.
    has_analysis: bool = Field(default=False, description="true si se puede volver a correr su análisis "
                                                           "(POST /calls/{id}/analyze)")
    analysis_status: Literal["armed", "pending", "running", "done", "failed"] | None = Field(
        default=None, description="Extracción final en la cola de la app: pending o running, está corriendo y los "
                                 "datos todavía no están; failed, se puede volver a correr; null, no corresponde")
    agent_version: int | None = Field(default=None, description="Versión del agente con la que corrió el chat")


class MessagePage(BaseModel):
    items: list[MessageItem]
    total: int


class MessageCampaign(BaseModel):
    id: str
    name: str


class MessageDetail(MessageItem):
    detail: dict = Field(description="purpose, area, persona, template {name, language, params}, body, campaña")
    updated_at: str | None
    origin_kind: Literal["call", "chat"] | None = Field(
        description="Qué es conversation_id (la llamada o el chat que originó el mensaje; solo del mismo cliente)")
    campaign: MessageCampaign | None
    reply_conversation_id: str | None = Field(description="Conversación que abrió la respuesta a la campaña")


class CallBulkDeleteIn(BaseModel):
    ids: list[Annotated[str, Field(max_length=36)]] = Field(min_length=1, max_length=500)


class CallBulkDeleteOut(BaseModel):
    deleted: int = Field(description="Cuantas habia de las pedidas; los ids inexistentes se ignoran")


class FieldValue(BaseModel):
    name: str
    label: str
    description: str
    value: Any
    rejected: Any = None


class ConversationVariable(BaseModel):
    """Una variable de la conversación (app/conversation/variables.py): la oculta va enmascarada y las del sistema
    llevan `source: system`."""
    name: str
    value: Any
    source: str
    hidden: bool = False


class TeamOutcome(BaseModel):
    answered: bool | None = Field(description="Si atendió alguien del equipo; null mientras suena")
    person: str | None = Field(default=None, description="Quien atendió en su celular (en el panel, user_name)")
    fallback: Literal["agent", "member", "voicemail", "hangup"] | None = Field(
        default=None, description="Nadie atendió: el respaldo (pasó al agente, llamando a la persona de respaldo, "
                                  "tomó un mensaje o cortó con un aviso); null si no se sabe (llamadas de antes)")


class CallInfo(BaseModel):
    mode: str
    via: Literal["whatsapp_qr"] | None = Field(default=None, description="whatsapp_qr: llamada de voz de WhatsApp "
                                                                          "por QR; null, el resto")
    phone: str | None
    client_number: str | None
    status: str
    ended_reason: str
    error: str
    duration_seconds: int
    latency: dict | None
    created_at: str | None
    started_at: str | None
    ended_at: str | None
    # Llamadas directas (docs/features/EQUIPO_TELEFONIA.md): como en CallSummary.
    user_id: str | None = None
    user_name: str | None = None
    answered_by: Literal["agent", "team"] | None = None
    opted_out_confirmed: bool = False
    # El contacto de la agenda con ese telefono, si hay.
    contact_id: str | None = None
    contact_name: str | None = None
    team: TeamOutcome | None = Field(default=None, description="Entrante al equipo: si atendió alguien y, si "
                                                                 "nadie, el respaldo usado")


class LlmCall(BaseModel):
    """Una llamada al LLM en un turno (conversacion o extraccion), tal cual."""
    kind: str
    input: str
    ms: int | None = None
    reasoning: str | None = None
    output: str | None = None
    # LLM externo (conexion BYOK) o el respaldo que contesto: docs/features/LLM_CONEXIONES.md.
    provider: str | None = None
    model: str | None = None
    fallback_from: str | None = None
    fallback_reason: str | None = None
    # Tu propio agente (definition.external, docs/features/LLM_CONEXIONES.md): ms hasta el primer texto y el error del endpoint.
    first_token_ms: int | None = None
    error: str | None = None
    # Herramienta del cliente (docs/features/HERRAMIENTAS.md): slug, type, revision, ok, status, ms y, si hubo, el pedido
    # (con los secretos tachados) y los logs del codigo.
    tool: dict[str, Any] | None = None
    # Control de un medio de la base de conocimiento (send_media): origen knowledge, entrada y base
    # (docs/features/CONOCIMIENTO.md, Medios).
    origen: str | None = None
    entrada: str | None = None
    base: str | None = None


class MessageOut(BaseModel):
    role: Literal["assistant", "user"]
    text: str
    llm: list[LlmCall] | None = None
    # Herramientas del cliente que usó el turno: [{id, name, arguments, result}], con los textos recortados.
    tools: list[dict[str, Any]] | None = None
    # Ids de las imágenes y videos que devolvió una herramienta en ese turno (conversation_media).
    media: list[str] | None = None
    # WhatsApp: del usuario, transcripcion de una nota de voz; del agente, enviada como nota de voz.
    voice_note: bool = False
    # Llamada con agent.record_audio: numero de su WAV (/calls/{id}/recordings/{n}), uno por mensaje.
    recording: int | None = None
    at: UTCDateTime | None = None
    # Llamada derivada: lo hablado con la persona del equipo lleva el tramo; lo que dijo ella, su nombre.
    handoff_leg: str | None = None
    person: str | None = None
    # WhatsApp con coexistencia: lo escribio el dueno del numero desde la app de WhatsApp Business.
    owner: bool = False
    # Teclas (DTMF) que marco esa parte, tal cual: el texto es "Marcó <dtmf>" (docs/features/EQUIPO_TELEFONIA.md).
    dtmf: str | None = None


class WhatsAppInfo(BaseModel):
    """La conversacion por WhatsApp: contacto, numero del negocio y envios fallidos."""
    wa_id: str
    contact_name: str | None
    business_number: str | None
    account_id: str
    last_user_at: str | None
    closed_at: str | None = Field(default=None, description="Cerrada: el proximo mensaje empieza otra conversacion")
    failed_messages: int
    last_error: dict | None


class ConversationMediaOut(BaseModel):
    """Una imagen o video que devolvio una herramienta en la conversacion (conversation_media)."""
    id: str
    type: Literal["image", "video"] | None = Field(default=None, description="image o video; null si rechazado")
    mime: str | None = None
    caption: str | None = None
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    status: str = Field(description="ok, rechazado, enviado o fallido")
    available: bool = Field(description="true si se puede ver ahora (viva y con archivo)")


class CallDetail(BaseModel):
    id: str
    client_id: str | None
    client_name: str | None
    agent_id: str | None
    agent_name: str | None
    agent_version: int | None
    created_at: str | None
    workflow_status: str
    fields: list[FieldValue]
    # Etiqueta del resultado de plataforma ("Fuera de tema", "Incompleta"); un id viejo de agente, tal cual.
    outcome: str | None
    messages: list[MessageOut]
    media: list[ConversationMediaOut] = Field(default_factory=list, description=(
        "Imagenes y videos que devolvieron las herramientas en la conversacion (con su estado y disponibilidad)"))
    # Del análisis (app/conversation/engine.py): el resumen y las variables de la conversación, en el orden de la
    # definición; las ocultas, enmascaradas.
    summary: str | None = None
    variables: list[ConversationVariable] = []
    # El prompt que vio el LLM en el primer turno, con las variables ya sustituidas (`progress.system_prompt`): null en
    # las conversaciones viejas o de WhatsApp sin renderizar.
    system_prompt: str | None = None
    model_tools: list[ModelToolOut] | None = Field(default=None, description=(
        "Herramientas que vio el modelo en el último turno, las de la plataforma primero; null en las "
        "conversaciones sin turnos o anteriores a este registro"))
    # Numero de cada WAV grabado (agent.record_audio), uno por mensaje, si los hay.
    recordings: list[int] = []
    # Grabacion completa de la llamada (opcion del numero, Asterisk): GET /calls/{id}/recording.
    full_recording: bool = False
    # Re-analizarla (POST /calls/{id}/analyze): solo si el agente de esta conversación tiene análisis y no
    # es tu propio agente (external).
    has_analysis: bool = Field(default=False, description="true si se puede volver a correr su análisis "
                                                          "(POST /calls/{id}/analyze)")
    analysis_status: Literal["armed", "pending", "running", "done", "failed"] | None = Field(
        default=None, description="Extracción final de una llamada de voz en la cola de la app: pending o running, "
                                 "está corriendo y los datos todavía no están; failed, se puede volver a correr; "
                                 "null, no corresponde")
    call: CallInfo | None
    whatsapp: WhatsAppInfo | None = None


# ---------- conversaciones por texto ----------

class ConversationIn(BaseModel):
    agent_id: str
    variables: dict[str, Any] | None = Field(default=None, description=VARIABLES_DESC,
                                             examples=[{"deuda": "125000"}])
    caller_phone: str | None = Field(default=None, max_length=32, description=CALLER_PHONE_DESC)
    workflows: bool = Field(default=False, description=TEST_WORKFLOWS_DESC)


class TurnIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ConversationStateOut(BaseModel):
    conversation_id: str
    agent_id: str
    agent_version: int
    client_id: str | None
    status: Literal["active", "completed"]
    fields: dict[str, Any]
    messages: list[MessageOut]


class ConversationStartOut(BaseModel):
    conversation_id: str
    message: str
    state: ConversationStateOut


class TurnOut(BaseModel):
    message: str
    state: ConversationStateOut
    status: Literal["active", "completed"]


# ---------- variables (app/conversation/variables.py) ----------

class SystemVariableOut(BaseModel):
    name: str = Field(examples=["call.phone"])
    description: str
    example: str = Field(examples=["+5491155550000"])
    applies_to: list[Literal["prompt", "first_message", "analysis", "handoff", "tool"]] = Field(
        description="Dónde se puede usar: prompt, first_message, analysis, handoff (mensajes de derivación) o tool")


class VariableLimitsOut(BaseModel):
    max_variables: int = Field(examples=[30])
    max_value_chars: int = Field(examples=[2000])


class ChannelInstructionsOut(BaseModel):
    """Sugerido de `channels.<canal>.instructions` de la definición."""
    voice: str = Field(examples=["Estás en una llamada telefónica. Tu respuesta se dice en voz alta."])
    whatsapp: str = Field(examples=["Estás conversando por WhatsApp. …"])
    webchat: str = Field(examples=["Estás conversando por el chat de un sitio web. …"])


class VariableDefaultsOut(BaseModel):
    """Textos de la plataforma. `analysis_prompt`: el del extractor cuando `analysis.prompt` está vacío (botones
    "Partir del predeterminado" y "Restaurar el predeterminado"). El resto, los sugeridos de la definición: el valor
    de cada campo cuando falta (`null` o ausente) y el que pone "Restaurar texto sugerido"."""
    analysis_prompt: str = Field(examples=["Sos el extractor de datos de {where}. No hablás con nadie…"])
    channel_instructions: ChannelInstructionsOut
    summary_instructions: str = Field(examples=["En summary, un resumen breve de la conversación: …"])
    handoff_summary_prompt: str = Field(examples=["Resumí la llamada para la persona del equipo que la va a atender, …"])
    repeat_when: str = Field(examples=["Cuando la persona pide que repitas, dice que no escuchó o contesta con una duda"])
    knowledge_when: str = Field(examples=["Cuando te pregunten por algo de la empresa que no está en tus instrucciones…"])
    knowledge_media_when: str = Field(examples=["Cuando la persona pida ver algo, o una foto o un video ayude a responder"])
    gaps_instructions: str = Field(examples=["En knowledge_gaps, las preguntas de la persona sobre la empresa…"])


class ProtocolEntryOut(BaseModel):
    """Un texto fijo de la plataforma que recibe el modelo (app/llm/protocol.py)."""
    key: str = Field(examples=["voice_note_tag"])
    label: str = Field(description="Qué es y dónde va")
    text: str = Field(description="El texto tal como se manda; <entre ángulos>, lo que se completa en cada caso")
    channels: list[Literal["voice", "whatsapp", "webchat"]]


class VariableCatalogOut(BaseModel):
    """Reglas de las variables de usuario ({{nombre}}) y las del sistema."""
    name_pattern: str = Field(examples=["^[a-z][a-z0-9_]{0,63}$"])
    reserved: list[str] = Field(examples=[["channel", "today", "now"]])
    reserved_prefixes: list[str] = Field(examples=[["call.", "agent.", "secrets.", "fields."]])
    limits: VariableLimitsOut
    system: list[SystemVariableOut]
    defaults: VariableDefaultsOut
    protocol: list[ProtocolEntryOut] = Field(description="Textos fijos de la plataforma que recibe el modelo, "
                                                         "además de la definición y las herramientas")


# ---------- voces ----------

class VoiceOut(BaseModel):
    nombre: str
    genero: str
    wer: float | None
    car_s: float | None


class TtsPreviewIn(BaseModel):
    voice: str
    text: str = Field(max_length=settings.tts_preview_max_chars)
    format: Literal["wav", "pcm"] = Field(
        default="wav", description="wav: archivo completo. pcm: crudo (16 bits, mono, 24 kHz) mientras se sintetiza")


# ---------- Estudio: texto a voz y transcripcion (docs/features/ESTUDIO.md) ----------

class StudioSpeechIn(BaseModel):
    text: str = Field(min_length=1, max_length=settings.studio_tts_max_chars)
    voice: str


class StudioItemOut(BaseModel):
    id: str
    kind: Literal["tts", "stt"]
    origin: Literal["studio", "voice_test"]
    status: Literal["queued", "processing", "done", "failed"]
    title: str
    voice: str | None = None
    progress: int
    audio_seconds: float | None = None
    billed_seconds: float = Field(description="Lo que descuenta de los minutos entrantes: reserva, real o 0 si fallo")
    error: str | None = None
    created_at: datetime.datetime
    finished_at: datetime.datetime | None = None
    excerpt: str = Field(description="El comienzo del texto")
    text: str | None = Field(default=None, description="Entrada del TTS o resultado del STT; solo al pedir un elemento")


class StudioItemPage(BaseModel):
    items: list[StudioItemOut]
    total: int


# ---------- link para llamar a un agente (docs/features/LINK_LLAMADA.md) ----------

class CallLinkIn(BaseModel):
    """Textos vacios: el nombre del agente y el del cliente. Topes en null: sin tope propio."""
    display_name: str = Field(default="", max_length=64, description="Nombre que ve quien llama")
    company_name: str = Field(default="", max_length=128, description="Empresa que ve quien llama")
    subtitle: str = Field(default="", max_length=120, description="Debajo de la empresa, ej. 'Turnos y consultas'")
    max_call_seconds: int | None = Field(default=None, ge=30, description="Duracion maxima de cada llamada")
    max_concurrent: int | None = Field(default=None, ge=0, description="Llamadas a la vez por este link")
    daily_minutes: int | None = Field(default=None, ge=0, description="Minutos por dia por este link")
    paused: bool = False


class CallLinkPatch(BaseModel):
    display_name: str | None = Field(default=None, max_length=64)
    company_name: str | None = Field(default=None, max_length=128)
    subtitle: str | None = Field(default=None, max_length=120)
    max_call_seconds: int | None = Field(default=None, ge=30)
    max_concurrent: int | None = Field(default=None, ge=0)
    daily_minutes: int | None = Field(default=None, ge=0)
    paused: bool | None = None


class CallLinkUsageOut(BaseModel):
    calls_today: int
    seconds_today: int
    seconds_month: int


class CallLinkOut(ORM):
    id: str
    agent_id: str
    token: str
    url: str
    display_name: str
    company_name: str
    subtitle: str
    image_url: str | None = Field(description="Imagen de arriba de la pagina (null: la inicial de la empresa)")
    max_call_seconds: int
    max_concurrent: int | None
    daily_minutes: int | None
    paused: bool
    created_at: UTCDateTime
    usage: CallLinkUsageOut


class CallLinkStateOut(BaseModel):
    """El link del agente (null si no tiene) y lo que permite el plan del cliente."""
    link: CallLinkOut | None
    plan_max: int | None = Field(description="Links que incluye el plan (null: sin tope; 0: no incluido)")
    plan_used: int = Field(description="Links activos del cliente")
    enabled: bool = Field(description="El servidor tiene configurada la pagina publica (Turnstile y LiveKit)")
    default_display_name: str
    default_company_name: str


class PublicLinkOut(BaseModel):
    display_name: str
    company_name: str
    subtitle: str
    image_url: str | None
    max_call_seconds: int
    records_audio: bool
    available: bool


class PublicLinkCallIn(BaseModel):
    turnstile_token: str = Field(min_length=1, max_length=2048)


class PublicLinkCallOut(BaseModel):
    livekit_url: str
    token: str
    max_call_seconds: int


# ---------- chat web embebible (docs/features/CHAT_WEB.md) ----------

class WebWidgetIn(BaseModel):
    """Vacio: titulo por defecto el nombre del agente y colores del panel."""
    title: str = Field(default="", max_length=64, description="Titulo del encabezado")
    subtitle: str = Field(default="", max_length=120)
    color: str = Field(default="", description="#rrggbb o vacio (el del panel)")
    position: str = Field(default="right", pattern=r"^(right|left)$", description="Lado de la burbuja")
    privacy_url: str = Field(default="", max_length=500)
    paused: bool = False
    allowed_origins: list[str] = Field(default_factory=list,
                                       description="Dominios donde se puede mostrar (hasta 20)")


class WebWidgetPatch(BaseModel):
    title: str | None = Field(default=None, max_length=64)
    subtitle: str | None = Field(default=None, max_length=120)
    color: str | None = None
    position: str | None = Field(default=None, pattern=r"^(right|left)$")
    privacy_url: str | None = Field(default=None, max_length=500)
    paused: bool | None = None
    allowed_origins: list[str] | None = None


class WebChatUsageItem(BaseModel):
    used: int
    limit: int | None = Field(description="Tope efectivo (null: sin tope; 0: no incluido)")


class WebChatUsageOut(BaseModel):
    """Consumo del chat web del cliente (services/web_chat_usage.py)."""
    widgets: WebChatUsageItem
    conversations: WebChatUsageItem
    turns: WebChatUsageItem
    active: WebChatUsageItem


class WebWidgetOut(ORM):
    id: str
    agent_id: str
    token: str
    script_url: str = Field(description="El <script> que se pega en el sitio")
    snippet: str
    page_url: str
    test_url: str
    image_url: str | None
    title: str
    subtitle: str
    color: str
    position: str
    privacy_url: str
    paused: bool
    allowed_origins: list[str]
    last_seen_host: str | None
    last_seen_at: UTCDateTime | None
    created_at: UTCDateTime


class WebWidgetStateOut(BaseModel):
    """El widget del agente (null si no tiene) y lo que permite el plan."""
    widget: WebWidgetOut | None
    plan_max: int | None = Field(description="Widgets que incluye el plan (null: sin tope; 0: no incluido)")
    plan_used: int = Field(description="Widgets activos del cliente")
    enabled: bool = Field(description="El servidor tiene Turnstile configurado")
    default_title: str
    usage: WebChatUsageOut


class PublicWebWidgetOut(BaseModel):
    """Lo que muestra la pagina publica del chat (sin la sesion del visitante)."""
    title: str
    subtitle: str
    image_url: str | None
    color: str
    position: str
    opening: str
    privacy_url: str
    allowed_origins: list[str]
    available: bool


class WebChatSessionIn(BaseModel):
    turnstile_token: str = Field(min_length=1, max_length=2048)
    site: str = Field(default="", max_length=500, description="Origen del sitio donde esta embebido el widget")
    page_url: str = Field(default="", max_length=500, description="Pagina donde se abrio (sin query ni hash)")


class WebChatSessionOut(BaseModel):
    session_token: str = Field(description="JWT del visitante (Authorization: Bearer)")
    expires_in: int = Field(description="Segundos de validez de la sesion")
    opening: str = Field(default="", description="La apertura guardada (el primer mensaje del agente); vacia sin apertura")


class WebChatMessageIn(BaseModel):
    text: str = Field(max_length=10000, description="Hasta 1000 caracteres (lo valida el servicio)")


class WebChatMediaOut(BaseModel):
    """Un medio de un mensaje en la transcripcion publica del chat web."""
    type: Literal["image", "video"] = Field(description="image o video")
    url: str | None = Field(default=None, description="URL firmada; null si no esta disponible")
    caption: str | None = None
    available: bool = Field(default=True, description="false si vencio o falta el archivo")


class WebChatMessageOut(BaseModel):
    role: str
    text: str
    at: str | None
    media: list[WebChatMediaOut] = Field(default_factory=list, description=(
        "Imagenes y videos que devolvio una herramienta en ese mensaje del agente"))


class WebChatTranscriptOut(BaseModel):
    messages: list[WebChatMessageOut]
    closed: bool
    busy: bool


class WebChatItem(BaseModel):
    """Una conversación del chat web en el panel (docs/features/CHAT_WEB.md, "Panel: Chat web")."""
    id: str = Field(description="ID de la conversación")
    client_id: str | None
    client_name: str | None
    agent_id: str | None
    agent_name: str | None
    site_host: str | None = Field(description="Sitio del cliente donde se abrió")
    started_at: str | None
    last_message_at: str | None = Field(description="Último mensaje del visitante")
    turns: int
    duration_seconds: int = Field(description="Del inicio al último mensaje del visitante")
    status: Literal["active", "idle", "closed"] = Field(
        description="active: en curso (mensaje en 5 min); idle: abierta sin mensajes; closed: cerrada")
    conversion: str | None = Field(description="complete, partial o empty (los datos que tomó el agente)")
    # Re-analizarlo (POST /calls/{id}/analyze): solo si el agente tiene análisis y no es tu propio agente.
    has_analysis: bool = Field(default=False, description="true si se puede volver a correr su análisis "
                                                           "(POST /calls/{id}/analyze)")
    analysis_status: Literal["armed", "pending", "running", "done", "failed"] | None = Field(
        default=None, description="Extracción final en la cola de la app: pending o running, está corriendo y los "
                                 "datos todavía no están; failed, se puede volver a correr; null, no corresponde")


class WebChatPage(BaseModel):
    items: list[WebChatItem]
    total: int


class WebChatDetail(WebChatItem):
    agent_version: int | None
    page_url: str
    close_reason: str | None = Field(description="idle, limit o widget_off")
    messages: list[MessageOut] = Field(description="Con las trazas del LLM; es la vista privada")
    media: list[ConversationMediaOut] = Field(default_factory=list, description=(
        "Imagenes y videos que devolvieron las herramientas en la conversacion"))
    fields: list[FieldValue]
    outcome: str | None = None
    summary: str | None = None
    post_call_status: Literal["armed", "pending", "running", "done", "failed"] | None = Field(
        default=None, description="Post-call del agente; null si no corresponde")
    post_call_note: str | None = None


# ---------- demo de la landing ----------

class DemoSessionIn(BaseModel):
    turnstile_token: str = Field(min_length=1, max_length=2048)


class DemoSessionOut(BaseModel):
    token: str
    expires_in: int


class DemoCallIn(BaseModel):
    agent: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", max_length=64)
    voice: str | None = Field(default=None, max_length=32)


class DemoCallOut(BaseModel):
    conversation_id: str
    room: str
    livekit_url: str
    token: str
    max_duration_seconds: int
    result_token: str


class DemoField(BaseModel):
    name: str
    label: str
    type: str
    value: Any


class DemoMessage(BaseModel):
    role: Literal["assistant", "user"]
    text: str


class DemoCallResult(BaseModel):
    final: bool
    status: str
    ended_reason: str
    duration_seconds: int
    agent_name: str
    completed: bool
    fields: list[DemoField]
    messages: list[DemoMessage]


class DemoTtsIn(BaseModel):
    voice: str = Field(max_length=32)
    text: str = Field(min_length=1, max_length=settings.tts_preview_max_chars)
    format: Literal["wav", "pcm"] = Field(
        default="wav", description="wav: archivo completo. pcm: crudo (16 bits, mono, 24 kHz) mientras se sintetiza")


class DemoContactIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=120)
    company: str = Field(default="", max_length=120)
    email: EmailStr | None = None
    phone: str = Field(default="", max_length=40, pattern=r"^$|^[0-9+()\- ]{6,40}$")
    message: str = Field(default="", max_length=2000)
    page: str = Field(default="", max_length=64, pattern=r"^$|^/[a-z0-9/_-]*$")
    # Trampa para bots: el campo esta oculto en el formulario. Con valor, se responde 204 sin guardar.
    website: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def email_or_phone(self):
        if not self.email and not self.phone:
            raise ValueError("Dejanos un email o un teléfono para contactarte")
        return self


class SignupIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    company: str = Field(min_length=1, max_length=120, description="Nombre de la empresa (el del cliente)")
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    phone: str = Field(default="", max_length=40, pattern=r"^$|^[0-9+()\- ]{6,40}$",
                       description="Celular (Argentina sin código de país o internacional con +): la llamada de "
                                   "prueba al celular va a este número, después de verificarlo")
    turnstile_token: str = Field(min_length=1, max_length=2048)
    # Plan elegido en la landing (nombre del tier). Pago y con Mercado Pago: `card_token_id` (campos
    # seguros de Mercado Pago, paso 2 del formulario) y la cuenta se crea solo si MP aprueba la tarjeta.
    plan: str = Field(default="", max_length=64, pattern=r"^[\w .-]*$")
    card_token_id: str | None = Field(default=None, max_length=128)
    # Casilla de las condiciones y las versiones que mostro el formulario (409 terms_outdated si ya no son las
    # vigentes: GET /legal).
    accept_terms: bool = False
    terms_version: str = Field(default="", max_length=16)
    privacy_version: str = Field(default="", max_length=16)
    # Trampa para bots, como en /contact.
    website: str = Field(default="", max_length=200)


ConsumerRequestKind = Literal["revocation", "cancellation"]
ConsumerRequestStatus = Literal["open", "done", "rejected"]


class ConsumerRequestIn(BaseModel):
    """Boton de arrepentimiento (`revocation`) o de baja (`cancellation`) de la landing, sin cuenta."""
    model_config = ConfigDict(str_strip_whitespace=True)

    kind: ConsumerRequestKind
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    company: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=2000)
    turnstile_token: str = Field(min_length=1, max_length=2048)
    website: str = Field(default="", max_length=200)   # trampa para bots


class ConsumerRequestCreated(BaseModel):
    code: str = Field(description="Codigo de tramite, que tambien sale por mail")


class ConsumerRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: datetime.datetime
    kind: ConsumerRequestKind
    code: str
    name: str
    email: str
    company: str
    message: str
    client_id: str | None
    status: ConsumerRequestStatus
    resolution: str
    resolved_at: datetime.datetime | None
    email_status: str


class ConsumerRequestPatch(BaseModel):
    status: ConsumerRequestStatus
    resolution: str = Field(default="", max_length=2000, description="Que se hizo (baja, devolucion, motivo)")


class SignupCheckIn(BaseModel):
    email: EmailStr


class PublicPlanOut(BaseModel):
    id: str
    name: str
    price_ars: int


class PublicPlansOut(BaseModel):
    """Planes con precio que se contratan en el registro. `mp_public_key`: si viene, los pagos se pagan con
    tarjeta en el registro (campos seguros de Mercado Pago)."""
    mp_public_key: str | None
    plans: list[PublicPlanOut]


class SignupOut(BaseModel):
    continue_url: str = Field(description="Link de un solo uso (10 min) que abre la sesion en el dashboard")


class HandoffIn(BaseModel):
    token: str = Field(min_length=10, max_length=2048)


class SessionSwitchIn(BaseModel):
    target: Literal["phone", "panel"] = Field(description="phone: la app del teléfono; panel: el Teléfono del equipo")


class SessionSwitchOut(BaseModel):
    url: str = Field(description="A dónde ir: con el pase de sesión de un solo uso (#sesion=) si es otro host")


class SessionRedeemIn(BaseModel):
    token: str = Field(min_length=10, max_length=2048)


# ---------- cobro de los planes (docs/features/COBROS.md) ----------

TaxCondition = Literal["ri", "monotributo", "exento", "cf"]
SubscriptionStatus = Literal["pending", "active", "past_due", "canceled"]
PaymentMethod = Literal["transfer", "mercadopago"]


class PlanOut(ORM):
    """Un tier publico, como se ofrece en la pantalla Plan."""
    id: str
    name: str
    description: str
    price_ars: int
    max_concurrent_calls: int | None
    unified_minutes: bool = True
    call_minutes: int | None = None
    inbound_minutes: int | None
    outbound_minutes: int | None
    max_phone_numbers: int | None
    api_rate_limit: int | None
    # Minutos de síntesis y de transcripción (API y Estudio; None = sin tope, 0 = no incluido).
    api_tts_minutes: int | None = None
    api_stt_minutes: int | None = None
    # Campañas y agenda (None = sin tope, 0 = no incluido).
    campaign_channels: list[CampaignChannel] = []
    max_campaigns_per_month: int | None = None
    max_campaign_contacts: int | None = None
    max_campaign_concurrency: int | None = None
    max_contacts: int | None = None
    max_call_links: int | None = None
    max_team_members: int | None = None
    max_tools: int | None = None
    code_tools: bool = False
    campaign_followup: bool = False
    # Chat web embebible (None = sin tope, 0 = no incluido).
    max_web_widgets: int | None = None
    web_chat_conversations_month: int | None = None
    web_chat_max_concurrent: int | None = None
    web_chat_turns_month: int | None = None


class SubscriptionOut(BaseModel):
    id: str
    tier: TierBrief
    pending_tier: TierBrief | None
    method: PaymentMethod
    status: SubscriptionStatus
    current_period_end: datetime.date | None
    grace_until: datetime.date | None
    cancel_at_period_end: bool
    amount_due: int = Field(description="Lo que se cobra en el proximo periodo, en pesos")
    created_at: UTCDateTime


class FiscalIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    legal_name: str = Field(min_length=1, max_length=128, description="Razon social o nombre y apellido")
    tax_id: str = Field(pattern=r"^\d{11}$", description="CUIT o CUIL, 11 digitos sin guiones")
    tax_condition: TaxCondition

    @field_validator("tax_id", mode="before")
    @classmethod
    def _digits(cls, v):
        return "".join(ch for ch in v if ch.isdigit()) if isinstance(v, str) else v


class FiscalOut(BaseModel):
    legal_name: str
    tax_id: str
    tax_condition: TaxCondition | Literal[""]


class BankRow(BaseModel):
    label: str
    value: str


class PaymentOut(BaseModel):
    id: str
    client_id: str
    client_name: str = ""
    tier_name: str | None
    method: PaymentMethod
    status: Literal["approved", "rejected", "refunded"]
    amount_ars: int
    paid_on: datetime.date
    period_end: datetime.date | None
    note: str
    invoiced_at: UTCDateTime | None
    recorded_by_email: str | None = None
    # Para facturar (vista de admin).
    legal_name: str = ""
    tax_id: str = ""
    tax_condition: str = ""


class BillingOut(BaseModel):
    """Plan y cobro de un cliente: lo que muestra la pantalla Plan."""
    tier: TierBrief
    tier_price_ars: int | None
    subscription: SubscriptionOut | None
    plans: list[PlanOut]
    methods: list[PaymentMethod] = Field(description="Medios de pago disponibles")
    mp_public_key: str | None = Field(default=None, description="Public key de Mercado Pago para el formulario de tarjeta")
    fiscal: FiscalOut
    bank: list[BankRow] = Field(description="Datos para la transferencia")
    support_email: str
    payments: list[PaymentOut]
    suspended_numbers: list[str]


class SubscribeIn(BaseModel):
    """transfer: queda pedido hasta el pago. mercadopago: sin plan pago, `card_token_id` (campos seguros de
    Mercado Pago) crea el debito automatico y cobra el primer mes; con uno activo, cambia el plan (sin tarjeta)."""
    tier_id: str
    method: PaymentMethod = "transfer"
    card_token_id: str | None = Field(default=None, max_length=128)


class PaymentIn(BaseModel):
    """Pago por transferencia confirmado por un admin."""
    tier_id: str
    amount_ars: int = Field(ge=0)
    paid_on: datetime.date
    note: str = Field(default="", max_length=255)


class PaymentPatch(BaseModel):
    invoiced: bool


class SubscriptionRowOut(SubscriptionOut):
    """Una suscripcion en la vista Cobros (admin)."""
    client_id: str
    client_name: str


# ---------- API de inferencia (LLM, STT, TTS) ----------

class ChatCompletionIn(BaseModel):
    """Compatible con OpenAI. `model` se acepta (los SDK lo piden) pero lo fija la plataforma."""
    model: str | None = None
    messages: list[dict[str, Any]] = Field(min_length=1)
    stream: bool = False
    max_tokens: int | None = Field(default=None, ge=1)
    max_completion_tokens: int | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    stop: str | list[str] | None = None
    seed: int | None = None
    presence_penalty: float | None = Field(default=None, ge=-2, le=2)
    frequency_penalty: float | None = Field(default=None, ge=-2, le=2)
    response_format: dict[str, Any] | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    n: int | None = Field(default=None, description="Solo 1")


class SpeechIn(BaseModel):
    model: str | None = None
    input: str = Field(min_length=1, description="Texto a sintetizar (hasta INFERENCE_TTS_MAX_CHARS)")
    voice: str = Field(description="Una de GET /inference/voices")
    response_format: Literal["wav", "pcm"] | None = Field(
        default=None,
        description="wav (default): archivo completo. pcm: 24 kHz, mono, 16 bits, a medida que se sintetiza")
    stream_format: Literal["audio", "sse"] = Field(
        default="audio", description="audio: los bytes. sse: eventos speech.audio.delta/done (solo con pcm)")


class InferenceModelOut(BaseModel):
    id: str
    object: str = "model"
    owned_by: str
    engine: Literal["llm", "stt", "tts"]


class InferenceModelsOut(BaseModel):
    object: str = "list"
    data: list[InferenceModelOut]


class MeterOut(BaseModel):
    used: float
    limit: int | None = Field(description="None: ilimitado; 0: no incluido en el plan")
    remaining: float | None


class InferenceRequestsOut(BaseModel):
    llm: int
    stt: int
    tts: int


class InferenceKeyUsageOut(BaseModel):
    key_id: str
    name: str
    prefix: str
    revoked: bool
    scopes: list[str]
    requests: InferenceRequestsOut
    llm_input_tokens: int
    llm_output_tokens: int
    tts_minutes: float
    stt_minutes: float


class InferenceStudioUsageOut(BaseModel):
    """Lo del Estudio (Texto a voz y Transcribir), que descuenta de los mismos cupos y no tiene key."""
    tts_minutes: float
    stt_minutes: float


class InferenceUsageOut(BaseModel):
    """Consumo del mes de la API de inferencia contra los limites del tier. `tts_minutes` y `stt_minutes` suman
    las keys y el Estudio (`studio`)."""
    month: str
    period_start: datetime.date
    period_end: datetime.date = Field(description="Exclusivo")
    rate_limit: int | None = Field(description="Pedidos por minuto; None: ilimitado")
    llm_input_tokens: MeterOut
    llm_output_tokens: MeterOut
    tts_minutes: MeterOut
    stt_minutes: MeterOut
    requests: InferenceRequestsOut
    keys: list[InferenceKeyUsageOut]
    studio: InferenceStudioUsageOut


# ---------- contactos (agenda del cliente, docs/features/CAMPANAS.md) ----------

OptoutChannel = Literal["whatsapp", "voice", "all"]
ContactSource = Literal["manual", "csv", "api", "campaign", "inbound"]


class ContactIn(BaseModel):
    """El telefono es lo unico obligatorio: E.164 o como se escribe (351 555-1234, +54 9 351 555-1234)."""
    phone: str = Field(min_length=3, max_length=32, examples=["+54 9 351 555-1234", "3515551234"])
    name: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=254)
    notes: str | None = Field(default=None, max_length=2000, description="Nota libre sobre el contacto")


class ContactImportIn(BaseModel):
    """CSV con encabezado: columna telefono (o celular, phone, whatsapp); nombre, email
    y notas opcionales; las demas columnas se ignoran (en una campaña de voz son variables de la llamada)."""
    csv: str = Field(min_length=1, max_length=900_000)


class ContactPatch(BaseModel):
    """Solo los campos enviados, que reemplazan a los anteriores; el telefono no se cambia."""
    name: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=254)
    notes: str | None = Field(default=None, max_length=2000)


class ContactOut(ORM):
    id: str
    client_id: str
    phone: str
    name: str | None
    email: str | None
    notes: str | None
    source: ContactSource
    archived_at: UTCDateTime | None
    created_at: UTCDateTime
    updated_at: UTCDateTime


class ContactPage(BaseModel):
    items: list[ContactOut]
    total: int


class ContactRejected(BaseModel):
    phone: str
    reason: str
    line: int | None = Field(default=None, description="Fila del CSV (la 1 es el encabezado)")


class ContactsUpsertOut(BaseModel):
    created: int
    updated: int
    archived: int = Field(description="De los actualizados, cuantos estan archivados (no se desarchivan solos)")
    invalid: list[ContactRejected]
    contacts: list[ContactOut] = Field(description="Los creados y actualizados")


class ContactsArchiveIn(BaseModel):
    contact_ids: list[str] = Field(min_length=1, max_length=10_000)


class ContactsArchiveOut(BaseModel):
    archived: int


class ContactOptoutIn(BaseModel):
    phone: str = Field(min_length=3, max_length=32)
    channel: OptoutChannel = Field(default="all", description="Canal que no se contacta; all: todos")


class ContactOptoutOut(BaseModel):
    client_id: str
    phone: str
    channel: OptoutChannel
    source: Literal["keyword", "outcome", "manual"]
    created_at: UTCDateTime


class BlockedNumberIn(BaseModel):
    phone: str = Field(min_length=3, max_length=32)
    note: str = Field(default="", max_length=500, description="Por qué se bloqueó (para el equipo)")


class BlockedNumberOut(BaseModel):
    client_id: str
    phone: str
    note: str
    created_at: UTCDateTime


# ---------- campañas (WhatsApp y voz, docs/features/CAMPANAS.md) ----------

CampaignContactStatus = Literal["pending", "in_progress", "retry", "done", "failed", "skipped"]
VoiceResult = Literal["answered", "no_answer", "busy", "voicemail", "invalid", "rejected", "failed"]


CampaignPurpose = Literal["comercial", "cobranza", "turnos", "aviso"]
FollowupResult = Literal["no_answer", "busy", "voicemail", "invalid", "rejected", "failed"]


class FollowupIn(BaseModel):
    """Seguimiento por WhatsApp de una campaña de voz: a quien termino sin atender (`after`) se le manda esta
    plantilla (cuenta de Meta) o texto (cuenta QR) despues del ultimo intento. Su respuesta abre la conversacion con
    `agent_id` o, sin el, el agente de la campaña. Lo incluye el plan (`campaign_followup`)."""
    after: list[FollowupResult] = Field(default=["no_answer", "busy", "voicemail"], min_length=1, max_length=6,
                                        description="Resultados finales de la llamada que disparan el seguimiento")
    account_id: str = Field(description="Numero de WhatsApp del cliente que manda la plantilla")
    template_name: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,512}$",
                                      description="Plantilla aprobada de ese numero (cuenta de Meta)")
    template_language: str = Field(default="es_AR", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    text: str | None = Field(default=None, min_length=1, max_length=1000, description=(
        "Texto para una cuenta de WhatsApp por QR (no oficial): 1 a 1000 caracteres, con {{1}}..{{n}} seguidas desde 1"))
    params: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default=[], max_length=20, description="Dato del contacto que completa cada variable ({{1}}, {{2}}...)")
    agent_id: str | None = Field(default=None, description="Quien atiende las respuestas; sin el, el agente de la campaña")

    @model_validator(mode="after")
    def _single_form(self):
        if self.text is not None and self.template_name is not None:
            raise ValueError("mandá text (cuenta QR) o template_name (cuenta de Meta), no los dos")
        if self.text is None and self.template_name is None:
            raise ValueError("indicá text (cuenta QR) o template_name (plantilla de Meta)")
        return self


class CampaignStartIn(BaseModel):
    """Cuerpo opcional de start y resume."""
    no_call_registry_checked: bool = Field(
        default=False, description="Una campaña comercial se inicia confirmando que la lista se filtro contra el Registro No Llame")


class CampaignContactIn(ContactIn):
    """Un contacto de la campaña de voz, con sus datos para la llamada."""
    variables: dict[str, Any] | None = Field(
        default=None, examples=[{"deuda": "125000"}],
        description="Solo voz: valores de {{nombre}} para la llamada de este contacto (hasta 30, texto, numero o "
                    "booleano, 2.000 caracteres). No se guardan en la agenda; nombre, telefono, email y params no se pisan")


class CampaignContactsIn(BaseModel):
    """Los contactos de la campaña, de una o varias fuentes a la vez. Los de `contacts` y `csv` tambien
    se cargan en la agenda (upsert por telefono). Los archivados, repetidos y dados de baja no entran:
    vuelven en `skipped`. En voz, las columnas del `csv` que no son telefono, nombre, email ni notas son
    variables de la llamada: el encabezado es el nombre (`Deuda Total` es `{{deuda_total}}`), hasta 30
    columnas y 2.000 caracteres por celda."""
    contact_ids: list[str] = Field(default=[], max_length=10_000, description="Contactos de la agenda")
    contacts: list[CampaignContactIn] = Field(default=[], max_length=10_000, description="Contactos nuevos o a actualizar")
    csv: str | None = Field(default=None, max_length=900_000, description="CSV de contactos: como /contacts/import")
    recipients: list[WaRecipientIn] = Field(
        default=[], max_length=10_000,
        description="Solo WhatsApp: contactos con los valores de {{1}}, {{2}}... de la plantilla en orden")


class CampaignIn(CampaignContactsIn):
    """channel whatsapp: account_id y template_name (la plantilla aprobada de Meta) o text (cuenta QR);
    `param_names` dice que dato de cada contacto completa {{1}}, {{2}}... (["nombre", "deuda"]). channel
    voice: agent_id y, opcional, from_number_id, voice, concurrency (1: de a uno) y reintentos."""
    channel: CampaignChannel
    name: str = Field(min_length=1, max_length=128)
    client_id: str | None = Field(default=None, description="Solo admin, en voz (en WhatsApp sale del numero)")
    agent_id: str | None = Field(default=None, description="Voz: obligatorio. WhatsApp: quien atiende las respuestas; sin el, el del numero")
    rate_per_minute: int = Field(default=20, ge=1, le=600, description="Envios o arranques de llamada por minuto")
    window_start: int = Field(default=9, ge=0, le=23, description="Hora local de inicio (BILLING_TIMEZONE)")
    window_end: int = Field(default=20, ge=1, le=24, description="Hora local de fin, sin incluir")
    weekdays: list[int] | None = Field(default=None, max_length=7, description="Dias permitidos, 0 lunes a 6 domingo; null: todos")
    starts_at: datetime.datetime | None = Field(default=None, description="No arranca antes de esta fecha")
    ends_at: datetime.datetime | None = Field(default=None, description="Termina pasada esta fecha")
    start: bool = Field(default=False, description="Iniciarla de una vez, con los contactos del mismo pedido")
    purpose: CampaignPurpose | None = Field(
        default=None, description="comercial, cobranza, turnos o aviso. La comercial se inicia confirmando el Registro No Llame")
    no_call_registry_checked: bool = Field(default=False, description="Con `start`: la confirmacion del Registro No Llame")
    callback_url: str | None = Field(
        default=None, max_length=512, description="Webhook: un POST firmado por cada contacto que termina y otro al terminar la campaña")
    callback_secret: str | None = Field(
        default=None, min_length=16, max_length=128, description="Firma del webhook (HMAC-SHA256). Sin el, se genera uno y se muestra una sola vez")
    # WhatsApp.
    account_id: str | None = Field(default=None, description="WhatsApp: numero que manda la campaña")
    template_name: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,512}$", description="WhatsApp: plantilla aprobada de la WABA del numero (cuenta de Meta)")
    template_language: str = Field(default="es_AR", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    text: str | None = Field(default=None, min_length=1, max_length=1000, description=(
        "WhatsApp: texto de la campaña para una cuenta por QR (no oficial): 1 a 1000 caracteres, con "
        "{{1}}..{{n}} seguidas desde 1"))
    param_names: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, max_length=20, description="WhatsApp: dato del contacto (nombre, telefono o email) de cada variable de la plantilla")
    # Voz.
    from_number_id: str | None = Field(default=None, description="Voz: numero del cliente que se muestra al llamar")
    voice: str | None = Field(default=None, max_length=64, description="Voz: voz del TTS; sin ella, la del agente")
    concurrency: int = Field(default=1, ge=1, le=100, description="Voz: llamadas simultaneas. 1: secuencial")
    max_attempts: int | None = Field(default=None, ge=1, le=10, description="Voz: intentos por contacto (default 3)")
    retry_minutes: int | None = Field(default=None, ge=1, le=10_080, description="Voz: minutos entre intentos (default 60)")
    retry_on: list[VoiceResult] | None = Field(default=None, description="Voz: resultados que se reintentan (default no_answer, busy, voicemail, failed)")
    followup: FollowupIn | None = Field(default=None, description="Voz: seguimiento por WhatsApp a quien no atendio; sin el, apagado")

    @model_validator(mode="after")
    def _single_form(self):
        if self.text is not None and self.template_name is not None:
            raise ValueError("mandá text (cuenta QR) o template_name (cuenta de Meta), no los dos")
        if self.channel == "whatsapp" and self.text is None and self.template_name is None:
            raise ValueError("indicá text (cuenta QR) o template_name (plantilla de Meta)")
        if self.channel != "whatsapp" and self.text is not None:
            raise ValueError("text es solo de las campañas de WhatsApp")
        return self


class CampaignPatch(BaseModel):
    """Solo los campos enviados, en una campaña que no termino. agent_id null en WhatsApp: el agente del numero."""
    name: str | None = Field(default=None, min_length=1, max_length=128)
    agent_id: str | None = None
    rate_per_minute: int | None = Field(default=None, ge=1, le=600)
    window_start: int | None = Field(default=None, ge=0, le=23)
    window_end: int | None = Field(default=None, ge=1, le=24)
    weekdays: list[int] | None = Field(default=None, max_length=7)
    starts_at: datetime.datetime | None = None
    ends_at: datetime.datetime | None = None
    from_number_id: str | None = None
    voice: str | None = Field(default=None, max_length=64)
    concurrency: int | None = Field(default=None, ge=1, le=100)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    retry_minutes: int | None = Field(default=None, ge=1, le=10_080)
    retry_on: list[VoiceResult] | None = None
    purpose: CampaignPurpose | None = Field(default=None, description="null: sin finalidad. Cambiarla pide la campaña pausada")
    followup: FollowupIn | None = Field(default=None, description="Voz. null: apaga el seguimiento")
    callback_url: str | None = Field(default=None, max_length=512, description="null: apaga el webhook")
    callback_secret: str | None = Field(default=None, min_length=16, max_length=128, description="Rota la firma del webhook")


class CampaignProgress(BaseModel):
    pending: int
    in_progress: int
    retry: int
    done: int
    failed: int
    skipped: int


class CampaignOut(BaseModel):
    """La campaña y su avance (el polling: GET /campaigns/{id}). `results`: en voz, contactos por
    resultado de la llamada; en WhatsApp, sent, delivered, read y replied (acumulativos: uno leido
    tambien fue entregado y enviado)."""
    id: str
    client_id: str
    client_name: str | None = None
    channel: CampaignChannel
    name: str
    agent_id: str | None = None
    agent_name: str | None = Field(default=None, description="El de la campaña o, sin uno en WhatsApp, el del numero")
    status: CampaignStatus
    status_reason: str | None = None
    in_window: bool = Field(description="Si ahora cae en el horario y los dias permitidos")
    rate_per_minute: int
    window_start: int
    window_end: int
    weekdays: list[int] | None = None
    timezone: str
    starts_at: UTCDateTime | None = None
    ends_at: UTCDateTime | None = None
    # WhatsApp.
    account_id: str | None = None
    display_phone_number: str | None = None
    template_name: str | None = None
    template_language: str | None = None
    template_category: str | None = None
    template_body: str | None = None
    template_params: int | None = None
    param_names: list[str] | None = None
    # Voz.
    from_number_id: str | None = None
    voice: str | None = None
    concurrency: int | None = None
    max_attempts: int | None = None
    retry_minutes: int | None = None
    retry_on: list[str] | None = None
    followup_config: dict[str, Any] | None = Field(default=None, description="Voz: el seguimiento por WhatsApp configurado")
    # Finalidad y webhook.
    purpose: CampaignPurpose | None = None
    registry_confirmed: bool = Field(default=False, description="Se confirmo el Registro No Llame (campañas comerciales)")
    callback_url: str | None = None
    callback_secret: str | None = Field(
        default=None, description="Solo en la respuesta que genera el secreto del webhook: no se vuelve a mostrar")
    # Avance.
    total: int
    percent: float = Field(description="Contactos que ya no esperan nada (terminados, fallidos o salteados)")
    eta_minutes: int | None = Field(default=None, description="Al ritmo de los ultimos 15 minutos; null sin ritmo o fuera de curso")
    progress: CampaignProgress
    results: dict[str, int]
    minutes_used: int | None = Field(default=None, description="Voz: minutos de llamada")
    followup: dict[str, int] | None = Field(
        default=None, description="Voz con seguimiento: contactos pending, sent, replied (de los enviados), failed y skipped")
    started_at: UTCDateTime | None = None
    finished_at: UTCDateTime | None = None
    created_at: UTCDateTime
    updated_at: UTCDateTime


class CampaignContactsAdded(BaseModel):
    added: int
    skipped: list[ContactRejected]


class CampaignCreated(CampaignContactsAdded):
    campaign: CampaignOut


class CampaignContactOut(BaseModel):
    id: str
    contact_id: str
    phone: str
    name: str | None = None
    vars: dict[str, Any]
    status: CampaignContactStatus
    result: str | None = Field(default=None, description="Voz: el resultado de la llamada. WhatsApp: sent, delivered, read, replied o failed")
    error: dict[str, Any] | None = None
    conversation_id: str | None = None
    attempts: int
    next_attempt_at: UTCDateTime | None = None
    last_attempt_at: UTCDateTime | None = None
    sent_at: UTCDateTime | None = None
    replied_at: UTCDateTime | None = None


class CampaignContactPage(BaseModel):
    items: list[CampaignContactOut]
    total: int


class CampaignHour(BaseModel):
    hour: int = Field(ge=0, le=23, description="Hora local (zona del campo timezone)")
    attempts: int = Field(description="Llamadas marcadas (voz) o mensajes enviados (WhatsApp) en esa hora")
    reached: int = Field(description="De esas, las atendidas (voz) o las que respondieron (WhatsApp)")


class CampaignStatsOut(BaseModel):
    """Indicadores de una campaña (GET /campaigns/{id}/stats). En voz, `attempts` son las llamadas
    marcadas (con los reintentos) y `reached` las atendidas; en WhatsApp, los mensajes enviados y los
    contactos que respondieron."""
    campaign_id: str
    channel: CampaignChannel
    contacts: int
    attempts: int
    reached: int
    contact_rate: float = Field(description="reached / attempts, en %")
    avg_duration_seconds: int | None = Field(default=None, description="Voz: duracion media de las atendidas")
    minutes: int | None = Field(default=None, description="Voz: minutos de llamada, con los intentos que no se atendieron")
    results: dict[str, int] = Field(description="Voz: contactos por resultado. WhatsApp: sent, delivered, read y replied")
    by_hour: list[CampaignHour] = Field(description="Las 24 horas del dia, para elegir el horario")
    timezone: str


PlanFeatureKey = Literal["outbound_calls", "campaigns_voice", "campaigns_whatsapp", "whatsapp", "contacts",
                         "team", "call_links", "external_agent", "custom_tools", "code_tools", "white_label",
                         "advanced_reports", "direct_calls", "web_chat", "whatsapp_qr", "knowledge"]


class PlanFeatureOut(BaseModel):
    enabled: bool
    reason: str | None = Field(default=None, description="Lo que hace falta para usarla (null si esta incluida)")


class PlanFeaturesOut(BaseModel):
    """Que funciones incluye el plan del cliente (GET /plan/features)."""
    client_id: str
    tier_name: str
    free: bool = Field(description="El plan es gratis (precio 0)")
    features: dict[PlanFeatureKey, PlanFeatureOut]


class CampaignPlanOut(BaseModel):
    """Lo que el plan del cliente permite en campañas y agenda (GET /campaigns/plan), para que la UI
    deshabilite lo que no entra. None = sin tope; 0 = no incluido."""
    client_id: str
    tier_name: str
    channels: list[CampaignChannel]
    followup: bool
    max_campaigns_per_month: int | None
    campaigns_started: int = Field(description="Campañas iniciadas en el mes en curso")
    max_campaign_contacts: int | None
    max_campaign_concurrency: int | None
    max_contacts: int | None
    contacts_active: int = Field(description="Contactos activos de la agenda (los archivados no cuentan)")


class ContactCampaignOut(BaseModel):
    """Un contacto en una campaña, para su ficha (GET /contacts/{id}/campaigns)."""
    campaign_id: str
    campaign_name: str
    channel: CampaignChannel
    campaign_status: CampaignStatus
    status: Literal["pending", "in_progress", "retry", "done", "failed", "skipped"]
    result: str | None
    attempts: int
    last_attempt_at: UTCDateTime | None
    sent_at: UTCDateTime | None
    conversation_id: str | None


# ---------- pedidos a la API de inferencia ----------

class ApiRequestOut(BaseModel):
    id: str
    created_at: UTCDateTime
    client_id: str
    client_name: str
    api_key_id: str | None
    api_key_name: str | None = Field(description="None si la key se borró")
    api_key_prefix: str | None
    kind: Literal["llm", "stt", "tts"]
    stream: bool
    status: Literal["ok", "cut", "error", "rejected"] = Field(
        description="ok; cut: stream cortado (se cobra lo entregado); error: del motor o del pedido; "
                    "rejected: cupo del mes agotado o motor fuera del plan")
    source: Literal["api", "voice_test_panel", "voice_test_api", "voice_test_landing"] = Field(
        description="api: la API de inferencia. voice_test_*: prueba de voz del panel, por API key o MCP, o de "
                    "la landing (en el cliente de la demo). Las pruebas no suman al cupo del plan")
    http_status: int
    error_code: str | None
    duration_ms: int = Field(description="Hasta el último byte (en un stream, hasta que terminó o se cortó)")
    ttfb_ms: int | None = Field(description="Hasta el primer byte o token (stream y TTS)")
    input_tokens: int | None
    output_tokens: int | None
    audio_seconds: float | None = Field(description="Transcripto (STT) o sintetizado (TTS)")
    characters: int | None = Field(description="Largo del texto del TTS")
    voice: str | None
    response_format: str | None
    has_content: bool = Field(description="Si hay contenido guardado (GET /api-requests/{id}/content)")


class ApiAudioOut(BaseModel):
    content_type: str
    bytes: int


class ApiRequestContentOut(BaseModel):
    """Contenido guardado de un pedido (app/services/api_content.py)."""
    id: str
    kind: Literal["llm", "stt", "tts"]
    source: Literal["api", "voice_test_panel", "voice_test_api", "voice_test_landing"]
    created_at: UTCDateTime
    request: dict | None = Field(description="El body del pedido (LLM y TTS); None en el STT")
    response: dict | None = Field(description="La respuesta del motor (LLM y STT); en stream, el mensaje rearmado")
    input_audio: ApiAudioOut | None = Field(description="El audio subido al STT: GET .../audio/input")
    output_audio: ApiAudioOut | None = Field(description="El WAV del TTS: GET .../audio/output")
    truncated: bool = Field(description="El audio guardado se corto en el tope (API_CONTENT_MAX_AUDIO_BYTES)")


class ApiRequestsSummaryOut(BaseModel):
    requests: int
    by_status: dict[str, int]
    by_kind: dict[str, int]
    input_tokens: int
    output_tokens: int
    stt_seconds: float
    tts_seconds: float
    avg_duration_ms: int | None = Field(description="De los pedidos ok")


class ApiRequestPage(BaseModel):
    items: list[ApiRequestOut]
    total: int
    summary: ApiRequestsSummaryOut = Field(description="Totales de todo el filtro, no solo de la página")


# ---------- equipo, areas de derivacion y eventos (docs/features/EQUIPO_TELEFONIA.md) ----------

class TeamMemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32, description="Para transferir llamadas (Argentina)")
    email: EmailStr | None = Field(default=None, description=(
        "Si viene, da acceso al panel: crea su usuario y le manda la invitación (solo con sesión del panel)"))
    role: Literal["admin", "user"] | None = Field(
        default=None, description="Rol dentro del cliente al dar acceso; sin indicarlo, user")
    active: bool = True
    whatsapp_notify: bool = Field(default=False, description="Recibe por WhatsApp, a su teléfono, los avisos de sus áreas")
    ip_phone: bool = Field(default=False, description=(
        "Crea la cuenta de teléfono IP (registrado en nuestro Asterisk). Los datos para cargar en el equipo se piden "
        "una sola vez con POST /team/{id}/ip-phone"))


class TeamMemberPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = Field(default=None, description=(
        "Da acceso a una persona que no lo tiene (solo con sesión del panel). Si ya tiene usuario, 422 "
        "email_readonly: lo cambia el usuario en Perfil con un código"))
    role: Literal["admin", "user"] | None = None
    panel_access: bool | None = Field(default=None, description="false desactiva el usuario y cierra sus sesiones; "
                                                                "true lo reactiva")
    active: bool | None = None
    whatsapp_notify: bool | None = None


class IpPhoneStatusOut(BaseModel):
    """El teléfono IP de una persona, como lo ve la API y el MCP: sin secretos."""
    user: str = Field(description="Usuario SIP (tel + 12 hex)")
    status: Literal["online", "offline", "unknown"] = Field(
        description="Registrado en Asterisk; `unknown` sin datos (Asterisk no lo reportó o la app no lo ve)")


class IpPhoneCredentialsOut(BaseModel):
    """Los datos para cargar en el teléfono, una sola vez al crearlo o regenerarlo. La clave no se guarda."""
    host: str = Field(description="Servidor SIP (IP_PHONES_HOST)")
    port: int = Field(description="Puerto TLS (IP_PHONES_PORT)")
    transport: Literal["tls"] = "tls"
    srtp: bool = True
    user: str
    password: str = Field(description="Clave de 24 caracteres: se muestra solo en esta respuesta")
    codec: Literal["PCMA"] = "PCMA"


class TeamMemberOut(ORM):
    id: str
    client_id: str
    name: str
    phone: str | None
    user_id: str | None
    email: str | None = None
    role: Literal["admin", "user"] | None = None
    panel_access: bool = False
    last_login_at: UTCDateTime | None = None
    active: bool
    whatsapp_notify: bool
    ip_phone: IpPhoneStatusOut | None = None
    created_at: UTCDateTime


class TeamMemberCreatedOut(TeamMemberOut):
    invite: InviteOut | None = None


class HandoffSchedule(BaseModel):
    """Horario semanal en la zona `tz`; `closed`: días sin atención (feriados). Sin horario = siempre."""
    tz: str = "America/Argentina/Buenos_Aires"
    week: dict[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"], list[tuple[str, str]]] = Field(
        default_factory=dict, description='Por día, franjas "HH:MM" (ej. {"mon": [["09:00", "13:00"], ["16:00", "20:00"]]})')
    closed: list[datetime.date] = Field(default_factory=list)


class HandoffWhatsappTemplate(BaseModel):
    """Un momento del WhatsApp del área: una plantilla aprobada de Meta de la cuenta (`name`, `language` y `params`)
    o, con una cuenta de WhatsApp por QR (no oficial), un texto con las variables de los mensajes del área (`text`).
    Al guardar, las plantillas nuevas o cambiadas de una cuenta de Meta tienen que estar aprobadas en la cuenta y
    llevar un valor por cada {{n}} del cuerpo (si Meta no contesta, se guarda igual)."""
    name: str | None = Field(default=None, min_length=1, max_length=512, exclude_if=lambda v: v is None)
    language: str | None = Field(default=None, min_length=1, max_length=16, exclude_if=lambda v: v is None,
                                  description="Código de Meta (ej. es_AR)")
    params: list[str] | None = Field(default=None, max_length=20, exclude_if=lambda v: v is None, description=(
        "Valores del cuerpo, en orden: area, persona, cliente, resumen, horario, nombre o un dato del pre-call del agente. "
        "Si el dato no llega, va -"))
    text: str | None = Field(default=None, min_length=1, max_length=1000, exclude_if=lambda v: v is None, description=(
        "Texto para una cuenta QR: admite las variables de los mensajes del área ({{area}}, {{persona}}, {{cliente}}, "
        "{{resumen}}, {{horario}}, {{nombre}}, las del pre-call y las del sistema)"))

    @model_validator(mode="after")
    def _single_form(self):
        # La forma que no corresponde no va en la respuesta: Cloud trae name, language y params; QR, text.
        if self.text is not None:
            if self.name is not None or self.language is not None or self.params:
                raise ValueError("mandá text o name, language y params, no los dos")
            self.params = None
        else:
            if self.name is None or self.language is None:
                raise ValueError("indicá text (cuenta QR) o name y language (plantilla de Meta)")
            if self.params is None:
                self.params = []
        return self


class HandoffWhatsapp(BaseModel):
    """WhatsApp del área: al menos una plantilla (cuenta de Meta) o un texto por momento (cuenta QR)."""
    account_id: str = Field(description="Número de WhatsApp conectado del cliente")
    template: HandoffWhatsappTemplate | None = Field(
        default=None, description="Rotación, con botón; en un área delivery=whatsapp, el aviso, sin botón")
    call_template: HandoffWhatsappTemplate | None = Field(
        default=None, description="Complemento de la llamada, sin botón")
    accept_template: HandoffWhatsappTemplate | None = Field(
        default=None, description="A la persona que acepta la derivación, sin botón; lleva las variables del equipo, "
                                  "ocultas incluidas (los datos del pre-call)")
    wait_seconds: int = Field(default=120, ge=30, le=3600, description="Espera por persona en la rotación")


NO_ANSWER_MEMBER = (
    "Persona a la que se llama si nadie del área acepta; no entra en la rotación y tiene que tener teléfono o "
    "teléfono IP. Excluyente con `no_answer_area_id`; sin ninguno, vuelve el agente y toma el mensaje")

CONNECT_ON_ANSWER = (
    "Conectar al atender, para una centralita o IVR: los miembros se conectan apenas atienden, sin whisper, "
    "detección de contestador ni tecla 1, y el pasajero escucha el mensaje de la central y marca el interno. "
    "La persona de «si nadie atiende» mantiene el whisper y el 1. Solo con `delivery: call`")


class HandoffAreaIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=1000, description="Qué atiende: lo lee el agente para elegir el área")
    active: bool = True
    member_ids: list[str] = Field(default_factory=list, description="Personas del equipo, en el orden en que se las llama")
    strategy: Literal["sequential", "round_robin"] = "sequential"
    ring_seconds: int = Field(default=20, ge=5, le=60, description="Timbre por persona (el buzón de Claro atiende a los ~33 s)")
    schedule: HandoffSchedule | None = None
    fallback: Literal["take_message"] = "take_message"
    on_person_hangup: Literal["resume", "end"] = Field(
        default="resume", description="Si la persona corta: resume (el agente vuelve) o end (se despide y corta)")
    return_digits: str = Field(default="2", max_length=4, description="Tecla de la persona para volver a la IA (sin *)")
    messages: dict[str, str] = Field(default_factory=dict, description="Textos que cambian los de /handoff-areas/defaults")
    after_hours_area_id: str | None = Field(default=None, description="Área a la que pasa fuera de horario")
    no_answer_area_id: str | None = Field(default=None, description="Área a la que pasa si nadie acepta o no se puede llamar")
    no_answer_member_id: str | None = Field(default=None, description=NO_ANSWER_MEMBER)
    delivery: Literal["call", "whatsapp"] = Field(
        default="call", description="call: se llama a la persona; whatsapp: solo aviso por plantilla, sin aceptación")
    connect_on_answer: bool = Field(default=False, description=CONNECT_ON_ANSWER)
    whatsapp: HandoffWhatsapp | None = None


class HandoffAreaPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    active: bool | None = None
    member_ids: list[str] | None = None
    strategy: Literal["sequential", "round_robin"] | None = None
    ring_seconds: int | None = Field(default=None, ge=5, le=60)
    schedule: HandoffSchedule | None = None
    fallback: Literal["take_message"] | None = None
    on_person_hangup: Literal["resume", "end"] | None = None
    return_digits: str | None = Field(default=None, max_length=4)
    messages: dict[str, str] | None = None
    after_hours_area_id: str | None = None
    no_answer_area_id: str | None = None
    no_answer_member_id: str | None = Field(default=None, description=NO_ANSWER_MEMBER)
    delivery: Literal["call", "whatsapp"] | None = None
    connect_on_answer: bool | None = Field(default=None, description=CONNECT_ON_ANSWER)
    whatsapp: HandoffWhatsapp | None = None


class HandoffUsageAgent(BaseModel):
    id: str
    name: str
    when: str = Field(description="Cuándo deriva este agente a esta área; vacío si usa la descripción del área")


class HandoffUsageNumber(BaseModel):
    id: str
    e164: str
    label: str
    answer_mode: str = Field(description="`team`: atiende el equipo y el agente entra solo como respaldo o reparto")


class HandoffUsageWhatsapp(BaseModel):
    id: str
    display_phone_number: str


class HandoffAreaUsage(BaseModel):
    """Quién deriva a esta área (solo lectura)."""
    agents: list[HandoffUsageAgent]
    phone_numbers: list[HandoffUsageNumber] = Field(description="Números de esos agentes")
    whatsapp_accounts: list[HandoffUsageWhatsapp] = Field(
        description="Cuentas de WhatsApp de esos agentes; solo si el área tiene plantilla de rotación")


class HandoffUsageAgent(BaseModel):
    id: str
    name: str
    when: str = Field(description="Cuándo deriva este agente a esta área; vacío si usa la descripción del área")


class HandoffUsageNumber(BaseModel):
    id: str
    e164: str
    label: str
    answer_mode: str = Field(description="`team`: atiende el equipo y el agente entra solo como respaldo o reparto")


class HandoffUsageWhatsapp(BaseModel):
    id: str
    display_phone_number: str


class HandoffAreaUsage(BaseModel):
    """Quién deriva a esta área (solo lectura)."""
    agents: list[HandoffUsageAgent]
    phone_numbers: list[HandoffUsageNumber] = Field(description="Números de esos agentes")
    whatsapp_accounts: list[HandoffUsageWhatsapp] = Field(
        description="Cuentas de WhatsApp de esos agentes; solo si el área tiene plantilla de rotación")


class HandoffAreaOut(ORM):
    id: str
    client_id: str
    name: str
    description: str
    active: bool
    member_ids: list[str]
    strategy: str
    ring_seconds: int
    schedule: HandoffSchedule | None
    schedule_text: str = Field(description="El horario como lo dice el agente")
    open_now: bool
    fallback: str
    on_person_hangup: str
    return_digits: str
    messages: dict[str, str] = Field(description="Solo los que cambian el default")
    after_hours_area_id: str | None
    no_answer_area_id: str | None
    no_answer_member_id: str | None = Field(description=NO_ANSWER_MEMBER)
    delivery: str
    connect_on_answer: bool = Field(description=CONNECT_ON_ANSWER)
    whatsapp: HandoffWhatsapp | None
    used_by: HandoffAreaUsage
    created_at: UTCDateTime


class HoldMusicOut(BaseModel):
    """Temas de musica de espera para workflow.handoff.hold_music.track."""
    tracks: list[str]


class HandoffDefaultsOut(BaseModel):
    messages: dict[str, str]
    variables: list[str] = Field(description="Además, las variables que trae la herramienta de «Antes de la conversación» del agente, por su nombre")
    pre_accept_messages: list[str] = Field(default_factory=list, description="Mensajes que salen antes de que alguien acepte: solo admiten `pre_accept_variables`")
    pre_accept_variables: list[str] = Field(default_factory=list, description="Variables que admiten los mensajes de `pre_accept_messages`")
    team_texts: dict[str, str] = Field(default_factory=dict, description="Textos sugeridos para las cuentas de WhatsApp por QR, por momento: aviso, rotacion, llamada y aceptar")


class EventOut(ORM):
    id: int
    client_id: str
    at: UTCDateTime
    type: str
    actor: str
    conversation_id: str | None
    area_id: str | None
    team_member_id: str | None
    data: dict


# ---------- OAuth del servidor MCP (app/api/oauth.py) ----------

class OAuthAuthorizeOut(BaseModel):
    """El pedido de un agente de IA para la pantalla de consentimiento. Con `valid` false, `redirect_to`
    (si viene) devuelve el error al agente; sin él, el pedido no se puede devolver."""
    valid: bool
    error: str | None = None
    error_description: str | None = None
    redirect_to: str | None = None
    client_name: str | None = None
    client_uri: str | None = None
    verified: bool = False          # el client_id es la URL de su documento (no un registro anónimo)
    redirect_host: str | None = None
    scope: str | None = None
    resource: str | None = None
    needs_client: bool = False      # admin: elegir el cliente con el que actúa el agente
    client_id: str | None = None
    client_name_tenant: str | None = None


class OAuthApproveIn(BaseModel):
    params: dict[str, Any] = Field(description="La query de /oauth/authorize, tal cual")
    approve: bool
    client_id: str | None = Field(None, description="Admin: el cliente con el que va a actuar el agente")
    platform: bool = Field(False, description="Admin: el agente actúa como admin en toda la plataforma "
                                              "(toolset `admin`), sin cliente")


class OAuthRedirectOut(BaseModel):
    redirect_to: str


class OAuthGrantOut(BaseModel):
    id: str
    client_id: str | None = Field(description="None: un admin que autorizó toda la plataforma")
    app_name: str
    app_uri: str | None
    verified: bool
    user_email: str
    created_at: UTCDateTime
    last_used_at: UTCDateTime | None


class McpToolUsageOut(BaseModel):
    tool: str
    calls: int
    errors: int
    avg_ms: int
    last_day: datetime.date


class McpUsageOut(BaseModel):
    since: datetime.date
    days: int
    calls: int
    errors: int
    tools: list[McpToolUsageOut]


# ---------- reportes (docs/features/REPORTES.md) ----------

class ReportPeriodOut(BaseModel):
    date_from: datetime.date
    date_to: datetime.date


class ReportByChannelOut(BaseModel):
    voice_in: int = Field(description="Teléfono entrante (también las pruebas y las conversaciones por API)")
    voice_out: int = Field(description="Teléfono saliente: del agente, de una campaña o directa de una persona")
    whatsapp: int
    web: int


class ReportKpisOut(BaseModel):
    conversations: int = Field(description="Consultas: llamadas (atendidas o no) y conversaciones de WhatsApp")
    by_channel: ReportByChannelOut
    with_agent: int = Field(description="Consultas atendidas por un agente: la base de los porcentajes (no cuenta las "
                                        "llamadas directas del equipo)")
    conversions: int = Field(description="Las que tienen todos los datos requeridos (conversion complete)")
    conversion_pct: float | None = Field(description="conversions / with_agent, en %")
    transfers: int = Field(description="Conversaciones con un pedido de derivación a una persona")
    transfers_answered: int = Field(description="Derivaciones atendidas por una persona")
    transfer_pct: float | None
    minutes: int
    finished: int = Field(description="Llamadas finalizadas")
    failed: int = Field(description="Llamadas que fallaron (estado fallida)")
    avg_duration: int | None = Field(description="Segundos, de las llamadas finalizadas")
    rejected_by_limit: int = Field(description="Llamadas rechazadas por el plan (concurrencia, cantidad o minutos)")
    wa_messages: int


class ReportSummaryDayOut(BaseModel):
    date: datetime.date
    voice_in: int
    voice_out: int
    whatsapp: int
    web: int
    transfers: int
    transfers_answered: int


class ReportSummaryOut(BaseModel):
    period: ReportPeriodOut
    kpis: ReportKpisOut
    previous: ReportKpisOut = Field(description="El mismo largo, inmediatamente antes")
    daily: list[ReportSummaryDayOut]


class ReportHeatCellOut(BaseModel):
    weekday: int = Field(description="0 = lunes")
    hour: int
    count: int


class ReportCallsDayOut(BaseModel):
    date: datetime.date
    entrante: int
    saliente: int
    directa: int
    web: int
    prueba: int


class ReportLineOut(BaseModel):
    phone_number_id: str
    number: str
    calls: int
    minutes: int
    conversion_pct: float | None


class ReportCallsAgentOut(BaseModel):
    agent_id: str
    agent_name: str
    calls: int
    minutes: int
    avg_duration: int | None
    conversion_pct: float | None


class ReportCallTypeOut(BaseModel):
    type: Literal["agent", "direct", "team"] = Field(
        description="agent: la atiende o la hace el agente; direct: la hace una persona del equipo; team: "
                    "entrante que atiende el equipo")
    calls: int
    minutes: int
    avg_duration: int | None = Field(description="Segundos, de las llamadas finalizadas")


class ReportCallUserOut(BaseModel):
    user_id: str
    user_name: str
    direct: int = Field(description="Directas que hizo")
    team: int = Field(description="Entrantes del equipo que atendió")
    calls: int
    minutes: int
    avg_duration: int | None = Field(description="Segundos, de las llamadas finalizadas")


class ReportCountOut(BaseModel):
    count: int


class ReportBucketOut(ReportCountOut):
    bucket: Literal["0-15s", "15-60s", "1-3m", "3-5m", "5-10m", "10m+"]


class ReportReasonOut(ReportCountOut):
    reason: str


class ReportCallerOut(ReportCountOut):
    phone: str = Field(description="Teléfono o wa_id, sin el +")
    last_at: UTCDateTime


class ReportCallersOut(BaseModel):
    new: int = Field(description="Su primer contacto es del período")
    returning: int = Field(description="Ya había llamado o escrito antes del período")
    top: list[ReportCallerOut] = Field(description="Los que más volvieron en el período")


class ReportCallsOut(BaseModel):
    daily: list[ReportCallsDayOut]
    heatmap: list[ReportHeatCellOut]
    by_line: list[ReportLineOut]
    by_agent: list[ReportCallsAgentOut]
    by_type: list[ReportCallTypeOut] = Field(description="Siempre los tres tipos, en el orden agent, direct, team")
    by_user: list[ReportCallUserOut] = Field(description="Usuarios del panel con directas hechas o entrantes "
                                                         "del equipo atendidas")
    durations: list[ReportBucketOut] = Field(description="Llamadas finalizadas por duración")
    total: int = Field(description="Llamadas del período, con cualquier estado: lo que suman by_type y ended")
    ended: list[ReportReasonOut] = Field(description=(
        "Siempre todos, en este orden: customer_hangup, agent_end, person_hangup (cortó la persona del equipo), "
        "off_topic, hangup_by_user, team_no_answer y after_hours (entrante al equipo que nadie atendió o fuera de "
        "horario), no_answer, busy, voicemail, user_not_joined (la persona no entró a su saliente), max_duration, "
        "quota_exhausted, blocked_number, rejected, worker_error, failed (otra falla) y other"))
    early_hangups: int = Field(description="Finalizadas en menos de 15 s")
    callers: ReportCallersOut


class ReportConversionDayOut(BaseModel):
    date: datetime.date
    complete: int
    partial: int
    empty: int


class ReportOutcomesAgentOut(BaseModel):
    agent_id: str
    agent_name: str
    total: int
    complete: int
    partial: int
    empty: int


class ReportFunnelOut(BaseModel):
    conversations: int
    with_data: int
    complete: int


class ReportFieldOut(BaseModel):
    agent_id: str
    agent_name: str
    field: str
    label: str
    captured: int
    total: int
    pct: float | None


class ReportVersionOut(BaseModel):
    agent_id: str
    agent_name: str
    version: int
    total: int
    conversion_pct: float | None


class ReportOutcomesOut(BaseModel):
    conversion_daily: list[ReportConversionDayOut]
    by_agent: list[ReportOutcomesAgentOut]
    funnel: ReportFunnelOut
    fields: list[ReportFieldOut] = Field(description="Datos del análisis de la versión vigente de cada agente")
    by_version: list[ReportVersionOut]


class ReportMessagesDayOut(BaseModel):
    date: datetime.date
    inbound: int
    outbound: int
    inbound_audio: int
    outbound_audio: int
    conversations: int


class ReportDeliveryOut(BaseModel):
    sent: int = Field(description="Salientes aceptados por Meta (incluye entregados y leídos)")
    delivered: int = Field(description="Entregados (incluye leídos)")
    read: int
    failed: int


class ReportFailureOut(BaseModel):
    code: str | None
    message: str | None
    count: int


class ReportConversionOut(BaseModel):
    complete: int
    partial: int
    empty: int


class ReportAccountStatusOut(BaseModel):
    at: UTCDateTime
    status: str | None
    quality_rating: str | None
    messaging_limit: str | None


class ReportAccountOut(BaseModel):
    account_id: str
    display_phone_number: str | None
    status: str | None
    quality_rating: str | None
    messaging_limit: str | None
    history: list[ReportAccountStatusOut] = Field(description="Cambios dentro del período")


class ReportMessagesOut(BaseModel):
    daily: list[ReportMessagesDayOut]
    heatmap: list[ReportHeatCellOut] = Field(description="Mensajes entrantes")
    delivery: ReportDeliveryOut
    failures: list[ReportFailureOut]
    per_conversation_avg: float | None
    conversion: ReportConversionOut
    accounts: list[ReportAccountOut]


class ReportTransfersKpisOut(BaseModel):
    requested: int
    answered: int
    not_answered: int
    unavailable: int = Field(description="Fuera de horario, sin miembros, sin canal o sin minutos")
    answer_pct: float | None
    avg_answer_seconds: float | None = Field(description="Del timbre a que atiende la persona")
    minutes: int = Field(description="Minutos salientes de los tramos a personas")


class ReportTransfersDayOut(BaseModel):
    date: datetime.date
    requested: int
    answered: int


class ReportAreaOut(BaseModel):
    area_id: str | None
    name: str
    requested: int
    answered: int
    not_answered: int
    unavailable: int


class ReportMemberOut(BaseModel):
    team_member_id: str
    name: str
    attempts: int
    answered: int
    not_answered: int
    avg_answer_seconds: float | None
    minutes: int


class ReportTransfersOut(BaseModel):
    kpis: ReportTransfersKpisOut
    daily: list[ReportTransfersDayOut]
    by_area: list[ReportAreaOut]
    by_member: list[ReportMemberOut]


class ReportSplitStatusOut(BaseModel):
    status: str
    count: int


class ReportSplitGroupOut(BaseModel):
    """Un brazo del reparto en un experimento y porcentaje (docs/features/EQUIPO_TELEFONIA.md)."""
    experiment: str | None = Field(description="Etiqueta del experimento; agrupa las llamadas, no cambia el sorteo")
    percent: int | None = Field(description="Porcentaje al agente que tenía el número en esa llamada")
    arm: Literal["agent", "team"]
    calls: int
    callers: int = Field(description="Llamantes distintos (últimos 10 dígitos del teléfono)")
    first_at: UTCDateTime | None
    last_at: UTCDateTime | None
    reasons: list[ReportReasonOut] = Field(description="Por qué cayó en ese brazo (random, cap, agent_unavailable, "
                                                       "team_unavailable)")
    statuses: list[ReportSplitStatusOut]
    ended: list[ReportReasonOut]
    duration_p25: int | None = Field(description="Segundos, de las llamadas finalizadas")
    duration_p50: int | None = Field(description="Segundos, de las llamadas finalizadas")
    duration_p75: int | None = Field(description="Segundos, de las llamadas finalizadas")
    duration_p90: int | None = Field(description="Segundos, de las llamadas finalizadas")
    early_hangups: int = Field(description="Llamadas finalizadas en menos de 15 s")
    handoff_requested: int = Field(description="Llamadas con un pedido de derivación a una persona")
    handoff_connected: int = Field(description="Llamadas con una derivación atendida")
    callbacks_24h: int = Field(description="Llamadas con otra entrante de los mismos 10 dígitos al mismo número "
                                            "dentro de 24 h del fin")


class ReportSplitBothArmsOut(BaseModel):
    """Los llamantes que pasaron por los dos brazos del mismo experimento y porcentaje."""
    experiment: str | None
    percent: int | None
    callers: int = Field(description="Llamantes distintos con llamadas en los dos brazos")
    calls: int = Field(description="Llamadas de esos llamantes")
    arms: list[ReportSplitGroupOut] = Field(description="Los mismos campos, solo con sus llamadas")
    rest: list[ReportSplitGroupOut] = Field(description="Los mismos campos, sin esas llamadas")


class ReportSplitOut(BaseModel):
    has_data: bool = Field(description="El cliente tiene alguna llamada con brazo registrado (histórico)")
    groups: list[ReportSplitGroupOut]
    both_arms: list[ReportSplitBothArmsOut]


class ReportCampaignOut(BaseModel):
    campaign_id: str
    name: str
    channel: CampaignChannel
    status: CampaignStatus
    contacts: int
    attempts: int = Field(description="Voz: llamadas; WhatsApp: plantillas enviadas")
    reached: int = Field(description="Voz: atendidas; WhatsApp: respondidas")
    complete: int
    optouts: int
    minutes: int


class ReportBestHourOut(BaseModel):
    weekday: int = Field(description="0 = lunes")
    hour: int
    attempts: int
    reached: int


class ReportCampaignsOut(BaseModel):
    campaigns: list[ReportCampaignOut]
    no_contact: list[ReportReasonOut] = Field(description="busy, no_answer, voicemail, invalid, failed, other")
    best_hours: list[ReportBestHourOut]


class ReportLatencyDayOut(BaseModel):
    date: datetime.date
    p50: float | None = Field(description="Segundos, del fin del habla del cliente al primer audio (total)")
    p95: float | None
    stt_p50: float | None
    eou_p50: float | None
    llm_p50: float | None
    tts_p50: float | None


class ReportProviderOut(BaseModel):
    provider: str
    model: str | None
    turns: int
    avg_ms: int | None
    errors: int


class ReportToolOut(BaseModel):
    tool_id: str | None
    slug: str
    type: str
    runs: int
    errors: int
    error_pct: float | None
    p50_ms: float | None
    p95_ms: float | None
    last_error: str | None
    last_error_at: UTCDateTime | None


class ReportTokensDayOut(BaseModel):
    date: datetime.date
    input: int
    output: int


class ReportTokensOut(BaseModel):
    input: int
    output: int
    by_day: list[ReportTokensDayOut]


class ReportTechnicalOut(BaseModel):
    latency_daily: list[ReportLatencyDayOut]
    by_provider: list[ReportProviderOut]
    tools: list[ReportToolOut]
    turns_avg: float | None = Field(description="Mensajes del cliente por conversación")
    errors: list[ReportReasonOut] = Field(description="Llamadas fallidas por motivo")
    tokens: ReportTokensOut


class ReportClientRowOut(BaseModel):
    client_id: str
    name: str
    tier: str | None
    conversations: int
    minutes: int
    quota_pct: float | None = Field(description="% de los minutos entrantes del mes en curso; None sin límite")
    conversion_pct: float | None
    errors: int
    last_activity_at: UTCDateTime | None
    delta_pct: float | None = Field(description="Conversaciones contra el período anterior")


class ReportAlertOut(BaseModel):
    client_id: str
    name: str
    kind: Literal["near_quota", "inactive"]
    detail: str


class ReportTierCountOut(BaseModel):
    tier: str
    count: int


class ReportDayCountOut(BaseModel):
    date: datetime.date
    count: int


class ReportBusinessOut(BaseModel):
    clients_by_tier: list[ReportTierCountOut]
    signups: list[ReportDayCountOut]
    mrr_ars: int = Field(description="Suscripciones activas o vencidas en gracia por el precio de su plan")
    payments_month_ars: int = Field(description="Pagos aprobados del mes en curso")
    past_due: int
    free_to_paid: int = Field(description="Clientes del registro con su primer pago en el período")


class ReportPeakOut(BaseModel):
    date: datetime.date
    hour: int
    peak: int


class ReportDayReasonOut(BaseModel):
    date: datetime.date
    reason: str
    count: int


class ReportOperationOut(BaseModel):
    peak_concurrency: list[ReportPeakOut]
    failures: list[ReportDayReasonOut]
    rejected: list[ReportReasonOut]


class ReportPlatformOut(BaseModel):
    clients: list[ReportClientRowOut]
    alerts: list[ReportAlertOut]
    business: ReportBusinessOut
    operation: ReportOperationOut


# --- Sistema: hardware y servicio (docs/OBSERVABILIDAD.md) ---

class SystemCpuOut(BaseModel):
    util_ratio: float | None
    cores: float | None
    load1: float | None
    load5: float | None
    load15: float | None
    pressure_ratio: float | None = Field(description="PSI: fracción del tiempo con tareas esperando CPU")
    temperature_c: float | None
    power_w: float | None = Field(description="Paquete de la CPU (RAPL)")


class SystemMemoryOut(BaseModel):
    total_bytes: float | None
    available_bytes: float | None
    used_ratio: float | None
    swap_total_bytes: float | None
    swap_used_bytes: float | None
    pressure_ratio: float | None
    oom_kills_24h: float | None


class SystemDiskOut(BaseModel):
    mountpoint: str
    device: str
    size_bytes: float
    avail_bytes: float | None
    used_ratio: float | None
    days_to_full: float | None = Field(description="Al ritmo de las últimas 6 h; null si no se llena en un año")


class SystemSmartOut(BaseModel):
    device: str
    model: str
    ok: bool
    io_busy_ratio: float | None
    wear_ratio: float | None
    media_errors: float | None
    temperature_c: float | None


class SystemNetOut(BaseModel):
    iface: str
    rx_bytes_s: float | None
    tx_bytes_s: float | None
    errors_s: float | None
    drops_s: float | None


class SystemPcieOut(BaseModel):
    gen: float | None
    gen_max: float | None
    width: float | None
    width_max: float | None


class SystemGpuProcessOut(BaseModel):
    service: str | None
    memory_bytes: float | None


class SystemGpuOut(BaseModel):
    index: int | str
    name: str
    bus: str
    util_ratio: float | None
    memory_used_bytes: float | None
    memory_total_bytes: float | None
    power_w: float | None
    power_limit_w: float | None
    temperature_c: float | None
    fan_ratio: float | None
    clock_sm_mhz: float | None
    clock_mem_mhz: float | None
    pcie: SystemPcieOut
    throttle: list[str] = Field(description="Motivos de recorte del reloj activos")
    throttle_bad: bool = Field(description="Recorte por temperatura o por hardware")
    xid_errors_24h: float | None
    processes: list[SystemGpuProcessOut]


class SystemPowerOut(BaseModel):
    gpus_w: float | None
    cpu_w: float | None
    estimated_w: float | None = Field(description="GPUs + CPU; sin medidor de pared")


class SystemClockOut(BaseModel):
    offset_s: float | None
    synced: bool | None


class SystemSipOut(BaseModel):
    registration: str
    ok: bool


class SystemConnectivityOut(BaseModel):
    internet_ok: bool | None
    public_ip_ok: bool | None
    sip: list[SystemSipOut]


class SystemServiceOut(BaseModel):
    service: str
    up: bool
    healthy: float | None = Field(description="1 healthy, 0,5 starting, 0 unhealthy, null sin healthcheck")
    restarts: float | None
    cpu_cores: float | None
    memory_bytes: float | None


class SystemProbeOut(BaseModel):
    name: str
    kind: str = Field(description="interna o externa")
    target: str
    ok: bool
    duration_s: float | None


class SystemQueueOut(BaseModel):
    running: float | None
    waiting: float | None
    kv_cache_ratio: float | None = Field(None, description="KV cache en uso (del TTS, el talker); el STT no tiene")
    kv_cache_tokens: float | None = Field(None, description="KV cache total en tokens (el TTS no lo publica)")
    kv_cache_used_tokens: float | None = None


class SystemSaturationOut(BaseModel):
    inference: dict[str, SystemQueueOut]
    llm_kv_cache_ratio: float | None
    calls_active: float | None
    anura_channels_busy: float | None
    anura_channels_total: float | None
    turn_latency_p95_s: float | None


class SystemHostOut(BaseModel):
    host: str
    collector_age_s: float | None = Field(description="Segundos desde la última vuelta de atentina-hostmon")
    uptime_s: float | None
    cpu: SystemCpuOut
    memory: SystemMemoryOut
    io_pressure_ratio: float | None
    disks: list[SystemDiskOut]
    smart: list[SystemSmartOut]
    network: list[SystemNetOut]
    udp_rcvbuf_errors_s: float | None
    gpus: list[SystemGpuOut]
    power: SystemPowerOut
    clock: SystemClockOut
    connectivity: SystemConnectivityOut
    services: list[SystemServiceOut]
    probes: list[SystemProbeOut]
    saturation: SystemSaturationOut


class SystemAlertOut(BaseModel):
    name: str
    severity: str
    state: str = Field(description="firing o pending")
    summary: str
    since: str | None
    host: str


class SystemNowOut(BaseModel):
    generated_at: float
    hosts: list[SystemHostOut]
    alerts: list[SystemAlertOut]


class SystemSeriesOut(BaseModel):
    host: str
    label: str = Field(description="GPU u otra etiqueta que separa las líneas; vacío si es una por host")
    points: list[list[float | None]] = Field(description="[[epoch, valor], ...]")


class SystemHistoryOut(BaseModel):
    window: str
    step_s: int
    start: float
    end: float
    series: dict[str, list[SystemSeriesOut]]


class SystemEventOut(BaseModel):
    name: str
    severity: str
    host: str
    detail: str
    start: float
    end: float | None = Field(description="null: sigue activa")


class SystemPeakOut(BaseModel):
    host: str
    day_end: float = Field(description="Medianoche local que cierra el día (epoch)")
    cpu_util_max: float | None = None
    memory_used_max: float | None = None
    gpu_power_max_w: float | None = None
    gpu_temp_max_c: float | None = None
    gpu_util_max: float | None = None
    llm_kv_cache_max: float | None = None
    calls_active_max: float | None = None
    alerts_critical: float | None = None


# ---------- asistente de primera vez (docs/features/PRIMERA_VEZ.md) ----------

class TrialCallsOut(BaseModel):
    """Llamadas de prueba al celular del cliente, en total (no por mes)."""
    calls_used: int
    calls_max: int
    seconds_used: int
    seconds_max: int


class OnboardingOut(BaseModel):
    has_agents: bool = Field(description="Con agentes sin archivar; sin ninguno, el panel muestra el asistente")
    industry: str | None = Field(description="Rubro elegido (GET /onboarding/industries)")
    website: str
    phone: str | None = Field(description="Celular del usuario de la sesión, en E.164")
    phone_verified: bool
    verify_available: bool = Field(description="Si se puede verificar el celular por WhatsApp (y llamar al celular)")
    trial: TrialCallsOut


class IndustryOut(BaseModel):
    id: str
    label: str
    template_id: str


class OnboardingAgentIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    industry: str = Field(max_length=24, description="Uno de GET /onboarding/industries")
    voice: str = Field(max_length=32, description="Una de GET /voices")
    website: str = Field(default="", max_length=200, description="Sitio de la empresa (opcional)")


class PhoneCodeIn(BaseModel):
    phone: str = Field(min_length=6, max_length=40, pattern=r"^[0-9+()\- ]{6,40}$")


class PhoneCodeOut(BaseModel):
    """Desafio del codigo por WhatsApp: se manda de vuelta con el codigo."""
    challenge: str
    phone: str
    expires_at: datetime.datetime


class PhoneVerifyIn(BaseModel):
    challenge: str = Field(min_length=1, max_length=4096)
    code: str = Field(min_length=4, max_length=12)


class CallMeIn(BaseModel):
    agent_id: str


# ---------- casos de prueba de un agente (docs/features/CASOS_DE_PRUEBA.md) ----------

class TestCasePreviewIn(BaseModel):
    """Una conversacion y el indice del mensaje del usuario que cierra el caso."""
    conversation_id: str
    message_index: int = Field(ge=0)


class TestCaseCreateIn(TestCasePreviewIn):
    """Lo generado se puede pisar (`messages`, `user_message`, `tool_results`): la UI manda el caso tal como lo ve."""
    name: str = Field(min_length=1, max_length=200)
    checks: list[dict] = Field(default_factory=list)
    known_failure: bool = False
    messages: list[dict] | None = None
    user_message: str | None = None
    tool_results: list[dict] | None = None


class TestCaseUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    checks: list[dict] | None = None
    known_failure: bool | None = None
    messages: list[dict] | None = None
    user_message: str | None = None
    tool_results: list[dict] | None = None


class TestCaseRunSummary(BaseModel):
    run_id: str
    created_at: UTCDateTime
    variants: list[dict] = Field(default_factory=list, description="Por variante: {key, passed, total}")


class TestCaseOut(BaseModel):
    id: str
    client_id: str
    agent_id: str
    name: str
    source_conversation_id: str | None
    source_message_index: int | None
    source_agent_version: int | None
    channel: str
    known_failure: bool
    checks: list[dict]
    tool_results: list[dict]
    snapshot: dict | None = None
    created_at: UTCDateTime
    updated_at: UTCDateTime
    last_run: TestCaseRunSummary | None = None


class TestCaseSummaryOut(BaseModel):
    id: str
    agent_id: str
    name: str
    channel: str
    known_failure: bool
    created_at: UTCDateTime
    updated_at: UTCDateTime
    last_run: TestCaseRunSummary | None = None


class TestCasePreviewOut(BaseModel):
    snapshot: dict
    reply: dict = Field(description="Lo que respondio el agente: text, tool_calls, handoff, tool_results")
    checks: list[dict] = Field(description="Chequeos sugeridos")


class TestCaseDetailOut(TestCaseOut):
    history: list[TestCaseRunSummary] = Field(default_factory=list, description="Corridas que incluyeron el caso")


class TestRunModelIn(BaseModel):
    """Un modelo para correr la versión publicada (POST /agents/{id}/test-runs, `models`)."""
    connection_id: str | None = Field(
        default=None, description="Conexión del cliente (GET /clients/{id}/llm-connections); null: un modelo de "
                                  "Atentina o el default de la plataforma")
    model: str | None = Field(
        default=None, max_length=200,
        description="Modelo del proveedor con una conexión; sin conexión, el slug de un modelo de Atentina "
                    "(GET /llm/models); vacío: el default de la plataforma")
    providers: list[str] = Field(
        default_factory=list, max_length=10,
        description="provider.only de OpenRouter para esta variante (solo conexiones OpenRouter)")


class TestRunCreateIn(BaseModel):
    repetitions: int = Field(default=5, ge=1, le=10)
    definition: dict | None = Field(default=None, description="Los cambios sin guardar (borrador)")
    case_ids: list[str] | None = None
    draft_case: TestCaseCreateIn | None = None
    models: list[TestRunModelIn] | None = Field(
        default=None, max_length=3,
        description="Corre la versión publicada con cada modelo, al lado de la publicada y sin respaldo local. "
                    "No se combina con `definition`")
    published_fallback: bool = Field(
        default=True,
        description="Con false, la publicada corre sin respaldo local: compara modelos sin la red de seguridad "
                    "de Atentina")


class TestRunOut(BaseModel):
    id: str
    client_id: str
    agent_id: str
    status: Literal["queued", "running", "done", "failed", "cancelled"]
    repetitions: int
    variants: list[dict]
    cases: list[dict]
    results: list[dict] | None
    summary: list[dict] | None = None
    done: int
    total: int
    input_tokens: int
    output_tokens: int
    error: str | None
    created_at: UTCDateTime
    started_at: UTCDateTime | None
    finished_at: UTCDateTime | None
    cancel_requested_at: UTCDateTime | None = None


# ---------- base de conocimiento (docs/features/CONOCIMIENTO.md) ----------

KnowledgeSource = Literal["manual", "gap", "import"]


class KnowledgeBaseIn(BaseModel):
    """Crear una base de conocimiento del cliente (Admin)."""
    slug: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$",
                      description="Minusculas, numeros y _ (ej. precios), de 2 a 64")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500,
                             description="Que hay en la base: la lee el modelo para elegirla")


class KnowledgeBaseUpdate(BaseModel):
    """PATCH: solo los campos enviados reemplazan a los anteriores; el slug no se cambia."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class KnowledgeAgentRef(BaseModel):
    id: str
    slug: str
    name: str


class KnowledgeBaseOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    revision: int = Field(description="Sube con cada cambio de entradas")
    used_by: list[KnowledgeAgentRef] = Field(description="Agentes vigentes que la usan")
    has_media: bool = Field(
        description="Tiene fotos o videos en entradas habilitadas: el agente ofrece send_media")
    created_at: UTCDateTime
    updated_at: UTCDateTime


class KnowledgeEntryIn(BaseModel):
    """Crear una entrada (pregunta/respuesta). El contenido puede quedar vacio si la entrada tiene medios."""
    title: str = Field(min_length=1, max_length=300, description="La pregunta (lo que la persona podria preguntar)")
    content: str = Field(default="", max_length=4000, description="La respuesta; vacio si la entrada tiene medios")


class KnowledgeEntryUpdate(BaseModel):
    """PATCH: solo los campos enviados; `enabled` la activa o desactiva."""
    title: str | None = Field(default=None, min_length=1, max_length=300)
    content: str | None = Field(default=None, max_length=4000)
    enabled: bool | None = None


class KnowledgeEntryOut(BaseModel):
    id: str
    base: str = Field(description="Slug de la base")
    title: str
    content: str
    enabled: bool
    source: KnowledgeSource
    media_text: str = Field(description="Texto de las descripciones de los medios, para la busqueda")
    embedded: bool = Field(description="Tiene embedding; false: pendiente, lo completa el barrido")
    created_at: UTCDateTime
    updated_at: UTCDateTime


class KnowledgeEntryPage(BaseModel):
    items: list[KnowledgeEntryOut]
    total: int


class KnowledgeImportIn(BaseModel):
    """CSV (coma o punto y coma, encabezado opcional; como archivo, UTF-8 con o sin BOM o cp1252):
    `base,pregunta,respuesta` o `pregunta,respuesta` (la base puede venir por columna o tomarla la ruta)."""
    csv: str = Field(min_length=1, max_length=900_000)


class KnowledgeImportError(BaseModel):
    row: int = Field(description="Numero de linea original (1 = primer registro)")
    message: str


class KnowledgeImportOut(BaseModel):
    created: int = Field(description="Entradas creadas (las filas validas)")
    errors: list[KnowledgeImportError] = Field(description="Las filas que no entraron, con el motivo")


class KnowledgeSearchIn(BaseModel):
    """Probar la busqueda que usa el agente (docs/features/CONOCIMIENTO.md): la misma consulta, con puntajes."""
    query: str = Field(min_length=1, max_length=500)
    bases: list[str] | None = Field(default=None, max_length=10,
                                    description="Solo estas bases (slugs); vacio: todas las del cliente")
    max_results: int = Field(default=3, ge=1, le=10)
    channel: str | None = Field(default=None, description="voice, whatsapp o webchat (para los medios)")


class KnowledgeSearchResult(BaseModel):
    entry_id: str
    base: str
    title: str
    content: str
    semantic_score: float | None = Field(description="Coseno contra la consulta; null si entro solo por la lexica")
    lexical_score: float | None = Field(description="Ranking de la busqueda lexica; null si entro solo por la semantica")
    score: float = Field(description="La fusion RRF (semantica + lexica)")
    media: list["KnowledgeSearchMedia"] | None = Field(
        default=None, description="Fotos y videos de la entrada; solo si el canal los muestra")


class KnowledgeSearchMedia(BaseModel):
    id: str
    tipo: str = Field(description="imagen o video")
    descripcion: str
    url: str | None = Field(default=None, description="Ruta del panel para la miniatura")


class KnowledgeSearchOut(BaseModel):
    results: list[KnowledgeSearchResult]
    ok: bool = Field(description="Si hubo embedding de la consulta; si es false no hay resultados")
    reason: str | None = Field(description="Por que fallo la busqueda (sin modelo, key ilegible, circuito abierto, timeout o error)")


class KnowledgeMediaOut(BaseModel):
    id: str
    entry_id: str = Field(description="Entrada a la que pertenece")
    tipo: str = Field(description="imagen o video")
    mime: str
    description: str = Field(description="Que muestra; es lo que la busqueda ve")
    position: int = Field(description="Orden dentro de la entrada (0 primero)")
    width: int | None
    height: int | None
    duration_ms: int | None
    bytes: int
    created_at: UTCDateTime


class KnowledgeMediaUploadIn(BaseModel):
    """Subir una foto o un video a una entrada. Por JSON (`data_base64` o `url` https publica, lo usa el
    MCP) o por multipart con el archivo `file` (el panel). La descripcion es obligatoria."""
    description: str = Field(min_length=1, max_length=200)
    data_base64: str | None = Field(default=None, description="El archivo en base64 (hasta 16 MB)")
    url: str | None = Field(default=None, description="URL https publica del archivo (hasta 16 MB)")


class KnowledgeMediaUpdate(BaseModel):
    """PATCH: solo los campos enviados reemplazan."""
    description: str | None = Field(default=None, min_length=1, max_length=200)
    position: int | None = Field(default=None, ge=0)


KnowledgeGapStatus = Literal["pending", "answered", "dismissed"]


class KnowledgeGapConversationOut(BaseModel):
    conversation_id: str
    excerpt: str = Field(description="La pregunta de esa conversacion")
    created_at: UTCDateTime


class KnowledgeGapEntryRef(BaseModel):
    id: str
    base: str = Field(description="Slug de la base")
    title: str


class KnowledgeGapAnsweredEntry(BaseModel):
    id: str
    title: str
    base: str = Field(description="Slug de la base")
    enabled: bool = Field(description="Si la entrada esta activa")
    in_agent: bool = Field(description="Si la base de la entrada esta en la version vigente del agente del hueco")


class KnowledgeGapOut(BaseModel):
    id: str
    question: str
    occurrences: int
    last_seen_at: UTCDateTime
    status: KnowledgeGapStatus
    team_answer: str | None = Field(description="Lo que contesto una persona del equipo, como borrador")
    agent_id: str | None
    base: str | None = Field(description="Slug de la base sugerida para la respuesta")
    entry_id: str | None = Field(description="La entrada creada o fusionada al responder")
    answered_at: UTCDateTime | None = Field(
        default=None, description="Cuando se respondio o fusiono; en un pending reabierto, la respuesta anterior")
    answered_entry: KnowledgeGapAnsweredEntry | None = Field(
        default=None, description="La entrada que lo respondia (null si se borro)")
    similar_entry: KnowledgeGapEntryRef | None = Field(description="Entrada parecida de las bases del agente")
    conversations: list[KnowledgeGapConversationOut]
    created_at: UTCDateTime


class KnowledgeGapPage(BaseModel):
    items: list[KnowledgeGapOut]
    total: int = Field(description="Huecos del filtro pedido")
    pending: int = Field(description="Total de huecos pendientes del cliente (para el contador)")


class KnowledgeGapAnswerIn(BaseModel):
    """Responder un hueco con una entrada nueva (source=gap)."""
    base: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$", description="Slug de la base donde crear la entrada")
    title: str | None = Field(default=None, min_length=1, max_length=300,
                             description="Pregunta de la entrada; si falta, la del hueco")
    content: str | None = Field(default=None, max_length=4000,
                                description="Respuesta; puede quedar vacia si se le agregan medios despues")


class KnowledgeGapMergeIn(BaseModel):
    """Fusionar un hueco con una entrada existente del cliente."""
    entry_id: str = Field(description="La entrada con la que fusionar")
    content: str | None = Field(default=None, max_length=4000,
                                description="Si viene, reemplaza el contenido de la entrada")


class KnowledgeGapActionOut(BaseModel):
    gap_id: str
    entry_id: str | None
    status: KnowledgeGapStatus
