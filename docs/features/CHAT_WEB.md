# Chat web embebible

Una burbuja que el cliente pega en su sitio (`<script src=".../widget.js" data-widget="TOKEN" async>`) para
que los visitantes chateen por texto con un agente. Es al chat lo que el [link para llamar](LINK_LLAMADA.md) es a
la voz: un activo por agente, con sus dominios permitidos y topes del plan. Estado: en desarrollo; cada tarea llena
su sección. Afuera: identidad de usuarios logueados, botón Llamar, derivar a una persona, aviso por uso, pestaña
en Reportes y búsqueda por texto. El chat web **no** aparece en Conversaciones (`/calls`) ni en Reportes hasta su
pestaña propia.

El canal de la conversación es `webchat` (constante `WEB_CHAT_CHANNEL`): `web` sigue siendo solo el link para
llamar (`CallMode.web`).

## Modelo de datos y límites del tier

Migraciones `0071_web_chat` (tablas nuevas y columnas del tier nulas, más un `UPDATE` por nombre),
`0072_web_widgets_sin_hide_branding` (borra `web_widgets.hide_branding`; el downgrade la recrea en `false`) y
`0073_web_widgets_sin_welcome_text` (borra `web_widgets.welcome_text`: la apertura pasa a ser el `first_message` del
agente; el downgrade la recrea vacía).

| Tabla / columna | Qué es |
|---|---|
| `web_widgets` | `client_id` (CASCADE), `agent_id` (CASCADE), `token` (único), `allowed_origins` (JSON, `[]`), `title`, `subtitle`, `image` (archivo con prefijo `w-` en `CALL_LINK_IMAGES_DIR`), `color`, `position` (`right`/`left`), `privacy_url`, `paused`, `created_by` (SET NULL), `revoked_at`, `last_seen_host`, `last_seen_at` |
| Índice `uq_web_widgets_agent_active` | Un widget activo por agente (`agent_id` donde `revoked_at` es nulo) |
| `web_chats` | Una fila por conversación (como `wa_threads`): `conversation_id` (PK, CASCADE), `widget_id` (RESTRICT), `client_id` y `agent_id` (RESTRICT), `site_host`, `page_url`, `turns`, `last_user_at`, `closed_at`, `close_reason` (`idle`, `limit`, `widget_off`), `created_at`. No se guarda la IP |
| `tiers` | `max_web_widgets`, `web_chat_conversations_month`, `web_chat_max_concurrent`, `web_chat_turns_month` (nulos, CHECK `>= 0`) |

`conversations.channel` es `String(16)` sin CHECK: el canal `webchat` no necesita migración.

Los 4 límites son **ajustables por cliente** por el admin (`LIMIT_FIELDS`, `app/services/limits.py`), nunca por el
cliente. `TIER_HAS["web_chat"]` es `max_web_widgets != 0`. Valores de la migración por nombre:

| | Free | Mostrador | Sucursal | Interno |
|---|---|---|---|---|
| Widgets | 1 | sin tope | sin tope | sin tope |
| Conversaciones / mes | 30 | 300 | 1.200 | sin tope |
| Chats a la vez | 1 | 2 | 5 | sin tope |
| Turnos / mes | 150 | 3.000 | 12.000 | sin tope |

`NULL` = sin tope; `0` = no incluido. Todo tier fuera de la tabla que no sea interno queda con
`max_web_widgets = 0` (no incluye el chat web); los internos conservan lo suyo.

**Conteo** (`app/services/web_chat_usage.py`): conversaciones del mes = filas de `web_chats` creadas en el mes;
turnos del mes = `SUM(turns)` de las creadas en el mes (como los minutos, cuentan en el mes en que empezó); a la
vez = `closed_at IS NULL AND last_user_at >= now - 5 min` (`ACTIVE_WINDOW`); widgets = no revocados. El mes sale
de `quota.month_bounds` (en `BILLING_TIMEZONE`). `usage(s, client)` devuelve `{used, limit}` de cada uno con los
límites efectivos.

Claves: `WEB_CHAT_BASE_URL` (vacío), `WEB_CHAT_MAX_CONCURRENT` 10 (sin medir), `WEB_CHAT_IP_SESSIONS_PER_HOUR` 10,
`WEB_CHAT_IP_SESSIONS_PER_DAY` 30 y `WEB_CHAT_IP_MESSAGES_PER_MINUTE` 20.

## Motor y canal

El chat web corre en el mismo motor de WhatsApp de texto (`app/whatsapp/service.py`): `engine.new_conversation(...,
channel=WEB_CHAT_CHANNEL)` y `ConversationStore.add` en la transacción de admisión, `run_pre_call`, `process_turn`, y al
cerrar `workflows.arm_text_end` + `engine.finish` + `workflows.mark_ended` (T4). Sin áreas de derivación: no se llama a
`call_areas`.

- **Canal:** `webchat` (`WEB_CHAT_CHANNEL` en `app/conversation/models.py`), sumado a `Channel`; `conversations.channel`
  lo guarda tal cual (`String(16)` sin CHECK). `{{channel}}` vale `webchat`. Todo el código nuevo usa la constante, nunca
  el literal. `web` sigue siendo el link para llamar.
- **Prompt:** `channels.webchat.instructions` de la definición, antes del `prompt` del agente; el sugerido
  (`app/conversation/suggested.py`) dice el canal y el formato: "Estás conversando por el chat de un sitio web. Podés dar
  formato con Markdown (negrita, listas, tablas y enlaces); sin imágenes ni HTML." `where_text` devuelve "una
  conversación por el chat de un sitio web". Nada de la página (URL, título) entra al prompt ni a las variables.
- **Fuera de Conversaciones y Reportes:** no tiene `CallRow`, así que sin excluirlo caería como `voice_in` en
  `report_stats.KIND` (también con `include_tests`) y como modo `api` en `/calls`. `report_stats._conv_where`,
  `reports.CallFilter.where` y `Reports.detail` (404 por id) lo excluyen siempre, al principio. Aparecerá en su pestaña
  propia (T8).
- **Turnos por API:** `POST /conversations/{id}/turns` responde 409 `web_chat_conversation` ("La conversación es del chat
  web: los mensajes llegan por el chat"): el turno se cruzaría con el del visitante.
- **Casos de eval:** `agent_tests/runner._load_areas` devuelve `[]` para el canal, aunque el caso grabado tenga áreas.

## API del cliente y MCP

Del cliente (`/api/v1`, sesión o API key con acceso al agente; pestaña **Chat web** del agente en T7):

| Ruta | Qué hace | MCP |
|---|---|---|
| `GET /agents/{id}/web-widget` | El widget (o null) con `script_url`, `snippet`, `page_url`, `test_url`, `image_url`, dominios y `last_seen_*`; y el estado: `plan_max`, `plan_used`, `enabled`, `default_title` y `usage` (`widgets`, `conversations`, `turns` y `active`, cada uno `used`/`limit`) | `get_web_widget` |
| `POST /agents/{id}/web-widget` | Crea (uno por agente): `title`, `subtitle`, `color`, `position` (`right`/`left`), `privacy_url`, `paused`, `allowed_origins`. 409 `web_widget_exists`; 429 `web_chat_not_in_plan` / `web_widgets_limit` | `create_web_widget` |
| `PATCH /agents/{id}/web-widget` | Los mismos campos; `allowed_origins` reemplaza la lista. `paused: true` cierra las conversaciones abiertas (`widget_off`) | `update_web_widget` |
| `POST /agents/{id}/web-widget/rotate` | Revoca y crea otro con la misma config e imagen: el token viejo da 404 y las conversaciones abiertas se cierran (`widget_off`) | `rotate_web_widget` |
| `DELETE /agents/{id}/web-widget` | Revoca (y borra la imagen) y cierra las conversaciones abiertas (`widget_off`) | `delete_web_widget` |
| `PUT` / `DELETE /agents/{id}/web-widget/image` | Imagen del encabezado (PNG, JPG o WebP de hasta 5 MB; `BodyLimitMiddleware` deja pasar el path) | — |

Validación de dominios (422 `invalid_origin` con `errors[].path` = `allowed_origins.<i>`): solo el host, en
minúsculas; IDN a punycode (`ñandú.com` → `xn--and-6ma2c.com`); `*.` solo como prefijo; sin IP salvo
`localhost:<puerto>`; hasta 20 y sin repetidos. Además el dominio tiene que ser **registrable** (Public Suffix List):
`com.ar`, `gob.ar`, `co.uk` y `github.io` son sufijos públicos y se rechazan con un mensaje que nombra el valor; la
sección privada también cuenta (`*.github.io` no, `usuario.github.io` sí). `localhost:<puerto>` no pasa por la PSL y
un TLD desconocido usa la regla `*` (`shop.example` vale). La lista la trae `publicsuffixlist==1.1.2.20261209` (MPL-2.0,
sin red): se actualiza subiendo la versión fija de `requirements.txt`. `color` `#rrggbb` o vacío y `privacy_url`
`http(s)://` de hasta 500. **Ningún valor guardado sale de esa validación**: T5 arma
`frame-ancestors` solo con ellos (`host_matches` para el sitio del visitante y `frame_ancestors` para la CSP); un valor
viejo que no pasa la regla se ignora al leer (`usable_origins`) en esas tres funciones, aunque el panel lo siga
mostrando y el próximo guardado dé 422 en su índice. `host_matches` acepta `*.x` solo para subdominios, no para `x`.
La imagen se codifica con `app/services/images.py` (la misma del link) en `CALL_LINK_IMAGES_DIR`, con archivos
`w-<hex>`.

`base_url()` es `WEB_CHAT_BASE_URL` o `<primer APP_ORIGINS>/chat`; de ahí salen `script_url` (`/widget.js`),
`page_url` (`/w/<token>`) y `test_url` (`/prueba/<token>`). Funciones para T4/T5: `_resolve(s, token)` (404
`widget_not_found`) y `public_view` (título por defecto el `agent.name` de la definición y `available` = Turnstile
configurado, cliente activo, no pausado y plan con `max_web_widgets != 0`).

`GET /agents` (lista) suma `published` por agente en una consulta por tabla: `phone_numbers` (E.164),
`whatsapp_numbers` (`display_phone_number`), `call_link_url` (sigue, compatible) y `web_chat` (bool). Es la columna
"Publicado en" de T7.

## API pública, admisión y cierre

Sin cookie: la sesión del visitante es un JWT en `Authorization: Bearer` (`CsrfMiddleware` deja pasar los pedidos con
`Authorization`). Clave derivada `sha256(AUTH_SECRET|web-widget)`, `aud=atentina-widget`, `sub`=conversación,
`wid`=widget, 2 h (`security.create_widget_session` / `decode_widget_session`). Un `wid` que no es el del `{token}` de
la ruta da 401.

| Ruta (`/api/v1`) | Qué hace |
|---|---|
| `GET /public/web-widgets/{token}` | La vista pública (`public_view`): título, subtítulo, imagen, color, posición, `opening` (el primer mensaje del agente renderizado), privacidad, `allowed_origins` y `available`. 404 `widget_not_found` |
| `GET /public/web-widgets/{token}/image` | La imagen del widget (`w-<hex>` en `CALL_LINK_IMAGES_DIR`), 404 si no tiene |
| `GET /public/web-widgets/{token}/media/{media_id}?e=&s=` | La imagen o el video de un mensaje del agente, con URL firmada (ver "Medios") |
| `POST .../sessions` | `{turnstile_token, site, page_url}` → 201 `{session_token, expires_in, opening}` (`opening` = la apertura guardada, `""` sin ella) |
| `POST .../messages` | `{text}` → `text/event-stream` con el turno |
| `GET .../messages` | `{messages: [{role, text, at, media}], closed, busy}` para retomar al recargar; `media` es `[{type, url \| null, caption, available}]` por mensaje |

### Flujo

`POST sessions`: Turnstile configurado (si no, `unavailable`), límite por IP de sesiones, `_resolve` del widget
(pausado o cliente inactivo → `unavailable`), `site`, `page_url`, Turnstile, y en un hilo con `get_sessionmaker()`:
`quota.lock_client` (el mismo lock de la admisión de llamadas), plan (`max_web_widgets == 0` →
`web_chat_not_in_plan`), conversaciones del mes (`web_chat_limit`), chats a la vez del cliente
(`web_chat_concurrency`), global `active_chats(s, None) >= WEB_CHAT_MAX_CONCURRENT` (`web_chat_global_limit`),
`engine.new_conversation(..., channel=webchat, opening=bool(first_message.strip()))`, `ConversationStore.add` y la
fila de `web_chats` en la misma transacción; commit, `last_seen_*` del widget y `engine.run_pre_call`. La apertura es
el `first_message` del agente renderizado con las variables para `webchat` (`{{channel}}`, `{{agent.slug}}`, los
`default` de la definición y lo que traiga el pre-call): el mismo texto que muestra la página (`public_view.opening`),
el que devuelve `POST sessions` y el que queda guardado en `conversations.messages`, así el modelo y la transcripción
ven lo que vio el visitante. Sin `first_message` no hay apertura; si al renderizar queda vacío (solo variables sin
valor) tampoco se guarda un mensaje del asistente vacío. Sin pre-call la conversación arranca sin mensajes y el
primero del visitante es el turno 1; con pre-call la apertura se renderiza después con lo que trae.

`site` es el origen del sitio del cliente (no el del chat): se guarda solo el host evaluado con
`web_widgets.host_matches` o uno propio (el host del chat o los de `APP_ORIGINS`); si no, 403 `origin_not_allowed`.
`page_url` se guarda solo si su host es el de `site`, sin query ni hash y hasta 500. El `Origin` (o, sin él, el
`Referer`) del pedido se valida con `http._origin_ok`: `Origin: null` y un sitio ajeno dan 403. El sitio del cliente
en sí se controla con `frame-ancestors` (T5).

`POST messages`: JWT válido y `wid` del token; texto `strip`, vacío → `message_empty`, más de 1.000 caracteres →
`message_too_long`; límite por IP de mensajes; un `asyncio.Lock` por conversación (si hay un turno en curso, 409
`turn_in_progress`); en un hilo, con el lock del cliente: widget activo y no pausado, `UPDATE last_user_at WHERE
closed_at IS NULL` (0 filas → 410 `chat_closed`) y turnos del mes (cierra `limit` → 503). El turno corre en una tarea propia (`asyncio.create_task`, guardada en un set con callback
que loguea) que llama a `engine.process_turn` con `on_message` a una `asyncio.Queue`; el generador del
`StreamingResponse` solo lee la cola. Si el visitante cierra la pestaña se cancela el generador, no la tarea: el turno
termina, se guarda y el `GET` lo muestra al volver. Al terminar bien, `UPDATE turns = turns + 1`; un turno fallido no
se cuenta.

Eventos SSE: `event: delta` `{"text": ...}`, `event: done` `{"message": ..., "ended": false, "media": [{"type": "image"|"video", "url": ..., "caption": ...}]}` (el texto final
reemplaza los deltas; `media` trae solo los disponibles, con URL firmada; si armar los medios falla por un error de base, se loguea y el `done` sale con `media: []`), `event: error` `{"code": "unavailable", "detail": ...}` y `: ping` cada 15 s. Headers:
`Cache-Control: no-cache` y `X-Accel-Buffering: no`. `EventSource` no hace POST: el iframe lo lee con `fetch` +
`ReadableStream` (T6).

### Medios

Las imágenes y videos que devolvieron las herramientas en el turno (`Message.media` / `AgentTurn.media`,
[`HERRAMIENTAS.md`](HERRAMIENTAS.md)) se sirven con URL firmada (`app/services/media_serve.py`):
`/api/v1/public/web-widgets/{token}/media/{media_id}?e=<exp>&s=<firma>`, con `exp` = el del JWT del visitante (2 h)
y `s` = HMAC-SHA256 con clave `sha256(AUTH_SECRET|web-chat-media)` sobre `widget_id|media_id|exp`. Rotar el token del
widget crea otro widget (otro id y otro token) y la URL vieja deja de valer. El `GET` exige widget activo por token
(no revocado, no pausado, cliente activo y agente no archivado), firma y `exp` vigentes, fila viva no rechazada,
que la conversación del medio tenga ese `web_chats.widget_id` y el archivo en disco; si no, 404 `media_not_found`
sin detalle. Devuelve el archivo con `Content-Type` de la fila, `X-Content-Type-Options: nosniff`,
`Cache-Control: private, max-age=<hasta exp>` y rangos (`FileResponse` de Starlette 0.46).

### Errores al visitante

El visitante no ve el plan ni el motivo real (ese va al log con widget y cliente: `web_chat_not_in_plan`,
`web_chat_limit`, `web_chat_concurrency`, `web_chat_turns`, `web_chat_global_limit`, `paused`).

| Código | HTTP | Cuándo |
|---|---|---|
| `unavailable` | 503 | Pausado, cliente inactivo, sin Turnstile, plan sin chat, conversaciones del mes agotadas o turnos del mes |
| `busy` | 429 | Chats a la vez del cliente o globales (`web_chat_concurrency`, `web_chat_global_limit`) |
| `rate_limited` | 429 | Sesiones o mensajes por IP (con `Retry-After`) |
| `captcha_failed` | 403 | Turnstile rechazó al visitante |
| `origin_not_allowed` | 403 | `Origin`/`Referer` ajeno, `null` o `site` no permitido |
| `session_invalid` | 401 | JWT ausente, vencido o de otro widget |
| `chat_closed` | 410 | La conversación ya se cerró (barrido, o widget pausado, regenerado o borrado) |
| `turn_in_progress` | 409 | Ya se está respondiendo el mensaje anterior |
| `message_empty` / `message_too_long` | 422 | Texto vacío o de más de 1.000 caracteres |
| `widget_not_found` | 404 | Token inexistente o revocado |

### Cierre

`close_chat(s, chat, reason)` hace `UPDATE ... WHERE closed_at IS NULL` (la base decide con el mensaje que marca
`last_user_at`) y, en la misma transacción, `workflows.arm_text_end`. Después del commit, una tarea corre
`engine.finish` y `workflows.mark_ended` (la extracción final y el post-call `always` quedan listos para el loop). El
barrido (`web_chat_loop`, cada 60 s en el `lifespan`) cierra los chats sin mensajes del visitante en 30 min (`idle`).
Pausar, regenerar o borrar un widget cierra los suyos con `widget_off`: `close_widget_chats` toma el lock de la fila
del cliente (sin el chequeo de activo, para que un admin pueda pausar el widget de un cliente inactivo), cierra antes
del cambio y el router commitea todo junto; después agenda `end_chats` con `BackgroundTasks` (el MCP pasa por el mismo
handler). `_finish` espera a que termine un turno en curso (`async with _lock_for(id): pass`) antes de
`engine.finish`, así la extracción final ve la última respuesta; no retiene el lock durante la extracción (un mensaje
en ese momento ve 410, no 409).

## Límites

Los 4 del tier (ajustables por el admin, nunca por el cliente): widgets, conversaciones del mes, chats a la vez y
turnos del mes. Además, de la plataforma, `WEB_CHAT_MAX_CONCURRENT` (chats activos de todos los clientes, valor
inicial 10 **sin medir**: mide conversaciones con un mensaje en 5 min, no turnos en vuelo). Por IP:
`WEB_CHAT_IP_SESSIONS_PER_HOUR`/`_PER_DAY` y `WEB_CHAT_IP_MESSAGES_PER_MINUTE`.

**No hay tope de mensajes por conversación.** El contexto del LLM crece con cada turno: al pasar la ventana del
modelo, los turnos dan `error` y no se cuentan hasta que el chat se cierra por `idle` (30 min sin mensajes). Es
consecuencia de la decisión; el tope de turnos del mes sí existe y cierra el chat con `limit`.

Un chat cuenta "a la vez" mientras esté abierto y tenga un mensaje del visitante en los últimos 5 min
(`web_chat_usage.active_chats`). La admisión toma el lock del cliente y lee los contadores en la misma transacción:
dos primeros chats del mismo cliente se serializan. Entre clientes el tope global puede pasarse por uno o dos. Los
turnos se verifican bajo el lock y se suman al terminar: con varios chats a la vez del mismo cliente se puede pasar
del tope del mes por esos chats (no por los turnos que corren dentro de un mismo chat, que son de a uno). Como el
resto de los límites, cuentan en el mes en que empezó la conversación.

## Reglas y trampas

- **Nada de `get_db` en el pedido con stream:** el `StreamingResponse` dura minutos y `get_db` retiene una conexión de
  su pool (el loop espera al loop hasta el timeout). Las consultas van en `asyncio.to_thread` con
  `get_sessionmaker()`, el pool de los loops y el worker.
- **El lock es el de la admisión de llamadas:** la transacción del chat dura milisegundos y nunca incluye al LLM. No
  se agrega trabajo lento adentro.
- **Cierre vs. mensaje:** los dos usan `UPDATE` condicionales (`closed_at IS NULL` y `last_user_at < corte`); la base
  decide quién gana. El barrido no cierra un chat que recibió un mensaje justo antes. Pausar, regenerar o borrar el
  widget cierran con el mismo `UPDATE`: pausado y reanudado, el JWT viejo da 410; regenerado o borrado, 404 (token
  revocado).
- **Un turno a la vez por chat:** el lock en memoria (un worker de uvicorn) da 409; no hay cola de mensajes.
- **Reinicio de `app` a mitad de turno:** se pierde ese turno (como WhatsApp): el mensaje del usuario no quedó
  guardado y el iframe muestra el error y conserva el texto. El post-call armado lo retoma el loop.
- **Cloudflare:** el túnel corta a los 100 s sin bytes; el `: ping` cada 15 s lo mantiene. No está comprobado que el
  túnel no bufferee: queda para `qa` en producción.
- **Aislamiento:** el JWT lleva `wid` y la transcripción solo `role`, `text`, `at` y `media` (nunca `llm`, `tools` ni
  `fields`). No se guarda la IP del visitante.
- **Turnstile en local:** con las claves de prueba (`TURNSTILE_SITE_KEY=1x00000000000000000000AA`,
  `TURNSTILE_SECRET_KEY=1x0000000000000000000000000000000AA`) valida cualquier token; sin las dos claves el chat dice
  `available: false` y las sesiones dan `unavailable`.
- **`hide_branding` y `welcome_text`:** se quitaron con las migraciones 0072 y 0073. La API ignora lo desconocido: un
  `POST`/`PATCH` viejo con esos campos da 200/201 y los descarta (las respuestas, la vista pública y `#chat-data` no
  los traen). El MCP sí rechaza argumentos fuera del esquema (`invalid_arguments`): un cliente con la lista vieja de
  herramientas tiene que refrescarla. La apertura ahora es el `first_message` del agente: solo se sustituyen las
  `{{x}}` que el texto nombra, así que no se filtran variables que no estén ahí (y `secrets.*`, `fields.*` y
  `call.summary` no pueden estar en `first_message`).

## Host, página y loader

- **Host `chat.`** (`WEB_CHAT_BASE_URL`, p. ej. `https://chat.atentina.com.ar`): `WebChatHostMiddleware`
  (`app/api/web_chat_host.py`) reescribe `/widget.js` → `/chat/widget.js`, `/w/<token>` → `/chat/w/<token>` y
  `/prueba/<token>` → `/chat/prueba/<token>`. Pasan `/assets/`, `/api/v1/public/web-widgets/` (incluida la ruta
  firmada de medios) y los íconos; `/` redirige a `SITE_URL` y todo lo demás (el panel, `/api/v1/agents`, login)
  es 404. Sin la variable, todo vive en `<panel>/chat/...`. Al desplegar, la ruta del túnel a `chat.` se crea
  **después** de `app` y de `WEB_CHAT_BASE_URL`: si existe antes, `chat.` sirve el panel y la API enteros.
- **Página del iframe** (`GET /chat/w/{token}`, `web/chat.html`, entrada `chat` de Vite): el server completa el
  título y los datos en `<script type="application/json" id="chat-data">`, escapados como en el link
  (`_json_for_html`). CSP propia: `default-src 'self'; script-src 'self' https://challenges.cloudflare.com;
  style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-src
  https://challenges.cloudflare.com; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors
  'self' <APP_ORIGINS> <dominios del widget>`. `Cache-Control: no-store`, `X-Robots-Tag: noindex` y
  `Permissions-Policy` sin micrófono. Token inexistente o revocado: 404 con `frame-ancestors 'none'`. Pausado:
  200 con `available: false` y sus dominios. `SecurityHeadersMiddleware` **no** agrega `X-Frame-Options` cuando
  la respuesta trae una CSP con `frame-ancestors` distinto de `'none'`; el panel y `llamar.` siguen con `DENY`.
- **Datos de la página** (`ChatData` en `web/src/chat/protocol.ts`): `found`, `token`, `available`, `title`,
  `subtitle`, `image_url`, `color`, `position`, `opening` (el primer mensaje renderizado; `""` o ausente = sin
  apertura), `privacy_url`, `turnstile_site_key`, `allowed_hosts` (dominios normalizados del widget), `panel_origins`
  (`APP_ORIGINS`) y `api_base` (`/api/v1/public/web-widgets`, relativo: el iframe llama a su mismo origen).
- **Loader** (`web/public/widget.js`, JS plano sin dependencias; Vite lo copia a `dist/`): con
  `document.currentScript` toma el `data-widget` y deriva el iframe de su `src` (`<base>/widget.js` →
  `<base>/w/<token>`), así anda igual en `chat.` que en `<panel>/chat/`. Una sola carga por página
  (`window.__atentinaChat`). Crea el iframe oculto (sin `sandbox`); la página contesta `ready` y recién ahí
  dibuja la burbuja, así un sitio no permitido no muestra nada (el navegador bloquea el iframe por
  `frame-ancestors`). Burbuja `<button>` con estilos por `style.setProperty` (anda sin `unsafe-inline`), lado
  según `position`; panel de 380×600 y pantalla completa bajo 480 px; `Escape` cierra. La app (React +
  assistant-ui) se carga con `import()` al abrir la burbuja; el cargador (`loading.ts` + `loading.css`, CSS de la
  entrada `chat`) se ve antes y, después del `init`, el chunk se precarga en un rato libre si el chat está
  disponible (costo: el `App-*.js` baja en cada visita aunque no se abra).
- **postMessage** (todo `{source: "atentina-chat", v: 1, type, ...}`): loader→iframe `init {page}` (al `load`,
  `targetOrigin` = origen de la página del chat) y `open`; iframe→loader `ready {available, color, position,
  title}` y `close`. El iframe acepta `init` solo si `event.source === window.parent` y el host de
  `event.origin` matchea `allowed_hosts` o es un `panel_origin`/el propio, y responde a ese origen, nunca a
  `'*'`. El loader acepta solo `event.origin === origen del chat` y `source === iframe.contentWindow`. La vista
  previa (`?preview=1`) acepta `preview {draft}` solo de `panel_origins` y no llama a la API.
- **Página de prueba** (`GET /chat/prueba/{token}`, servida por Python): HTML mínimo con
  `<script src="../widget.js" data-widget="<token>">` (relativo: resuelve a `/chat/widget.js` en el panel y a
  `/widget.js` en `chat.`), CSP `script-src 'self'`. Siempre aparece; el token tiene que existir para que el
  iframe cargue.
- **Sitios con CSP estricta:** el cliente tiene que permitir el origen del chat en `script-src` (el loader) y
  en `frame-src` (el iframe); el snippet de T7 lo recuerda.


## Lo que ve el visitante

El iframe (`web/src/chat/`) usa las primitivas de `@assistant-ui/react` (`ThreadPrimitive`,
`ComposerPrimitive`, `MessagePrimitive`) con `useExternalStoreRuntime` y CSS propio en `chat.css` (tokens de
`llamar.css`), sin Tailwind ni `AssistantModal`: la burbuja es del loader. La librería queda en la UI
(`App.tsx`, `ChatPanel.tsx` y `Preview.tsx`); `api.ts` (SSE) y `session.ts` (storage) no la importan.

- **Panel:** encabezado con la imagen del widget o sus iniciales, título y subtítulo, y cerrar (`close` al
  loader); la bienvenida como primer mensaje es el `opening` que arma el server con el `first_message` del
  agente (sin primer mensaje, sin bienvenida); composer con el tope de 1.000 caracteres (`maxLength`, sin
  contador visible); pie solo con "Privacidad" si hay
  `privacy_url` (sin "con Atentina" para nadie). El color de `color` se aplica con `textOn`/`contrast` de
  `web/src/branding/color.ts`.
- **Carga:** al abrir la burbuja, el cargador centrado ("Cargando…") con una X que cierra el panel (solo al
  origen del `init` validado, nunca a `'*'`) se muestra hasta que el chat está listo para escribir; al retomar
  una conversación, el mismo cargador queda en el hilo mientras llega `GET messages`. Si el `import()` falla,
  "No se pudo cargar el chat." con "Reintentar"; si vuelve a fallar, "Recargá la página.". En `?preview=1`
  no hay X en el cargador (el panel tiene la suya).
- **Sesión y turnos:** el primer mensaje pide el Turnstile `interaction-only` en un contenedor visible del
  panel y hace `POST sessions` con `site` (`location.ancestorOrigins[0]` o el origen de
  `document.referrer`) y el `page_url` del `init`. La respuesta de `POST sessions` trae la `opening` guardada:
  el iframe reemplaza la bienvenida por ese texto (o la quita si viene vacía) antes del mensaje del visitante,
  así lo mostrado es lo que ve el LLM. Cada mensaje hace `POST messages` y lee el stream con
  `fetch` + `ReadableStream`: `SseParser` maneja eventos partidos entre chunks y pings; los `delta` se
  muestran y `done` reemplaza el texto. Error: texto genérico y el mensaje vuelve al composer. 401/410:
  se borra la sesión y aparece "Empezar otra conversación".
- **Storage:** el JWT va en `localStorage` con clave `atentina-chat:<token>` dentro de `try/catch`, con
  respaldo en memoria. Sin storage el chat anda hasta recargar. Con sesión guardada, al abrir hace
  `GET messages` y retoma la conversación (`closed` si ya terminó).
- **Medios:** debajo del mensaje del agente van las imágenes (`<img loading="lazy">`) y los videos
  (`<video controls preload="metadata">`) de su `media`, en un bloque `data-media` del mensaje, con el `caption` si
  lo trae. Si el medio no está disponible (venció o falta el archivo; `available: false` o `url: null` en la
  transcripción) se muestra "Imagen no disponible" o "Video no disponible". Las URLs son relativas al mismo
  origen: la CSP no suma dominios (`img-src` y `default-src` ya son `'self'`).
- **Texto del modelo:** Markdown GFM con `react-markdown` + `remark-gfm` (`web/src/chat/markdown.tsx`), sin HTML crudo ni
  `dangerouslySetInnerHTML`. Los enlaces son solo `http(s)` (`safeHttp`), en `target="_blank" rel="noopener noreferrer"`;
  `javascript:` o `data:` quedan texto. Las imágenes nunca son `<img>` (la CSP no las permite): enlace si son `http(s)`, si no su
  texto alternativo. Las tablas hacen scroll horizontal dentro del globo. La bienvenida y la vista previa usan el mismo render;
  los mensajes del visitante quedan texto plano. La instrucción de usar Markdown es la de `channels.webchat.instructions`
  (editable; vacía, el modelo no la recibe), y el chat renderiza igual lo que el modelo mande. El detalle del panel muestra los mensajes del agente con el mismo componente.
- **Vista previa (`?preview=1`, T7):** `Preview.tsx` muestra una página de fondo, la burbuja y el panel
  abierto con el borrador; el composer queda deshabilitado y nunca llama a la API. Acepta `preview {draft}`
  solo si `event.source === window.parent` y el origen está en `panel_origins`, y responde `ready` (lo hace
  `main.ts`); cada `preview` nuevo actualiza el panel sin recargar el iframe.

Safari, Firefox con bloqueo estricto y el cross-site real no se probaron en local: quedan para `qa`
(`?preview=1` y la página de prueba sí se verificaron en Chrome).

## Panel: pestaña del agente

La pestaña **Chat web** del agente (`/agents/:id/chatweb`) usa `GET /agents/{id}/web-widget` (`webChat.ts`, calcado de
`callLink.ts`). Sin widget explica la función y crea con `POST`; si el plan no lo incluye, `PlanAlert
feature="web_chat"` y el botón queda deshabilitado. Con widget:

- **Encabezado:** título y badge Activo/Pausado, Pausar/Reanudar, menú ⋯ con **Regenerar código** (cambia el token:
  el snippet viejo deja de andar) y **Borrar** (con confirmación), el uso de solo lectura (conversaciones, turnos del
  mes y chats a la vez; "sin tope" si el límite es null) y "Visto por última vez en <host>, hace …" (o "Todavía no se
  usó"). Pausar, Regenerar y Borrar cierran las conversaciones en curso (`widget_off`); el aviso de pausa y las
  confirmaciones lo dicen.
- **Dónde aparece:** `TagsInput` con los dominios. La validación de sintaxis de T3 está copiada en `webChat.ts`
  (`normalizeOrigin`, misma regex, IDN a punycode y sin IPs) y marca el error al escribir; los dominios públicos
  (PSL) los valida solo la API al guardar y los 422 `invalid_origin` se muestran por `errors[].path`, nombrando el
  valor; aviso si no hay ninguno ("No se muestra en ningún sitio"); el `snippet` con copiar; "Probar en
  una página de prueba" (`test_url`, cuenta como uso real); y "Copiar instrucciones para mi desarrollador" (snippet,
  antes de `</body>`, dominios y `script-src`/`frame-src` del origen del chat para sitios con CSP).
- **Apariencia y Vista previa:** campos de T3 (imagen con el uploader del link, color con el contraste que va a usar
  el iframe, posición y privacidad). En lugar de la bienvenida hay un texto fijo con link a **Prompt > Primer
  mensaje** ("Sin primer mensaje, arranca sin bienvenida").
  `WebChatPreview` es un `<iframe src="{page_url}?preview=1&v=<version>">` que manda `preview {draft}` con
  `targetOrigin` = origen de `page_url` al cargar, en cada cambio y al `ready`, sin repetir el mismo borrador. La
  versión del agente en el `src` recarga el iframe al guardar el agente (las pestañas quedan montadas).

La columna **Publicado en** de la lista de agentes (`PublishedCell`) muestra con íconos y tooltip el número, el
WhatsApp, el link para llamar y el chat web, desde `published`.

## Panel: Chat web

La pestaña **Chat web** del panel (`/chat-web`, `/admin/chat-web`) lista las conversaciones del chat embebible con el
mismo alcance que Conversaciones: el cliente ve las suyas; el admin elige el cliente o ve todas. `GET /web-chats`
(`{"items", "total"}`, paginado) filtra por `client_id` (solo admin), `agent_id`, `status` (`active`, `idle`,
`closed`), `field` (datos del análisis, con `agent_id`: [`FILTRO_ANALISIS.md`](FILTRO_ANALISIS.md)) y
`date_from`/`date_to`/`tz` sobre `web_chats.created_at`. Cada ítem: `id` (la conversación), `client_name`,
`agent_name`, `site_host`, `started_at`, `last_message_at`, `turns`, `duration_seconds` (último mensaje del visitante
menos el inicio), `status` (`active`: abierta con un mensaje en los últimos 5 min; `idle`: abierta; `closed`), `conversion`
(`complete`/`partial`/`empty`, la columna **Datos**), `has_analysis` y `analysis_status` (los de la conversación: si se
puede volver a correr la extracción y el estado de la cola). Una consulta con joins, sin N+1.

`GET /web-chats/{id}` (404 si no existe o no es del cliente, `p.can_access`) suma `agent_version`, `page_url`,
`close_reason`, `fields` (con su etiqueta y `rejected`), `messages` (la transcripción completa, **con las trazas del
LLM** y las herramientas: es la vista privada; la pública de T4 nunca las trae), `media` (los de la conversación:
`[{id, type, mime, caption, width, height, duration_ms, status, available}]`, también en el detalle de llamadas y
en MCP `get_call`), `outcome`, `summary`,
`post_call_status` y `post_call_note`. El post-call del agente puede traer los mensajes (`{{call.messages}}`) sin
pedir el detalle. No hay IP (no se guarda). MCP: `list_web_chats` y `get_web_chat` (toolset
`web_chat`, plan con la función). El archivo de un medio se pide por `GET /calls/{id}/media/{media_id}` con sesión
(`p.can_access` del cliente de la conversación y la fila de esa conversación; sirve también para chats web; 404 si
es de otro cliente u otra conversación, venció o falta el archivo). En la UI, el detalle refresca cada 5 s mientras el chat está `active` y muestra la
conversación con el switch de trazas del detalle de llamadas y un panel con los datos. La lista no está en
Conversaciones ni en Reportes (ver "Motor y canal"); sin widgets muestra el estado vacío con el link a Mis agentes.

La fila tiene **volver a correr el análisis** (`POST /calls/{id}/analyze`, compacto, solo Admin del cliente y con el chat
fuera de `active`) y **borrar** (`POST /calls/bulk-delete`, solo admin de la plataforma, con confirmación y deshabilitado
mientras está `active`). El detalle ofrece el mismo re-análisis completo si `has_analysis` y el chat no está `active`; no
tiene borrar, igual que el detalle de Conversaciones. Borrar un chat en curso responde 409 `chat_in_progress`; en
PostgreSQL la FK borra su fila de `web_chats`, y el servicio la borra explícita para SQLite.

## Uso en Plan

`GET /clients/{id}/usage` suma `web_chat` con `{widgets, conversations, turns, active}`, cada uno `{used, limit}` de
`web_chat_usage.usage` (límites efectivos). Conversaciones y turnos son del mes pedido (con `?month=`); widgets y chats a
la vez, de ahora, como `active_calls`: un mes pasado muestra 0 conversaciones y turnos y los chats activos actuales.

En el panel, la tarjeta **Llamadas, minutos y chat web** de Reportes > Consumo y de la ficha del cliente (la misma de
`UsageMeters`) agrega el bloque del chat web: widgets, conversaciones y turnos del mes y chats a la vez. El bloque no se
muestra cuando el plan no lo incluye (`widgets.limit == 0`) y, en su lugar, `PlanAlert` avisa con "Mejorar mi plan". El
aviso **Cerca de un tope** (`usageStatus`, desde `NEAR_PCT` 70 %) vigila conversaciones y turnos del chat web.

En `/plan`, `planFeatures` lista el chat web de cada plan ("Chat web en 1 sitio, 30 conversaciones por mes", "sin límite de
sitios"); un plan con `max_web_widgets` 0 o sin el campo no lo lista. El conteo no incluye la IP ni aparece en
Conversaciones ni Reportes (ver "Motor y canal").

## Desplegar y probar

**Antes:** en el `.env` de server2 (diff enmascarado contra un backup) `WEB_CHAT_BASE_URL=https://chat.atentina.com.ar`,
`WEB_CHAT_MAX_CONCURRENT=10`, `WEB_CHAT_IP_SESSIONS_PER_HOUR=10`, `WEB_CHAT_IP_SESSIONS_PER_DAY=30` y
`WEB_CHAT_IP_MESSAGES_PER_MINUTE=20`. `TURNSTILE_SITE_KEY` y `TURNSTILE_SECRET_KEY` son los del link y ya están.

**Despliegue de los ajustes (contador, "con Atentina", carga y apertura):** un solo deploy con T1 y T2. Tras el
pull, `make migrate-test` (si falla, parar sin recrear) y `make up-app`: hace el build, corre `0071`/`0072`/`0073` y
recién después recrea `app`; no corta llamadas. **Antes**, en server2 (`make psql`):
`select id, token, welcome_text from web_widgets where welcome_text <> '';` (guardá la salida: es lo que se pierde;
los textos se recargan a mano en el `first_message` del agente) y
`select count(*) from web_chats where closed_at is null and last_user_at > now() - interval '10 minutes';` — si da 0,
adelante; si no, esperar (entre la migración y el recreate, el `app` viejo que todavía mapea `welcome_text` devuelve
500 a esos chats). No hace falta `up-agent`: el worker no lee `web_widgets` y el motor no cambia. Sin claves nuevas en
`.env`. Después, abrir la burbuja en `atentina.com.ar` y ver el primer mensaje de "Atentina Comercial". Vuelta atrás:
`make migrate-down REV=0072` (la columna vuelve vacía) **antes** del `git revert` y `make up-app`; los textos se
recargan a mano desde la salida guardada.

`make up-app` reconstruye la imagen también por la dependencia `publicsuffixlist` (capa de pip del `Dockerfile`):
`make test-image` en local antes de `make test`; `make up-app` en el deploy. El worker de voz no cambia de
comportamiento, así que no hace falta recrearlo (si se recrea: `make calls-active && make up-agent`).

**Después del deploy**, el usuario crea la ruta del túnel `chat.atentina.com.ar` → `localhost:8011`. Nunca al revés: si
la ruta existe antes que `WEB_CHAT_BASE_URL`, `chat.` sirve el panel y la API enteros. La landing (`make mcp-docs` y su
deploy) va después de `app`.

## Pendientes
