# Arquitectura

Plataforma multi-cliente de agentes con IA que atienden por teléfono, WhatsApp y navegador, con inferencia
propia. Este documento es la referencia técnica de la app (API, UI, worker de voz, base). La infraestructura
(GPUs, servicios de inferencia, hosts) está en [`INFRA.md`](INFRA.md), la capacidad en
[`capacity/`](capacity/README.md), el uso de la UI en [`GUIA_UI.md`](GUIA_UI.md) y el detalle de cada función en
[`features/`](features/).

## Componentes

```text
                     ┌──────────────┐  cookie de sesión / API key / OAuth (MCP)
  navegador ────────►│  app :8011   │◄──────────── sistemas y agentes de IA del cliente
  (SPA web/dist)     │  FastAPI     │◄──────────── Meta (/wa/webhook), Mercado Pago (/mp/billing/webhook)
                     │  /api/v1     │── dispatch ──┐
                     └──────┬───────┘              ▼
                            │               ┌─────────────┐   SIP    ┌──────────┐   SIP   ┌───────┐
                     ┌──────▼───────┐       │  LiveKit    │◄────────►│ Asterisk │◄──────►│ Anura │◄── PSTN
                     │ PostgreSQL   │◄──────│  + SIP      │          └────┬─────┘        └───────┘
                     │ (db)         │       └─────┬───────┘               └── TLS :5061 ◄── Meta (llamadas de WhatsApp)
                     └──────▲───────┘             │ job (room)
                            │              ┌──────▼───────┐   HTTP (API OpenAI)
                            └──────────────│ agent        │──────────► vllm-llm, stt-parakeet, vllm-tts
                                           │ worker de voz│──────────► tools-runner (código del cliente)
                                           └──────────────┘
```

| Proceso | Código | Qué hace |
|---|---|---|
| `migrate` | `migrations/`, `app/cli.py` | Una vez antes de `app` y `agent`: `alembic upgrade head` y el seed idempotente. |
| `app` | `app/main.py`, `app/api/` | API `/api/v1`, la SPA, el MCP (`/mcp`), OAuth, los webhooks de WhatsApp y Mercado Pago, las páginas de `llamar.` y `telefono.`. Crea conversaciones y llamadas, admite por tier y despacha el worker a una room de LiveKit. Loops en el lifespan: barrido de WhatsApp, campañas, webhook de campañas, cobros, post-call de los agentes (`post_call_loop`) y rotación de derivaciones por WhatsApp (`handoff_loop`). |
| `agent` | `app/voice/worker.py` | Worker de LiveKit Agents: STT → motor → TTS. Salientes (metadata del despacho) y entrantes (dispatch rule, sin metadata). Las llamadas directas del equipo (sin agente) van por `app/voice/direct.py`. |
| `db` | `app/models/` | PostgreSQL 16: tenencia, agentes, conversaciones, llamadas, todo. |
| `tools-runner` + `tools-egress` | `tools-runner/` | Sandbox Deno para las herramientas de código, con salida a internet solo por Smokescreen ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md)). |
| `crm` | `crm/` | CRM de ventas propio, base `crm` aparte ([`features/CRM.md`](features/CRM.md)). |
| `registros` | `apps/registros/` | App de fichas con API `/v1` y panel propio, base y rol `registros` en el mismo `db`; perfil de compose, sin `.env` de la plataforma ([`features/REGISTROS.md`](features/REGISTROS.md)). |

`app` y `agent` son la misma imagen (`Dockerfile` multi-etapa: Node compila la SPA y Python la sirve) con
distinto comando. **Un solo worker de uvicorn:** el debounce y el lock por contacto de WhatsApp, el cupo de ritmo
del dialer, los límites de login y el `api_limiter` viven en memoria; con más de un worker se rompen.

## Código

```text
app/
  main.py            create_app(): routers en /api/v1, webhooks, MCP, OAuth, hosts llamar./telefono., SPA; lifespan con los loops
  config.py          Settings (pydantic-settings, .env)
  db.py              Base, jsonb, engine y sessionmaker. Dos pools: `get_request_sessionmaker` (solo `get_db`) y `get_sessionmaker` (loops, WhatsApp, motor, catálogo). La sesión de `get_db` espera al loop con la conexión tomada: no se consulta desde el loop sin `to_thread` (riesgo aceptado: endpoints `async` que commitean y piden otra conexión, bloquean hasta 30 s)
  runtime.py         ConversationEngine compartido por API y worker
  cli.py             seed (tier Interno, cliente atentina, agentes de referencia, número de Anura), create-admin, create-api-key,
                     agents-reference (pasa a los agentes de atentina su referencia reescrita)
  api/
    deps.py          sesión de base, Principal (usuario, API key, OAuth, soporte), require_admin, require_not_support,
                     scoped_client_id, client_ip, rate_limit, inference_access
    http.py          middlewares: tope de cuerpo, CSRF por Origin, HTTPS, headers (CSP, HSTS)
    schemas.py       contratos pydantic (fuente del OpenAPI y de los tipos de la UI)
    errors.py        ServiceError -> JSON {detail, code, errors}; 500 sin detalles internos
    oauth.py         OAuth 2.1 del MCP: metadata .well-known, /oauth/authorize|register|token|revoke, grants
    call_link_host.py   página pública de llamar.<dominio>/<token>
    phone_app_host.py   teléfono del equipo en telefono.<dominio>
    web_chat_host.py    chat web embebible: loader, iframe con CSP por widget (host chat.) y página de prueba
    internal_metrics.py  /internal/metrics para Prometheus
    routers/         un archivo por recurso (ver "API")
  services/          negocio sin HTTP (lo usan la API, el MCP y el worker)
    quota.py         admisión con lock, consumo del mes, saldo en curso, canales de Anura, derivaciones
    limits.py        límites efectivos (tier + ajustes) y check_* por función del plan
    features.py      TIER_HAS y plan_features (GET /plan/features)
    calls.py         salientes, pruebas, loadtest y entrantes (start_inbound); borrado
    livekit.py       despacho, tokens de participante, trunks SIP en caliente
    agents.py        alta, validación, versionado, archivo
    phone_numbers.py, phones.py      inventario de números; normalización E.164 única
    contacts.py, blocked_numbers.py  agenda, bajas por canal, números bloqueados
    campaigns.py, campaign_calls.py, campaign_reports.py, campaign_callbacks.py   campañas (común, intentos de voz, reportes, webhook)
    handoff.py, ip_phones.py, events.py   equipo, áreas, horario; teléfonos IP en nuestro Asterisk; registro de eventos
    direct_calls.py  llamadas directas: saliente, presencia, timbre del panel, respaldo al agente
    call_links.py    link público para llamar
    web_widgets.py   chat web embebible: widget del agente, dominios permitidos y vista pública
    web_chats.py     sesiones y mensajes del visitante (admisión, SSE con un worker, cierre y barrido) y la lista y el detalle del panel
    images.py        imágenes de los activos públicos (recorte y recodificación del link y del chat)
    tools.py         herramientas, secretos y credenciales del cliente
    llm_connections.py  conexiones de LLM del cliente (BYOK)
    inference_catalog.py  catalogo de inferencia de Atentina: servidores, modelos, clientes habilitados y sus reglas (admin)
    reports.py, report_stats.py      lista y detalle de conversaciones; reportes agregados en SQL
    inference.py, api_usage.py, api_requests.py   gateway de la API de inferencia, cupos y log por pedido
    oauth.py, mcp_usage.py           OAuth 2.1 del MCP; uso por herramienta
    branding.py      marca blanca: colores, contraste, logo
    signup.py, legal.py, legal_gate.py   registro autoservicio; aceptaciones y pedidos de baja; corte por condiciones
    security.py, profile.py, session_switch.py, ratelimit.py   argon2, JWT, API keys; perfil; pase de sesión panel↔teléfono; topes en memoria
    wa_routing.py    ruteo por contacto de WhatsApp
    system_status.py, platform_metrics.py   pantalla Sistema del admin; métricas para Prometheus
    tts.py, voices.py, demo.py, contact.py  prueba de voz, catálogo, demo y formulario de la landing
    errors.py        NotFound, Forbidden, Conflict, Invalid, QuotaExceeded, Upstream
  models/            ORM SQLAlchemy 2: tenancy, agents, conversations, calls, campaigns, handoff, whatsapp, tools,
                     llm, inference, oauth, billing, legal, call_links, web_chat, contact
  conversation/      el motor: engine, models (Workflow = definición), workflow (validación y resultado), store,
                     variables ({{x}} de la conversación), legacy (conversión de definiciones viejas), opening_audio,
                     recordings, workflows (post-call durable)
  agents/            templates/*.json (asistente y una por rubro), reference/*.json (agentes de referencia),
                     definitions.py (DbDefinitions), templates.py (en blanco, objetivo del prompt, referencia)
  llm/               client.py (OpenAI, tools nativos, streaming), spec.py (ModelSpec y Dialect: qué acepta cada modelo),
                     catalog.py (modelos de la plataforma: DbCatalog de la base y EnvCatalog del .env),
                     checks.py (prueba json_schema y listado de modelos), anthropic_client.py, resolver.py (qué LLM por turno),
                     prompt.py, params.py (hiperparámetros), platform_tools.py (end_call, transfer_call, repeat_last_reply), external.py (tu propio agente)
  tools/             herramientas del cliente: schema, runtime (http, code, SSRF), conversation (el turno con herramientas)
  voice/             worker.py, latency.py, speech_text.py (texto a palabras para el TTS, es-AR), handoff.py (transferencia),
                     attention.py (watchdog de silencio, turn_attention), listen.py (VAD + STT por frase), direct.py (llamadas directas)
  whatsapp/          webhook (firma), graph.py (Cloud API), store.py, service.py (turnos, barrido), audio.py (notas de voz),
                     signup.py (Embedded Signup), own_app.py (app de Meta del cliente), crypto.py, campaigns.py, sender.py,
                     handoffs.py (derivación a personas por texto: rotación, entrega, reenvío), team_notify.py (plantillas al equipo),
                     api_send.py (envío por API: plantilla de Meta o texto por QR)
  campaigns/         loop.py (por canal), dialer.py (voz), voicemail.py (contestador), callbacks.py (webhook)
  billing/           service.py (ciclo del plan), mp.py (Mercado Pago), webhook.py, loop.py (vencimientos)
  legal/             texts/ (condiciones y privacidad con versión), sync.py (copia a la landing)
  mail/              Resend: sender, layout, messages (bienvenida, número, clave), notify
  mcp/               server.py (POST /mcp), catalog.py (herramientas), guides.py (resources y prompts), docs.py (genera el catálogo)
web/                 SPA React (ver "Frontend")
crm/                 FastAPI propio: routes (leads, outreach, reminders), services (Resend, GA, envío), migrations
apps/                apps aparte, cada una con su imagen, su base y su compose: registros/ (fichas; no importa app/ ni crm/)
tools-runner/        server.ts (POST /run) y runner.js (un proceso Deno por ejecución); egress/ (Smokescreen)
landing/             sitio público Astro ([`features/LANDING.md`](features/LANDING.md))
migrations/          Alembic, 0001 a 0070
tests/               pytest, solo con LLM falso
scripts/             ops, capacidad, loadtest, evals, dev_backend.sh
```

**Capas:** los routers validan la entrada, resuelven permisos y llaman a `services/`; los servicios tienen la
lógica y levantan `ServiceError` sin saber de HTTP; los modelos son solo persistencia. El worker de voz y el MCP
usan los mismos servicios (el MCP, por dentro de `/api/v1`).

**Migraciones principales:** 0002 tenencia, 0003 inventario de números, 0004-0005 WhatsApp y Embedded Signup,
0009 API de inferencia, 0011 ajustes de límites, 0012 cobros, 0015 ruteo de WhatsApp, 0016 conexiones de LLM,
0017 agenda y campañas, 0018-0019 links para llamar, 0020 resumen por email (sin uso desde 0064), 0021 números bloqueados, 0022
`api_requests`, 0023-0024 equipo, derivaciones y eventos, 0025-0026 funciones por plan, 0028-0029 OAuth y uso
del MCP, 0030 agente propio por plan, 0031 legal, 0032 herramientas, 0033 un solo motor y `tool_versions`, 0034
marca blanca, 0035 secretos y credenciales del cliente, 0036 reportes, 0037 `tiers.internal`, 0038 app de Meta
propia, 0039 llamadas directas, 0040-0041 agenda, 0042 limpieza (columnas sin uso y slug `demo_booking`), 0048 workflows
pre-call y post-call y derivación por WhatsApp de texto, 0049 tope de retomas de esa rotación, 0050 orden o rotativa en la
entrante al equipo, 0057 definiciones guardadas a la forma con `prompt` (y `definition_legacy` para la vuelta atrás), 0058 contenido de la API
(ajuste en `clients` y `api_requests.content_bytes`), 0060 reparto agente/equipo de la entrante, 0061 coexistencia, 0062 minutos unificados, 0064 una persona por usuario y rol del cliente
de WhatsApp y 0062 minutos unificados (`tiers.call_minutes` y `tiers.unified_minutes`), y 0074 teléfonos IP del equipo.

## Modelo de datos

```text
tiers 1───* clients 1───* agents 1───* agent_versions
                │            ├───* agent_secrets
                │            └───1 call_links
                ├───1 client_branding, ───* subscriptions, ───* billing_payments
                ├───* phone_numbers (SET NULL al liberar) ───* phone_number_members
                ├───* users (rol client)              users (rol admin: sin cliente)
                ├───* api_keys ───* api_usage_daily, api_requests
                ├───* client_limit_adjustments
                ├───* contacts, contact_optouts, blocked_numbers
                ├───* campaigns 1───* campaign_contacts ───* call_logs (intentos)
                │              1───* campaign_callbacks
                ├───* team_members ───* handoff_area_members *─── handoff_areas
                ├───* user_presence, events
                ├───* tools 1───* tool_versions; tool_runs
                ├───* client_secrets, credentials, llm_connections
                ├───* knowledge_bases 1───* knowledge_entries 1───* knowledge_media
                │               └───* knowledge_gaps 1───* knowledge_gap_conversations
                ├───* wa_accounts 1───* wa_routes, wa_threads, wa_account_status_log
                └───* conversations 1───1 call_logs        (voz y web)
                         │          1───1 wa_threads       (WhatsApp)
                         │          1───* wa_messages, handoff_legs, call_rings
                         └── agent_id + agent_version (la versión con que corrió)
users ───* oauth_grants ───* oauth_codes, oauth_tokens;  oauth_clients;  mcp_tool_usage
legal_acceptances, consumer_requests, contact_requests (sueltas, con client_id opcional)
```

Las fechas se guardan en UTC sin zona; la API las devuelve con zona. NULL en un límite es ilimitado y 0, no
incluido.

### Tenencia, planes y acceso

| Tabla | Claves y reglas |
|---|---|
| `tiers` | Límites de llamadas: `max_concurrent_calls`, `max_calls_per_hour`/`_day`/`_month`, `call_minutes` (bolsa unificada, `unified_minutes=true`) o `inbound_minutes`/`outbound_minutes` (`unified_minutes=false`), `max_phone_numbers`. Campañas y agenda: `campaign_channels` (`[]`, `whatsapp`, `voice`), `max_campaigns_per_month`, `max_campaign_contacts`, `max_campaign_concurrency`, `max_contacts`, `campaign_followup`. Inferencia: `api_llm_input_tokens`, `api_llm_output_tokens`, `api_tts_minutes`, `api_stt_minutes`, `api_rate_limit`. Funciones: `max_call_links`, `max_team_members`, `max_tools`, `max_knowledge_entries` (entradas de la base de conocimiento; 0 = no incluido, NULL = sin tope, default 0), `media_storage_mb` (MB para imágenes y videos de las herramientas y de la base de conocimiento, cuota compartida por `sha256`; 0 = no incluido, NULL = sin tope, default 200), `code_tools`, `whatsapp`, `max_wa_qr_accounts` (0 = no incluido, NULL = sin tope), `external_agent`, `white_label`, `advanced_reports`, `direct_calls`. Chat web: `max_web_widgets`, `web_chat_conversations_month`, `web_chat_max_concurrent`, `web_chat_turns_month`. Venta: `price_ars` (NULL = no se vende por el dashboard, 0 = el gratis del registro), `public` (se ofrece en el registro y en Plan), `sort`. `internal`: el tier de Atentina, no se ofrece ni cuenta en las estadísticas. Ver "Funciones por plan". |
| `clients` | `slug` único, `tier_id` (RESTRICT), `active`, `created_via`, datos fiscales (`legal_name`, `tax_id`, `tax_condition`), `call_emails` y `call_emails_to` (sin uso desde 0064), `direct_recording_notice`, `industry` y `website` (asistente de primera vez, [`features/PRIMERA_VEZ.md`](features/PRIMERA_VEZ.md)), contenido de la API (`store_api_content`, `true`; `api_content_retention_days`, 30, NULL = indefinido). |
| `client_limit_adjustments` | Ajuste de un límite numérico del tier para un cliente: `field`, `mode` (`add`/`set`), `value`, `starts_on`/`ends_on` (inclusive, `BILLING_TIMEZONE`), `note`, `created_by`. Ver "Límites por tier". |
| `client_branding` | 1:1 con el cliente (PK `client_id`): `enabled`, `logo`, `logo_ratio`, `color_primary`, `color_header`, `color_accent`, `powered_by`, `updated_by`. Ver "Marca blanca". |
| `users` | `email` único; `role` admin o client (CHECK: client ⇔ `client_id`); `client_role` admin o user dentro del cliente (nulo = Usuario; todo usuario `client` tiene una persona en `team_members`, 0064); hash argon2; `session_version`; `welcomed_at`; `last_login_at`; `phone` y `phone_verified_at` (celular del registro, verificado por WhatsApp para la llamada de prueba). |
| `api_keys` | SHA-256 (`key_hash` único), `prefix` visible, `revoked_at`, `last_used_at`, `scopes` (ver "Autenticación"). |
| `studio_items` | Lo sintetizado y transcripto en el Estudio, con los segundos que descuenta de `api_tts_minutes` o `api_stt_minutes` (`origin='voice_test'`: pruebas de voz, que no descuentan ni se crean) ([`features/ESTUDIO.md`](features/ESTUDIO.md)) |
| `api_usage_daily`, `api_requests` | Consumo de la API de inferencia por día y key (pedidos, tokens, segundos de TTS/STT) y un registro por pedido (`kind`, `status`, `http_status`, `duration_ms`, `ttfb_ms`, tokens, segundos, `voice`, `source`: la API o una prueba de voz, que no suma al cupo) y `content_bytes` (NULL = sin contenido). El contenido va a disco, en `CALL_RECORDINGS_DIR/api/<cliente>/<día UTC>/<pedido>/` (`app/services/api_content.py`): lo vence la purga del barrido de cobros según los días del cliente, se borra con el cliente y se sincroniza sin cifrar a R2 con los audios ([`API_INFERENCIA.md`](API_INFERENCIA.md)). |
| `subscriptions`, `billing_payments` | Plan pago: `method`, `status` (`pending`, `active`, `past_due`...), `current_period_end`, `grace_until`, `pending_tier_id`, `cancel_at_period_end`, `mp_preapproval_id`; pagos con `amount_ars`, `paid_on`, `period_end`, `mp_payment_id`, `recorded_by` ([`features/COBROS.md`](features/COBROS.md)). |
| `legal_acceptances`, `consumer_requests` | Cada aceptación (`document`, `version`, `sha256`, `statement`, `channel` `signup`/`panel`, IP, user agent) y los botones de arrepentimiento y de baja (`kind`, `code`, `status`) ([`features/LEGAL.md`](features/LEGAL.md)). |
| `oauth_clients`, `oauth_grants`, `oauth_codes`, `oauth_tokens`, `mcp_tool_usage` | OAuth 2.1 del MCP (registro dinámico o por documento, permiso por usuario y cliente con `scope` y `resource`, PKCE) y uso por día, cliente y herramienta ([`features/MCP.md`](features/MCP.md)). |

### Agentes, conversaciones y llamadas

| Tabla | Claves y reglas |
|---|---|
| `agents` | `(client_id, slug)` único; `version` y `definition` vigentes (copia de la última versión); `definition_legacy` (la definición de antes de la 0057, solo para la vuelta atrás); `archived_at`. |
| `agent_versions` | `(agent_id, version)`; inmutables, con `created_by` y `definition_legacy`. |
| `agent_test_cases` | Caso de eval: copia de la conversación (`snapshot` con mensajes, turno del usuario y variables sin las `tool:*`), resultados de herramienta grabados (`tool_results`), `checks`, `known_failure`, origen (`source_conversation_id`, SET NULL al borrar la llamada) y versión de origen. Por cliente y agente ([`features/CASOS_DE_PRUEBA.md`](features/CASOS_DE_PRUEBA.md)). |
| `agent_test_runs` | Corrida: `status` (queued/running/done/failed/cancelled), `repetitions`, `variants` (publicada y, con cambios, borrador), copia de nombre y chequeos de cada caso, `results`, `summary` (el `pasa X/N` y los `models` por variante, para lista e historial sin bajar `results`), `done/total`, tokens, `tool_revisions`, error, fechas y `cancel_requested_at` (pedido de cancelación de una en curso). Índice único parcial: una sola queued/running por agente. |
| `conversations` | Estado del motor (`fields`, `messages`, `progress`; un mensaje con `dtmf` son teclas marcadas, texto `Marcó 123`: [EQUIPO_TELEFONIA](features/EQUIPO_TELEFONIA.md#teclas-marcadas)), `client_id`, `agent_id` + `agent_version` (RESTRICT; `agent_id` nulo en las directas), `channel` (`voice`, `whatsapp` o `webchat`, fijo al crearla), `status`. Al terminar: `outcome` (solo plataforma: `fuera_de_tema`; `goal`, congelada con sus valores históricos, ya no se escribe), `conversion` (`complete`, `partial`, `empty`), `llm_input_tokens`/`llm_output_tokens`. Post-call del agente: `post_call_status` (`armed`, `pending`, `running`, `done`, `failed`), `post_call_attempts`, `post_call_next_at` y `post_call_note` (solo el mensaje para el operador). Extracción final de una llamada de voz en la cola de la app: `analysis_status` (`armed`, `pending`, `running`, `done`, `failed`; NULL si no corresponde: WhatsApp, texto, sin `analysis`, tu propio agente o anterior), `analysis_attempts` y `analysis_next_at`; con `armed`, `pending` o `running` el post-call espera. `legacy_workflow_id` para las anteriores a los agentes. |
| `conversation_media` | Un medio (imagen o video) que devolvió una herramienta o `send_media` en un turno, rechazados incluidos (sin archivo): `client_id` y `conversation_id` (CASCADE), `turn`, `tool_slug` (el de la herramienta o `knowledge:<base>`), `tool_revision` (el de la herramienta o de la base), `sha256`, `mime`, `bytes`, `width`, `height`, `duration_ms`, `caption`, `status` (`ok`, `rechazado`, `enviado`, `fallido`), `reason`, `source_host`, `created_at` y `expires_at`. Índices por `(client_id, sha256)`, `expires_at` y `conversation_id`. |
| `knowledge_bases`, `knowledge_entries`, `knowledge_media`, `knowledge_gaps`, `knowledge_gap_conversations`, `knowledge_search_minutes` | Base de conocimiento ([`features/CONOCIMIENTO.md`](features/CONOCIMIENTO.md)): bases por cliente (`slug` único, `description`, `revision`), entradas (`title`, `content`, `enabled`, `source`, `media_text`, `embedding` bytea float32, `embedding_model` hasta 255, `updated_by`; `tsv` generada en PostgreSQL con `unaccent` e índice GIN), medios por entrada (hasta 5; `sha256`, `mime`, `bytes`, medidas, `description`, `position`; índice `(client_id, sha256)`; archivo en `RECORDINGS_DIR/knowledge/<client_id>/<sha256>.<ext>`, que va al espejo de R2 sin cifrar y cuenta en la cuota `media_storage_mb` compartida por `sha256` con `conversation_media` de las herramientas), huecos (`question`, `question_norm`, `team_answer`, `occurrences`, `status`, `answered_at`, `entry_id`/`similar_entry_id` SET NULL) y sus conversaciones (`excerpt`); búsquedas por minuto y origen (`atentina` o `cliente`: `ok`, `failed`; PK `minute, source`) para la métrica de la alerta. |
| `call_logs` | Una por conversación de voz: `mode` (`saliente`, `entrante`, `prueba`, `web`, `loadtest`, `directa`, `celular`: de prueba al celular verificado, sin minutos), `status` (`pendiente`, `sonando`, `en_curso`, `finalizada`, `fallida`, `rechazada`, `cancelada`), `phone`, `phone_number_id`, inicio, fin, `duration_seconds`, `latency`, `ended_reason`, `sip_status`, `room` (para cortar), `campaign_contact_id`, `call_link_id`, `from_landing` (prueba de la demo de la landing, no del panel), `summary_email`, `user_id` y `answered_by` (`agent`/`team`), `opted_out_confirmed`, `line_id` (entrante: `UNIQUEID` del canal de Asterisk, nombre de su grabación completa), `split_arm`/`split_reason`/`split_percent`/`split_experiment` (reparto agente/equipo de la entrante: brazo, motivo, porcentaje y experimento; NULL sin reparto), `wa_account_id` (llamada de WhatsApp por QR: la cuenta que la recibió; FK SET NULL; la API la expone como `via: "whatsapp_qr"`). Base del consumo. |
| `phone_numbers` | `e164` único; `client_id` NULL = libre; `agent_id` solo con cliente (CHECK); `label`, `provider`, `assigned_at`, `suspended_at`. Quién atiende: `answer_mode` (`agent`, el default, o `team`), `strategy` (`sequential`/`round_robin`, con `last_member_id`: la última que atendió en su celular), `ring_first`, `ring_seconds`, `schedule`, `team_fallback` (`agent`, `member`, `voicemail`, `hangup`), `team_fallback_member_id` (la persona de `member`; SET NULL), `team_fallback_message`, `team_connect_on_answer` (conecta apenas atiende el teléfono), `team_hold_music`, `team_retry_seconds`/`team_retry_interval_seconds`/`team_retry_message` (reintentos antes del respaldo), `team_busy_message`/`team_no_answer_message` (aviso apenas una persona da ocupado o no atiende, una vez por motivo), `record_full_call` (graba la llamada completa; marcador del spool en `app/services/line_spool.py`), y el reparto agente/equipo ([EQUIPO_TELEFONIA](features/EQUIPO_TELEFONIA.md#reparto-agenteequipo-ab)): `agent_percent` (0-100, con `team`), `split_experiment`/`split_started_at` y `split_max_agent_calls` (tope de activas del brazo agente); personas en `phone_number_members`. |
| `call_links` | Un link por agente: `token`, textos de la página, `image`, `max_call_seconds`, `max_concurrent`, `daily_minutes`, `paused`, `revoked_at` ([`features/LINK_LLAMADA.md`](features/LINK_LLAMADA.md)). |
| `web_widgets` | Un chat web por agente: `token`, `allowed_origins` (frame-ancestors), apariencia (`title`, `subtitle`, `image`, `color`, `position`, `privacy_url`), `paused`, `revoked_at`, `last_seen_host`/`last_seen_at`. Un widget activo por agente; la apertura es el `first_message` del agente ([`features/CHAT_WEB.md`](features/CHAT_WEB.md)). |
| `web_chats` | Una por conversación del chat web: `conversation_id` (PK), `widget_id`, `client_id`, `agent_id`, `site_host`, `page_url`, `turns`, `last_user_at`, `closed_at`, `close_reason` (`idle`, `limit`, `widget_off`). Sin IP. El texto va en `conversations.messages` (canal `webchat`). Cuenta para los límites del mes de facturación en que empezó (`services/web_chat_usage.py`): conversaciones y `SUM(turns)`; a la vez, abierta con un mensaje del visitante en 5 min. `GET /clients/{id}/usage` lo devuelve en `web_chat`. |
| `blocked_numbers` | `(client_id, phone)` con `note`: sus entrantes (línea o WhatsApp) se cortan sin atender. API `/blocked-numbers`. |
| `contact_requests` | Formulario de contacto de la landing, con `email_status`. |

### Campañas, equipo y herramientas

| Tabla | Claves y reglas | Detalle |
|---|---|---|
| `contacts` | `phone` (E.164) único por cliente, `name`, `email`, `notes`, `source`, `archived_at`. **No se borran, se archivan**; `max_contacts` cuenta los activos. | [`CAMPANAS.md`](features/CAMPANAS.md) |
| `contact_optouts` | Bajas por `(client_id, phone, channel)` (`whatsapp`, `voice`, `all`) y `source`; siguen aunque el contacto se archive. | ídem |
| `campaigns`, `campaign_contacts`, `campaign_callbacks` | Campaña por `channel` (`whatsapp` o `voice`, CHECK por canal) con `status`, horario, programación, `purpose`, webhook (`callback_url`, secreto cifrado); cada contacto con `vars`, `status`, `result`, intentos y seguimiento; cola del webhook. | ídem |
| `team_members`, `handoff_areas`, `handoff_area_members` | Personas (`phone`, `user_id`, `whatsapp_notify`, `ip_phone_user`/`ip_phone_md5`: su teléfono IP en nuestro Asterisk), áreas con estrategia, timbre, horario, respaldo, `return_digits`, mensajes, rutas (`after_hours_area_id`, `no_answer_area_id`) o persona de «si nadie atiende» (`no_answer_member_id`), `delivery` (`call`/`whatsapp`), `connect_on_answer` (conectar al atender, para una centralita o IVR) y `whatsapp` (cuenta y plantillas); miembros en orden. | [`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md), [`TELEFONOS_IP.md`](features/TELEFONOS_IP.md) |
| `handoff_legs` | Cada intento de pasar la llamada a una persona (o de sonar el celular en una entrante al equipo): `result` (con la rotación por WhatsApp, también `whatsapp_sent` e `interrupted`), `sip_status`, tiempos, `billed_seconds` (minutos del plan; en el modo separado, salientes), `wamid` (la plantilla enviada) e `ip_phone` (el tramo fue a un teléfono IP, sin canal de Anura). | ídem |
| `user_presence`, `call_rings` | Disponible en el panel (pulso, TTL 60 s); timbre de una entrante al equipo por usuario (el primero que atiende se queda). | ídem |
| `events` | Línea de tiempo (`call.*`, con `call.dtmf` por tecla de quien llama, `handoff.*`, `hold.*`, `team.*`, `workflow.*`), `id` incremental para leer con cursor. Por WhatsApp de texto, los `handoff.*` llevan `channel: whatsapp`; `handoff.ignored` (una segunda derivación con otra viva) trae `area`, `live_area`, `live_status` y `other_conversation`. | ídem |
| `tools`, `tool_versions`, `tool_runs` | Herramienta del cliente (`slug`, `type` `http`/`code`, `definition`, `revision`, última prueba), cada revisión (las dos con `definition_legacy`) y cada ejecución (`ok`, `status_code`, `ms`). | [`HERRAMIENTAS.md`](features/HERRAMIENTAS.md) |
| `client_secrets`, `agent_secrets`, `credentials` | Secretos del cliente con valor propio opcional por agente (cifrados, `last4`) y credenciales de autenticación de una API. | ídem |
| `llm_connections` | Conexión de LLM del cliente: `kind` (`openai_compatible`, `openrouter`, `anthropic`), `base_url`, `api_key_enc`, `default_model`, `json_mode`, última prueba. | [`LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md) |
| `inference_servers` | Servidor del catálogo de Atentina: `kind` (`openai_compatible`, `openrouter`), `base_url`, `api_key_enc` (NULL = clave interna), `last4`, afinidad, reintentos, timeout, `enabled`. | ídem, "Modelos de Atentina" |
| `inference_models` | Modelo del catálogo: `slug` inmutable, `server_id`, `model`, `task` (`chat` o `embedding`, inmutable), `provider` (solo OpenRouter), `reasoning`, `params`, `defaults`, `thinking_defaults`, `query_prefix` (embeddings, hasta 500), `is_default` único parcial por `task`, `enabled`, última prueba. | ídem |
| `inference_server_clients` | Cliente habilitado en un servidor restringido (PK `server_id` + `client_id`): `api_key_enc` (NULL = la key global del servidor, cifrada como las demás), `last4`, `created_by`. Sin fila, el cliente no usa los modelos de ese servidor. | ídem |

### WhatsApp

Detalle en [`features/WHATSAPP.md`](features/WHATSAPP.md).

| Tabla | Claves y reglas |
|---|---|
| `wa_accounts` | Un número: `phone_number_id` único entre las no archivadas, `waba_id`, `business_id`, número visible, `client_id`, `agent_id` (RESTRICT), `access_token` (NULL = `WA_ACCESS_TOKEN`; cifrado con `WA_TOKEN_KEY`), `pin_enc`, `active`, `attendance` (`agent` u `owner`: quién atiende el número), `answer_calls` (cuenta QR: el agente atiende las llamadas de voz), `on_biz_app` (el número sigue en la app de WhatsApp Business), `status` (`connected`, `pending`, `disconnected`) con motivo, `quality_rating`, `messaging_limit`, `source` (`manual`, `embedded_signup`, `coexistence`, `own_app`), `connected_by`. Con `own_app` (app de Meta del cliente): `app_secret` y `verify_token` cifrados y `webhook_key` (única: su webhook es `/wa/webhook/<clave>`). `archived_at`: archivada, no existe para la operación (`store` la ignora) y conserva el historial. Sin borrado: se desactiva o se archiva; el agente y el cliente con cuentas, aunque sean archivadas, no se borran (se archiva el agente, se desactiva el cliente). |
| `wa_routes` | Ruteo por contacto de una cuenta: `(account_id, agent_id)` con la lista `contacts` (wa_id). Un contacto en una sola regla. |
| `wa_threads` | Una por conversación de WhatsApp: cuenta, `wa_id`, nombre del perfil, `last_user_at`, `closed_at`. Más el estado de la derivación a una persona del equipo: `handoff_status` (`sending`, `waiting`, `delivering`, `accepted`, `closed`), área, tramo vigente, inicio, cierre, `handoff_deadline`, `handoff_voice_note`, `handoff_delivery_tries` y `handoff_retakes`. |
| `wa_messages` | Uno por `wamid` (dedupe de reenvíos de Meta), dirección, tipo (con `team_notice` y `team_relay` para lo enviado al equipo), `origin` (`app` en el eco de lo que el dueño manda desde la app), estado (`not_sent`: falló antes de Meta) y error, `client_id` y `detail` (propósito, área, persona, plantilla con valores, campaña); el texto de los chats va en `conversations.messages`. |
| `wa_account_status_log` | Cada cambio de estado, calidad o límite de una cuenta (reportes). |
| `wa_media_uploads` | Caché del `media_id` de Meta por `(account_id, sha256)` con `uploaded_at`: una fila por cuenta y medio subido; la vencida se renueva subiendo el medio de nuevo. `account_id` FK `wa_accounts` (RESTRICT: las cuentas se archivan, no se borran). |

**Migraciones:** el esquema lo manejan las de Alembic (`make migrate`; antes de desplegar, `make migrate-test`
contra una copia del backup). Un cambio de modelo va con una migración nueva, probada de ida y vuelta en
PostgreSQL y SQLite; `alembic check` no tiene que dar diferencias. `create_all` solo para SQLite en tests y evals.
La **0057** reescribió las definiciones guardadas con `legacy.upgrade` (`prompt`, `first_message` y `analysis`) y las
herramientas con `{{vars.x}}`/`{{contact.x}}` a `{{x}}`, y dejó la de antes en `definition_legacy` (la escribe y la
lee la migración; la app no la usa). `make migrate-down REV=0056` la restaura; aborta, sin tocar nada, si hay
definiciones nuevas sin copia (después de la migración), y ahí se vuelve con el backup.

## Definición de un agente

La definición es un JSON (`app/conversation/models.py`, clase `Workflow`; JSON Schema en
`GET /api/v1/agents/schema`):

```json
{
  "id": "ventas", "version": 3, "record_audio": false,
  "generation": {"params": {"temperature": 0.5, "enable_thinking": false}},
  "agent": {"name": "Sofía", "language": "es-AR", "voice": "sofia"},
  "prompt": "# Identidad\nSos Sofía, asesora de Acme…\n\n# Objetivo\n…\n\nDeuda: {{deuda}}. Hoy es {{today}}.",
  "first_message": "Hola {{nombre}}, te habla Sofía…",
  "variables": [{"name": "deuda", "default": "", "description": "Lo que debe, del pre-call"}],
  "analysis": {
    "summary": true, "prompt": "…",
    "fields": [
      {"name": "contact_name", "label": "Nombre", "description": "Nombre", "type": "string"},
      {"name": "wants_demo", "description": "Quiere una demo", "type": "boolean"}
    ]
  }
}
```

- `id` y `version` los fija la app (slug y número de versión).
- **`variables` y `analysis.fields` son listas con `name`**, no mapas: `agents.definition` es `jsonb`, que no conserva
  el orden de las claves de un objeto, y su orden es el del análisis, el editor y el detalle. La forma mapa da 422
  ("debe ser una lista"). En el código, `Workflow.variable_specs` y `Workflow.analysis_fields` dan `{nombre: spec}`
  en ese orden.
- **`prompt`** (hasta 40.000 caracteres): va tal cual al LLM, después de las instrucciones del canal. Los títulos `#` son
  convención de las plantillas (`# Objetivo` da `AgentOut.objective`), no los lee el motor. **`first_message`**
  (hasta 1.000): lo primero que dice el agente en una llamada; por WhatsApp entrante escribe primero la persona, y en
  el chat web es la apertura que se muestra y se guarda (renderizada para `webchat`).
- **Variables** (`app/conversation/variables.py`): `{{x}}` se sustituye en `prompt`, `first_message`,
  `analysis.prompt`, descripciones de campos, mensajes de derivación y herramientas; nada se agrega solo. Un espacio por conversación en
  `progress.variables` (texto, número o booleano; hasta 30 y 2.000 caracteres por valor), con `hidden_variables` y
  `variable_sources`. Fuentes, de menor a mayor: `default` de `variables` < `contact` (agenda o columnas de la
  campaña, nombre normalizado sin acentos ni mayúsculas) < `request` (`variables` de `POST /calls` y
  `POST /conversations`) < `pre_call:<slug>` < `tool:<slug>` (siempre pisa). Del sistema, no pisables: `call.id`,
  `call.from`, `call.to`, `call.phone` (la otra punta), `call.direction`, `call.mode`, `channel`, `agent.slug`,
  `agent.version`, `today` y `now` (los de la hora de inicio, `AGENT_TIMEZONE`). Nombres de usuario
  `[a-z][a-z0-9_]{0,63}` salvo `channel`, `today` y `now`. Una sola pasada (un valor con `{{y}}` no se vuelve a
  renderizar); lo que no tiene valor queda vacío y el texto se acomoda. Las ocultas (`hide` del `assign`) van a
  herramientas y a los mensajes de derivación, nunca al LLM (prompt, análisis, headers del agente externo). `call.*` sale
  de `progress.call`, que arma quien crea la conversación (`new_conversation(variables=, call=)`): saliente y
  celular, `from` nuestro número y `to`/`phone` el de la persona, `outbound`; entrante, `from`/`phone` quien llama y
  `to` el número marcado, `inbound`; WhatsApp, `+wa_id` y el número de la cuenta (`outbound` si responde a una
  campaña, con los datos de su contacto); prueba, link y `POST /conversations` (`mode` `api`), `inbound` con el
  número simulado si hay. Catálogo para UI y MCP: `GET /variables/catalog` (`variables.catalog()`, igual para todos),
  con `defaults`: `analysis_prompt` para los botones "Partir del predeterminado" / "Restaurar el predeterminado" del
  editor y los textos sugeridos (`channel_instructions`, `summary_instructions`, `handoff_summary_prompt`,
  `repeat_when`), y `protocol` (`[{key, label, text, channels}]`): los textos fijos que recibe el modelo además de la
  definición y las herramientas (marca de las notas de voz, teclas, arranque con Anthropic, nota y error de las
  herramientas del cliente, recorte, resultado de `transfer_call`, formato del resumen de derivación, línea y
  resultado omitido de una herramienta en el análisis, y estructura del pedido del análisis). Los arma
  `app/llm/protocol.py` desde las constantes que usa el motor, sin copiar textos.
- **Textos de comportamiento** (`app/conversation/suggested.py`): `channels.{voice,whatsapp,webchat}.instructions`,
  `analysis.summary_instructions`, `handoff.summary_prompt`, `turn_attention.repeat_when`, `knowledge.when`,
  `knowledge.media_when` y `knowledge.gaps.instructions`. Ausentes o `null` (también
  `channels: {}` o un canal `{}`) toman el texto sugerido; `""` no agrega nada. Al guardar quedan escritos (el sugerido,
  si no venían): un `PUT` de una definición vieja sin tocar crea una versión nueva. Son literales, sin `{{variables}}`.
  Los sugeridos están congelados (`tests/test_suggested.py`): cambiarlos cambiaría los agentes guardados sin el campo,
  así que va con una migración. `channels` (hasta 2.000 cada uno) va antes del `prompt` en el system prompt; con
  `external` no se usa.
- **`analysis`** (opcional; sin él no hay extracción de datos ni resumen): `fields` en el orden de la
  lista, `type` `string`, `integer`, `boolean`, `email`, `email_or_phone`, `choice` (con `options`) o `phone`;
  `label` es el nombre para mostrar. `summary: true` pide un resumen (`progress.summary`); `prompt` es el
  system message del extractor (hasta 20.000; vacío = el default de la plataforma). `summary_instructions` (hasta
  2.000) se suma al final, tras un espacio, si `summary` y no está vacío. `instructions` quedó
  deprecado: se sigue aceptando y, si `prompt` está vacío, se pliega al default en runtime.
  **El resultado es solo de plataforma**: el agente cierra con `end_call` (`motivo` `terminada` o
  `fuera_de_tema`) y `conversations.outcome` guarda `fuera_de_tema` en ese caso (None en los demás cierres;
  `incompleta` y los ids viejos de agente se conservan solo para leer filas históricas).
- **Definiciones viejas** (`objective`, `conversation`, `knowledge`, `fields`, `completion`, `agent.role`):
  `Workflow` las convierte al leer con `app/conversation/legacy.py`: un prompt con títulos (`# Identidad`,
  `# Objetivo`, `# Datos a pedir`, `# Cómo conversar`, `# Información`, `# Cierres`), la apertura a `first_message`
  y los datos a `analysis` (los `outcomes` viejos no se convierten; su texto queda en el prompt). Lo que se guarda
  por la API queda en la forma actual.
- **`generation`** (opcional) y **`llm`** (LLM por etapa, desde el turno N): hiperparámetros del catálogo
  `app/llm/params.py` (temperatura, `top_p`/`top_k`/`min_p`, penalizaciones, razonamiento y su tope, `max_tokens`,
  esfuerzo), con override por etapa; cada proveedor manda los que soporta. Sin `generation` rigen los `defaults` del
  modelo del catálogo (el seed los toma de `LLM_THINKING`, `LLM_THINKING_BUDGET`, `LLM_TEMPERATURE`, `LLM_TOP_P`,
  `LLM_TOP_K` y `LLM_MIN_P`; el respaldo sin base, de la configuración). En `llm`, una etapa sin `connection` ni
  `model` usa el default de la plataforma; con `model` y sin `connection`, ese modelo de Atentina por slug
  (`GET /api/v1/llm/models`); con `connection`, la conexión BYOK del cliente. `analysis.llm` (mismo formato) elige el
  modelo de la extracción, con su propia `generation`; sin él, la etapa del turno. El editor usa
  `GET /api/v1/llm/params` ([`features/LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md)).
- **`tools`** y **`tool_settings`:** herramientas del cliente por slug (`[{"tool": "<slug>"}]`) y, opcional,
  `max_calls_per_turn` (default 3, hasta 10) con `limit_message` ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md)).
- **`external`** ("Tu propio agente", con `tiers.external_agent`): cada turno lo contesta el endpoint del cliente
  (`connection`, `model`, `system`, `first_token_timeout_ms`, `error_message`, `max_errors`, `on_errors`
  `hang_up` o `transfer:<area_id>`), sin el prompt de la definición ni extracción; no va con `tools`.
  `AgentOut.own_agent` lo marca ([`features/LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md)).
- **`knowledge`** (opcional, no con `external`): la base de conocimiento del agente
  ([`features/CONOCIMIENTO.md`](features/CONOCIMIENTO.md)). `bases` (1 a 10 slugs de bases del cliente), `when`
  (hasta 300, sugerido), `media_when` (hasta 300, sugerido) y `max_results` (1 a 5, default 3) alimentan las
  herramientas de plataforma `search_knowledge`, que sí se ejecuta, y `send_media` cuando el canal muestra medios y
  alguna base tiene medios; `gaps` (T6) activa los huecos del análisis. Al guardar se valida el plan, que cada base
  sea del cliente y que ninguna herramienta del cliente use los slugs `search_knowledge` o `send_media`.
- **`handoff`:** áreas (`area_id` y `when`, hasta 10), música de espera (`hold_music`: `enabled`, `track` de
  `GET /hold-music`, `volume`) y `summary_prompt` (hasta 2.000; el pedido del resumen para la persona del equipo, sin
  bloque el sugerido). Al guardar se valida que cada área sea del cliente. El modelo deriva con
  `transfer_call` ([`features/EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md)).
- **`turn_attention`:** atención del turno en voz — si la persona no responde, avisos (repite la última
  pregunta, insiste) y cierre con `hang_up("no_response")` o derivación (`on_end`). Defaults 7 s el primer
  aviso, 2 avisos cada 7, cierre a los 30; presupuesto compartido con el pedido de repetición por STT vacío.
  `repeat_when` (hasta 300) es el "cuándo" de la descripción de `repeat_last_reply`.
  Sin el bloque o `enabled: false`, apagado ([`features/ATENCION_TURNO.md`](features/ATENCION_TURNO.md)).
- **`workflows`:** herramientas automáticas, ocultas al modelo: `pre_call` (`tool`, `timeout_ms` 200 a 5000, 1500) y
  `post_call` (`tool`, `when` `handoff_accepted` o `always`). Se validan al guardar ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md#workflows-antes-y-después-de-la-conversación)).
  Con `external`, las variables visibles llegan al endpoint del cliente por el header `X-Atentina-Variables`, no
  como prompt.
- **`wa_session_minutes`:** ventana de contexto de WhatsApp del agente (NULL = `WA_SESSION_HOURS`).
- **`first_message_audio`** (default `false`) y **`first_message_delay_ms`** (200): al guardar, `app` sintetiza
  el primer mensaje entero en un pedido (en segundo plano) y lo deja en
  `storage/openings/<agent_id>/<versión>-<voz>.wav` (`OPENING_AUDIO_DIR`); el worker la reproduce si coinciden
  versión, voz y texto, y si no (otra voz, `{{variables}}`, falló el TTS) la sintetiza en vivo frase por frase. Al
  cambiar el checkpoint del TTS, borrar `storage/openings/` o volver a guardar los agentes
  (`app/conversation/opening_audio.py`).
- **`record_audio`** (default `false`): un WAV mono de 16 kHz por mensaje en
  `storage/recordings/<conversation_id>/NNN.wav` (`CALL_RECORDINGS_DIR`, `app/conversation/recordings.py`), con su
  número en `Message.recording`. En llamadas, cliente y agente por separado; el del cliente recortado a lo que el
  VAD marcó como habla (`user_state_changed`, 0,3 s de pre-roll); si el turno se deshace (ver "Motor"), su audio
  pasa al turno siguiente. En WhatsApp, el audio entrante y la nota de voz enviada (si la respuesta sale en
  texto, no hay WAV del agente). Se escucha en el chat del dashboard por
  `GET /calls/{conversation_id}/recordings/{n}`. `storage/` está en el backup. Aparte, la grabación completa de la
  llamada (opción del número, no del agente) queda en el mismo directorio como `llamada.ogg`
  (`CallDetail.full_recording`, `GET /calls/{conversation_id}/recording`;
  [`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md#grabación-completa)).
- **`recording_notice`** (default `false`): con `record_audio`, "Esta llamada está siendo grabada." antes de la
  apertura (`RECORDING_NOTICE` en `app/voice/worker.py`), fuera del contexto del LLM; no aplica a WhatsApp.
- **Validación al guardar:** nombres de campo en minúsculas y sin repetir (error en `analysis.fields.<i>.name`), `choice` con `options`, `when` sobre campos de
  `analysis`, ids de resultado únicos, el último sin `when`; nombres de `variables` válidos, no reservados y sin repetir (`variables.<i>.name`), hasta
  30, `default` hasta 2.000 y `description` hasta 300 caracteres; `{{secrets.X}}`, `{{fields.x}}`,
  `{{call.summary}}` o `{{call.messages}}` en `prompt`, `first_message` o `analysis` dan 422 con esa ruta (solo valen
  en herramientas); una
  `{{x}}` sin declarar es válida. `agent.voice` en el catálogo y nunca `default` (tumba el TTS), conexiones y áreas
  del mismo cliente.
- **Versionado:** `PUT /agents/{id}/definition` crea la versión N+1 si cambió algo (con lock del agente). La
  conversación guarda `agent_version` y el motor carga siempre esa (`DbDefinitions`, cacheada por
  `(agent_id, version)`): editar no afecta las llamadas en curso ni el historial.
- **Alta:** en blanco (un prompt corto con los títulos y sin análisis) o desde una plantilla de
  `app/agents/templates/` (`asistente` y una por rubro: `salud`, `gimnasio`, `inmobiliaria`, `gastronomia`,
  `cobranzas`; `[EMPRESA]` y `[AGENTE]` se completan al crear, con la voz opcional de `AgentCreate.voice`). Las
  reglas de comportamiento son texto del prompt, editables. La UI la edita por formulario
  (`web/src/features/agents/DefinitionForm.tsx`, `draft.ts`), con el JSON como alternativa.
- **Quién los crea:** un usuario o API key de un cliente, en el suyo; el admin, entrando como el cliente. Todo
  pedido sobre un agente pasa por `get_agent`: el de otro cliente responde 404. `POST /agents/prompt` devuelve lo
  que recibe el modelo con una definición sin guardar, por `channel` (`voice`, `whatsapp`, `webchat`): `system` (sin
  renderizar las variables; con tu propio agente, `external.system`) y `tools` (`[{name, origin, description,
  parameters}]`, las de la plataforma primero, `origin` `platform` o `client`), con las mismas funciones que una
  conversación (`platform_tools.model_tools`). Con `agent_id` (404 si no es accesible) suma las herramientas del
  cliente de ese agente que nombra la definición (solo lo que ve el modelo: sin credenciales ni valores fijos; con
  tu propio agente, ninguna) y `transfer_call` con sus áreas activas (`call_areas`; ninguna en `webchat`); sin él,
  solo las de la plataforma que no dependen de la cuenta.

## Motor conversacional

Uno solo (`app/conversation/engine.py`, `ConversationEngine`), igual para voz, WhatsApp, chat web y texto.

- **Turno:** el prompt de sistema son las instrucciones del canal de la definición (`channels`, texto literal) y el
  `prompt` del agente con sus variables (`build_system_prompt` en `app/llm/prompt.py`), sin frases de comportamiento en
  el código; con las instrucciones vacías, solo el prompt, y con los dos vacíos no se manda mensaje de sistema. Se
  renderiza una vez, en el primer turno (ya corrió
  el pre-call), y queda en `progress.system_prompt`: lo que asigne una herramienta después no lo cambia (va a las
  herramientas siguientes) y el prompt es igual en todos los turnos, para el prefix cache de vLLM (`{{today}}` de un
  chat de días es el del primer mensaje). La conversación va como mensajes multiturno; el LLM responde texto en streaming (`on_message` en
  `app/llm/client.py`): el TTS empieza con la primera frase. Antes del TTS cada frase pasa por el normalizador
  `app/voice/speech_text.py` (números, horas, fechas, plata, emails, teléfonos y códigos a palabras, es-AR).
- **Herramientas:** function calling nativo (OpenAI y Anthropic). El modelo ve las del cliente y las de la
  plataforma (`end_call` con `motivo` `terminada` o `fuera_de_tema`; `transfer_call` con `area`, solo si la
  conversación tiene áreas: las del agente en una llamada, y por WhatsApp de texto las que tienen plantilla;
  `repeat_last_reply` sin parámetros, solo en voz con `turn_attention` activo: repite la última respuesta y
  el motor pone el texto, sin otra vuelta al LLM ni extracción; su descripción empieza con `turn_attention.repeat_when`;
  `search_knowledge`, solo con `knowledge` en la definición y sus bases resueltas: sí se ejecuta y vuelve al modelo
  con el resultado, con `max_results` de la definición; `send_media` con `ids` (hasta 5), solo con `knowledge` y
  cuando la conversación decidió ofrecerlo: no se ejecuta, `apply` junta los ids y el motor adjunta los medios en
  `process_turn`; `app/llm/platform_tools.py`). La lista sale de
  `platform_tools.offered` (la plataforma primero), la misma en los
  clientes OpenAI y Anthropic, tu propio agente y la vista previa; cada turno deja en `progress.model_tools` las del
  último turno (`{name, origin, description, parameters}`; el origen sale de la posición, no del nombre). La
  plataforma ejecuta, dice una frase de voz mientras tanto y le devuelve el resultado; tope de rondas por turno en
  `tool_settings`.
- **Historial de herramientas:** lo que corrió cada turno queda en el mensaje (`Message.tools`: `{id, name,
  arguments, result}`, ids del proveedor, argumentos hasta 2.000 y resultado hasta 4.000 con un recorte fijo) y el
  turno siguiente lo ve como `assistant` con `tool_calls` + `tool` en los dos clientes (`classic_history`; en
  Anthropic, bloques `tool_use`/`tool_result`). Como los ids y el recorte son los guardados, el historial es el
  mismo en cada turno (prefix cache). Si `retract_last_turn` deshace el turno, sus herramientas pasan a
  `progress.carry_tools` y van en la respuesta del siguiente.
- **Medios de las herramientas:** los ids de `conversation_media` que devolvió un turno van en `Message.media`
  (también en `AgentTurn.media` y `MessageOut.media`); no entran al LLM ni a `{{call.messages}}`. Si
  `retract_last_turn` deshace el turno, pasan a `progress.carry_media` y el turno siguiente los suma a los suyos
  sin repetir los del mismo `sha256` (`app/services/media_store.py`, [`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md)). Se sirven por URL
  firmada en el chat web (`GET /public/web-widgets/{token}/media/{media_id}?e=&s=`) y por
  `GET /calls/{id}/media/{media_id}` con sesión en el panel; la lista `media` va en el detalle de llamadas y de chat
  web (`app/services/media_serve.py`, [`features/CHAT_WEB.md`](features/CHAT_WEB.md), "Medios").
- **Medios de la base (`send_media`):** `send_media` se decide en el primer turno (canal que muestra medios y alguna
  base del agente con medios; `Progress.knowledge_send_media`) y queda fijo en la lista de herramientas (prefix
  cache); `search_knowledge` suma los ids que muestra en `Progress.knowledge_media_offered` (últimos 200). En
  `process_turn`, antes de `_merge_media`, cada id se valida en un hilo (salió de una búsqueda de esta conversación y
  es de una entrada habilitada de una base actual del agente, del cliente, con archivo), se arma un `MediaItem` y va
  por el `StoreSink` del turno con origen `knowledge:<base>` y la revisión de la base (`media_store.MediaOrigin`): el
  tope de 5 es el mismo del turno y la copia en `media/` no suma cuota. `Message.knowledge_media` (`[{id, estado}]`)
  reconstruye la llamada y su resultado en `classic_history` y en `render_analysis_conversation`; la traza deja
  entradas `kind: control` con `origen: knowledge`, `entrada` y `base`
  ([`features/CONOCIMIENTO.md`](features/CONOCIMIENTO.md), "Medios").
- **Qué LLM:** `app/llm/resolver.py` elige por turno entre el modelo de la plataforma (default y respaldo) y una
  conexión del cliente según `Workflow.llm`. Los modelos de la plataforma salen del catálogo (`app/llm/catalog.py`,
  `ModelCatalog`: `default()`, `get(slug)` y `stamp`, que invalida los clientes cacheados); `EnvCatalog` tiene uno,
  `atentina-conversational-v1`, armado del `.env` (`env_spec`). Lo leen también la API de inferencia (modelo, URL,
  key y `chat_template_kwargs`), `GET /llm/params` (`local_model`, `local_defaults`) y el worker.
- **Análisis (extracción):** con `analysis`, una llamada guiada aparte con esquema `{"fields": {...}, "summary"}`
  (`summary` si se pide; con `knowledge.gaps.enabled` suma `knowledge_gaps` requerido con `question`, `kind` y
  `team_answer`, hasta 5, ver [`features/CONOCIMIENTO.md`](features/CONOCIMIENTO.md#huecos)), un system message con
  el `analysis.prompt` (o el default) y, si se pide resumen,
  `analysis.summary_instructions`, y un user message con el nombre
  del agente, los campos, las variables visibles y la conversación completa en texto plano, un mensaje o una
  herramienta por línea (`prompt.render_analysis_conversation`). En cada respuesta del agente van, en orden, sus
  herramientas (`Message.tools`), la repetición (`repeat_last_reply`), el texto, la derivación (`transfer_call`
  con el resultado de `handoff_result`), `send_media` (`Message.knowledge_media`) y el cierre (`end_call` con
  `Message.end_call`: `terminada` o `fuera_de_tema`, que pone `process_turn`; tu propio agente no lo llena). Cada herramienta es
  `herramienta {name}({arguments}) → {result}` (sin resultado, sin la flecha), en una línea; los argumentos se
  recortan a 500 caracteres y el resultado a 1.500, y el total de las líneas de herramienta se reparte de la más
  nueva a la más vieja con 20.000 caracteres; las que no entran van con `[resultado omitido por tamaño]`. El
  resumen para la persona del equipo (`prompt.render_conversation`) no ve las herramientas ni sus resultados. Las
  conversaciones viejas (sin `end_call`, con argumentos o resultados que no son texto) se renderizan con lo que
  haya. Una vez, al terminar (`end_call`) o al cortar (`ConversationEngine.finish`). El modelo sale de
  `analysis.llm` o, sin él, de la etapa del turno
  (`LLMResolver.for_analysis`). En voz la corre `app`, fuera del proceso de la llamada
  (`app/conversation/analysis.py`): el worker la arma al conectar (`analysis_status` en `armed`, con vencimiento) y
  `finalize` la deja en `pending`; el loop de la app (cada `ANALYSIS_TICK_SECONDS`, 2 s) reclama la fila y corre
  `ConversationEngine.run_final_analysis` con un tope de 120 s, 3 intentos y reintentos solo de transporte (timeout,
  conexión, 408/429/5xx: inmediato, 30 s y 5 min). Un JSON inválido o un 400 del modelo dan `failed` sin reintento.
  Con `done` o `failed` el post-call pasa a `pending`: lo espera (`workflows.ANALYSIS_BUSY`). `armed` vencido (murió
  el worker) y `running` vencido (lease de 180 s, murió `app`) se retoman; cada intento cuenta. Un intento vencido o
  con 5xx pudo cobrarse igual en el proveedor de una conexión BYOK. WhatsApp y el texto lo corren en el proceso como
  antes.
  `ConversationEngine.analyze` la corre sin terminar la conversación. La app solo valida los datos (campos
  inexistentes o de tipo inválido no se guardan). `conversion`: `complete` si el agente terminó la conversación y
  no fue fuera de tema, `partial` con algún dato capturado, `empty` el resto; `incompleta` ya no se asigna (las
  guardadas lo conservan). **Volver a correrla:** `POST /calls/{id}/analyze` (solo Admin del cliente, tope por hora)
  re-analiza una conversación guardada con `reset`: el extractor no ve los datos viejos (sin `KNOWN FIELDS`) y el
  resultado pisa `fields` y `summary` (lo que no extraiga queda en null; si el LLM falla, los viejos no se tocan).
  `?version=conversation` (default) usa la versión de la conversación; `?version=latest`, el `analysis` completo de
  la última del agente (prompt, campos, tipos, resumen y etapa del LLM); la conversación conserva su
  `agent_version`. `progress.analysis_version` guarda la versión que produjo el último análisis y el detalle y la
  lista muestran sus campos (las viejas, sin ese dato, los de su `agent_version`).
  Espera hasta 15 s y responde `{pending}`: `true` si la extracción sigue en el fondo (no se cancela). 409 sin
  `analysis`, con `external`, con la llamada en curso o con el análisis final en la cola (`analysis_in_progress`).
  `analysis_status` en la lista y el detalle dice si esa extracción sigue (`pending`, `running`), falló (`failed`) o
  no corresponde (`null`).
- **Qué decide cada uno:** el LLM decide la respuesta, cuándo termina y si deriva; la app no corrige lo que dice
  (ver "Reglas de desarrollo" en `AGENTS.md`).
- **Voz, interrupciones:** si el cliente sigue hablando y la respuesta sonó menos de `CONTINUATION_WINDOW`
  (1,5 s en `app/voice/worker.py`: ~1 s de respuesta más los 0,55 s de voz que exige para interrumpir), es
  la misma frase: `retract_last_turn` deshace el turno (y su extracción) y el siguiente recibe todo junto. Los
  turnos se procesan de a uno, porque LiveKit genera antes de confirmar el fin de turno (preemptive generation).
  El VAD cierra la frase con 0,45 s de silencio (`min_silence_duration` en `build_session`) y el endpointing
  espera 0,55 s si el turn detector cree que la frase terminó y hasta 1,3 s si duda
  (`VOICE_MIN_ENDPOINTING_DELAY`, `VOICE_MAX_ENDPOINTING_DELAY`).
- **WhatsApp:** junta los mensajes seguidos en un turno (`WA_DEBOUNCE_SECONDS`, el equivalente de la ventana de
  continuación).
- **Chat web (`webchat`):** `POST /public/web-widgets/{token}/sessions` valida Turnstile y el sitio, y crea la
  conversación y su fila de `web_chats` en la misma transacción que el lock del cliente
  (`quota.lock_client`, el mismo de la admisión de llamadas): plan, conversaciones del mes, chats a la vez del
  cliente y el global (`WEB_CHAT_MAX_CONCURRENT`). Cada `POST .../messages` verifica `wid` del JWT, marca
  `last_user_at` con `UPDATE ... WHERE closed_at IS NULL` (si el chat se cerró, 410), cuenta el turno al terminar
  bien (`turns + 1`) y lo corre en una tarea aparte que empuja a una cola; el `StreamingResponse` solo lee la cola
  (`delta`, `done`, `error`, `: ping` cada 15 s), así el visitante que cierra la pestaña no corta el turno. El
  pedido con stream no retiene una sesión de `get_db`: cada consulta abre la suya con `get_sessionmaker` en
  `asyncio.to_thread`. Sin mensajes en 30 min, el barrido de `app` cierra el chat (`UPDATE ... WHERE last_user_at <
  corte`) y hace `engine.finish`; los turnos del mes lo cierran en el pedido. Pausar, regenerar o borrar el widget
  cierra sus chats abiertos con `widget_off` (antes del cambio, en la misma transacción; `end_chats` agenda el fin en
  `BackgroundTasks`). La transcripción pública devuelve solo `role`, `text`, `at` y `media` (los medios firmados o
  no disponibles de cada mensaje).
- **Agentes de referencia** (`app/agents/reference/*.json`, para seed, evals y tests; no se ofrecen en la UI):
  `atentina_comercial` (la home, la línea y el WhatsApp de Atentina), `demo_booking` (agenda una demo; atiende el número
  de Anura y lo usa el test de capacidad),
  `landing_turnos`, `landing_cobranzas` y `landing_reclamos` (la demo de la landing, sin el prefijo),
  `sales_discovery` y `berlin_signup` (tests) y `eval_*` (eval del LLM y de herramientas).
  Editarlos no cambia los agentes ya creados: `make agents-reference` (`SLUG=`, `APPLY=1`; sin `APPLY` muestra el diff) deja
  en los de `atentina` el `prompt`, `first_message`, `variables` y `analysis` de la referencia en una versión nueva y conserva el
  resto de la vigente (herramientas, derivación, `workflows`, `llm`, `generation`, grabación, email, voz). Idempotente;
  avisa si el agente tiene herramientas que el prompt nuevo no nombra. Vuelta atrás: activar la versión anterior.
- **Probar por texto:** `POST /api/v1/conversations {"agent_id", "variables"?}` y `POST /conversations/{id}/turns {"message"}`
  (en la UI, la pestaña "Probar" del agente); aparecen con origen "API". **Por voz:**
  `POST /api/v1/calls {"agent_id"}` devuelve el `join_url` de la prueba (`POST /calls/{id}/join` da el token); con
  `"phone"` marca por la troncal. Solo con la sesión del panel (API key u OAuth: 403 `panel_test_only`; el MCP no los
  ofrece), las dos pruebas aceptan `caller_phone` (número de quien llama simulado, no se marca) y `workflows` (corre el
  pre-call y el post-call): [`HERRAMIENTAS.md`](features/HERRAMIENTAS.md).
- **Medir** (los evals informan y terminan en 0):

| Comando | Qué mide |
|---|---|
| `make eval-llm`, `make eval-llm-juez` | Calidad del LLM por tipo de agente y de cliente, con cliente simulado y juez ([`eval/`](eval/README.md)). |
| `make eval-tools LLM=...` | Llamadas a herramientas con un LLM real ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md)). |

## Flujos

### Llamada saliente o de prueba (`POST /api/v1/calls`)

1. `services/calls.prepare_call` (en un thread: la base es bloqueante) valida el agente (visible y no archivado),
   el teléfono E.164 y la voz, y elige el caller ID (el pedido o el primero del cliente). Con `contact_id`, el
   contacto tiene que ser del cliente y estar activo; sus datos van como `vars`. Un teléfono en las bajas de voz da
   409 `opted_out` (salvo en campañas, que filtran antes). `variables` (objeto plano, hasta 30 de hasta 2.000
   caracteres, sin nombres del sistema) se valida antes: 422 `invalid_variables` con `errors[].path`
   `variables.<nombre>`. Un `context` se ignora.
2. `engine.new_conversation(session=s, variables=, call=)` arma el estado con la versión vigente, sus variables (los
   datos del contacto o de la campaña, fuente `contact`; las del pedido, `request`) y los datos de la llamada
   (`conversation/variables.py`).
3. `quota.admit(s, client, mode)` toma el lock del cliente (`SELECT … FOR NO KEY UPDATE OF clients`) y verifica
   cliente activo, simultáneas, topes de llamadas por hora, día y mes (cuenta `call_logs` sin las `rechazada`) y
   minutos de esa modalidad. Devuelve los segundos que quedan.
4. En la misma transacción se guardan conversación y `call_logs` (`pendiente`); el commit suelta el lock. Todo
   por una sola conexión: pedir otra con el lock tomado agotaba el pool bajo carga.
5. `livekit.dispatch_call` crea el dispatch con `{conversation_id, phone, voice, loadtest,
   max_duration_seconds, from_number, handoff}`. Si falla: `fallida` (`dispatch_failed`) y 502.
6. El worker marca por SIP (`create_sip_participant` con `max_call_duration` y `sip_number`) o, en prueba, espera
   al participante del navegador.
7. Estados: `sonando` → `en_curso` → `finalizada` (con duración y latencia) o `fallida`.

### Llamada entrante

1. Anura → Asterisk → trunk entrante de LiveKit → la dispatch rule crea una room `anura-*` y despacha el worker
   sin metadata. Anura manda el número marcado en formato nacional y Asterisk lo pasa como `+54` + 10 dígitos
   (sin uno válido, `+54<ANURA_DID>`); un número que no está en el trunk da 404 (`make livekit-sip`,
   [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md)).
2. El worker lee el número marcado (`sip.trunkPhoneNumber`) y `calls.start_inbound` lo busca en `phone_numbers`:
   - libre, o sin agente y sin equipo: se corta (`number_without_agent`);
   - el que llama está en `blocked_numbers` (por el caller o el `wa.wacid`): `rechazada` (`blocked_number`);
   - con el equipo, el que llama es un número del mismo cliente (una central desviada de vuelta): `rechazada`
     (`team_loop`);
   - sin lugar o sin minutos: `rechazada` y el que llama escucha `QUOTA_REJECT_MESSAGE`;
   - `answer_mode=team` con personas, plan con `direct_calls` y condiciones aceptadas (`legal_gate`): conversación
     sin agente (`answered_by=team`) y el worker toma la rama de las llamadas directas; si falta algo de eso, va al
     agente del número. Una regla de `wa_routes` que elige agente gana sobre el equipo; con `agent_percent > 0`,
     cada entrante sin regla se sortea entre el agente del número y el equipo, y el brazo queda en
     `call_logs.split_*` ([EQUIPO_TELEFONIA](features/EQUIPO_TELEFONIA.md#reparto-agenteequipo-ab));
   - si no: conversación con el agente del número, `entrante`, `answered_by=agent`.
3. Llamadas de WhatsApp: Meta → `sip.atentina.com.ar:5061` (TLS, SRTP) → Asterisk → LiveKit. El inbound trunk
   mapea `X-WA-Meta-Wacid` al atributo `wa.wacid`; con regla de ruteo para ese contacto atiende el agente de la
   regla.

### Llamada de WhatsApp por QR

Con `WA_QR_CALLS_ENABLED` y `answer_calls` en la cuenta. El sidecar manda la oferta a `POST /internal/wa-qr/calls/offer` y
`calls.start_wa_qr` decide: `ignore` (suena en el celular) o `accept`, con `CallRow` `entrante` (`wa_account_id`, sin
`phone_number_id`), despacho a LiveKit sin `phone` en la metadata y token de la room. Pasa por `quota.admit` como una
entrante (concurrencia, minutos), más 1 llamada por cuenta y `WA_QR_MAX_CALLS` en total bajo advisory lock; no ocupa
canales de Anura (`busy_channels`). El worker (`wa_qr` en la metadata) la trata como entrante: no marca por SIP, toma a
quien llama de `caller`, espera `join_timeout_seconds` a que el puente entre a la room antes del pre-call (si no,
`fallida`/`wa_join_timeout`, sin pisar un motivo ya puesto) y arma el corte por minutos y `max_duration_seconds`.
Una llamada que no conecta se cierra con el evento `call_end`. Contratos y motivos en
[`features/WHATSAPP_QR.md`](features/WHATSAPP_QR.md#llamadas).

### Durante la llamada

- **Turnos:** ver "Motor conversacional".
- **Atención del turno (`turn_attention`):** watchdog de silencio en el worker
  (`app/voice/attention.py`): si la persona no responde tras el turno del agente, a los 7 s repite la
  última pregunta, a los 14 insiste y a los 30 cierra con aviso (`ended_reason=no_response` o
  derivación con `on_end`). Voz, tecla o transcripción reinician la ventana; los avisos no la
  reinician ([`features/ATENCION_TURNO.md`](features/ATENCION_TURNO.md)).
- **Repetición (`repeat_last_reply`):** con `turn_attention` activo y el canal en voz, el modelo puede
  repetir la última respuesta ("¿cómo?", "no te escuchó"): sin texto del modelo, el motor pone la
  última respuesta real del agente y `llm_node` la empuja al TTS; el turno no extrae ni completa y
  queda marcado (`Message.repeat`). Cubre también el agente propio (`external`).
- **Corte por minutos:** el worker mira `calls.call_remaining_seconds` cada `QUOTA_CHECK_SECONDS` (15 s): las
  terminadas del mes, por minuto iniciado, más los segundos que llevan todas las en curso del cliente. En 0 (o cliente desactivado) dice
  `QUOTA_END_MESSAGE`, corta y deja `ended_reason=quota_exhausted`. La saliente además sale con
  `max_call_duration` = minutos que quedan al empezar. Las llamadas sin teléfono cortan en
  `max_duration_seconds` (`ended_reason=max_duration`).
- **Cortar desde el panel o la API:** `POST /calls/{id}/hangup` cierra la room (`call_logs.room`) y la llamada
  termina con `hangup_by_user`, que `finalize` no pisa.
- **Fin de tema:** con `end_call` y `motivo=fuera_de_tema` el resultado es "Fuera de tema"
  (`ended_reason=off_topic`) y se corta aunque lo interrumpan.
- **Al cortar:** `finalize` no espera la extracción: la deja en la cola de la app (`analysis_status` en `pending`) y
  guarda duración, fin, latencia y los datos de reportes. La duración y
  el fin son los del primer corte (cuelga el cliente, corta el agente, se cierra la room: `direct.CallEnd`), no los de
  `finalize`; en el tope y sin minutos, al terminar el aviso de cierre (la línea sigue abierta y Anura cobra ese
  tiempo); sin corte (se cayó el worker), los del cierre. Las directas, igual. `finalize` corre en el proceso de la
  llamada, que el SDK de LiveKit mata al vencer `shutdown_process_timeout` (10 s por defecto); si muere antes de
  escribir, la llamada queda `en_curso` para siempre. El worker lo fija en `SHUTDOWN_PROCESS_TIMEOUT`
  (`NOTICE_WAIT_SECONDS` + `SHUTDOWN_MARGIN_SECONDS` = 18 s): avisos por WhatsApp (8 s) más el margen de las
  escrituras. Al alargar una espera de `finalize`, sumarla ahí (`app/voice/worker.py`).

### Otros flujos (detalle en su doc)

- **Demo de la landing** (`/api/v1/demo`): sesión JWT por Turnstile (`aud=atentina-demo`), límites por IP y cupo
  diario, `calls.start_call` con un `Principal` del cliente `atentina` solo para `DEMO_AGENTS`, tope
  `DEMO_MAX_CONCURRENT_CALLS`. También el formulario de contacto, el registro y los pedidos de baja
  ([`features/LANDING.md`](features/LANDING.md)).
- **Link para llamar** (`llamar.<dominio>/<token>`): `CallMode.web`, gasta minutos del plan, Turnstile y topes por
  link ([`features/LINK_LLAMADA.md`](features/LINK_LLAMADA.md)).
- **Campañas** (`/campaigns`, `whatsapp` o `voice`): `app/campaigns/loop.py` en el lifespan delega en el sender
  de WhatsApp y el dialer de voz (cada `CALL_CAMPAIGN_TICK_SECONDS`), que respeta horario, `concurrency`,
  `rate_per_minute` y `CALL_CAMPAIGN_MAX_CONCURRENT` (8, global y sin medir), y cada llamada pasa por
  `quota.admit`. Resultado SIP, contestador, reintentos, seguimiento por WhatsApp y webhook firmado en
  [`features/CAMPANAS.md`](features/CAMPANAS.md).
- **Mensaje de WhatsApp:** Meta → túnel (`wa.atentina.com.ar/wa/webhook` o `/wa/webhook/<clave>`) → `app`; firma
  `X-Hub-Signature-256`, 200 sin esperar; dedupe por `wamid`, debounce, lock por contacto, hilo abierto dentro de
  la ventana del agente, `process_turn` y respuesta en texto o nota de voz. No pasa por `quota.admit` ni crea
  `call_logs`. Si `app` se reinicia con un mensaje en debounce, transcripción o LLM, queda `received` sin respuesta; solo sobrevive una
  derivación ya reservada ([`features/WHATSAPP.md`](features/WHATSAPP.md)).
- **Derivación a una persona** (`transfer_call`): transferencia atendida en la misma room, con música, whisper,
  confirmación con `1`, modo escucha y vuelta a la IA con el código del área; cada intento es un `handoff_legs`
  y gasta minutos del plan. Un tramo a un celular ocupa un canal de Anura; uno a un teléfono IP del equipo
  ([`features/TELEFONOS_IP.md`](features/TELEFONOS_IP.md)), no. Un área puede pasar a otra (fuera de horario o si nadie acepta), a una persona (si nadie acepta) o solo
  avisar por WhatsApp. Por WhatsApp de texto: rotación por plantillas con botón, entrega de los datos al operador que
  toca y reenvío de 24 h de lo que escribe la persona; el estado vive en `wa_threads` y lo mueve el `handoff_loop`
  ([`features/WHATSAPP.md`](features/WHATSAPP.md#derivación-a-personas-del-equipo)).
- **Workflows del agente:** una herramienta antes de la conversación y otra después (post-call durable, que se reintenta
  por transporte), ocultas al modelo ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md#workflows-antes-y-después-de-la-conversación)).
- **Llamadas directas:** el equipo llama desde el panel o atiende las entrantes de un número en `team`, sin
  `AgentSession` ni LLM (VAD + STT por frase, `app/voice/listen.py`); se graban y transcriben siempre. Las dos
  últimas, en [`features/EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md).
- **Herramientas del cliente:** `http` (con SSRF por un backend de red propio de httpcore que conecta a una IP
  global ya validada) y `code` (sandbox `tools-runner`); secretos cifrados; resultado `ok`/`error` al modelo y
  `messages.failed` por el TTS ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md)).

## Límites por tier

| Límite | Dónde se aplica | Qué cuenta |
|---|---|---|
| Simultáneas | `quota.admit` (todas las modalidades) | Llamadas del cliente `pendiente`, `sonando` o `en_curso` creadas hace menos de `CALL_MAX_DURATION_SECONDS` + 10 min (las más viejas se consideran colgadas). |
| Llamadas por hora, día y mes | `quota.admit` | Entrantes y salientes por `created_at`, sin las `rechazada`. |
| Minutos del plan | `quota.admit`, el watchdog del worker y `quota.handoff_check` | Cada llamada por minuto iniciado, igual que Anura (12 s = 1, 60,02 s = 2; `call_logs` guarda los segundos reales redondeados hacia arriba), también las en curso; prueba y loadtest no consumen. El corte de una llamada mira los segundos reales de las en curso, para que use entero el minuto ya descontado. Con `tiers.unified_minutes` (default) entrantes, web, salientes, directas y tramos salen de una sola bolsa (`tiers.call_minutes`); sin él, cada sentido tiene la suya (`inbound_minutes`/`outbound_minutes`). Las salientes suman las directas y los tramos de derivación desde que la persona atiende, acepte o no (`handoff_legs.billed_seconds`). Mes calendario en `BILLING_TIMEZONE`. |
| Canales de Anura | `quota.busy_channels` contra `ANURA_CHANNELS` (10), en la saliente directa y antes de cada derivación (`quota.channels_full`) | Entrantes, salientes y directas activas más tramos a celulares abiertos (los tramos a un teléfono IP no ocupan canal); sin canal: 429 `no_channel` en la directa, y en la derivación se llaman solo los teléfonos IP del área (sin ninguno, `no_channel` y pasa a `no_answer_area_id`). Las demás llamadas no lo miran. |
| Números | `phone_numbers.assign`, cambio de tier o de tope | Números asignados; asignar toma el lock del cliente y el del número. |
| Campañas | `limits.check_campaign_*` | Canal en `campaign_channels`, campañas iniciadas en el mes, contactos por campaña, `concurrency` de voz, seguimiento. Al perder un canal, sus campañas pasan a `paused`. |
| Agenda, equipo, links, herramientas | `contacts.py`, `handoff.py`, `call_links.py`, `tools.py` | `max_contacts` (activos), `max_team_members`, `max_call_links`, `max_tools` y `code_tools`. |
| Base de conocimiento | `features.py` (`knowledge`); el servicio de entradas lo corta | `max_knowledge_entries`: entradas por cliente (0 = no incluido, NULL = sin tope; techo de 2.000). |
| WhatsApp por QR (no oficial) | `limits.check_wa_qr` (`app/whatsapp/qr.py`, reactivación en `whatsapp.py`) | `max_wa_qr_accounts` (cuentas QR activas del cliente; 0 = no incluido, NULL = sin tope) y tope global `WA_QR_MAX_SESSIONS` de cuentas QR activas de todos: 429 `whatsapp_not_in_plan` (alta y reactivación: exige WhatsApp en el plan), `whatsapp_qr_not_in_plan`, `whatsapp_qr_limit` y `wa_qr_capacity`; al reactivar, 409 `client_inactive` si el cliente está inactivo. |
| Funciones sí/no | `limits.check_*`, `features.py` | Ver "Funciones por plan". |
| API de inferencia | `deps.inference_access` + `InferenceGateway` | Tokens de entrada y salida, minutos de TTS y STT por mes y pedidos por minuto (`api_limiter`, en memoria); solo el uso por API key ([`API_INFERENCIA.md`](API_INFERENCIA.md)). |

**Ajustes por cliente** (`services/limits.py`): darle a un cliente algo distinto de su tier sin tocarlo. Todo lo
anterior lee `effective_limits(s, client)`, no `client.tier`. Por campo, los `set` vigentes reemplazan el valor
(gana el último) y después se suman los `add`; un `add` sobre ilimitado se rechaza (`already_unlimited`). Vale
entre `starts_on` y `ends_on`; al vencer, vuelve al tier solo. Quitar un ajuste o un `set` más bajo que deje al
cliente con más números de los permitidos da 409 `phone_numbers_limit`. Solo admin
(`GET /clients/{id}/limits`, `POST|DELETE /clients/{id}/limit-adjustments`). `LIMIT_FIELDS` tiene que seguir
igual a las columnas numéricas de `Tier` (`tests/test_limits.py`).

Carreras medidas en PostgreSQL: 20 llamadas simultáneas con tope 3 entran exactamente 3; 5 asignaciones de
números con tope 2, exactamente 2.

## Funciones por plan

Qué incluye un plan sale de los campos del tier, nunca del nombre.

- **`TIER_HAS`** (`app/services/features.py`): una clave por función (`outbound_calls`, `campaigns_voice`,
  `campaigns_whatsapp`, `whatsapp`, `contacts`, `team`, `call_links`, `external_agent`, `custom_tools`,
  `code_tools`, `knowledge`, `white_label`, `advanced_reports`, `direct_calls`, `web_chat`, `whatsapp_qr`) con la condición
  sobre el tier. `plan_features` aplica lo mismo a los límites efectivos del cliente; `outbound_calls` pide además
  un número asignado.
- **`GET /api/v1/plan/features`:** `{tier_name, free, features: {clave: {enabled, reason}}}`; `reason` dice en qué
  planes está ("Disponible en los planes Mostrador y Sucursal", de los tiers no internos y no gratis).
- **UI:** `PlanGate`/`PlanAlert` (`web/src/components/PlanGate.tsx`; aviso con borde amarillo, planes que la
  incluyen y "Mejorar mi plan", panel atenuado), `useFeatureLock`, y candado en la navegación por `feature` en
  `components/nav.ts`.
- **Corte real:** en cada servicio, con 429 `QuotaExceeded`: `whatsapp_not_in_plan` (alta de cuentas y reactivación
  de cuentas QR; los mensajes quedan `ignored` y la llamada de WhatsApp se rechaza), `direct_calls_not_in_plan`,
  `external_agent_not_in_plan`, `campaign_channel_not_in_plan`, `campaign_followup_not_in_plan`,
  `campaign_concurrency`, `tools_not_in_plan`, `code_tools_not_in_plan`, `contacts_limit`, `team_members_limit`,
  `call_links_limit`, `web_chat_not_in_plan`, `web_widgets_limit`, `whatsapp_qr_not_in_plan`, `whatsapp_qr_limit`,
  `wa_qr_capacity`. Reportes completos: 403 `advanced_reports_not_in_plan`. WhatsApp por QR: 403
  `wa_qr_client_user_required` (la aceptación del riesgo la hace un Admin del cliente) y 409 `client_inactive`
  (reactivar la cuenta de un cliente inactivo). La marca blanca no corta: sin `white_label` no se aplica
  (`branding.available`).
- Una saliente sin número propio no se corta en la API (las campañas y los tests marcan con `ANURA_DID`); solo la
  UI la bloquea.

**Planes vigentes** (tabla `tiers` de producción; se editan en Tiers):

| | Free | Mostrador | Sucursal | Interno |
|---|---|---|---|---|
| Precio/mes | $ 0 (registro) | $ 29.000 | $ 99.000 | no se vende (`internal`) |
| Simultáneas | 1 | 1 | 3 | sin tope |
| Minutos del plan (bolsa unificada) | 20 | 300 | 1.200 | sin tope |
| Números | 0 | 1 | 3 | sin tope |
| WhatsApp | No | Sí | Sí | Sí |
| Campañas | No | WhatsApp y voz (3/mes, 50 contactos; concurrencia de voz 0) | WhatsApp y voz (concurrencia 1) | sin tope |
| Contactos / equipo / links | 0 / 0 / 1 | 500 / 2 / sin tope | 5.000 / 2 / sin tope | sin tope |
| Chat web (widgets / conversaciones por mes / a la vez / turnos por mes) | 1 / 30 / 1 / 150 | sin tope / 300 / 2 / 3.000 | sin tope / 1.200 / 5 / 12.000 | sin tope |
| Herramientas (código) | 0 | 3 (sí) | 10 (sí) | sin tope (sí) |
| Entradas de conocimiento | 0 | 10 | 50 | sin tope |
| Agente propio | No | No | Sí | Sí |
| Marca blanca | No | No | Sí | Sí |
| Reportes completos, llamadas directas | No | Sí | Sí | Sí |
| API de inferencia (tokens LLM entrada y salida / min TTS / min STT / pedidos por min) | 262.144 / 20 / 20 / 10 | 262.144 / 20 / 50 / 50 | 262.144 / 500 / 500 / 10 | sin tope |

**Red** es un plan a medida de la landing (instancia propia que cotiza un asesor), sin tier: en las tablas de la
landing figura con todo y sin tope. **Al cambiar un tier**, actualizar la tabla de planes de
`/desarrolladores/docs/api` y `/desarrolladores/docs/mcp` (`planFeatures`) y las tarjetas de
`landing/src/data/site.ts`.

## Autenticación y permisos

El dashboard se publica en `https://app.atentina.com.ar` por el túnel, **sin Cloudflare Access**: todo lo de
esta sección es lo que lo protege. Código en `app/api/http.py` y `app/api/deps.py`.

- **Sesión de la UI:** `POST /auth/login` valida contra argon2 (tiempo constante si el email no existe) y setea
  `vaas_session`: JWT HS256 con `AUTH_SECRET`, httpOnly, SameSite=Strict, path `/api`, `Max-Age` de
  `AUTH_TOKEN_HOURS`, `Secure` si `AUTH_COOKIE_SECURE=true` o el pedido llegó por HTTPS.
- **Sesión revocable:** el JWT lleva `sv` = `users.session_version`; logout, cambio de clave o de email y
  desactivación lo incrementan y cierran **todas** las sesiones. Cada pedido relee el usuario de la base.
- **Roles del cliente:** `users.client_role` (`admin`/`user`; nulo = Usuario) se relee en cada pedido, también con
  OAuth. `deps.require_client_admin` (403 `client_admin_required`) cubre la escritura de la cuenta; una API key y el
  admin de la plataforma cuentan como Admin, el token OAuth de un Usuario no. Plan, cobros y API keys piden usuario
  (sesión del panel u OAuth), no API key. El último Admin activo no se baja, desactiva ni borra (409 `last_admin`,
  `services/team_access.py`). Detalle: [`features/EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md#roles-y-acceso-al-panel).
- **Alta con link por mail** (`POST /clients` con `owner_email`, `POST /users/{id}/invite`, `POST /team` con `email`,
  registro): el usuario
  se crea con una clave al azar y recibe `/set-password?token=…`, un JWT con clave derivada de `AUTH_SECRET`, que
  vence a las `PASSWORD_SETUP_HOURS` (72) y lleva la huella de la clave (un solo uso, sin tabla).
  `POST /auth/password-setup/check|password-setup` (30 pedidos por hora por IP) y `/auth/password-reset` son
  públicos, con tope por IP (429). Link vencido o usado: 422 `invalid_setup_token`.
- **Perfil** (`app/services/profile.py`, `/profile`): cambio de clave o email con un código de 6 dígitos al email
  actual (desafío JWT sin tabla, vence a los `ACCOUNT_CODE_MINUTES`, 15); topes en memoria de 5 mails por hora y 5
  intentos. Errores `invalid_code`, `email_taken`, `mail_failed`. Solo con sesión.
- **Panel y teléfono del equipo** (`session_switch.py`): la cookie es de cada host; para pasar de `app.` a
  `telefono.` sin volver a ingresar, el origen da un pase de un solo uso (60 s) en el fragmento `#sesion=` y el
  destino lo canjea (`POST /auth/switch/redeem`).
- **Límites de login fallido** (`services/ratelimit.py`, en memoria): 5 por IP y email y 10 por email en 15 min;
  20 por IP en 15 min y 100 por día (`LOGIN_FAIL_*`). Atómicos y contados antes de verificar; el de email solo
  frena a las IP que ya fallaron. 429 `too_many_attempts`.
- **IP real:** `deps.client_ip` toma `CF-Connecting-IP` solo si el par TCP está en `TRUSTED_PROXY_CIDRS` (localhost
  y el gateway de la red de compose por donde llega cloudflared); igual con `X-Forwarded-Proto`. Un pedido por el
  túnel con `http` recibe 308 a `https://`. Límite conocido: un contenedor de otro proyecto del host que entre por
  el puerto publicado puede llegar como ese gateway y falsificar `CF-Connecting-IP`.
- **CSRF:** SameSite=Strict no alcanza (la landing, `api.`, `wa.` y `rtc.` son same-site con `app.`). Un POST,
  PATCH, PUT o DELETE con cookie y sin `Authorization` tiene que traer `Origin` del mismo host o de
  `APP_ORIGINS`; sin `Origin`, se rechaza `Sec-Fetch-Site` `same-site`/`cross-site`. Si no, 403 `csrf`.
- **API keys** (`Authorization: Bearer vaas_…`): se guarda el SHA-256; `last_used_at` con resolución de un minuto.
  `scopes` (separados por coma, `api_usage.ALL_SCOPES`):

| Scope | Qué puede |
|---|---|
| `calls` | La API `/api/v1` (agentes, llamadas, números, campañas...). |
| `mcp` | El MCP con escritura (y la API por dentro). |
| `mcp_read` | El MCP solo lectura: por fuera del MCP, solo GET. |
| `llm`, `stt`, `tts` | Solo `/api/v1/inference` (la de inferencia no acepta cookie). Sin `calls`/`mcp`/`mcp_read`, la API da 403 `scope_missing`. |

- **OAuth 2.1 y MCP:** `POST /mcp` acepta API keys `mcp`/`mcp_read` o un token OAuth (login del panel, PKCE,
  consentimiento en `/oauth/consent`); un token OAuth solo vale para el MCP. Detalle en
  [`features/MCP.md`](features/MCP.md).
- **Otros topes por hora:** conversaciones de texto y turnos
  (`RATE_CONVERSATIONS_PER_HOUR`, `RATE_TURNS_PER_HOUR`), altas, plantillas, envíos por API y vinculación por QR de WhatsApp
  (`WA_SIGNUP_PER_HOUR`, `WA_TEMPLATES_PER_HOUR`, `WA_API_SENDS_PER_HOUR`, `WA_QR_LINKS_PER_HOUR`). Cuerpo de `/api`
  hasta `API_MAX_BODY_BYTES` (1 MiB, 413), salvo subidas de imagen, STT y medios de la base de conocimiento
  (hasta 16 MiB, ~21,4 MiB en base64).
- **Loadtest:** `POST /calls {"loadtest": true}` solo para admin o `LOADTEST_CLIENT` (`atentina`); si no, 403
  `loadtest_forbidden`.
- **Permisos:** un recurso de otro cliente responde 404, no 403.

| Acción | Admin de la plataforma (`/admin`) | Admin del cliente | Usuario del cliente | API key `calls` |
|---|---|---|---|---|
| Tiers, clientes, ajustes de límites, usuarios, marca blanca, Sistema | Sí | No | No | No |
| Números: cargar, asignar, liberar, borrar | Sí | No | No | No |
| Conversaciones: borrar (una o en bulk) | Sí | No | No | No |
| Agentes, herramientas, secretos, conexiones de LLM, WhatsApp, campañas, contactos en lote y bajas, equipo y áreas, links | Entrando como el cliente | Sí | Lee y usa (valida agentes, prueba herramientas guardadas, contactos de a uno) | Sí |
| Base de conocimiento: bases | Entrando como el cliente | Sí | No (403 `client_admin_required`) | Sí |
| Base de conocimiento: entradas, import, medios y prueba de búsqueda | Entrando como el cliente | Sí | Sí | Sí |
| WhatsApp por QR (no oficial): ver QR, renovar, código | Sí, en soporte; el alta da 403 `support_read_only` y fuera de soporte 403 `wa_qr_client_user_required` (la aceptación la hace un Admin del cliente) | Sí, con sesión del panel | No (403 `client_admin_required`) | No (403; pide sesión del panel) |
| Números: agente, etiqueta, quién atiende | Entrando como el cliente | Sí | No (403 `client_admin_required`) | Sí |
| Llamadas, conversaciones, reportes, consumo, voces, Estudio | Todo (vistas de todos en `/admin`) | Lo suyo | Lo suyo | Lo suyo |
| Reportes `technical` y `platform` | Sí | No | No | No |
| Plan y cobros | Sí (en soporte, solo lectura) | Sí, con sesión u OAuth | No | No (403 `panel_user_required`) |
| Llamadas directas: llamar | No | Sí, con el plan | Sí, con el plan | Con `user_id` (y `join_url`) |
| Llamadas directas: atender, rechazar, presencia | No | Sí | Sí | No (403 `panel_user_required`) |
| API keys | Sí | Sí, con sesión del panel | No | No |
| Dar acceso, rol o invitación; borrar una persona con usuario | Entrando como el cliente | Sí, con sesión del panel | No | No (403 `panel_user_required`) |

- **Headers:** HSTS (`max-age=31536000; includeSubDomains`) solo por HTTPS; CSP con el hash de cada `<script>`
  inline de `web/dist/index.html` y el SDK de Facebook (`connect.facebook.net`, `*.facebook.com`),
  `frame-ancestors 'none'` y `frame-src` con `'self'` y el origen de `WEB_CHAT_BASE_URL` (la vista previa del
  panel es un iframe) (`CSP_REPORT_ONLY=true` la manda como Report-Only);
  `Cross-Origin-Opener-Policy: same-origin-allow-popups` (con `same-origin` se rompe el popup de Meta),
  `Referrer-Policy`, `Permissions-Policy`, `X-Content-Type-Options`, `X-Frame-Options: DENY`; sin header `server`.
  `X-Frame-Options` se omite cuando la respuesta trae una CSP con `frame-ancestors` distinto de `'none'`
  (solo la página del chat web embebible): el navegador prioriza `frame-ancestors`.
- **Errores sin detalle interno:** los 500 y 502 no traen el error de abajo (queda en el log) y los 422 de
  validación salen sin `input`.
- **Públicos:** `/api/v1/demo/*` (Turnstile, CORS de `DEMO_ALLOWED_ORIGINS`), `/api/v1/public/*` (link para
  llamar, chat web y marca del login), las páginas `/llamar/{token}`, `/chat/w/{token}` y `/chat/prueba/{token}`,
  los webhooks y el OAuth.

## Soporte del admin

El admin administra en `/admin/*` y, para operar lo de un cliente (también los agentes propios, del cliente
`atentina`), **entra como el cliente** sin otro login.

- **Backend:** con la sesión de un `admin` y el header `X-Atentina-Client: <client_id>`, `get_principal` devuelve
  `Principal(role=client, client_id=<ese>, support=True)` (`id` sigue siendo el del admin). Una API key o un token
  OAuth no lo pueden usar (el MCP tiene su `x-atentina-mcp-client`). Cliente inexistente: 404 `client_not_found`.
  `GET /auth/me` responde el cliente con `support: true`, sin `legal_pending` ni bienvenida.
- **Solo lectura en soporte** (`require_not_support`, 403 `support_read_only`): `/auth/me/*` (perfil, clave,
  email, condiciones, bienvenida), plan y cobros del cliente (pagar, cambiar, dar de baja, datos fiscales), y
  llamar, atender o cambiar presencia en las llamadas directas. El resto (agentes, WhatsApp, campañas, equipo, accesos) se hace como el cliente, sin auditoría aparte.
- **Frontend:** `src/api/client.ts` agrega el header si la pestaña está en un cliente (`src/features/support/`:
  `useSupportSwitch()` con `enter`/`exit`, `useAreaPath()`, `supportUrl()`); el cliente activo vive en
  `sessionStorage` (por pestaña) y al entrar o salir se vacía la caché de TanStack Query. Rutas `/admin/*` con
  `RequireAdminArea` y `ADMIN_NAV`; en soporte `me.role === 'client'` y `useIsAdmin()` es falso: lo de un admin en
  soporte va con `me.support` (`useSupportReadOnly()`). "Volver a administración" es la única salida.
- **`tiers.internal`** marca el tier de Atentina (no se ofrece, no cuenta en las estadísticas de la plataforma).
- WhatsApp con la app de Meta propia del cliente: [`features/WHATSAPP.md`](features/WHATSAPP.md).

## Marca blanca

El panel del cliente con su logo y tres colores. Plan: `tiers.white_label` (`TIER_HAS["white_label"]`); lo
configura el admin en la ficha del cliente, pestaña "Marca blanca" (`app/services/branding.py`,
`app/api/routers/branding.py`, `web/src/branding/`; migración 0034). Themes de clientes en
`comercial/marca-blanca/<slug>/`.

| Ruta | Quién | Qué |
|---|---|---|
| `GET /clients/{id}/branding` | admin | Lo guardado, `available` (si el tier la incluye) y `logo_url`. |
| `PUT /clients/{id}/branding` | admin | `enabled`, `color_primary`, `color_header`, `color_accent`, `powered_by`. |
| `PUT /clients/{id}/branding/logo` | admin | Multipart: PNG, JPG o WebP (hasta 2 MB, se achica a 480 × 120, mínimo 24 px de alto) o SVG (200 KB, sin scripts, eventos ni referencias externas). Errores `logo_format`, `logo_too_large`, `logo_invalid`, `logo_unsafe`. |
| `DELETE /clients/{id}/branding/logo` | admin | Saca el logo (se muestra el nombre del cliente en texto). |
| `GET /auth/me` | todos | `branding` resuelto (fila `enabled` + tier con `white_label` + rol `client`) o `null`. |
| `GET /public/branding/{slug}` | público | `BrandingPublic` (`slug`, `name`, `logo_url`, `logo_ratio`, colores, `powered_by`) para el login; 404 si no está activa, el plan no la incluye o el cliente está inactivo. |
| `GET /public/branding/{slug}/logo?v=` | público | El archivo, cacheado un año (nombre por hash del contenido); el SVG con CSP `default-src 'none'` y `nosniff`. |

- **Contraste** (WCAG 2.1, `branding.contrast` y `web/src/branding/color.ts`, con tests de los dos lados): el
  primario tiene que dar 4,5:1 con blanco; si no, 422 `color_contrast` con el sugerido en `errors[0].suggested` (el
  mismo matiz oscurecido de a 5 %). Ej.: `#fd6421` da 2,99:1 y se rechaza; `#0068fd`, 4,77:1. El encabezado es
  libre (el texto es blanco o tinta según contraste); el acento, libre y solo decorativo.
- **Login:** `/login?c=<slug>` muestra la marca; los mails de alta y de clave arman ese link si el cliente la tiene.
- Logos en `storage/branding/<client_id>/` (en el backup). Los mails siguen con la plantilla de Atentina.
- Cómo se aplica en la UI: [`DESIGN_GUIDELINE_APP.md`](DESIGN_GUIDELINE_APP.md), "Marca blanca".

## API

- Versionada en `/api/v1`; OpenAPI en `/api/v1/openapi.json` y documentación en `/api/v1/docs`, solo para un admin
  con sesión (`API_DOCS=admin`; `public` u `off`). `make openapi` usa `app.openapi()`.
- **Errores:** `{"detail": "texto", "code": "snake_case", "errors": [{"path", "message"}]}`: 404 `not_found`, 403
  `forbidden`/`support_read_only`/`scope_missing`, 409 `conflict`/`agent_in_use`/..., 422
  `invalid`/`invalid_definition`, 429 límites del plan, 502 `upstream_error` (LiveKit, TTS o LLM caídos), 500
  `internal_error`. Los 422 de pydantic mantienen el formato de FastAPI.
- **Listas:** `GET /calls` pagina con `limit`/`offset` y devuelve `{items, total}`, y filtra por uno o varios `mode` y por `landing`; `GET /calls`, `/web-chats` y `/messages` filtran también por los datos del análisis (`field`, [`FILTRO_ANALISIS.md`](features/FILTRO_ANALISIS.md)); el resto, listas simples. Las
  fechas de `/calls` y `/reports` toman días locales de `tz` (default `BILLING_TIMEZONE`). Los admins pasan
  `client_id` en las rutas de recursos de un cliente. Cada ítem trae `captured` (datos capturados) y `total` (los del
  análisis de la versión que lo produjo, `progress.analysis_version`) y `has_analysis` (si se puede volver a correr el
  análisis).
- **Detalle de la conversación** (`GET /calls/{id}`, `Reports.detail`): `fields` trae cada dato del análisis de la versión
  que lo produjo, con `name`, `label`, `description`, `value` y `rejected`; `summary` es `progress.summary` y `variables` las de la conversación
  (`[{name, value, source, hidden?}]`: las ocultas con `•••`, las del sistema con `source: system`); `system_prompt` es
  el prompt renderizado del primer turno (`progress.system_prompt`, null en las viejas o en WhatsApp sin renderizar);
  `model_tools`, las herramientas que vio el modelo en el último turno (`progress.model_tools`, null sin turnos o en
  las anteriores al registro); `has_analysis`, como en la lista, dice si se puede volver a correr su análisis. No
  hay `context`: el motivo es la variable `motivo`. Los mensajes traen `tools` (`{id, name, arguments, result}`) si el
  turno usó herramientas del cliente.

| Router (`app/api/routers/`) | Rutas | Detalle |
|---|---|---|
| `auth.py` | `/auth`: login, logout, `me` (perfil, bienvenida, condiciones, clave, email), alta y reset de clave, pase de sesión (`/switch*`, `/handoff`) | "Autenticación" |
| `tiers.py`, `clients.py`, `users.py`, `api_keys.py` | `/tiers`, `/clients` (más `api-content`, `usage`, `inference-usage`, `limits`, `limit-adjustments`), `/users` (`invite`), `/clients/{id}/api-keys` | [`GUIA_UI.md`](GUIA_UI.md) |
| `plan.py` | `GET /plan/features` | "Funciones por plan" |
| `billing.py` | `/clients/{id}/billing/*` (subscribe, cancel, fiscal, payments, suspend), `/billing/subscriptions`, `/billing/payments` | [`COBROS.md`](features/COBROS.md) |
| `branding.py` | `/clients/{id}/branding*`, `/public/branding/{slug}*` | "Marca blanca" |
| `agents.py` | `/agents` (CRUD, `schema`, `validate`, `prompt`, `definition`, `versions`), `/agent-templates` | "Definición de un agente" |
| `agent_tests.py` | `/agents/{id}/test-cases*` (preview, crear, lista, detalle, editar, borrar) y `/agents/{id}/test-runs*` (crear — con `models` corre la publicada con otros modelos sin guardar, `published_fallback` —, progreso con `limit`/`include_results`, resultados, cancelar) | [`features/CASOS_DE_PRUEBA.md`](features/CASOS_DE_PRUEBA.md) |
| `conversations.py` | `/conversations` (texto, turnos) | "Motor conversacional" |
| `calls.py` | `/calls` (crear, lista, detalle, `join`, `hangup`, `recordings/{n}`, `recording` (completa), `media/{media_id}` (imagen o video que devolvió una herramienta), `analyze` (re-correr el análisis, admin del cliente, con la versión de la conversación o la última), borrar y `bulk-delete` solo admin) | "Flujos", [`CHAT_WEB.md`](features/CHAT_WEB.md) |
| `messages.py` | `GET /messages` (filtros `account_id`, `agent_id`, `field`, `direction`, `type`, `status`, fechas; `{items, total}`) y `GET /messages/{id}` | [`WHATSAPP.md`](features/WHATSAPP.md), "Mensajes" |
| `voices.py`, `llm_params.py` | `/voices`, `/tts/preview`, `/llm/params` | |
| `variables.py` | `GET /variables/catalog` (reglas de nombres, topes, variables del sistema con `applies_to`, textos sugeridos y protocolo) | "Definición de un agente" |
| `studio.py` | `/studio/speech`, `/studio/transcriptions`, `/studio/items` | Texto a voz y transcripción ([`features/ESTUDIO.md`](features/ESTUDIO.md)) |
| `phone_numbers.py`, `blocked_numbers.py` | `/phone-numbers` (carga, `bulk`, `assign`, `release`, quién atiende), `/blocked-numbers` | [`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md) |
| `handoff.py` | `/team`, `/handoff-areas` (y `defaults`, con los mensajes de antes de aceptar y sus variables), `/hold-music`, `/events` | ídem |
| `direct_calls.py` | `/direct-calls` (`join`, `answer`, `decline`), `/me/presence`, `/me/ringing`, `/team/presence`, `/clients/{id}/direct-call-settings` | ídem |
| `call_links.py` | `/agents/{id}/call-link*`, `/public/call-links/{token}*` | [`LINK_LLAMADA.md`](features/LINK_LLAMADA.md) |
| `web_widgets.py` | `/agents/{id}/web-widget*` (y `/public/web-widgets/{token}*`: sesión, mensajes SSE, transcripción y `media/{media_id}` firmado) | [`CHAT_WEB.md`](features/CHAT_WEB.md) |
| `web_chats.py` | `GET /web-chats` (filtros `client_id`, `agent_id`, `field`, `status`, fechas; `{items, total}`) y `GET /web-chats/{id}` (detalle con `media`) | [`CHAT_WEB.md`](features/CHAT_WEB.md), "Panel: Chat web" |
| `contacts.py`, `campaigns.py`, `wa_campaigns.py` | `/contacts` (y `optouts`, `import`, `archive`), `/campaigns` (y `plan`, `contacts`, `stats`, `report.csv`, `start|resume|pause|cancel`); `/whatsapp/campaigns` y `/whatsapp/optouts` son alias de lo mismo | [`CAMPANAS.md`](features/CAMPANAS.md) |
| `whatsapp.py` | `/whatsapp`: `config`, `accounts` (alta, `own-app`, `routes`, `register`, `refresh`, `deactivate`, `archive`, `templates`, `messages`: envío de una plantilla por API), `signup`, `threads/{id}/close` (también corta el reenvío al operador) | [`WHATSAPP.md`](features/WHATSAPP.md) |
| `tools.py` | `/tools/schema`, `/tools/code-template`, `/clients/{id}/tools*` (prueba, versiones), `/clients/{id}/secrets`, `/clients/{id}/credentials`, `/agents/{id}/secrets` | [`HERRAMIENTAS.md`](features/HERRAMIENTAS.md) |
| `knowledge.py` | `/clients/{id}/knowledge-bases*` (bases, entradas, import CSV, medios de una entrada), `/clients/{id}/knowledge-media*` (`{id}/file`), `/clients/{id}/knowledge/search`, `/clients/{id}/knowledge-gaps*` | [`CONOCIMIENTO.md`](features/CONOCIMIENTO.md) |
| `llm_connections.py` | `/clients/{id}/llm-connections` (prueba, modelos) | [`LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md) |
| `admin_llm.py` | `/admin/llm-servers` (y `/clients`: clientes habilitados y su key), `/admin/llm-models` (alta, edición, prueba, `used_by`) | ídem, "Modelos de Atentina" |
| `reports.py` | `/reports/summary|calls|outcomes|messages|transfers|campaigns|technical|platform` | [`REPORTES.md`](features/REPORTES.md) |
| `inference.py`, `api_requests.py` | `/inference/chat/completions`, `/audio/transcriptions`, `/audio/speech`, `/models`, `/voices`, `/usage`; `/api-requests` (más `{id}/content` y `{id}/audio/{input|output}`) | [`API_INFERENCIA.md`](API_INFERENCIA.md) |
| `mcp_usage.py` (y `app/api/oauth.py`) | `/mcp/usage`; `/oauth/authorize`, `/oauth/grants` | [`MCP.md`](features/MCP.md) |
| `consumer_requests.py` | `/consumer-requests` (arrepentimiento y baja) | [`LEGAL.md`](features/LEGAL.md) |
| `legal_versions.py` | `/legal/versions` (admin: cada versión de las condiciones y la privacidad) | [`LEGAL.md`](features/LEGAL.md) |
| `demo.py` | `/demo`: `sessions`, `calls`, `tts`, `contact`, `signup`, `plans`, `legal`, `consumer-requests` | [`LANDING.md`](features/LANDING.md) |
| `onboarding.py` | `/onboarding` (estado, `industries`, `agent`, `phone/code`, `phone/verify`, `call-me`) | [`PRIMERA_VEZ.md`](features/PRIMERA_VEZ.md) |
| `system.py` | `/system/now|history|events|peaks` (admin) | [`OBSERVABILIDAD.md`](OBSERVABILIDAD.md) |

Fuera de `/api/v1`: `/wa/webhook` y `/wa/webhook/{key}`, `/mp/billing/webhook`, `POST /mcp`, `/oauth/*` y
`/.well-known/oauth-*`, `/llamar/{token}` (host `llamar.`), `/movil` (teléfono del equipo), `/internal/metrics` y
`/health`.

**Mails** (Resend, `app/mail/`): bienvenida con link de alta, número asignado (a cada usuario activo del cliente),
clave olvidada y resumen de llamada. Un fallo de Resend no corta la operación; sin `RESEND_API_KEY` no se envía
nada (`disabled`). Variables `MAIL_FROM`, `APP_URL`, `SITE_URL`, `SUPPORT_EMAIL`.

## Frontend (`web/`)

- **Stack:** React 19 + TypeScript strict + Vite, React Router 7 (carga diferida por página), TanStack Query 5,
  Mantine 8 (tema Atentina, solo claro), CodeMirror (JSON y código) y Recharts. Diseño:
  [`DESIGN_GUIDELINE_APP.md`](DESIGN_GUIDELINE_APP.md); cómo correrlo: [`web/README.md`](../web/README.md).
- **Entradas** (`web/vite.config.ts`):

| HTML | Código | Qué es | Quién lo sirve |
|---|---|---|---|
| `index.html` | `src/main.tsx`, `src/router.tsx` | El panel: `/admin/*` y el del cliente en `/` | `app`, cualquier ruta que no sea de la API |
| `llamar.html` | `src/llamar/` (sin React) | Página del link para llamar | `app/api/call_link_host.py` (`/llamar/{token}`, host `llamar.`) |
| `chat.html` | `src/chat/` | Iframe del chat web embebible (bootstrap; la UI se importa al abrir) | `app/api/web_chat_host.py` (`/chat/w/{token}`, host `chat.`) |
| `telefono.html` | `src/telefono/` | Teléfono del equipo tipo app de Android | `app/api/phone_app_host.py` (`/movil`, host `telefono.`) |
| `crm.html` | `src/crm/` | UI del CRM | servicio `crm` |

- **Organización:** `src/features/<recurso>/` (páginas, componentes y un `api.ts` de hooks de query y mutación),
  `src/components/` (layout, `nav.ts` con `CLIENT_NAV` y `ADMIN_NAV`, `PlanGate`, badges, estados), `src/lib/`
  (formatos es-AR, etiquetas), `src/branding/` (marca blanca), `src/api/` (cliente). Filtros, pestañas y mes de
  consumo viven en la URL.
- **Cliente de la API:** `openapi-fetch` tipado con `src/api/schema.d.ts`, generado del OpenAPI (`make openapi`).
  Un cambio en `app/api/schemas.py` se refleja regenerando los tipos y `npm run typecheck` marca lo que rompe.
- **Auth:** `GET /auth/me` al cargar; un 401 limpia la sesión y lleva a `/login`. Guardas por área
  (`RequireAdminArea`, `RequireClientArea`).
- **Build:** `web/dist`. FastAPI sirve `/assets/*` y cualquier otra ruta devuelve `index.html` (sin cache; los
  assets llevan hash).

## Tests y calidad

| Qué | Comando | Cubre |
|---|---|---|
| Backend | `make test` | API, permisos, límites, motor, campañas, WhatsApp (payloads de Meta y Graph simulado), seguridad del dashboard público, MCP. Solo LLM falso con respuestas grabadas: ningún test depende de un servicio real ni valida lo que contesta un modelo. |
| Herramientas | `make e2e-tools`, `make test-tools-code` | API y MCP de punta a punta con LLM falso, API falsa y sandbox de prueba (bloquea). |
| SIP | `make e2e-sip` | Señalización y transferencia en un entorno SIP aislado. |
| Frontend | `make web-check` | ESLint, tipos y Vitest. |
| Migraciones | `make migrate-test`; `alembic upgrade/downgrade/check` | Copia del backup en PostgreSQL; ida y vuelta en PostgreSQL y SQLite. |
| Modelos | `make eval-*` | Ver "Motor conversacional": informan, no bloquean. |

## Configuración

Todo por `.env`, leído con `app/config.py` (ver `.env.example`):

- **Obligatorias:** `AUTH_SECRET` (sin ella `app` no arranca), las de LiveKit y las de inferencia
  (`VLLM_API_KEY`, URLs y modelos).
- **Primer admin:** `ADMIN_EMAIL`, `ADMIN_PASSWORD` (los usa el seed).
- **Límites:** `BILLING_TIMEZONE`, `QUOTA_CHECK_SECONDS`, `QUOTA_REJECT_MESSAGE`, `QUOTA_END_MESSAGE`,
  `CALL_MAX_DURATION_SECONDS`, `ANURA_CHANNELS`.
- **Voz:** `VOICE_MIN_ENDPOINTING_DELAY`, `VOICE_MAX_ENDPOINTING_DELAY`, `VLLM_TTS_VOICE`, `LLM_*` (muestreo por
  defecto del modelo vigente, en su override de compose).
- **Scripts de carga:** `VAAS_API_KEY` (API key del cliente `atentina`).
- **WhatsApp:** `WA_APP_SECRET`, `WA_VERIFY_TOKEN`, `WA_ACCESS_TOKEN`, `WA_TOKEN_KEY`, `WA_SESSION_HOURS`,
  `WA_DEBOUNCE_SECONDS`, `WA_EMBEDDED_SIGNUP` (apagado), `WA_AUDIO_*`, `WA_HANDOFF_*`, `WA_TEAM_*`
  ([`features/WHATSAPP.md`](features/WHATSAPP.md)).
- **Workflows:** `WORKFLOW_TICK_SECONDS` (10), `POST_CALL_WAIT_SECONDS` (3) ([`features/HERRAMIENTAS.md`](features/HERRAMIENTAS.md)).
- **Registros** (los lee el compose, no `app`): `REGISTROS_*` ([`features/REGISTROS.md`](features/REGISTROS.md)).
- **Campañas:** `CALL_CAMPAIGN_MAX_CONCURRENT` (8), `CALL_CAMPAIGN_TICK_SECONDS`, `CALL_CAMPAIGN_FAILURE_STREAK`
  (10), `CALL_RINGING_TIMEOUT_SECONDS` (30), `CAMPAIGN_HOLIDAYS`, `CAMPAIGN_CALLBACK_*`
  ([`features/CAMPANAS.md`](features/CAMPANAS.md)).
- **Mails:** `RESEND_API_KEY`, `MAIL_FROM`, `APP_URL`, `SITE_URL`, `SUPPORT_EMAIL`, `CALL_SUMMARY_*`.
- **Demo:** `DEMO_*`, `TURNSTILE_SECRET_KEY` ([`features/LANDING.md`](features/LANDING.md)).
- **Teléfono del equipo:** `PHONE_APP_BASE_URL`.
- **Seguridad del dashboard público:** `AUTH_COOKIE_SECURE`, `TRUSTED_PROXY_CIDRS`, `APP_ORIGINS`, `API_DOCS`,
  `CSP_REPORT_ONLY`, `LOGIN_FAIL_*`, `API_MAX_BODY_BYTES`, `RATE_*`, `LOADTEST_CLIENT`. No relajarlas sin medir.
- **Base de conocimiento:** `EMBEDDINGS_URL`, `EMBEDDINGS_API_KEY`, `EMBEDDINGS_MODEL` (default
  `qwen/qwen3-embedding-8b`), `EMBEDDINGS_QUERY_PREFIX` (prefijo de la consulta, formato de Qwen3-Embedding; el seed
  crea con estas variables el default de embeddings del catálogo; sin key no hay default de embeddings y la búsqueda
  da error, sin respaldo léxico), `KNOWLEDGE_EMBED_TIMEOUT_MS`, `KNOWLEDGE_MIN_SIMILARITY`, `KNOWLEDGE_GAP_SIMILARITY`,
  `KNOWLEDGE_ENTRY_SIMILARITY`, `KNOWLEDGE_CACHE_MB`, `KNOWLEDGE_EMBED_TICK_SECONDS` y
  `KNOWLEDGE_EMBED_PACE_SECONDS` ([`features/CONOCIMIENTO.md`](features/CONOCIMIENTO.md)).
