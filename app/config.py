"""Configuracion por variables de entorno (.env), validada con pydantic-settings.

Uso: `from app.config import settings` y `settings.vllm_api_key`. Por compatibilidad
con los scripts, `config.VLLM_API_KEY` (el nombre de la variable) tambien funciona.
"""
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    db_dsn: str = "postgresql+psycopg://aiva_validate:changeme@127.0.0.1:5432/aiva_validate"

    # --- Auth ---
    # Firma de los JWT de sesion. Sin valor la app no arranca (ver main.create_app).
    auth_secret: str = ""
    auth_token_hours: int = 12
    # Cookie de sesion con Secure. True: siempre. False: solo si el pedido llega por HTTPS
    # (por el tunel); asi sigue andando en http://localhost:8011.
    auth_cookie_secure: bool = True
    # Pares TCP de los que se cree CF-Connecting-IP y X-Forwarded-Proto. cloudflared (host)
    # llega al contenedor por el gateway de la red de compose (hoy 172.24.0.1): `gateway` lo
    # resuelve al arrancar (la subred puede cambiar si se recrea la red). No todo 172.16/12:
    # ahi estan las redes de los contenedores de otros proyectos de este host.
    trusted_proxy_cidrs: str = "127.0.0.1/32,::1/128,gateway"
    # Origenes validos para un POST/PATCH/DELETE con la cookie, ademas del mismo Host (CSRF).
    app_origins: str = "https://app.atentina.com.ar"
    # /api/v1/docs y openapi.json: admin (solo admin con sesion), public u off.
    api_docs: Literal["admin", "public", "off"] = "admin"
    # CSP solo informativa (Content-Security-Policy-Report-Only), para probar sin romper.
    csp_report_only: bool = False
    # Logins fallidos (en memoria, por proceso), en ventanas de 15 min y de un dia. El tope
    # por email solo frena a las IP que ya fallaron en la ventana (no deja afuera al dueno).
    login_fail_ip_email_15m: int = 5
    login_fail_ip_15m: int = 20
    login_fail_ip_day: int = 100
    login_fail_email_15m: int = 10
    # Tope del cuerpo de los pedidos a /api (413).
    api_max_body_bytes: int = 1_048_576
    # Prueba de voz (panel, API key, MCP y landing): sin cargo y sin tope por hora en el panel; el texto es una frase
    # para escuchar una voz, no para generar audio. 250 entra la frase fija mas larga (160 del editor, 128 de la landing).
    tts_preview_max_chars: int = 250
    # Uso de GPU por usuario o API key, por hora.
    rate_conversations_per_hour: int = 60
    rate_turns_per_hour: int = 600
    # Unico cliente (slug) que puede pedir llamadas de loadtest, ademas de los admins.
    loadtest_client: str = "atentina"
    # Admin inicial que crea `python -m app.cli seed` (solo si no existe).
    admin_email: str = ""
    admin_password: str = ""

    # --- Limites por tier ---
    # El mes de consumo empieza el dia 1 a las 00:00 en esta zona.
    billing_timezone: str = "America/Argentina/Buenos_Aires"
    # Cada cuanto el worker revisa los minutos del cliente durante una llamada.
    quota_check_seconds: int = 15
    quota_reject_message: str = (
        "Hola. En este momento no podemos atender tu llamada. Por favor, volvé a llamar más tarde. Gracias."
    )
    quota_end_message: str = "Disculpá, tenemos que terminar la llamada. Gracias por tu tiempo."
    # Atención del turno en voz (turn_attention; docs/features/ATENCION_TURNO.md): textos de los
    # avisos de silencio, protocolo del canal como el de minutos (el texto del agente gana).
    voice_no_response_reminder: str = "¿Me escuchás? Te repito:"      # se le agrega la última pregunta
    voice_no_response_second: str = "Sigo acá. ¿Querés que te pase con una persona?"      # con áreas
    voice_no_response_second_no_areas: str = "Sigo acá. ¿Me repetís lo que necesitás?"    # sin áreas
    voice_no_response_end: str = (
        "No te escucho bien. Podés volver a llamarnos o escribirnos por WhatsApp. ¡Gracias!"
    )
    voice_no_response_stt: str = "No te escuché, ¿podés repetir?"

    # --- LiveKit ---
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    # Trunk SIP saliente. Vacio: el agente busca por nombre el que crea `make livekit-sip`
    # (LIVEKIT_SIP_OUTBOUND_TRUNK_NAME). Con LiveKit propio conviene dejarlo vacio: su Redis no
    # persiste y el ID cambia en cada reinicio del host (docker-compose.livekit.yml).
    livekit_sip_trunk_id: str = ""
    livekit_sip_outbound_trunk_name: str = "anura-asterisk-outbound"
    # Trunk SIP entrante (lo crea `make livekit-sip`). Al cargar o borrar numeros por la API
    # se agregan o quitan de los dos trunks en caliente (app/services/livekit.py): sin
    # reiniciar livekit-sip ni cortar llamadas. Los tests lo apagan.
    livekit_sip_inbound_trunk_name: str = "anura-asterisk-inbound"
    livekit_sip_sync: bool = True
    livekit_agent_name: str = "aiva-outbound-caller"
    call_max_duration_seconds: int = 900
    # Grabaciones por mensaje (record_audio en la definicion; app/conversation/recordings.py):
    # storage/ montado en `agent` y en `app` (WhatsApp), no versionado (.gitignore).
    call_recordings_dir: Path = Field(default=BASE_DIR / "storage" / "recordings")
    # Spool de la grabacion completa (Asterisk MixMonitor): marcadores numbers/<e164> que escribe la app
    # (app/services/line_spool.py), bajo call_recordings_dir/line-spool; cada cuanto los reconcilia con la base.
    line_spool_tick_seconds: float = 60
    # Telefonos IP del equipo (docs/features/TELEFONOS_IP.md): servidor y puerto TLS que se cargan en el telefono.
    # Las cuentas van en el mismo spool (line-spool/phones/accounts) y el estado lo escribe Asterisk (status).
    ip_phones_host: str = "sip.atentina.com.ar"
    ip_phones_port: int = 5062
    # Cada cuanto la app toma las grabaciones terminadas del spool (app/services/line_recordings.py).
    line_recordings_tick_seconds: float = 10
    # Contenido de la API de inferencia (app/services/api_content.py), bajo call_recordings_dir/api: con menos
    # espacio libre que esto no se guarda (el disco es el de las grabaciones); tope del audio de un pedido de TTS.
    api_content_min_free_gb: float = 50
    api_content_max_audio_bytes: int = 30 * 1024 * 1024
    # Aperturas pregeneradas (first_message_audio; app/conversation/opening_audio.py).
    opening_audio_dir: Path = Field(default=BASE_DIR / "storage" / "openings")
    # Imagenes de los links para llamar (app/services/call_links.py): las sirve `app`; en el backup.
    call_link_images_dir: Path = Field(default=BASE_DIR / "storage" / "call-links")
    # Logos de la marca blanca (app/services/branding.py): <client_id>/<hash>.<ext>; en el backup.
    branding_dir: Path = Field(default=BASE_DIR / "storage" / "branding")
    # Musica de espera de las derivaciones (docs/features/EQUIPO_TELEFONIA.md): <tema>.ogg; "default" es la de
    # LiveKit Agents.
    hold_music_dir: Path = Field(default=BASE_DIR / "storage" / "hold-music")
    # Aviso "Esta llamada está siendo grabada" de las llamadas directas (app/voice/direct.py): <voz>.wav, lo
    # sintetiza el worker la primera vez. Al cambiar el checkpoint del TTS, borrarlo como las aperturas.
    notice_audio_dir: Path = Field(default=BASE_DIR / "storage" / "notices")

    # --- Inferencia ---
    vllm_api_key: str = "not-needed"
    vllm_llm_base_url: str = "http://vllm-llm:8000/v1"
    vllm_llm_model: str = "RedHatAI/Qwen3.5-9B-quantized.w4a16"
    # Hosts de la red interna que puede usar un servidor de inferencia del catalogo (SSRF, "Modelos de
    # Atentina" en docs/features/LLM_CONEXIONES.md). Ademas de los de la lista, siempre vale el host de
    # VLLM_LLM_BASE_URL. Un servidor con otro host queda restringido (sus modelos, solo para los clientes
    # habilitados).
    inference_internal_hosts: str = "vllm-llm,llm-lb,vllm-embed"
    # Configuracion del modelo propio (la de cada modelo va en su override o en el .env, no en el codigo):
    # razonamiento (chat_template_kwargs.enable_thinking) con su tope de tokens, y muestreo. Sin definir, rige
    # el del servidor (vLLM toma el generation_config del modelo).
    llm_thinking: bool = False
    llm_thinking_budget: int = 128
    llm_temperature: float | None = None
    llm_top_p: float | None = None
    llm_top_k: int | None = None
    llm_min_p: float | None = None
    # Voz: espera de silencio para dar el turno por terminado, con el turn detector seguro (min) o dudando
    # (max). Es configuracion del detector de turno (modelo), no del codigo. 0,55/1,3 (y el 0,45 del VAD en
    # build_session) son los del perfil "equilibrado" del plan scratch/planes/perfiles-escucha.md; sin perfiles
    # por cliente implementados todavia.
    voice_min_endpointing_delay: float = 0.55
    voice_max_endpointing_delay: float = 1.3
    vllm_stt_base_url: str = "http://stt-parakeet:8000/v1"
    vllm_stt_model: str = "nvidia/parakeet-tdt-0.6b-v3"
    vllm_tts_base_url: str = "http://vllm-tts:8000/v1"
    # Sin default: tienen que coincidir con el checkpoint que sirve vllm-tts (.env, docs/TTS_FINETUNE.md).
    vllm_tts_model: str = ""
    vllm_tts_voice: str = ""

    # --- Demo de la landing (/api/v1/demo, docs/features/LANDING.md) ---
    turnstile_secret_key: str = ""
    demo_allowed_origins: str = "https://atentina.com.ar,https://www.atentina.com.ar"
    # Cliente de los agentes de la demo (Atentina, el mismo del loadtest y del WhatsApp propio).
    demo_client: str = "atentina"
    # Unicos agentes (slugs) que se pueden llamar desde la landing, y su tope de llamadas activas
    # entre todos (el tier de Atentina no tiene limites). El cupo diario cuenta solo sus llamadas.
    demo_agents: str = "atentina_comercial,turnos,cobranzas,reclamos"
    demo_max_concurrent_calls: int = 3
    demo_livekit_url: str = ""
    demo_session_minutes: int = 30
    demo_call_max_seconds: int = 180
    # Derivacion a personas desde la demo (agentes con areas, hoy atentina_comercial): cualquiera de internet
    # hace sonar al equipo y gasta minutos y canales de Anura; los topes por IP y diarios son los de la demo.
    demo_handoff: bool = False
    demo_join_timeout_seconds: int = 60
    demo_daily_minutes: int = 120
    demo_ip_calls_per_hour: int = 4
    demo_ip_calls_per_day: int = 10
    demo_ip_tts_per_hour: int = 30
    demo_ip_sessions_per_hour: int = 20

    # --- Link publico para llamar a un agente (docs/features/LINK_LLAMADA.md) ---
    # Base de las URLs (https://llamar.atentina.com.ar): con ese Host, app sirve solo la pagina del
    # link y su API (app/api/call_link_host.py). Vacio: la pagina queda en <host del panel>/llamar/<token>.
    call_link_base_url: str = ""
    # Site key publica de Turnstile (la misma de la landing); el widget tiene que permitir el host
    # del link. Sin ella o sin TURNSTILE_SECRET_KEY la pagina dice "no disponible".
    turnstile_site_key: str = ""

    # --- Teléfono del equipo en su host (docs/features/EQUIPO_TELEFONIA.md) ---
    # Base (https://telefono.atentina.com.ar): con ese Host, app sirve en `/` la app del teléfono (web/telefono.html)
    # y la API; nada más del panel (app/api/phone_app_host.py). Vacío: queda en <host del panel>/movil.
    phone_app_base_url: str = ""
    call_link_default_seconds: int = 300
    call_link_join_timeout_seconds: int = 60
    call_link_ip_calls_per_hour: int = 4
    call_link_ip_calls_per_day: int = 10
    # Llamadas por link a la vez entre todos los clientes: deja lugar a las entrantes por telefono.
    # Sin medir (como CALL_CAMPAIGN_MAX_CONCURRENT): no subirlo sin un CAP.
    call_link_max_concurrent: int = 8

    # --- Chat web embebible (docs/features/CHAT_WEB.md) ---
    # Base de las URLs (https://chat.atentina.com.ar): con ese Host, app sirve solo el widget y su API.
    # Vacio: la pagina queda en <host del panel>/chat/<token>.
    web_chat_base_url: str = ""
    # Conversaciones activas (con mensaje en 5 min) a la vez entre todos los clientes. Sin medir: no
    # subirlo sin un CAP.
    web_chat_max_concurrent: int = 10
    # Sesiones y mensajes por IP (el visitante de un mismo lugar): freno de costo.
    web_chat_ip_sessions_per_hour: int = 10
    web_chat_ip_sessions_per_day: int = 30
    web_chat_ip_messages_per_minute: int = 20

    # --- Formulario de contacto de la landing (POST /api/v1/demo/contact) ---
    # Aviso por mail con Resend (dominio atentina.com.ar verificado). Sin clave o sin destino,
    # el pedido igual se guarda en contact_requests.
    resend_api_key: str = ""
    contact_to: str = ""   # destinos separados por coma
    contact_from: str = "Atentina <web@atentina.com.ar>"
    contact_ip_per_hour: int = 3
    contact_ip_per_day: int = 10

    # --- API de inferencia (/api/v1/inference: LLM, STT y TTS con API key; docs/API_INFERENCIA.md) ---
    # Tope de tokens que genera un pedido de chat (se achica al saldo del mes del cliente).
    inference_llm_max_tokens: int = 4096
    # Audio por pedido de transcripcion (bytes) y texto por pedido de sintesis (caracteres).
    inference_stt_max_bytes: int = 25 * 1024 * 1024
    inference_tts_max_chars: int = 1500
    # Tiempo maximo de cada pedido al motor.
    inference_timeout_seconds: float = 120
    # --- Estudio: texto a voz y transcripcion para todos los planes (docs/features/ESTUDIO.md) ---
    rate_studio_per_hour: int = 60
    studio_tick_seconds: float = 2
    # Casos de prueba de un agente: turnos al LLM a la vez y cada cuanto mira la cola (app/agent_tests/runs.py).
    agent_tests_concurrency: int = 2
    agent_tests_tick_seconds: float = 2
    # Unos 20 minutos de audio, el cupo de Free.
    studio_tts_max_chars: int = 20_000
    # Por debajo del tope de subida de Cloudflare (100 MB segun el plan).
    studio_stt_max_bytes: int = 95 * 1024 * 1024
    studio_stt_max_seconds: int = 7_200
    # De a pedazos cortos: los motores son los mismos que atienden las llamadas en vivo.
    studio_tts_chunk_chars: int = 500
    studio_stt_chunk_seconds: int = 30

    # --- Mails transaccionales (app/mail/): alta de cliente y numero asignado ---
    # Salen por Resend (RESEND_API_KEY, arriba); sin clave no se envian y la API sigue igual.
    mail_from: str = "Atentina <hola@atentina.com.ar>"
    # Dashboard y sitio: los links de los mails. El de la clave es /set-password?token=...
    app_url: str = "https://app.atentina.com.ar"
    site_url: str = "https://atentina.com.ar"
    support_email: str = "hola@atentina.com.ar"
    # Vigencia del link para crear la clave (de un solo uso).
    password_setup_hours: int = 72

    # --- Registro autoservicio y cobro de planes (docs/features/COBROS.md) ---
    # Registro desde la landing (POST /api/v1/demo/signup, con Turnstile). Va al tier publico con precio 0.
    signup_enabled: bool = True
    signup_ip_per_hour: int = 3
    signup_ip_per_day: int = 10
    # Verificacion del email antes del paso del pago (POST /api/v1/demo/signup/check), por IP.
    signup_check_ip_per_hour: int = 30
    # "Olvidé mi clave" (POST /api/v1/auth/password-reset): por IP y por email.
    password_reset_ip_per_hour: int = 5
    password_reset_email_per_hour: int = 3
    # Cambio de clave o de email desde el perfil (POST /api/v1/auth/me/...): codigo de 6 digitos al email
    # actual, vigencia, mails por hora e intentos fallidos por cada 15 min, por usuario.
    account_code_minutes: int = 15
    account_code_sends_per_hour: int = 5
    account_code_attempts_15m: int = 5
    # Asistente de primera vez (docs/features/PRIMERA_VEZ.md). Codigo por WhatsApp para verificar el celular:
    # desde el numero de Meta PHONE_VERIFY_WA_NUMBER_ID con la plantilla de autenticacion aprobada
    # PHONE_VERIFY_WA_TEMPLATE (vacios: no se verifica y no hay llamada de prueba al celular). Usa los topes
    # y la vigencia de account_code_*.
    phone_verify_wa_number_id: str = ""
    phone_verify_wa_template: str = ""
    phone_verify_wa_language: str = "es_AR"
    # Llamadas de prueba al celular verificado, por cliente y en total (no por mes): cantidad y segundos.
    trial_calls: int = 3
    trial_call_seconds: int = 300
    # Datos para la transferencia, como se muestran al cliente (una linea por dato: titular, CUIT, CBU, alias).
    bank_transfer_info: str = ""
    # A quien avisar de un pedido de plan por transferencia y de cada pago aprobado (vacio: SUPPORT_EMAIL).
    billing_notify_to: str = ""
    # Dias con el plan pago despues del vencimiento sin pago, y dias que un numero queda suspendido
    # (asignado, sin atender) despues de bajar a un plan con menos numeros, antes de volver al inventario.
    billing_grace_days: int = 7
    billing_number_hold_days: int = 30
    # Aviso de renovacion de las transferencias, estos dias antes del vencimiento.
    billing_reminder_days: int = 5
    # Cada cuanto corre el barrido de vencimientos (app/billing/loop.py).
    billing_tick_seconds: float = 900
    # Mercado Pago (suscripciones con debito automatico, fase 3). Sin access token no se ofrece.
    # En sandbox: las credenciales de prueba de la app y, como pagador, el email del comprador de prueba
    # (MP rechaza un pagador real con credenciales de prueba).
    mp_billing_access_token: str = ""
    mp_billing_public_key: str = ""
    mp_billing_webhook_secret: str = ""   # firma x-signature; vacio = el webhook rechaza todo
    mp_billing_test_payer_email: str = ""
    mp_api_url: str = "https://api.mercadopago.com"

    # --- WhatsApp (Cloud API de Meta, docs/features/WHATSAPP.md) ---
    wa_app_id: str = ""
    wa_app_secret: str = ""  # firma X-Hub-Signature-256; vacio = el webhook rechaza todo
    wa_verify_token: str = ""  # challenge GET del webhook; vacio = lo rechaza
    wa_access_token: str = ""
    wa_public_url: str = ""
    wa_graph_version: str = "v25.0"
    # PIN de dos pasos de nuestros numeros (alta manual, sin token propio): retry_register.
    wa_registration_pin: str = ""
    # Fase 2 (Embedded Signup): config de Facebook Login for Business. Apagado hasta tener el Tech Provider: los
    # clientes conectan su numero con su propia app de Meta (docs/ARQUITECTURA.md).
    wa_embedded_signup: bool = False
    wa_config_id: str = ""
    # Coexistencia (Embedded Signup v5): el cliente conecta el numero que ya usa en la app de WhatsApp Business y
    # lo sigue usando en el telefono. Apagado, el alta pide un numero nuevo.
    wa_coexistence: bool = True
    # Claves Fernet separadas por coma (la primera cifra; las otras solo descifran, para rotar).
    wa_token_key: str = ""
    # WhatsApp por QR (no oficial, sidecar wa-qr con Baileys; docs/features/WHATSAPP_QR.md). Apagado en produccion.
    wa_qr_enabled: bool = False
    wa_qr_url: str = "http://wa-qr-gw:8090"
    wa_qr_token: str = ""
    # Tope global de cuentas QR activas (memoria del sidecar; sin medir, lo fija el despliegue).
    wa_qr_max_sessions: int = 4
    # Altas, renovaciones y codigos de vinculacion por cliente y por hora (sin medir).
    wa_qr_links_per_hour: int = 10
    # Reserva para las respuestas del agente y los avisos: envios de campana y seguimiento por QR, por cuenta y
    # ventana movil. Sin medir: tienen que quedar debajo de WA_QR_SENDS_PER_HOUR/DAY del VPS.
    wa_qr_campaign_per_hour: int = 60
    wa_qr_campaign_per_day: int = 400
    # Llamadas de voz por QR (docs/features/WHATSAPP_QR.md, "Llamadas"). Apagado: la oferta da 404 y nada nuevo corre.
    wa_qr_calls_enabled: bool = False
    # Tope global de llamadas QR activas (CPU y memoria del sidecar; sin medir, lo fija el despliegue).
    wa_qr_max_calls: int = 1
    # Lo que espera el worker a que el puente entre a la room antes de dar la llamada por fallida.
    wa_qr_call_join_seconds: int = 45
    wa_signup_per_hour: int = 10      # por cliente
    wa_templates_per_hour: int = 20   # plantillas creadas, por cliente
    # Envios por API (POST /whatsapp/accounts/{id}/messages), por cliente; cuenta tambien los rechazados. Sin medir:
    # un hotel confirma decenas por noche; con una UTILITY a ~US$0,03 el peor caso es ~US$45/dia.
    wa_api_sends_per_hour: int = 60
    # Altas e invitaciones al equipo del cliente (app/api/routers/handoff.py): mails a cualquier dirección.
    team_invites_per_hour: int = 20
    wa_sdk_locale: str = "es_LA"
    # Fase 1: tras estas horas sin mensajes del cliente, un mensaje nuevo abre otra conversacion.
    wa_session_hours: int = 24
    # Junta en un turno los mensajes que llegan seguidos (el equivalente de CONTINUATION_WINDOW).
    wa_debounce_seconds: float = 2.0
    wa_unsupported_reply: str = "Por ahora no puedo ver imágenes ni archivos. ¿Me lo escribís?"
    wa_max_reply_chars: int = 4096  # tope de Meta para un texto; se trunca
    # Topes contra abuso y contra el largo de contexto del LLM (--max-model-len 32768):
    # caracteres por turno (lo que pase se descarta) y turnos por conversacion (despues, otra).
    wa_max_turn_chars: int = 2000
    wa_max_turns: int = 40
    # Audios (fase 3 parcial): entrada por el STT, salida como nota de voz por el TTS.
    # mirror: nota de voz si el turno tuvo algun audio del cliente; never: siempre texto; always: siempre audio.
    wa_audio_reply: Literal["mirror", "never", "always"] = "mirror"
    wa_audio_max_bytes: int = 4 * 1024 * 1024  # Meta acepta hasta 16 MB; 4 MB = mp3 de 128 kbps y 120 s, holgado
    wa_audio_max_seconds: float = 120.0
    wa_audio_max_reply_chars: int = 600  # respuesta mas larga: sale en texto
    wa_audio_concurrency: int = 4  # pedidos simultaneos desde WhatsApp a cada uno (STT, TTS); guarda, sin medir
    wa_audio_voice_flag: bool = True  # "voice": true al enviar: se ve como nota de voz
    wa_audio_too_long_reply: str = "Ese audio es muy largo para mí. ¿Me mandás uno más corto o me lo escribís?"
    wa_audio_empty_reply: str = "No te escuché bien, ¿me lo repetís?"
    wa_audio_error_reply: str = "No pude escuchar el audio. ¿Me lo escribís?"
    # Campañas salientes (app/whatsapp/campaigns.py y sender.py).
    wa_campaign_tick_seconds: float = 5.0   # cada cuanto el sender manda lo que toca segun el ritmo
    wa_campaign_reply_days: int = 7         # una respuesta dentro de estos dias abre la conversacion con la plantilla
    wa_campaign_max_recipients: int = 10_000  # por campaña
    wa_optout_reply: str = "Listo, no te vamos a escribir más. ¡Gracias!"
    # Campañas de voz (app/campaigns/dialer.py, docs/features/CAMPANAS.md).
    call_campaign_tick_seconds: float = 2.0     # cada cuanto el dialer revisa que llamar
    # Llamadas de campaña a la vez entre todos los clientes: deja lugar a las entrantes y la demo. 8 hasta
    # medir la capacidad (docs/capacity/).
    call_campaign_max_concurrent: int = 8
    call_campaign_failure_streak: int = 10      # intentos seguidos fallidos que pausan la campaña (trunk o Anura caidos)
    call_ringing_timeout_seconds: int = 30      # cuanto suena antes de dar la llamada por no atendida
    # Derivacion de llamadas (docs/features/EQUIPO_TELEFONIA.md): canales de la cuenta de Anura (rtp.conf). Una
    # llamada por Anura ocupa uno y una derivada dos; sin canal libre la derivacion no se intenta.
    anura_channels: int = 10

    # --- Observabilidad del hardware (docs/OBSERVABILIDAD.md) ---
    # Prometheus de docker-compose.monitoring.yml; vacio = la pantalla Sistema responde 503 monitoring_off.
    prometheus_url: str = "http://prometheus:9090"
    # Token con el que Prometheus lee /internal/metrics (make monitoring-config lo crea); vacio = 404.
    monitoring_token: str = ""
    # Segundos para marcar 1 despues del whisper (sin el 1 no se conecta: un contestador termina aca).
    handoff_confirm_seconds: int = 8
    # Feriados (fechas YYYY-MM-DD separadas por coma, hora local de billing_timezone): el dialer no marca esos
    # dias (plan, seccion 11). Las campañas de WhatsApp no los miran.
    campaign_holidays: str = ""
    # Webhook de las campañas (app/campaigns/callbacks.py, plan seccion 8): cada cuanto se entrega lo pendiente,
    # tiempo maximo de un POST, intentos por evento (con espera creciente) y si se permite un host privado
    # o http (solo para desarrollo: sin esto un cliente podria apuntar a la red interna).
    campaign_callback_tick_seconds: float = 5.0
    campaign_callback_timeout_seconds: float = 10.0
    campaign_callback_max_attempts: int = 6
    campaign_callback_allow_private: bool = False

    # Herramientas del cliente (docs/features/HERRAMIENTAS.md). Sandbox de codigo (servicio tools-runner, red interna);
    # vacio = sin herramientas de codigo.
    tools_runner_url: str = ""
    tools_runner_token: str = ""
    # Zona de {{today}} y {{now}} en la definicion de un agente y en las herramientas.
    agent_timezone: str = "America/Argentina/Buenos_Aires"

    # Workflows del agente y derivacion por WhatsApp (valores sin medir). Barrido del post-call
    # (app/conversation/workflows.py) y cuanto espera la entrega al operador a que termine.
    workflow_tick_seconds: float = 10
    post_call_wait_seconds: float = 3
    # Barrido de la extraccion final de las llamadas de voz (app/conversation/analysis.py).
    analysis_tick_seconds: float = 2
    # Rotacion por WhatsApp: su barrido, el tope de un toque tardio y el reenvio al operador que la tomo.
    wa_handoff_tick_seconds: float = 10
    wa_handoff_late_minutes: int = 30
    wa_handoff_relay_hours: int = 24
    # Respuesta fija a una persona del equipo que le escribe al numero de avisos, y por cuantas horas desde el aviso.
    wa_team_notice_hours: int = 24
    wa_team_reply: str = "Este número solo envía avisos. Respondele a la persona desde tu WhatsApp."

    # --- Base de conocimiento (docs/features/CONOCIMIENTO.md) ---
    # Embeddings (POST {EMBEDDINGS_URL}/embeddings, compatible con OpenAI). El default de embeddings del
    # catálogo de Atentina lo siembra `seed` desde estas variables; si el catálogo no tiene default, rige el
    # del .env (slug fijo atentina-embeddings-v1). Sin EMBEDDINGS_API_KEY no hay default de embeddings.
    embeddings_url: str = "https://openrouter.ai/api/v1"
    embeddings_api_key: str = ""
    embeddings_model: str = "qwen/qwen3-embedding-8b"
    # Prefijo que se antepone solo a la consulta (no a las entradas): el formato que pide Qwen3-Embedding.
    embeddings_query_prefix: str = ("Instruct: Given a customer question, retrieve the knowledge base entries "
                                    "that answer it\nQuery: ")
    # Espera del embedding de la consulta en la búsqueda (ms). La de guardar usa 10 s fijos.
    knowledge_embed_timeout_ms: int = 800
    # Coseno mínimo para que una entrada cuente como semánticamente parecida a la consulta.
    knowledge_min_similarity: float = 0.5
    # Coseno para agrupar una pregunta de hueco con un `pending` (T6) y con una entrada parecida.
    knowledge_gap_similarity: float = 0.85
    knowledge_entry_similarity: float = 0.75
    # Tope del caché de matrices de embeddings por proceso (LRU por bytes).
    knowledge_cache_mb: int = 128
    # Cada cuanto el barrido despierta si no hay `kick()` ni pendientes que siguen (y limpia contadores viejos).
    knowledge_embed_tick_seconds: float = 300
    # Ritmo del barredor: espera entre tandas (100 textos por tanda, unos 6.000 por minuto).
    knowledge_embed_pace_seconds: float = 1.0

    # --- Frontend ---
    # Build de la SPA (web/, `npm run build`). Si no existe, la API funciona sin UI.
    web_dist_dir: Path = Field(default=BASE_DIR / "web" / "dist")


@cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def __getattr__(name: str):
    """config.VLLM_API_KEY -> settings.vllm_api_key (scripts anteriores a Settings)."""
    if name.isupper() and hasattr(settings, name.lower()):
        return getattr(settings, name.lower())
    raise AttributeError(name)
