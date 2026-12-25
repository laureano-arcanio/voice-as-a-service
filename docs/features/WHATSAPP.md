# WhatsApp

El mismo agente (misma definición, mismo motor) atiende por WhatsApp: mensajes de texto, notas de voz y
llamadas. Cloud API de Meta directa, sin intermediario, con la app `Atentina` de Meta o con la app propia del
cliente. Estado: en producción desde el 1-oct-2026 (llamadas por SIP con el número de Atentina). Plan:
`tiers.whatsapp` (`TIER_HAS["whatsapp"]`); las campañas, `campaign_channels` (ver [CAMPANAS.md](CAMPANAS.md)).

| Parte | Estado |
|---|---|
| Texto y notas de voz | En producción con el número de Atentina (+54 9 351 700-2592, agente `atentina_comercial`) |
| Número con la app de Meta propia del cliente (`own_app`) | Desplegado; falta probar con un número real |
| Embedded Signup (alta con la app de Atentina) | Prendido en producción desde el 16-nov-2026 (`WA_EMBEDDED_SIGNUP=true`); falta la primera alta real |
| Llamadas de WhatsApp por SIP | En producción, solo con el número de Atentina |
| Ruteo por contacto (`wa_routes`) | En producción |
| Editar y borrar plantillas (`PUT/DELETE /accounts/{id}/templates/{template_id}`) | API y panel (`Templates.tsx`) implementados y probados en local con Meta simulado; sin desplegar, sin probar con una plantilla real (el entorno de desarrollo no tiene WABA) |
| Derivación a personas del equipo (rotación, aviso, reenvío) | Implementada y probada en local con Meta simulado; sin desplegar, sin probar con un toque de botón real ni con un `failed` real de Meta |
| WhatsApp por QR (no oficial, cuentas `source=qr`) | Mensajes en producción desde el 19-dic-2026 (`WA_QR_ENABLED`, plan Interno); llamadas de voz apagadas hasta probarlas con celular (`WA_QR_CALLS_ENABLED`): [WHATSAPP_QR.md](WHATSAPP_QR.md) |

Revisión de Meta (Tech Provider y App Review): [META_APP_REVIEW.md](META_APP_REVIEW.md).

## Modelo de datos

Modelos en `app/models/whatsapp.py`. El texto de los mensajes no está acá: va en `conversations.messages`, con
`conversations.channel = 'whatsapp'`.

| Tabla | Qué guarda | Migración |
|---|---|---|
| `wa_accounts` | Un número conectado: `client_id`, `agent_id` (agente por defecto), `phone_number_id` (único entre las no archivadas: índice parcial), `waba_id`, `display_phone_number`, `access_token` (cifrado; NULL = `WA_ACCESS_TOKEN`), `attendance` (`agent` u `owner`: quién atiende), `on_biz_app` (sigue en la app de WhatsApp Business), `status` (`connected`, `pending`, `disconnected`) y `status_reason`, `quality_rating`, `messaging_limit`, `source` (`manual`, `embedded_signup`, `coexistence`, `own_app`, `qr`), `pin_enc`, `show_owner_messages` (ecos del dueño visibles en Mensajes; default falso); en `own_app`, `app_secret` y `verify_token` cifrados y `webhook_key` única; `archived_at` (archivada: ver [Archivar un número](#archivar-un-número)) | 0004, 0005, 0038, 0061, 0068, 0077 |
| `wa_threads` | Una fila por conversación de WhatsApp: `account_id`, `wa_id` (como lo manda Meta, `549…`), `contact_name`, `last_user_at`, `closed_at` (cerrada: el próximo mensaje abre otra). La derivación a una persona del equipo vive acá: `handoff_status`, `handoff_area_id`, `handoff_leg_id`, `handoff_started_at`, `handoff_closed_at`, `handoff_deadline`, `handoff_voice_note`, `handoff_delivery_tries` y `handoff_retakes` | 0004, 0007, 0048, 0049 |
| `wa_messages` | Por `wamid` (único): dedupe y estados. `direction` (`in`/`out`), `type` (`text`, `audio`, `image`, `video`, `template`…; `team_notice` y `team_relay` para lo que se le envía al equipo), `origin` (`app` en el eco de lo que el dueño manda desde la app), `status` (entrante: `received`, `answered`, `ignored`, `error`; saliente: `sent`, `delivered`, `read`, `failed` si lo rechazó Meta, `not_sent` si falló antes de llegar a Meta: sin `wamid`, `error` `{reason}`), `error` de Meta, `client_id` (nullable; en la lectura, `coalesce` con el de la cuenta) y `detail` (qué se mandó y por qué: `purpose`, área y persona con su nombre, plantilla con valores, `body`, campaña, `media_id`; valores de 1024 caracteres y `body` de 4096, `store.clip_detail`) | 0004, 0061, 0068 |
| `wa_routes` | Ruteo por contacto: `account_id`, `agent_id` y `contacts` (lista de `wa_id`) | 0015 |
| `wa_account_status_log` | Historial de estado, calidad y límite de cada cuenta (para Reportes) | 0036 |
| `tiers.whatsapp` | Si el plan incluye WhatsApp (cuentas, mensajes y llamadas) | 0025 |
| `Workflow.wa_session_minutes` | Ventana de contexto por agente (en la definición, no es columna) | — |

## API

Bajo `/api/v1/whatsapp` (`app/api/routers/whatsapp.py`). El cliente ve lo suyo; registro, `/refresh` y plantillas
de una cuenta sin token propio (alta manual, WABA de Atentina) son solo de admin.

| Ruta | Qué hace |
|---|---|
| `GET /config` | Si Embedded Signup está disponible y por qué no (`enabled`, `reason`), `app_id`, `config_id`, y si ofrece coexistencia (`coexistence`) |
| `GET/POST /accounts`, `PATCH /accounts/{id}` | Lista para todos; alta manual y cambios (agente, nombre, quién atiende) solo Admin del cliente (la API key cuenta como Admin); un Usuario da 403 `client_admin_required` |
| `POST /accounts/{id}/deactivate` | Desactiva el número (deja de atender) |
| `POST /accounts/{id}/archive` | Archiva el número (204): ver [Archivar un número](#archivar-un-número) |
| `POST /accounts/own-app` | Alta con la app de Meta del cliente: devuelve URL de webhook y verify token |
| `POST /signup` | Alta por Embedded Signup, solo Admin del cliente (tope `WA_SIGNUP_PER_HOUR` por cliente) |
| `POST /accounts/{id}/register` | Reintenta suscripción y registro (PIN opcional) sin repetir el popup |
| `POST /accounts/{id}/refresh` | Relee de Meta nombre, calidad y límite |
| `GET/POST /accounts/{id}/templates`, `PUT/DELETE /accounts/{id}/templates/{template_id}` | Plantillas en vivo contra Meta (sin tabla); alta, edición y borrado con tope `WA_TEMPLATES_PER_HOUR`. Borrar una que usa una campaña viva o un área de la cuenta: 409 `template_in_use` con los usos; `force=true` borra igual |
| `PUT /accounts/{id}/routes` | Reemplaza la lista completa de reglas de ruteo |
| `POST /accounts/{id}/messages` | Envía una plantilla `UTILITY` aprobada (cuenta de Meta) o un texto (cuenta QR) a un número, fuera de un chat (el sistema del cliente confirma una reserva o un pago). Admin del cliente o API key; tope `WA_API_SENDS_PER_HOUR` por cliente. Ver [Envío por API](#envío-por-api) |
| `POST /threads/{conversation_id}/close` | Cierra la conversación: el próximo mensaje abre otra con la versión vigente del agente. También corta el reenvío al operador, aunque el hilo ya esté cerrado: es la salida manual de una emergencia tomada |

### Qué guarda cada envío saliente

Todo envío deja una fila en `wa_messages` con `client_id` y `detail`; nada de esto va a logs ni a eventos.

| Camino | `type` | `detail.purpose` |
|---|---|---|
| Aviso de un área (`team_notify.notify_area`) | `team_notice` | `aviso` |
| Plantilla a cada persona de la rotación (`handoffs._send_template`) | `team_notice` | `rotacion` |
| Plantilla que acompaña la llamada (`voice/handoff.py`) | `team_notice` | `complemento` |
| Respuesta a un toque que no tomó la derivación | `team_notice` | `respuesta` |
| Acuse y datos de contacto al operador | `team_notice` | `acuse`, `contacto` |
| Lo que escribe la persona, reenviado al operador | `team_relay` | `reenvio` |
| Plantilla de campaña y de su seguimiento (`sender.py`) | `template` | `campana`, `seguimiento` |
| Envío por API (`api_send.py`) | `template` | `api` (más `idempotency_key` si vino; en QR, `body` en lugar de `template`) |
| Imagen o video de la respuesta (`service._send_medias`) | `image`, `video` | — (`detail.media_id`: la fila de `conversation_media`) |

Las plantillas guardan `template` (`name`, `language`, `params` con `name` si la variable tiene nombre y su valor), más
`area_id`/`area_name` y `team_member_id`/`person_name` (los nombres de ese momento); los textos libres, `body`; las
campañas, `campaign_id` y `campaign_contact_id`. El `detail` va tanto en el envío aceptado como en el rechazado por Meta
(`failed`).

Una falla **antes de Meta** (comprobación previa, cuenta o plantilla sin usar, `no_members`, `area_missing`, error al
armar o releer) crea una fila `not_sent` con `error={"reason"}` y sin `wamid`, y no suma a los `failed` del reporte ni a
los "Envíos fallidos" del chat. Si Meta ya respondió `failed` (`meta_failed`) la fila existe y no se crea otra. Las
decisiones "¿salió un aviso?" (`recent_notice`, `_later_notice`) cuentan solo `sent`, `delivered` y `read`; el reporte de
WhatsApp (`_wa_messages`) excluye `not_sent`.

### Envío por API

`POST /api/v1/whatsapp/accounts/{id}/messages` (`app/whatsapp/api_send.py`), cuerpo `{to, template, language
(es_AR), params}` (hasta 20, de 1 a 1024 caracteres: `{{1}}..{{n}}` del cuerpo, en orden) en una cuenta de Meta, o
`{to, text}` (1 a 4096 caracteres) en una cuenta de WhatsApp por QR (no oficial; ver [WHATSAPP_QR.md](WHATSAPP_QR.md)).
Tiene que venir una sola de las dos formas y la que corresponde a la cuenta: `text` en una de Meta da 422
`text_not_supported`; `template` en una QR da 422 `template_not_supported`. Responde 201 `{id, wamid, status, to,
replayed}`; `id` es el de `GET /messages/{id}` y `status` puede ser ya `delivered` o `failed` si el webhook llegó
antes. Comprueba, en orden:

| Comprobación | Error | Fila en `wa_messages` |
|---|---|---|
| Cuenta de otro cliente | 404 | no |
| Número de Meta sin token propio o con alta `manual` (usaría el token y las plantillas de Atentina); una cuenta QR no necesita token | 403 `account_not_own` | no |
| Número inactivo o no `connected`; cliente inactivo; plan sin WhatsApp | 409 `account_unavailable`; 403 `client_inactive`; 429 `whatsapp_not_in_plan` | no |
| Cuenta QR con un plan sin WhatsApp por QR (`max_wa_qr_accounts` 0) | 403 `whatsapp_qr_not_in_plan` | no |
| `text` en una cuenta de Meta o `template` en una cuenta QR | 422 `text_not_supported` / `template_not_supported` | no |
| Teléfono: `phones.normalize_strict` (la de la plataforma, sin 8 dígitos sin área, sin el 15 y sin `+549` seguido de `0` o de un `1` que no sea `11`) | 422 `invalid_phone` con el motivo | no |
| Dado de baja de WhatsApp en el cliente | 409 `recipient_opted_out`, `errors: [{message_id}]` | `not_sent`, `reason: optout` |
| `WA_TOKEN_KEY` no descifra el token (cuenta de Meta) | 503 `wa_token_key_missing` | `not_sent`, `reason: token_key_missing` |
| Plantilla inexistente, no aprobada, con variables fuera del cuerpo, no `UTILITY` o con otra cantidad de `params` (cuenta de Meta) | 422 (`template_not_utility`, `template_params`) | no |
| Meta falla al listar las plantillas (cuenta de Meta) | 502 `meta_error` | no |
| El envío queda sin respuesta del canal (Meta o sidecar): error de red, timeout de httpx (15 s), `SEND_DEADLINE` (20 s, listar y enviar) o un 2xx ilegible | 502 `meta_timeout` | no |
| El sidecar QR está en su tope (`send_limit`) | 429 `send_limit` | no |
| La cuenta QR no está vinculada (sidecar 404 o 409) o el canal no está disponible (401 o 5xx) | 503 `channel_unavailable` | no |
| El canal responde el envío con un error (Meta 190: la cuenta queda `disconnected`; en QR, un 400 del destino) | 502 `meta_rejected`, `errors: [{message_id, meta_code, meta_subcode}]` | `failed` |

- **Idempotencia:** header `Idempotency-Key` (1 a 255 caracteres imprimibles). Con un envío del mismo cliente con esa
  clave en las últimas 24 h que el canal aceptó (con `wamid`), responde 200 con ese envío y `replayed: true`, sin
  mandar; si cambian la cuenta, el número, la plantilla, el idioma, los `params` o el `text`, 409
  `idempotency_conflict`. Si los anteriores no llegaron al canal, vuelve a intentar. Un lock en memoria por clave
  serializa los pedidos en paralelo (la app corre un solo worker). **Hueco:** si `app` se reinicia entre la respuesta
  del canal y el registro (segundos), no queda fila y el reintento vuelve a mandar.
- **`meta_timeout` es ambiguo:** el mensaje pudo haber salido, y no queda fila. Un reintento con la misma clave vuelve
  a enviar (al menos una vez): para una confirmación, un duplicado a la persona correcta es menos grave que un mensaje
  perdido. Si salió, el status del webhook crea una fila `other` sin detalle.
- El tope `WA_API_SENDS_PER_HOUR` (60 por cliente, sin medir) cuenta también los rechazados; está en memoria y se
  reinicia con `app`. Por QR el sidecar suma el suyo (100 por hora y 600 por día por sesión), compartido con las
  respuestas del agente, los avisos y las campañas: un 429 no deja fila ni reintenta.
- Si la persona responde, abre un chat normal con el agente de la cuenta, sin contexto del envío (`reply_target` solo
  mira campañas), y escribir "baja" no la da de baja (solo vale tras una campaña).
- Las plantillas se leen de Meta en cada envío (la categoría de hoy) y solo las primeras 100 de la WABA
  (`graph.list_templates`): en una WABA con más, una existente puede dar "No existe". Con una cuenta QR no se lee
  Meta: `text` sale tal cual (sin variables) por el sidecar, que manda el `wa_id` sin quitar el 9.

### Mensajes (`GET /api/v1/messages`)

Lista por fecha de lo que pasó por WhatsApp (`app/services/messages.py`, `app/api/routers/messages.py`). Mismo principal y
alcance que `/calls` (un cliente ve lo suyo, el admin filtra con `client_id`; `client_id` ajeno da 403 y un
`account_id` ajeno, lista vacía). `agent_id` y `field` (datos del análisis, [`FILTRO_ANALISIS.md`](FILTRO_ANALISIS.md))
limitan la lista a chats: los salientes no tienen agente ni análisis. Dos tipos de fila (`kind`):

- `chat`: un `wa_threads` con su conversación (entrante). `id` es el `conversation_id`; `status` `active` o `closed`
  (cerrado el hilo o terminada la conversación).
- `message`: un saliente de `wa_messages` que no es parte de un chat: `origin` nulo y (`type` `team_notice` o `team_relay`, o sin
  conversación; las plantillas de campañas y los envíos sueltos). Los avisos al equipo conservan el `conversation_id` de la llamada o
  el chat que los originó, pero son filas propias. Las respuestas del agente dentro de un chat no son filas. El eco del
  dueño sin conversación (`origin='app'`, `type` `app`) solo cuenta si su cuenta tiene `show_owner_messages`; se lee al
  listar, así que apagarlo lo oculta sin borrar nada.

El cliente de un saliente es `coalesce(wa_messages.client_id, wa_accounts.client_id)` (cubre filas de un worker sin
recrear); sin cliente ni cuenta, solo el admin. Filtros: `direction` `in|out`, `type` `chat|team_notice|team_relay|template|app|other`,
`status` `active|closed|sent|delivered|read|failed` (`failed` incluye `not_sent`; `active` y `closed` son solo de chats),
`date_from`, `date_to`, `tz`, `limit` 1-500, `offset`; `{items, total}`. El ítem trae `name` (contacto del chat, persona del
aviso o contacto de la agenda por teléfono), `purpose`, `area_name`, `template_name`, `business_number` y `error`.
En los chats suma `has_analysis`, `analysis_status` y `agent_version`, como en `/calls`; los salientes van en `false`/`null`.

`GET /messages/{id}` (404 si no existe, no es del cliente o no es fila de Mensajes) suma `detail` (la forma de
`wa_messages.detail`), `updated_at`, `campaign {id, name}`, `reply_conversation_id` (la conversación que abrió la respuesta a la
campaña) y `conversation_id` con `origin_kind` (`call` o `chat`) solo si esa conversación es del mismo cliente. Borrar una
conversación borra sus `wa_messages`: sus avisos dejan de verse.

Pantalla (`web/src/features/messages/`, [`GUIA_UI.md`](../GUIA_UI.md#mensajes-mensajes-del-cliente-y-adminmensajes)): menú
debajo de Conversaciones, `/mensajes`, `/mensajes/:id` y `/admin/...`. En la fila de un chat, el admin de la plataforma lo
borra con confirmación (`POST /calls/bulk-delete`, deshabilitado mientras está `active`): se va el hilo con sus mensajes.
El Admin del cliente (y el admin) tiene además "Volver a correr el análisis" (`POST /calls/{id}/analyze`, el de Conversaciones) en los chats cerrados con `has_analysis` y sin extracción en cola; refresca la lista.
Los salientes no se borran por fila. Conversaciones ya no pide `mode=whatsapp`; Contactos y Campañas siguen mostrando los
chats por `GET /calls`.
El detalle de una plantilla busca la cuenta por `business_number` y pide sus plantillas a `GET /whatsapp/accounts/{id}/templates` (cache de 10 min en el navegador) para mostrar el texto con los valores en el cuerpo; si falla, muestra lo guardado en `detail`.

Webhook (`app/whatsapp/webhook.py`, fuera de `/api/v1`):

| Ruta | Para qué |
|---|---|
| `GET/POST /wa/webhook` | WABA de Atentina y cuentas de Embedded Signup: challenge con `WA_VERIFY_TOKEN`, firma `X-Hub-Signature-256` con `WA_APP_SECRET` |
| `GET/POST /wa/webhook/{key}` | Una cuenta `own_app`: challenge y firma con el verify token y el app secret de esa cuenta; solo pasa lo de su WABA y su número (`own_app.scoped_payload`) |

MCP: `list_whatsapp_accounts`, `update_whatsapp_account`, `set_whatsapp_routes`, `list_whatsapp_templates`,
`create_whatsapp_template`, `edit_whatsapp_template`, `delete_whatsapp_template` (con `force`;
`destructive`), `send_whatsapp_template` (envío por API; `destructive`, solo Admin, sin idempotencia), `close_whatsapp_thread` ([MCP_HERRAMIENTAS.md](../MCP_HERRAMIENTAS.md)).

## Flujo

```text
cliente final (WhatsApp) <-> Meta Cloud API <-> Cloudflare Tunnel (wa.atentina.com.ar) <-> app: /wa/webhook[/{key}]
                     app/whatsapp/service.py -> ConversationEngine -> app/whatsapp/channel.py -> graph.py / qr.py
```

Todo corre en `app` (no en `agent`): el webhook es HTTP y no hay room.

| Archivo | Qué hace |
|---|---|
| `app/whatsapp/webhook.py` | Challenge y firma; responde 200 enseguida y procesa en segundo plano |
| `app/whatsapp/service.py` | Del webhook al motor y de vuelta: dedupe, lock por contacto, debounce, ventana, audios, eventos de cuenta, barrido |
| `app/whatsapp/channel.py` | Canal por cuenta: `CloudChannel` (Graph) o `QrChannel` (sidecar); capacidades, destino, envíos (texto, nota de voz, imagen y video), lectura, audio y motivo de falla de la cuenta |
| `app/whatsapp/graph.py` | Cliente de la Graph API (`WA_GRAPH_VERSION`, v25.0): texto, audio, imagen, video, plantillas, media, registro |
| `app/whatsapp/audio.py` | OGG/Opus → WAV 16 kHz → STT; TTS → WAV → OGG/Opus (PyAV, sin ffmpeg) |
| `app/whatsapp/store.py` | Acceso a `wa_accounts`, `wa_threads`, `wa_messages` y la caché `wa_media_uploads` |
| `app/whatsapp/handoffs.py` | Derivación a personas del equipo: reserva, rotación por plantillas o textos, toque, entrega, reenvío (`TextHandoffs`) |
| `app/whatsapp/team_notify.py` | Envío de plantillas o textos al equipo y aviso de un área; lo usan también `agent` y `app/voice/handoff.py` |
| `app/whatsapp/signup.py` | Embedded Signup: código → token, suscripción, registro, plantillas |
| `app/whatsapp/own_app.py` | Cuentas con la app de Meta del cliente |
| `app/whatsapp/crypto.py` | Tokens, PIN y secretos cifrados con `WA_TOKEN_KEY` (Fernet) |
| `app/services/wa_routing.py` | Ruteo por contacto |
| `web/src/features/whatsapp/` | Página WhatsApp: cuentas, plantillas, ruteo, alta con app propia (`OwnAppModal.tsx`) |

### Mensaje entrante

1. Dedupe por `wamid`; cuenta por `phone_number_id`. Se ignora (queda `ignored`) si la cuenta no existe, está
   inactiva o desconectada, el cliente está inactivo o su plan no incluye WhatsApp. En modo `owner` no se sigue con
   el flujo: ver [Modo de atención](#modo-de-atención-attendance).
2. Junta lo que llega en `WA_DEBOUNCE_SECONDS` (2 s) en un turno, ordenado por el timestamp de Meta; un turno a la
   vez por contacto. Si llega texto mientras responde el LLM, deshace el turno y responde todo junto; los medios del
   turno deshecho se conservan sin repetirse (mismo `sha256`) y el tope de 5 es entre los dos intentos
   ([HERRAMIENTAS.md](HERRAMIENTAS.md)).
3. Conversación activa del contacto, o una nueva **sin apertura** (el primer mensaje del cliente es el turno 1). Si
   el contacto responde a una campaña, la apertura es el cuerpo de la plantilla (o el texto renderizado en QR) y
   atiende el agente de la campaña.
4. `process_turn` con las instrucciones del canal de la definición (`channels.whatsapp.instructions`; el sugerido:
   texto, solo `*negrita*`, audios transcriptos marcados `[nota de voz transcripta]`). El mismo agente sirve voz y
   WhatsApp. El resumen para la persona del equipo usa `handoff.summary_prompt`, como en voz.
5. Envío (`send_text`, recortado a `WA_MAX_REPLY_CHARS`, 4096) y `mark_read`. Los `statuses` no retroceden
   (`sent < delivered < read`); `failed` gana y guarda el error de Meta. Un envío fallido no se reintenta.
   Justo después del texto, el entrante pasa a `answered` y, si el turno deriva, `handoffs.start` arranca la
   rotación; después salen los medios si el turno los guardó (imágenes o videos de las herramientas), uno por
   mensaje y en orden ([Imágenes y videos de respuesta](#imágenes-y-videos-de-respuesta)).

**Topes:** `WA_MAX_TURN_CHARS` (2000) por turno, lo que pase se descarta; `WA_MAX_TURNS` (40) por conversación,
después sigue en otra. Los turnos por `/conversations/{id}/turns` a una conversación de WhatsApp dan 409.

**No texto** (imagen, video, documento): `WA_UNSUPPORTED_REPLY`, una vez por ventana de debounce, sin LLM.

### Notas de voz

- **Entrada:** `GET /{media_id}` (url que vence en 5 min, con `file_size`). Más de `WA_AUDIO_MAX_BYTES` (4 MB) o
  `WA_AUDIO_MAX_SECONDS` (120 s): `WA_AUDIO_TOO_LONG_REPLY` sin bajarlo. Descarga solo por https a un host de Meta
  (`graph.MEDIA_HOSTS`), PyAV a WAV mono 16 kHz, `stt-parakeet`. El texto entra al debounce marcado como nota de
  voz; el turno espera a que terminen las transcripciones en curso.
- **Respuestas fijas sin LLM:** transcripción vacía (`WA_AUDIO_EMPTY_REPLY`), STT o descarga caídos
  (`WA_AUDIO_ERROR_REPLY`).
- **Salida:** `WA_AUDIO_REPLY` = `mirror` (default: nota de voz si el turno tuvo audio), `always` o `never`. Voz:
  `agent.voice` si está en el catálogo, si no `VLLM_TTS_VOICE`. El texto pasa por `app/voice/speech_text.py`,
  TTS → OGG/Opus mono 32 kbps → `POST /{pnid}/media` → mensaje `audio` con `"voice": true`
  (`WA_AUDIO_VOICE_FLAG`). Respuestas de más de `WA_AUDIO_MAX_REPLY_CHARS` (600) salen en texto.
- **Fallback:** si falla TTS, conversión, subida o envío, la misma respuesta va en texto.
- **Grabación:** con `agent.record_audio`, el audio entrante y la nota de voz enviada quedan como WAV por mensaje
  (ver [ARQUITECTURA.md](../ARQUITECTURA.md#definición-de-un-agente)).
- `WA_AUDIO_CONCURRENCY` (4) limita los pedidos simultáneos desde WhatsApp al STT y al TTS por separado; topes
  totales con espera incluida: STT 45 s, TTS 90 s.

Medido en vivo (número de prueba, voz `sofia`): STT 80 ms (417 ms en frío), TTS 1,1–2,1 s, turno total 2,9–4,2 s;
OGG ~240 bytes por carácter (600 caracteres ≈ 140 KB, bajo los 512 KB en que WhatsApp deja de mostrar play).

### Imágenes y videos de respuesta

Los medios que guarda una herramienta en el turno ([HERRAMIENTAS.md](HERRAMIENTAS.md)) quedan en `Message.media`
(ids de `conversation_media`) y el canal los manda con la respuesta:

- **Entrega:** después del texto o de la nota de voz (y de `set_inbound` y `handoffs.start` si deriva, para que la
  rotación no espere las subidas), `service._send_medias` lee cada fila y archivo del cliente de
  la cuenta (`media_store.get`, `live`, `path_of`; una fila de otro cliente no existe) y manda un mensaje por medio
  en orden. Cada envío pasa por `_deliver` con tipo `image`/`video` y `detail={"media_id": ...}`, deja su fila en
  `wa_messages` y pone la fila de `conversation_media` en `enviado` o `fallido`. Una falla no corta los demás ni
  cambia el estado `answered` del entrante; un `token_rejected` desconecta la cuenta como en cualquier envío. Una
  respuesta vacía con medios igual manda los medios. Si la fila venció, está rechazada o falta el archivo, se omite
  (o queda `fallido`) sin cortar el resto.
- **Turno rehecho que falla con derivación:** si el segundo intento levanta y vale la derivación del turno deshecho,
  sus medios se envían una vez y, antes de mandarlos, se relee el estado, se vacía `progress.carry_media` y se guarda:
  el turno siguiente no los repite.
- **Cloud (Meta):** `CloudChannel.send_media` sube una sola vez cada archivo por cuenta (`wa_media_uploads`,
  `(account_id, sha256)` valido 25 días) con su mime y nombre, y manda `send_image`/`send_video` con `id` y
  `caption`. Si Meta rechaza un envío con un `media_id` cacheado (un error de respuesta que no es de token ni de red),
  borra la caché, sube una vez más y reintenta; si se repite, la falla queda registrada.
- **QR:** `QrChannel.send_media` manda los bytes al sidecar (`POST /sessions/{sid}/media`), con el wamid con prefijo
  `<sid>:` y timeout de 60 s; 429, 409 o 413 del sidecar quedan en `wa_messages` `failed` y en `conversation_media`
  `fallido`, sin cortar los medios siguientes ([WHATSAPP_QR.md](WHATSAPP_QR.md)).

### Fin de una conversación y ventana de contexto

- `end_call` del agente marca la conversación `completed`, pero un mensaje dentro de la ventana de contexto la
  retoma con el historial (un "sí" después del cierre no abre otra).
- **Ventana de contexto por agente:** `Workflow.wa_session_minutes` (minutos sin mensajes del contacto para dar
  la conversación por terminada); `None` usa `WA_SESSION_HOURS` (24 h). Se edita en la sección Voz del editor del
  agente. `WhatsAppService._session_minutes` la resuelve por el agente que abrió el hilo, al atender un mensaje y en
  el barrido (`sweep`, cada 300 s), que cierra los hilos vencidos y llama a `engine.finish` (extracción final): el análisis corre al terminar o al cerrar el chat.
- No confundir con la ventana de 24 h de Meta (texto libre vs. plantillas), que aplica Meta.
- La conversación corre con la versión del agente con que empezó: **Cerrar conversación** fuerza la vigente.

### Modo de atención (`attendance`) y coexistencia

Cada número tiene un modo excluyente en `wa_accounts.attendance`, independiente de cómo se conectó: `agent`
(default) o `owner`. Con la coexistencia de Meta (Embedded Signup v5), el número sigue en la app de WhatsApp
Business del dueño y atiende desde el teléfono.

- **`agent`:** el flujo de arriba. Si el dueño además escribe desde la app, el eco (`smb_message_echoes`) se
  registra en `wa_messages` (`direction='out'`, `origin='app'`) y, con un hilo abierto con ese contacto, su texto se
  agrega a la conversación como assistant con `person="Dueño"` y `owner=true`. Entra al historial del LLM como un
  assistant con nombre, como lo que dijo una persona del equipo; no dispara un turno ni toca `last_user_at`. La UI
  avisa "en este modo no respondas desde la app".
  Los ecos sin conversación se ven en Mensajes solo si el número tiene `show_owner_messages` (apagado por defecto):
  switch "Mostrar en Mensajes lo que escribís desde la app de WhatsApp Business" en el alta por Embedded Signup
  (`POST /signup`, campo `show_owner_messages`; al reconectar sin el campo no se pisa) y al editar un número con
  coexistencia (`PATCH /accounts/{id}`, Admin del cliente). No aplica a `own_app` ni al alta manual.
- **`owner`:** la IA no responde nunca. El entrante queda solo en `wa_messages` (`received`, sin texto, sin
  conversación, LLM, derivación, ruteo ni `mark_read`: sigue sin leer en el teléfono). Siguen las campañas y las
  plantillas; la baja por palabra clave se registra y se contesta una vez (`WA_OPTOUT_REPLY`, sin `mark_read`), y la
  respuesta a una campaña marca `replied_at` sin abrir conversación. Los ecos del dueño quedan solo como fila. El
  reenvío al operador vigente se corta al pasar a `owner`; las llamadas de WhatsApp siguen la config del número y
  `wa_routes`, con las reglas de mensajes guardadas.
- **Ecos:** un eco con `id` y `to`; el `to` es el contacto. Se registran con dedupe por `wamid` (si un status llegó
  antes y dejó la fila `other`, se completa). El texto es el del mensaje, el `caption`, o `[imagen]`, `[documento]`,
  `[sticker]`, `[video]`, `[ubicación]`. Sin `mark_read` ni envío. `edit` y `revoke` no son mensajes nuevos (sin
  respuesta).
- En `own_app`, el webhook filtra por `metadata.phone_number_id` todo cambio que lo traiga (mensajes, ecos y
  statuses), no solo `messages`.

**Coexistencia con WhatsApp por QR (no oficial).** Un número no queda activo en dos cuentas: el alta oficial
(`/signup`, `/accounts/own-app`) y la manual (`POST /accounts`) responden 409 `numero_en_qr` antes de escribir en Meta
si otra cuenta activa QR ya tiene ese número, comparando sin el 9 argentino (`store.number_in_use`/`check_number_free`);
también `PATCH /accounts/{id}` (panel y MCP `update_whatsapp_account`) de una cuenta oficial da 409 al reactivarla
(`active=false` → `true`) o cambiar `display_phone_number` si ese número está en una QR activa, mientras que reactivar
sin QR en el número sigue andando. Al conectar una cuenta QR con un número que ya tiene otra cuenta activa, la QR queda
`disconnected`/`numero_ya_conectado` y su sesión se cierra. Para pasar un número de QR a la API oficial, desactivar la
cuenta QR (o archivarla) y conectar el número (las conversaciones quedan en la cuenta vieja). Las áreas (`validate_whatsapp`)
admiten cuentas QR con un texto por momento (`{"text": ...}`) en lugar de plantillas de Meta; los avisos al equipo salen
por el sidecar `QrChannel` y quedan en `wa_messages` con `detail.body`. Las campañas de WhatsApp y los seguimientos de voz
usan texto en una cuenta QR (y plantilla de Meta en una Cloud: ver [CAMPANAS.md](CAMPANAS.md)); el envío por API manda
`text` en una QR y `template` en una de Meta. `signup.list_templates` da 409 `account_is_qr` sin llamar a Graph. Ver
[WHATSAPP_QR.md](WHATSAPP_QR.md).

### Ruteo por contacto (`wa_routes`)

Cada cuenta tiene su agente por defecto y reglas (un agente + lista de contactos). Aplica a mensajes y llamadas de
WhatsApp; la voz de Anura sigue con el agente del número.

- **Prioridad:** respuesta a campaña > regla > agente por defecto. Un contacto de una regla con un hilo abierto con
  otro agente pasa a una conversación nueva; una conversación abierta por una campaña no se pisa. Un agente de regla
  archivado se saltea.
- **Contactos:** se cargan como `wa_id` (se aceptan `+`, espacios, guiones). Se comparan canonizados: solo dígitos
  y, en Argentina, sin el 9 (Meta manda `549…`, Anura `54…`). Un contacto está en una sola regla de la cuenta; el
  agente tiene que ser del cliente y no estar archivado.
- **Llamadas:** Asterisk pasa `X-WA-Meta-Wacid` en el INVITE (`whatsapp-predial`), el inbound trunk lo mapea al
  atributo `wa.wacid` (`headers_to_attributes`, `scripts/livekit_sip_setup.py`) y el worker lo pasa a
  `calls.start_inbound`.
- UI: WhatsApp → menú de la fila → **Ruteo por contacto** (`RoutesModal.tsx`).

### Derivación a personas del equipo

Con `transfer_call` el agente pasa una conversación de texto a una persona del equipo (personas con «Recibe WhatsApp» y
áreas con plantillas o textos por momento: [EQUIPO_TELEFONIA.md](EQUIPO_TELEFONIA.md)). El estado vive en `wa_threads`,
fuera de `store.save`; cada transición es un `UPDATE ... WHERE` y, si afecta 0 filas, ese camino no hace nada. Un loop de
`app` (`handoff_loop`, cada `WA_HANDOFF_TICK_SECONDS`) retoma lo vencido.

- **Quién deriva:** `transfer_call` solo está en una conversación **nueva** que no sea respuesta a una campaña, y solo
  con las áreas del agente que tienen `template` (plantilla de Meta o texto por QR; en un área de aviso, es el aviso). Un
  hilo abierto antes de configurar deriva recién en su próxima conversación; **Cerrar conversación** lo fuerza. Sin
  texto del modelo, sale el mensaje `transfer` del área. La respuesta a la persona sale en su formato (nota de voz si el
  turno lo fue).
- **Reserva antes de responder:** `reserve` deja la rotación en `sending` antes de contestarle a la persona, y `start`
  la arranca en su propia tarea después de enviar la respuesta. Si `app` muere en el medio, el barrido la retoma. Solo
  deriva el último turno: una retracción del turno no despacha dos. Si falla el segundo intento de un turno rehecho,
  vale la derivación ya decidida.
- **Una rotación viva por contacto y cuenta, sin importar el área.** Otra derivación se ignora (evento `handoff.ignored`
  con `area`, `live_area`, `live_status`, `other_conversation`) y la persona lee el texto que escribió el modelo: un
  agente con dos áreas con rotación las atiende de a una. Un toque tardío de otra conversación del contacto se corta
  solo si la derivación nueva gana. Un área borrada en el medio se reserva sin área y termina en `no_answer` ("el equipo").

| `handoff_status` | Significa | `handoff_deadline` | Si vence |
|---|---|---|---|
| `sending` | Enviando la siguiente plantilla, texto o el aviso | +30 s | El barrido retoma el avance |
| `waiting` | Esperando el toque del tramo vigente | +`wait_seconds` del área (30 a 3600, 120) | El tramo queda `no_answer` y avanza |
| `delivering` | Alguien tocó; entrega en curso | +20 s | El barrido retoma la entrega |
| `accepted` | El operador tiene los datos; reenvío vigente | +`WA_HANDOFF_RELAY_HOURS` (24 h) | Fin del reenvío; el barrido no lo mira |
| `closed` | Rotación terminada | +`WA_HANDOFF_LATE_MINUTES` (30) | Fin del toque tardío |

**Rotación.** Cada intento es un tramo de `handoff_legs` con el `wamid` de la plantilla o del texto, creado antes del envío y ya
cerrado (`ended_at`): no ocupa canal ni descuenta minutos. Se le manda a una persona por vez (`candidates` con el toggle,
menos las ya intentadas en esta rotación) y se espera `wait_seconds`. Sigue por `after_hours_area_id` fuera de horario y
por `no_answer_area_id` si nadie acepta o no hay a quién, con un tope de 10 pases (sin repetir áreas); al final, a la
persona se le dice `no_answer` o `after_hours`. Un área de aviso (`delivery=whatsapp`) manda una plantilla o un texto sin
botón a **una** persona (si la rechaza, a la siguiente, salvo los fallos de la cuenta que cortan la lista), dice
`notified` solo si salió y no arma el post-call salvo que sea `always`. Antes de cada envío se relee a la persona: la
desactivada o borrada se saltea, y si la relectura falla no se envía. El envío tiene un tope de `SEND_DEADLINE` (20 s) y
va por la cuenta de WhatsApp del área (plantilla por Meta, o texto por el sidecar QR).

**Toque.** Con una cuenta de Meta el botón de la plantilla llega como `button` con `context.id`, que identifica el
tramo por su `wamid`. Con una cuenta QR no hay botón de respuesta rápida: cualquier texto que llega por esa cuenta
busca, para ese número, el último tramo con `wamid` sin contestar (`answered_at` nulo) y con su hilo en `sending`,
`waiting` o `closed` con toque tardío vigente, dentro de `WAIT_SECONDS_MAX + WA_HANDOFF_LATE_MINUTES`; si no hay
ninguno, el texto sigue el flujo normal (por ejemplo `wa_team_reply`) sin marcar leído dos veces. En los dos casos el
toque solo cuenta si es del mismo número, cliente y cuenta que envió la plantilla o el texto, y mientras la rotación
está en `sending`, `waiting` o `closed` con toque tardío vigente. El primero que toca pasa la rotación a `delivering`
(con QR, la entrega, el acuse, el contacto y el reenvío son los mismos). Los demás reciben un texto, fuera de la
conversación: `tap_wait` (quien ya tocó, mientras se entrega), `tap_taken` (otro la tomó) o `tap_closed` (cerrada, otra
rotación o la persona se fue). Quien tocó y perdió queda registrado: recibe la entrega si la del otro falla. Un toque de
una plantilla cuyo `wamid` todavía no se registró sigue como botón común y no acepta: el operador acepta con la
plantilla que manda la retoma.

**Entrega**, en este orden: (a) `operator_ack` sin datos de la persona; (b) el análisis del agente (`engine.analyze`) y
después su post-call, dentro de la misma espera de hasta `POST_CALL_WAIT_SECONDS` (3): el análisis va primero para que
`{{fields.x}}` y `{{call.summary}}` lleguen con el dato, y si vence el post-call corre igual con lo que haya y la entrega
sigue; (c) un solo texto con la nota del post-call
(`operator_message`; si falló, `post_call_failed`) y `operator_contact` con nombre, teléfono y motivo (se recorta la nota
antes que el teléfono); (d) `accepted`: se manda `accepted` a la persona, el tramo queda `connected` y arranca el reenvío.
Se relee al operador justo antes de enviarle el contacto. Si el envío del contacto falla, se reintenta hasta 3 veces; si
una entrega falla (`no_route`, `ack_rejected`, `contact_rejected`, `retakes_exhausted` o un `failed` de Meta), le toca,
en orden, a quien tocó y perdió, al tramo que ese toque desplazó si sigue vigente, o a la siguiente persona; con la
rotación ya terminada vuelve a `closed` sin repetirle el mensaje a la persona. Un post-call ya hecho no se repite con el
operador siguiente. Un `failed` tardío de Meta no reabre un reenvío cerrado a mano y no actúa si hubo un envío
posterior sano al mismo número.

**Reenvío de 24 h.** Con la rotación en `accepted` la IA no contesta: lo que escribe la persona va al operador, sin el
modelo, como `team_relay` con el formato `*Nombre · +549…*` y el texto. Las notas de voz se transcriben y van como
`[audio] …`; imagen, documento, sticker, video y ubicación, como `[La persona envió: imagen]`; un audio que no se pudo
transcribir, como `[Audio que no se pudo transcribir]`. No se graba audio. El mensaje queda en la conversación y la baja
de campañas por palabra no corre. Si el envío al operador falla o el operador se fue, el reenvío termina, la persona lo
sabe (`relay_failed`) y su siguiente mensaje va a la IA, que puede derivar otra vez.

**Respuesta fija al equipo.** A quien recibió un aviso o un reenvío en las últimas `WA_TEAM_NOTICE_HOURS` (24) y escribe
sin tener una conversación activa se le responde `WA_TEAM_REPLY`, sin modelo ni conversación. Si además es cliente final del agente, recibe la fija mientras no tenga una conversación activa con él.

**Recuperación.** Un `sending` o `delivering` vencido es un paso abandonado. Los tramos sin `wamid` pasan a `interrupted`
(se vuelve a intentar a esa persona; quedan fuera de los reportes) y un `wamid` que llega tarde los deja tocables. Tope de
5 retomas seguidas (`MAX_RETAKES`, solo en `sending` y `delivering`): al llegar, en `sending` se cierra con `no_answer` y
en `delivering` es una falla de entrega, con `handoff.whatsapp_failed` `reason=retakes_exhausted`. Cota: el lease (30 s en
`sending`, 20 s en `delivering`) más el tick; el envío suma hasta 24 s (20 de Meta y 4 del resumen). Medido con
`docker kill` y `docker stop` y tick de 10 s: 4 a 9 s desde que vuelve el proceso.

**Eventos** (`channel: whatsapp`): `handoff.requested`, `dialing`, `whatsapp_sent`, `whatsapp_failed` (`reason`, entre
otras `no_template`, `meta_rejected`, `meta_failed`, `no_route`, `retakes_exhausted`), `no_answer`, `confirmed` (puede
repetirse en una conversación), `connected`, `notified`, `unavailable`, `rerouted`, `relay_failed` e `ignored`. Sin
teléfonos ni textos en logs ni eventos. Reportes: [REPORTES.md](REPORTES.md).

**Límites y riesgos aceptados:**

- **Un reinicio de `app`, también un deploy común, pierde el mensaje** que está en debounce, transcripción o LLM: queda
  `received` y la persona no recibe nada. Solo sobrevive una derivación ya reservada.
- **Una sola rotación viva por contacto bloquea a las demás áreas:** mientras dura (`wait_seconds` por persona; con 3 personas
  en un área y el default de 120 s, 6 minutos), una derivación a otra área se ignora y la persona puede leer «Te paso con
  Soporte» sin que Soporte se entere hasta que vuelva a escribir. Se ve con `handoff.ignored` en `GET /events`. Un
  área de aviso bloquea solo mientras está en `sending`: segundos, hasta 24 s.
- **Con el reenvío vigente, si el operador no actúa, nadie más se entera** durante 24 h: la IA no contesta ni escala. Se
  corta con **Cerrar conversación** o llamando por teléfono.
- **Doble pedido del post-call:** si `app` muere durante el cobro, la herramienta se vuelve a llamar con la misma
  `Idempotency-Key`; que no cobre dos veces depende de la API del cliente.
- **Cobro sin entrega:** si el post-call ya corrió y después nadie puede recibir el contacto, el cobro queda `done` y no se
  revierte.
- **Dos operadores pueden quedar con el contacto** si un envío de uno llegó a Meta pese a un error de red.
- **Un mensaje ya en vuelo hacia Meta sale igual** aunque el operador se haya desactivado.
- **Toque tardío con otro operador en turno:** el segundo se entera al tocar; puede cobrar después de que la persona oyó
  `no_answer`, y recibe `accepted`.
- **Si una entrega falla con otra plantilla en vuelo** (hasta 20 s), la rotación puede cerrar `no_answer` aunque esa
  persona todavía pueda tocar. Con dos plantillas tocables de la misma persona se espera sobre la otra.
- **Con una respuesta de más de 30 s**, el operador recibe la plantilla antes que la persona. Tras una caída durante el
  envío, la plantilla le puede llegar dos veces.
- **Un texto con NUL** no llega al operador, y un turno normal con NUL falla al guardar: se pierde ese mensaje.
- **Sin medir:** leases, `MAX_RETAKES`, hasta 100 pasos por tick (`BATCH`) y el efecto sobre el LLM y el TTS.
- Un solo canal por emergencia: voz y texto de la misma persona son dos conversaciones, con dos rotaciones y dos cobros.

### Alta de un número

| Vía | Quién | Cómo |
|---|---|---|
| Manual | Admin | Número de la WABA de Atentina, token `WA_ACCESS_TOKEN`. `make wa-account PNID=… WABA=… NUMBER=… AGENT=<slug> [CLIENT=…]` o la UI |
| App de Meta propia (`own_app`) | Cliente | WhatsApp → "Conectar con mi app de Meta" (guía en el modal) |
| Embedded Signup | Cliente | WhatsApp → "Conectar WhatsApp"; el botón solo aparece con `GET /config` habilitado |

**App propia del cliente** (`app/whatsapp/own_app.py`): el cliente crea una app tipo Business con WhatsApp, la pasa
a Live, crea un usuario de sistema con token permanente (`whatsapp_business_messaging`,
`whatsapp_business_management`) y carga `phone_number_id`, `waba_id`, el token y el app secret. La app valida con
Graph que el número sea de esa WABA y suscribe su app (`subscribed_apps`; si falla, queda `pending`). Devuelve
`WA_PUBLIC_URL/wa/webhook/<clave>` y el verify token, que el cliente pega en su app y suscribe `messages`. Reenviar
el alta con el mismo número cambia token y secret; URL y verify token no cambian.

**Embedded Signup** (`app/whatsapp/signup.py`, v5): el popup de Meta devuelve un código (vence a los 30 s) y el
`FINISH` con `waba_id` (o `messaging_account_ids`) y `phone_number_id`; la UI espera hasta 10 s entre uno y otro y
llama a `/signup`. El popup va en v5 y ofrece la coexistencia con `WA_COEXISTENCE` (default `true`): el cliente
conecta el número que ya usa en la app de WhatsApp Business y lo sigue usando en el teléfono. La app cambia el
código por el business token, comprueba que el número sea de esa WABA, suscribe la app, registra el número con PIN
(no en coexistencia) y lee `is_on_biz_app`/`platform_type` de Meta (`on_biz_app`: el número sigue en la app; si
falla, queda NULL y el alta no pasa a `pending`). No se piden historial ni contactos. Errores: número de otro
cliente 409; `signup_no_phone`, `signup_mismatch`, `signup_code_expired` (400); `meta_error` (502, con `meta_code`);
`wa_signup_disabled` y `wa_token_key_missing` (503). En coexistencia
(`FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING`) el número sale de `GET /{waba_id}/phone_numbers` y la cuenta queda
`connected` tras suscribir; `/register` solo reintenta la suscripción.

**Volver a conectar un número archivado:** `signup.connect` y `own_app.connect` buscan solo cuentas no archivadas, así
que el número (del mismo cliente o de otro) entra en una fila nueva y la archivada conserva su historial. El registro
usa el PIN de la última cuenta archivada **del mismo cliente** con ese `phone_number_id` (`store.archived_pin`; también
en `/register`): el número ya tiene la verificación en dos pasos con ese PIN, que el cliente nunca vio. Otro cliente
registra con uno nuevo. Que Meta rechace `register` con otro PIN no se midió.

**Estados de la cuenta:** un 190 o 401 con el token del cliente la pasa a `disconnected` y deja de responder;
también `account_update` con `PARTNER_REMOVED`, `PARTNER_APP_UNINSTALLED`, `ACCOUNT_OFFBOARDED`, `ACCOUNT_DELETED` o
`DISABLED_UPDATE` con `DISABLE`. `PARTNER_REMOVED` guarda el motivo de Meta si viene
(`account_update PARTNER_REMOVED PRIMARY_INACTIVITY|COMPANION_INACTIVITY`). `REINSTATE` reconecta lo que desconectó un
`DISABLE`; `SCHEDULE_FOR_DISABLE` solo se loguea. `phone_number_quality_update` guarda `messaging_limit`; `message_template_status_update` solo se loguea.

**Plantillas:** se listan, crean, editan y borran en vivo contra Meta (sin tabla; la lista siempre se lee de Meta).
Variables `{{1}}`… solo en el cuerpo, con un ejemplo por variable; encabezado y pie fijos; botón de enlace (https fijo),
un botón de respuesta rápida con texto libre sin variables (por ejemplo «Aceptar», el de la rotación) y el de baja "No
me interesa". La UI ofrece Utilidad y Marketing (Autenticación tiene texto fijo de Meta). Editar y borrar van por fila,
con el motivo en el tooltip cuando Meta no lo permite; el mismo modal del alta edita — nombre e idioma fijos y, en una
aprobada, categoría también — con los avisos de Meta (re-revisión, 1 edición cada 24 h en aprobadas) y, si cambia la
cantidad de variables, el recordatorio de que campañas y áreas mandan los parámetros por posición. El borrado pide
confirmación (en una aprobada, el bloqueo de 30 días del nombre) y el 409 de uso muestra campañas y áreas con
"borrar igual" (`force`). Solo se edita lo que el modal sabe cargar (HEADER de texto, botones de enlace y respuesta
rápida): una plantilla con imagen, video, carrusel u otros botones queda con el botón deshabilitado, porque editar
reemplaza TODOS los componentes y lo que no se muestra se perdería.

**Editar** es en el lugar (`POST /{template_id}` de Meta): mismo id, nombre e idioma inmutables; reemplaza TODOS los
componentes (nunca parcial; los que falten se quitan) y la categoría solo si no está APPROVED. Solo
APPROVED/REJECTED/PAUSED (el resto lo rechaza Meta): aprobadas se editan 1 vez por 24 h (10 por 30 días), las
rechazadas sin tope. Tras editar una aprobada Meta la re-revisa: si falla queda REJECTED y la versión anterior no
vuelve. **Borrar** es por id (`hsm_ids`), nunca por nombre (borraría todas las lenguas); borrar una aprobada bloquea
crear otra con el mismo nombre por 30 días, y lo ya enviado sin entregar queda PENDING_DELETION (Meta reintenta 30
días). Una en uso responde 409 `template_in_use` con las campañas vivas (draft/scheduled/running/paused) y las áreas
de la cuenta que la referencian; `force=true` borra igual. Un 502 `meta_error` lleva el mensaje de Meta y su código en
`errors`; si Meta lo manda vacío (visto una vez, código 100/2388293), el detalle lleva el código: nunca un `detail`
vacío.

### Archivar un número

`POST /accounts/{id}/archive` (`app/whatsapp/archive.py`) es la única baja: nunca se borra la fila y no hay
desarchivar. Admin del cliente, API key, admin y soporte "ver como cliente"; un Usuario recibe 403
`client_admin_required`; otro cliente, una ya archivada o una inexistente, 404. Con la fila bloqueada (`FOR UPDATE`),
en una transacción:

1. **409 `account_in_use`** si algo envía por la cuenta, con `errors: [{kind, id, name}]`: campañas vivas de la cuenta
   (`campaign`; `draft`, `scheduled`, `running` o `paused`), campañas de voz vivas con seguimiento por ella
   (`followup`), áreas que avisan por ella (`area`) y los códigos de Primera vez (`platform`,
   `PHONE_VERIFY_WA_NUMBER_ID`). Sin `force`: las campañas se cancelan o se borran y las áreas se cambian antes.
2. Cierra las conversaciones abiertas (`service.close_thread` y `service.end` después del commit, como
   `/threads/{id}/close`) y las rotaciones y reenvíos (`handoff_status` `sending`, `waiting`, `delivering` o
   `accepted` → `closed`, con `handoff_deadline` = ahora: nadie la toma tarde).
3. `archived_at`, `active=false` y `disconnected`/`account_archived` (queda en `wa_account_status_log`); borra las
   `wa_routes` y los secretos (`access_token`, `app_secret`, `verify_token`, `webhook_key`) y conserva `pin_enc`.
4. Después de responder (`BackgroundTasks`; si falla, solo se loguea): en QR, el `DELETE` de la sesión al sidecar;
   en `embedded_signup` y `coexistence` con token propio, `DELETE /{waba_id}/subscribed_apps` con el token leído antes
   de borrarlo, salvo que otro número no archivado comparta la WABA. Manual (WABA de Atentina) y `own_app` (app del
   cliente) no llaman a Meta; la URL de webhook de una `own_app` archivada responde 403.

Una archivada no existe para la operación: `store.get_account`, `account_by_pnid`, `list_accounts` y
`accounts_by_waba` la ignoran (404 en `PATCH`, `/deactivate`, `/routes`, `/register`, `/refresh`, plantillas,
`/messages` y `/qr/*`), `store.token_for` da `""` (nunca sale con `WA_ACCESS_TOKEN`), las áreas no la aceptan y no
figura en los números publicados del agente ni en los usos de un área. El reporte de estado de los números la muestra
solo si se archivó dentro del período. Mensajes, el detalle, los reportes y las campañas la siguen mostrando
(`db.get` o join). El número queda libre: se vuelve a conectar en una fila nueva ([Alta de un
número](#alta-de-un-número)) y, en QR, libera el cupo `max_wa_qr_accounts`.

**Del lado de Meta**, archivar no da de baja el número (`deregister`): en coexistencia Meta lo bloquea mientras el
número está en la app, y en los demás casos es irreversible para el número del cliente. Desuscribir la app solo corta
los webhooks y no toca la app del celular. La baja completa la hace el dueño desde la app de WhatsApp Business o su
WABA.

**Agente y cliente:** `wa_accounts.agent_id` y `client_id` son RESTRICT, así que un agente o un cliente con una cuenta,
aunque esté archivada y sin historial, no se borra: `DELETE /agents/{id}` responde 409 `agent_in_use` ("atendió un
número de WhatsApp archivado: archivá el agente") y `DELETE /clients/{id}`, 409 `client_in_use` (se desactiva).

### Llamadas de WhatsApp por SIP

```text
WhatsApp → Meta ──SIP/TLS :5061, SRTP (SDES), PCMA──▶ Asterisk ──SIP/UDP, RTP, PCMA──▶ LiveKit → agente
```

Meta ofrece PCMA, el mismo códec de Anura y LiveKit: Asterisk descifra y reenvía, sin transcodificar. SDES y no
DTLS porque Asterisk lo hace sin ICE. Asterisk pasa a LiveKit el DID (`+543517002592`) y atiende el agente de ese
número (o el de la regla de `wa_routes`). Requisito de Meta: límite de envío de 2.000 o más por día (cumplido).

Código: `asterisk/conf/whatsapp/pjsip_whatsapp.conf` (transporte TLS, auth, endpoint), contexto `from-whatsapp` en
`asterisk/conf/extensions.conf`, `asterisk/entrypoint.sh` (lo activa solo con `WA_SIP_PASSWORD` y el certificado;
si falta, arranca sin WhatsApp y lo dice en el log), `res_srtp`, `scripts/wa.py` (`calling-*`, `sip-password`).

**Procedimiento** (otro número u host):

1. **DNS** en Cloudflare: `A` `sip` → IP fija, **DNS only** (el proxy no pasa SIP).
   `dig +short sip.atentina.com.ar @1.1.1.1` tiene que dar la IP fija.
2. **Router:** TCP 5061 → `192.168.1.99`. El audio usa el rango RTP de Anura (UDP 10000-10199), ya reenviado.
3. **Token de Cloudflare** (plantilla *Edit zone DNS*, zona `atentina.com.ar`) en `CLOUDFLARE_DNS_API_TOKEN`.
4. **Certificado:** `make sip-cert` (certbot DNS-01, en `asterisk/letsencrypt/`, Let's Encrypt de 90 días).
5. **Meta:** `make wa-calling-enable [PNID=…]` (llamadas `ENABLED`, SIP a `WA_SIP_HOST:5061`, SDES, PCMA).
   `make wa-calling-status` muestra la config.
6. **Clave SIP:** `make wa-sip-password` la trae a `WA_SIP_PASSWORD` (entre comillas simples), con backup en
   `scratch/` y diff enmascarado. Revisar que solo cambie esa línea.
7. **Asterisk:** `make up-pbx` (**corta las llamadas en curso**). En `make logs S=asterisk`:
   `tls/5061 (WhatsApp, sip.atentina.com.ar)` y `libsrtp2 ... initialized`.
8. **Prueba:** llamar desde un WhatsApp personal; en el log, `Entrante de WhatsApp: <usuario> -> +543517002592`.

Apagar: `make wa-calling-disable` (Meta borra la config SIP y el ícono desaparece).

**Trampas:**

- El primer INVITE llega sin credenciales y Asterisk responde 401 (`No matching endpoint found`, normal); Meta
  reintenta con digest y usuario = número con el 9 y sin `+` (`5493517002592`). Si cambia el número:
  `make pbx-cli` → `pjsip set logger on`, leer el `username` y ponerlo en `WA_SIP_USER`.
- Request-URI con el 9 aunque sea un fijo (`+549…`); el dialplan lo pasa a `+543517002592`.
- **TLS:** sin `method`, pjproject servía solo TLS 1.0; `method=sslv23` da 1.2 y 1.3.
- Con SIP activo, Meta no manda el webhook `calls` ni deja usar los endpoints de llamadas de la Graph API.
- **Certificado:** cron diario 04:15 (`scripts/ops/sip-cert-renew.sh`, log `~/atentina-ops/sip-cert.log`): renueva
  a menos de 30 días del vencimiento y reinicia Asterisk solo sin llamadas en curso (espera hasta 60 min).
  `scripts/ops/healthcheck.sh` falla si el certificado servido vence en menos de 14 días o no hay TLS 1.2. En un
  host nuevo, la línea del cron está en [MIGRACION_SERVER.md](../MIGRACION_SERVER.md).
- El modo automático de Claude Code bloquea crear el registro DNS y `wa-calling-enable`: los corre el usuario.
- Bloqueo de números: `blocked_numbers` corta sin atender las llamadas de WhatsApp de ese número (por `wa.wacid`),
  no los mensajes ([CAMPANAS.md](CAMPANAS.md#bloquear-y-cortar)).

## Reglas y trampas

- **Webhook por el túnel:** `wa.atentina.com.ar`, path `^/wa/webhook` → `localhost:8011` (cubre también
  `/wa/webhook/{key}`); sin 443 en el router ni certificado propio. Si `tunnel` cae, Meta reintenta un tiempo y
  después desactiva el webhook.
- **App suscrita a la WABA:** configurar el webhook en el panel de Meta no la suscribe; sin
  `POST /{waba_id}/subscribed_apps` no llega ningún mensaje real. Alta manual: hacerlo con el token del system user.
- **App sin publicar:** Meta solo manda webhooks de prueba. La app `Atentina` está publicada.
- **Número nuevo sin registrar** (`status: PENDING`): todo envío da `133010` hasta `POST /{pnid}/register` con el PIN
  de 6 dígitos (`WA_REGISTRATION_PIN`, Meta lo pide al re-registrar). Un PIN que falla no pisa el guardado.
- **Celulares de Argentina:** Meta manda `wa_id` `549…`; `channel.recipient()` (re-exportada en `service`) responde sin el 9 (`54…`), que Meta
  entrega igual (a `549…` daba `131030` con el número de prueba).
- **Borrar una plantilla en uso rompe el envío en el momento:** en una cuenta de Meta, campañas y áreas mandan por
  nombre en cada envío (campañas `sender.py`, áreas `handoffs.py`); en QR usan texto y no dependen de plantillas. Por
  eso el borrado responde 409 `template_in_use` (salvo `force=true`), con las campañas vivas de Meta y las áreas que
  la usan.
  Editar no se bloquea (Meta re-revisa igual): cambiar la cantidad de variables deja literales los `{{n}}` que
  falten en campañas (render por posición) y en áreas con params fijos; si va a pasar, lo avisa la UI.
- **Registro del número de Anura:** sin SMS; Meta verifica por llamada de voz, que entra por Anura → Asterisk →
  LiveKit y la atiende el agente: el código se lee en el transcript de la llamada (probado con el número de
  Atentina; el STT transcribió los 6 dígitos con un "tres" espurio). Ver [TELEFONIA_ANURA.md](../TELEFONIA_ANURA.md).
- **Origen del popup de Embedded Signup:** la UI compara el hostname exacto (`facebook.com` o `*.facebook.com`, por
  https), no `endsWith` como el ejemplo de Meta (aceptaría `evilfacebook.com`). El backend igual valida que el número
  sea de esa WABA con el token del cliente.
- **Embedded Signup solo por HTTPS** desde un dominio declarado en la app de Meta: anda por
  `app.atentina.com.ar`, no por `localhost`. `CSP_REPORT_ONLY=true` hasta el primer alta real.
- **Token de Embedded Signup:** la configuración `WA_CONFIG_ID` (2303541346881216, creada el 16-nov-2026 tras aprobarse
  el Tech Provider) no muestra vencimiento; la anterior (2936386673383943) vencía a los 60 días. Confirmar con
  `GET /debug_token` en la primera alta: si vence, la cuenta pasa a desconectada (190) y se reconecta con el mismo botón.
- **Tokens y secretos** cifrados con `WA_TOKEN_KEY` (varias claves separadas por coma para rotar); sin ella no se
  leen: guardarla aparte. Nunca en logs; el access log tapa `hub.verify_token`.
- **Webhooks duplicados y fuera de orden:** dedupe por `wamid`; un `status` puede llegar antes que el `sent` propio.
- **Fallback a texto duplicado:** si el envío del audio llega a Meta pero la respuesta se corta, sale también el
  texto. Fuera de la ventana de 24 h (131047) fallan los dos.
- **Costo de Meta:** lo paga la WABA del número (cada cliente carga su medio de pago). Desde el 1-oct-2026 los
  mensajes de servicio se cobran como *utility* después de 1.000 gratis por mes por número. La app no los muestra ni
  los topea, y los mensajes no consumen cuota del tier (solo se exige el plan con WhatsApp y el cliente activo).
- **Límites de Meta:** 2 números por WABA hasta verificar el negocio; el portfolio de Atentina tiene 2.000
  conversaciones iniciadas por el negocio cada 24 h (el número todavía dice `TIER_250` por la API).
- **Select en un celular, dentro de una ventana:** los combobox de todos los modales usan `ModalSelect` /
  `ModalMultiSelect` / `ModalAutocomplete` / `ModalTagsInput` (`web/src/components/ModalDropdown.tsx`). Mantine 8
  vuelve a elegir el lado de la lista en cada cuadro y, en un modal centrado con el teclado abierto, la lista salta
  de arriba a abajo sin parar (lo arreglaron recién en Mantine 9.3, mantine#8255); el wrapper elige el lado una vez
  por apertura. En un modal nuevo, usar los `Modal*`, no los `Select` de Mantine.
- **Tope del tier:** `max_phone_numbers` no cuenta los números de WhatsApp (cuenta DID de Anura).
- **Capacidad:** un turno de texto es un pedido al LLM; uno con audio usa además STT y TTS. Una nota de 120 s llena
  sola un batch del STT y demora el STT de las llamadas en curso. Sin medir con carga.

## Variables de `.env`

| Grupo | Variables |
|---|---|
| App y webhook | `WA_APP_ID`, `WA_APP_SECRET`, `WA_VERIFY_TOKEN`, `WA_ACCESS_TOKEN` (system user de Atentina), `WA_PUBLIC_URL` (`https://wa.atentina.com.ar`), `WA_GRAPH_VERSION`, `WA_REGISTRATION_PIN`, `WA_PHONE_NUMBER_ID` (solo `scripts/wa.py`) |
| Embedded Signup y cifrado | `WA_EMBEDDED_SIGNUP` (false), `WA_CONFIG_ID`, `WA_TOKEN_KEY`, `WA_SIGNUP_PER_HOUR`, `WA_TEMPLATES_PER_HOUR`, `WA_API_SENDS_PER_HOUR` (60, envío por API), `WA_SDK_LOCALE`, `WA_COEXISTENCE` (true) |
| Conversación | `WA_SESSION_HOURS`, `WA_DEBOUNCE_SECONDS`, `WA_UNSUPPORTED_REPLY`, `WA_MAX_REPLY_CHARS`, `WA_MAX_TURN_CHARS`, `WA_MAX_TURNS` |
| Audios | `WA_AUDIO_REPLY`, `WA_AUDIO_MAX_BYTES`, `WA_AUDIO_MAX_SECONDS`, `WA_AUDIO_MAX_REPLY_CHARS`, `WA_AUDIO_CONCURRENCY`, `WA_AUDIO_VOICE_FLAG`, `WA_AUDIO_TOO_LONG_REPLY`, `WA_AUDIO_EMPTY_REPLY`, `WA_AUDIO_ERROR_REPLY` |
| Campañas | `WA_CAMPAIGN_TICK_SECONDS`, `WA_CAMPAIGN_REPLY_DAYS`, `WA_CAMPAIGN_MAX_RECIPIENTS`, `WA_OPTOUT_REPLY`, `WA_QR_CAMPAIGN_PER_HOUR` (60) y `WA_QR_CAMPAIGN_PER_DAY` (400) (reserva de campañas y seguimientos por QR) ([CAMPANAS.md](CAMPANAS.md)) |
| Derivación a personas | `WA_HANDOFF_TICK_SECONDS` (10), `WA_HANDOFF_LATE_MINUTES` (30), `WA_HANDOFF_RELAY_HOURS` (24), `WA_TEAM_NOTICE_HOURS` (24), `WA_TEAM_REPLY`, `POST_CALL_WAIT_SECONDS` (3); el post-call: `WORKFLOW_TICK_SECONDS` ([HERRAMIENTAS.md](HERRAMIENTAS.md)). Valores sin medir |
| Llamadas por SIP | `WA_SIP_HOST`, `WA_SIP_PORT`, `WA_SIP_USER`, `WA_SIP_PASSWORD`, `CLOUDFLARE_DNS_API_TOKEN` |

Al editar `.env`: diff enmascarado contra el backup antes de reiniciar.

## Desplegar y probar

- Cambios de código de WhatsApp: `make calls-active && make up-agent` (recrea `app`; la imagen compila `web/`).
  Migraciones: `make migrate-test` y `make migrate`. Recrear `app` pierde los mensajes en debounce, transcripción o LLM
  (ver Derivación a personas, límites). La derivación sale con las migraciones 0048 y 0049, el post-call y las áreas con
  plantilla; antes de desplegar, mirar `POST_CALL_WAIT_SECONDS` en el `.env` de server2: con 20 s o más, el lease de la
  entrega vence durante una espera sana (default 3).
- **Vuelta atrás de la derivación:** `git revert` y deploy no alcanzan, porque `docker-compose.yml` corre
  `alembic upgrade head` al arrancar `migrate`. Primero `make migrate-down REV=0048` (si sale solo el tope de retomas) o `REV=0047` (si sale toda la
  función: la 0048 sale junta), con la imagen que todavía tiene la migración, y después el revert y el deploy. Antes, cerrar las rotaciones
  abiertas (`UPDATE wa_threads SET handoff_status='closed', handoff_deadline=now() AT TIME ZONE 'utc' WHERE handoff_status IN ('sending','waiting','delivering','accepted')`)
  y esperar que no queden conversaciones con `post_call_status` `armed`, `pending` o `running`, o esos cobros no corren.
  Entre el `migrate-down` y el deploy, el `app` en marcha lee una columna que ya no existe y WhatsApp falla en esa ventana
  (sin medir).
- Cambios del ruteo de llamadas o de Asterisk: `make livekit-sip` y `make up-pbx` (corta las llamadas en curso).
- Tests (`make test`, Meta, STT y TTS simulados): `tests/test_whatsapp_*.py` (webhook, service, audio, signup,
  own_app, templates, prompt, graph, channel, api, api_send, handoffs, team_notify) con payloads en `tests/fixtures/wa/` y
  `tests/fixtures/wa_button_webhook.json` (el toque de un botón).
- A mano: `make wa-send TO=54351… TEXT="hola"`; escribirle al número y ver la conversación en Conversaciones
  (origen "WhatsApp").
- Embedded Signup: `WA_EMBEDDED_SIGNUP=true` con `WA_APP_ID`, `WA_APP_SECRET`, `WA_CONFIG_ID` y `WA_TOKEN_KEY`; en
  Meta, Facebook Login for Business con `app.atentina.com.ar` en dominios y URIs de redirección, y los campos
  `account_update`, `phone_number_quality_update`, `message_template_status_update` y `smb_message_echoes`
  suscritos.

## Pendientes

- **Primera alta por Embedded Signup:** prendido en producción ([META_APP_REVIEW.md](META_APP_REVIEW.md)). Falta la
  primera alta real, confirmar que el business token no vence (`GET /debug_token`) y volver `CSP_REPORT_ONLY` a `false`.
- **`own_app` con un número real:** que una app en Live sin App Review reciba los webhooks de sus números, y que un
  número que está en la app WhatsApp Business del celular no se pueda usar por la API sin coexistencia.
- **Coexistencia:** el alta está y los ecos de `smb_message_echoes` se leen, pero no se piden historial ni contactos
  (`history`, `smb_app_state_sync`); si Meta no ofrece la pantalla sin suscribirlos, se agregan y `handle_payload` los
  ignora (no traen `messages`). Desconocido: a dónde llegan los ecos (a la app o al número) y si Meta desconecta sola
  si no se piden los datos en 24 h.
- **Llamadas de WhatsApp en `call_logs`:** hoy quedan como una entrante de teléfono; el `wa.wacid` ya llega al
  worker, falta marcarlas como de WhatsApp. Las llamadas por SIP siguen solo con el número de Atentina.
- **Capacidad:** perfiles `whatsapp` y `whatsapp-audio` del test de capacidad (texto y audio junto con llamadas,
  p95 por turno y efecto en las llamadas), `CAP-NNN`. `WA_AUDIO_CONCURRENCY` y los topes de STT/TTS son guardas sin
  medir.
- **Consumo:** costo de Meta por cliente en el dashboard y consumo de mensajes en el tier.
- **Eval con canal `whatsapp`** (`make eval-llm`) comparado con voz.
- **Derivación con Meta real:** el toque de un botón de plantilla (`context.id` = `wamid` del tramo) y el `failed` de Meta
  de una plantilla, un acuse o un reenvío, y si Meta lo envía antes de responder al envío. Los tests y el QA local usan un
  Graph simulado. Sin medir: la capacidad con rotaciones y reenvíos en curso junto a las llamadas.
- **Aviso al administrador** si el operador que tomó una emergencia no actúa durante el reenvío de 24 h.
- **Desuscripción fallida al archivar:** si `DELETE subscribed_apps` falla, Meta sigue mandando los webhooks del número
  archivado; quedan como entrantes `ignored` sin cuenta, sin texto ni respuesta, y nada lo reintenta.
- **Doble canal:** la persona que escribe por una emergencia ya tomada y además llama.
