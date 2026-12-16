# WhatsApp por QR (no oficial)

Conexión de un número de WhatsApp por QR o código de 8 caracteres, con Baileys en un sidecar Node (`wa-qr/`), como
otro `source` de `wa_accounts` (`qr`). **Estado: en desarrollo para producción (rama `whatsapp-qr`, solo en
desarrollo)**: `WA_QR_ENABLED=false` por defecto; el servicio `wa-qr` está en `docker-compose.yml` detrás del perfil
`wa-qr` (apagado por defecto, no arranca con `make up`). Es un canal no oficial:
WhatsApp puede bloquear el número sin apelación; usar solo números de prueba (ni el de Atentina ni el de un cliente).

## Riesgos y límites

- Las credenciales de la sesión valen lo que la cuenta de WhatsApp entera. Quedan cifradas con AES-256-GCM en
  `wa_qr_auth` (Postgres, rol `wa_qr`); sin `WA_QR_STORE_KEY` no se descifran y hay que volver a vincular.
- Notas de voz entrantes y salientes sí (OGG/Opus, con `WA_AUDIO_MAX_BYTES`); imágenes entrantes siguen con respuesta
  fija. Sin plantillas, campañas, derivaciones ni historial. Un grupo, estado o canal se descarta en el sidecar.
- Los contactos que llegan por LID se resuelven a teléfono (`getPNForLID`) antes de armar el evento: el `wa_id`
  siempre es el teléfono, coincide con `wa_routes`, y si no hay teléfono el mensaje, eco o estado se descarta con un
  aviso sin datos. El mapa de contactos guarda teléfono→jid y las respuestas a un chat LID van al jid original (el
  LID). Los lotes de `messages.upsert`/`messages.update` se procesan en orden de llegada por sesión (`session.inbound`),
  también los que no traen LID; un cierre transitorio no descarta un lote ya recibido (solo una sesión borrada), y si
  la resolución de LID falla el lote se aplica con los LID descartados y su aviso. Las áreas rechazan una cuenta QR al
  guardar (422 `validate_whatsapp`); campañas y avisos al equipo no llaman a Meta con una cuenta QR: el envío queda
  `not_sent` con `account_is_qr`.
- `renew` o un desvinculado desde el celular borran las credenciales y generan una vinculación nueva. `app` reinicia
  y pierde los mensajes en debounce como en Cloud API.

## Modelo de datos y transporte

Migración 0076: `wa_qr_auth(session_id String(32), kind String(32), key_id String(255), value bytea, updated_at)` con
PK `(session_id, kind, key_id)`, para el store cifrado de credenciales de Baileys y contactos (`kind=contact`) del
sidecar; `tiers.max_wa_qr_accounts` (`Integer`, nullable, `server_default 0`: ningún plan lo incluye).
`wa_accounts.source` no tiene CHECK y guarda `qr` (además de `manual`, `embedded_signup`, `coexistence`, `own_app`).
`phone_number_id` = `qr` + 30 hex al azar: es único y es también el `sid` (id de la sesión en el sidecar).
`waba_id` y `display_phone_number` quedan vacíos hasta conectar; `status` usa `pending` (esperando QR),
`connected` y `disconnected`; `status_reason` muestra `wa_qr_unavailable`, `numero_ya_conectado`, `logged_out`,
`qr_timeout`, `store_unreadable`, etc.

- `AccountInfo.source` elige el transporte (`WhatsAppService._client`): `QrClient` (`app/whatsapp/qr.py`) para `qr`,
  `GraphClient` para el resto. `QrClient` tiene la firma de `GraphClient` en `send_text`, `mark_read`, `get_media`,
  `download_media`, `upload_media` y `send_audio`; solo `send_template` levanta `GraphError(status=501)`. `get_media`
  arma la url del sidecar; `download_media` solo acepta esa url y corta en `max_bytes` (`MediaTooLarge`); `upload_media`
  guarda el OGG/Opus en memoria local (hasta 8, ids `local-<hex>`) y `send_audio` lo manda por `POST /audio`.
- `recipient()` (quita el 9 de Argentina) se aplica solo a Graph; a una cuenta QR se le manda el `wa_id` tal cual
  (`_to`): WhatsApp Web usa el jid original.
- `wamid` de una cuenta QR: `<phone_number_id>:<id de WhatsApp>`, armado por el backend al entrar (mensaje, eco,
  status) y al salir (`QrClient.send_text`, `QrClient.send_audio`). Los id de Baileys no son únicos entre cuentas y
  `wa_messages.wamid` es único. `mark_read` quita el prefijo antes de pedir `read` al sidecar.

## Ciclo de vida, coexistencia y bloqueos

- **Desactivar y reactivar.** `POST /accounts/{id}/deactivate` y `PATCH /accounts/{id}` con `active=false` usan
  `qr.deactivate`: la cuenta queda inactiva y `disconnected` con `account_deactivated`, se commitea y se pide el
  `DELETE` al sidecar (si no responde, solo se loguea). Para `renew` y `pairing-code`, `qr.ensure_linkable` rechaza:
  cuenta inactiva 409 `account_inactive`; cliente inactivo 409 `client_inactive`; plan sin WhatsApp 429
  `whatsapp_not_in_plan`; plan sin QR 429 `whatsapp_qr_not_in_plan`. `PATCH active=true` de una cuenta QR pasa por
  `qr.ensure_linkable` (409 `client_inactive`) y `limits.check_wa_qr` (429 `whatsapp_not_in_plan` si el plan no
  incluye WhatsApp, o de cupo/tope global), y la deja `disconnected` hasta volver a vincular; no crea la sesión en el
  sidecar.
- **Campos.** En una cuenta QR, `PATCH` de campos fuera de `CLIENT_PATCH_FIELDS` (`display_phone_number`,
  `access_token`) da 409 `account_is_qr`; agente, nombre, atención, `show_owner_messages` y `active` se editan.
- **Cliente o plan que deja de admitirla.** `service.block_reason` (lo usa `_why_ignore`) devuelve `cliente inactivo`,
  `plan sin WhatsApp` o `plan sin WhatsApp por QR` (`max_wa_qr_accounts=0`). `GET /accounts/{id}/qr` de una cuenta
  activa bloqueada no sincroniza `connected`: la marca `disconnected` con el motivo, programa el cierre y devuelve
  `disconnected` sin QR. Si la cuenta está inactiva, devuelve `disconnected` con `status_reason` o
  `account_deactivated`, sin QR ni código y sin consultar el sidecar; programa `close_later` sin marcar el estado (no
  pisa `account_deactivated`). Ante un `message`, `echo` o `status` de una
  cuenta inactiva o bloqueada, `/internal/wa-qr/events` la marca `disconnected` con el motivo solo si está bloqueada,
  programa el cierre en segundo plano y sigue a `handle_payload`, que registra `ignored` como en Meta. Los eventos
  `connection` de una cuenta inactiva, bloqueada o sin cuenta activa también programan el cierre sin esperar al
  sidecar. `qr.close_later` usa `BackgroundTasks` después de responder, no repite el mismo sid en una respuesta y marca
  el cierre en curso recién cuando la tarea corre (si la request falla, el reintento del sidecar sí cierra); deja un
  cierre por sesión a la vez.
- **Un número, una cuenta activa (D4).** `store.number_in_use` compara por dígitos ignorando el 9 argentino (Meta puede
  dar `display_phone_number` con 9 y el jid de Baileys sin el, o al revés). Al conectar una cuenta QR con un número que
  ya usa otra cuenta activa (cualquier cliente y `source`), queda `disconnected`/`numero_ya_conectado` y su cierre se
  programa en segundo plano; `qr.sync_connection` devuelve si hay que cerrar y quien llama lo programa con
  `close_later` (también en `GET /accounts/{id}/qr`). En sentido inverso, el alta oficial (`/signup`,
  `/accounts/own-app`) y la manual (`POST /accounts`) comprueban `store.check_number_free` antes de suscribir o
  registrar en Meta (en `signup.connect`, después de leer los
  números de la WABA y antes de `subscribe_app`) y responden 409 `numero_en_qr` si el número está en una cuenta QR
  activa. También `PATCH /accounts/{id}` (panel y MCP `update_whatsapp_account`) de una cuenta oficial llama a
  `store.check_number_free` al reactivarla (`active=false` → `true`) o cambiar `display_phone_number`, con 409
  `numero_en_qr` si el número está en una QR activa. Para pasar a la oficial: desactivar la cuenta QR y conectar el
  número; las conversaciones quedan en la vieja.
- **Bloqueado.** `handoff.validate_whatsapp` rechaza una cuenta QR (422 al guardar un área). `signup.list_templates` da
  409 `account_is_qr` antes de armar el cliente de Graph: bloquea `templates_or_none` (validar plantillas al guardar un
  área), `campaigns.fetch_template` y el envío por API sin pedido a Meta. `team_notify` y `CampaignSender` no llaman a
  Graph con una cuenta QR: dejan el envío `not_sent` con `reason=account_is_qr` (y el contacto/campaña con error
  `account_is_qr`) sin marcarla `token_invalid`. El envío por API ya da 403 `account_not_own` y las campañas se rechazan
  al crearse (`_get_managed` 409 `account_is_qr`).

## Contrato del sidecar

`http://wa-qr:8090` (red de compose), `Authorization: Bearer $WA_QR_TOKEN` en todo salvo `GET /health`. `sid` valida
`^qr[0-9a-f]{30}$`.

| Pedido | Respuesta |
|---|---|
| `GET /health` | 200 `{status: "ok"}`, sin token ni datos (healthcheck) |
| `POST /sessions/{sid}` | Crea o reanuda (idempotente). 202 `{status}` |
| `GET /sessions/{sid}` | `{status: starting\|qr\|connected\|disconnected, qr_png, pairing_code, phone, reason}`; 404 si no existe |
| `POST /sessions/{sid}/pairing-code {phone}` | `{code}`; 409 si no está en `qr` |
| `POST /sessions/{sid}/messages {to, text}` | `{id}`; 409 `not_connected` |
| `GET /sessions/{sid}/media/{id}` | Bytes del audio entrante (Content-Type del mensaje, `downloadMediaMessage`), cortados en `WA_AUDIO_MAX_BYTES`; 404 `media_not_found` si venció o no está, 409 `not_connected`, 413 `media_too_large` |
| `POST /sessions/{sid}/audio?to=<wa_id>&voice=1\|0` | Cuerpo crudo OGG/Opus (tope `WA_AUDIO_MAX_BYTES`, no los 64 KB del JSON); `{id}`; 409 `not_connected`, 413 `audio_too_large`, 400 sin `to` o cuerpo vacío |
| `POST /sessions/{sid}/read {id}` | 204 |
| `DELETE /sessions/{sid}` | Logout en WhatsApp y borra las filas de la sesión (también las borra `logged_out`). 204 |

Eventos sidecar → `POST /internal/wa-qr/events` (`{session_id, type, ...}`, mismo Bearer; cola por sesión en orden,
tope 1000 eventos, reintento hasta ~10 min desde que entró a la cola solo ante error de red/timeout, 5xx y 429; otro
4xx descarta enseguida con aviso de tipo y código, sin datos, ver abajo):
`connection {status, phone?, reason?}`; `message {id, from, name, timestamp, message_type, text?}`;
`echo {id, to, timestamp, message_type, text?}`; `status {id, to, status: sent|delivered|read}`. El endpoint copia
la protección de `/internal/metrics`: 404 sin `WA_QR_ENABLED` o `WA_QR_TOKEN`, con `cf-connecting-ip` o con otro token
(`hmac.compare_digest`). `message`, `echo` y `status` se traducen al payload del webhook de Meta (`messages`,
`smb_message_echoes`, `statuses`, `metadata.phone_number_id = session_id`) y van a `handle_payload` sin tocar la base
ni la red. `connection` actualiza el estado con `store.mark_status`: al conectar guarda `display_phone_number`; si el
número ya tiene otra cuenta activa (cualquier cliente y `source`, por dígitos), la nueva queda `disconnected` con
`numero_ya_conectado` y se pide el `DELETE` al sidecar. Un `connection connected` de una sesión sin cuenta activa
también pide el `DELETE`.

## Notas de voz y límites de media

- En memoria por sesión, el sidecar guarda solo el mensaje de Baileys de los audios entrantes (los bytes no): tope
  100 mensajes y 10 min (`MEDIA_TTL_MS`), se borra al vencer o al rearmar/eliminar la sesión. Un audio viejo o de otro
  tipo da `media_not_found`; no se guardan textos, ecos propios ni imágenes. `id` es el id del mensaje de WhatsApp en
  Baileys; en el payload traducido el backend pone `audio.id = id` (el mismo wamid sin `<sid>:`) y `mime_type`
  `audio/ogg; codecs=opus`.
- `GET /media/{id}` baja con `downloadMediaMessage` en modo stream y corta en `WA_AUDIO_MAX_BYTES` (default 4 MB, igual
  que la app; si se cambia en la app, pasarlo también al sidecar). El pipeline de `service.py` no cambia: audio entrante
  -> `get_media`/`download_media` -> STT -> turno (nota de voz) -> TTS -> `upload_media` local -> `send_audio`
  (`POST /audio` con cuerpo OGG/Opus). Si el audio pasa el tope, `QrClient.download_media` levanta `MediaTooLarge` y sale
  la respuesta fija `wa_audio_too_long_reply`; si la descarga falla (p. ej. el sidecar ya no lo tiene), `wa_audio_error_reply`.
- `POST /audio` usa `readBinary` con tope propio (`WA_AUDIO_MAX_BYTES`): no comparte los 64 KB de `readJson`. Manda nota
  de voz (`ptt: true` con `voice=1`, default) o audio común (`voice=0`). El `upload_media` de `QrClient` no viaja al
  sidecar: devuelve un id local y `send_audio` consume los bytes de ahí.

## Store cifrado, cola de eventos y caídas

- **Store (`wa-qr/src/store.mjs`, `crypto.mjs`).** Baileys guarda `creds` (`kind=creds`, `key_id=creds`) y las claves
  de Signal (`kind=<tipo de Baileys>`, `key_id=<id>`) en `wa_qr_auth`; los contactos van en `kind=contact`
  (`key_id=<waId>`). Cada valor es JSON de Baileys (`BufferJSON`) cifrado con AES-256-GCM, nonce al azar y dato
  asociado `session_id|kind|key_id`: un blob movido a otra sesión, tipo o id no descifra. Las claves salen de
  `WA_QR_STORE_KEY` (32 bytes en base64 separados por coma): la primera cifra, todas descifran; el valor cifrado lleva
  la huella de la clave que lo cifró. `keys.set` va en una transacción y las escrituras de una sesión se serializan;
  la lectura usa `makeCacheableSignalKeyStore`. Nada de la sesión queda en el disco del sidecar (sin
  `useMultiFileAuthState`, sin `jids.json`, sin volumen `dev_wa_qr`).
- **Base y rol.** El sidecar conecta con `WA_QR_DB_DSN` y el rol `wa_qr` (`make wa-qr-db`, idempotente): `CONNECT`
  en la base principal, `USAGE` en `public` y SELECT/INSERT/UPDATE/DELETE solo en `wa_qr_auth`. Es compatible con
  `registros_db.sh`, que quita el `CONNECT` de `PUBLIC`, porque el rol tiene `GRANT CONNECT` propio. `make wa-qr-db`
  toma siempre `WA_QR_DB_PASSWORD` por stdin y actualiza la clave del rol (`ALTER ROLE`), así que rotarla es cambiar
  `.env`, correr `make wa-qr-db` y después `make up-wa-qr`. Si el sidecar arranca con la clave vieja, `waitForDb`
  loguea el rechazo `28P01` sin mostrarla. La tabla va en el backup de la base y el rol no: después de restaurar hay
  que correr `make wa-qr-db` (T5).
- **Cola de eventos.** Una cola por sesión, en orden, hasta 1000 eventos, con espera creciente hasta ~10 min desde
  que el evento entró a la cola (`enqueuedAt`) y backoff acotado al tiempo que le queda a la ventana. Un evento que ya
  pasó la ventana se descarta sin enviarlo solo si el último intento de la cola falló; si la app viene respondiendo,
  se intenta igual. Solo reintenta errores de red/timeout, 5xx y 429; otro 4xx descarta el evento en el primer intento
  con un aviso de tipo y código, sin datos, y la cola sigue. Al llenarse descarta el más viejo con un aviso sin
  contenido. El dedupe por wamid de la app absorbe los repetidos.
- **Estados y reconexión.** Estados del snapshot: `starting`, `qr`, `connected` y `disconnected`. Son terminales
  `logged_out`, `connection_replaced`, `forbidden`, `multidevice_mismatch`, `qr_timeout`, `store_unreadable` y
  `start_failed` (solo una sesión nueva sin creds que no puede ni empezar a abrir el socket). Los cierres
  transitorios (`connection_lost`, `connection_closed`, etc.) y los errores al abrir el socket que no son
  `store_unreadable` reintentan con espera creciente (1 s ... 30 s) sin borrar filas. Si una sesión conectada o que
  arranca con creds pasa ~60 s o 5 intentos sin socket, emite una sola vez `disconnected` con `connection_lost` y
  sigue reintentando en silencio; al abrir emite `connected`. `POST /sessions/{sid}` (`create()`) sobre una sesión
  que reintenta devuelve su estado y no abre otra conexión.
- **Caídas.** Al arrancar, `resume()` lee las sesiones con `creds` y reconecta; si la base no responde reintenta con
  espera creciente (1 s, 2 s, ... hasta 30 s). Un descifrado que falla (clave equivocada o perdida) deja la sesión
  `disconnected` con `store_unreadable` y no borra filas; con la clave correcta vuelve al reiniciar, sin ella hay que
  volver a vincular. `DELETE` y `logged_out` borran las filas de la sesión.
- **Apagado y topes.** En `SIGTERM`/`SIGINT` deja de aceptar, cierra sockets, aplica los lotes ya recibidos,
  persiste contactos y espera las escrituras del store dentro de la primera parte del tope; después vacía la cola de
  eventos (`emit.flush`) y sale, con un tope total de 8 s (por debajo de los 10 s de `docker stop`): la mayor parte
  (60 %) queda reservada para entregar eventos y lo que no entra en el tope se pierde. La resolución de LID de cada
  lote tiene un tope de 5 s; durante el apagado usa el tiempo restante de esa primera parte y al vencer conserva los
  LID ya resueltos (solo los no resueltos salen con su aviso sin datos), y la cadena sigue. El pool de Postgres usa
  `connectionTimeoutMillis`, `statement_timeout` y `query_timeout` de 5 s; si una conexión falla, se libera con error
  para que el pool la destruya y la siguiente consulta use una sana.
- **Rotar `WA_QR_STORE_KEY`.** Poner la clave nueva primero y la vieja después (separadas por coma) y reiniciar el
  sidecar: las filas viejas descifran con la segunda y las nuevas se cifran con la primera. No hay re-cifrado
  automático: `creds` se reescribe al conectar y las claves de Signal al usarse, pero los contactos solo al cambiar;
  quitar la clave vieja antes de tiempo deja lo que quede con ella en `store_unreadable`.
- **Lo que llega con el sidecar caído.** Al reconectar entran los mensajes que WhatsApp guardó; uno de más de 10 min
  se descarta sin respuesta (`MAX_AGE_SECONDS`). Una respuesta que salga con el sidecar caído queda `not_sent`, sin
  reintento.

## API

Bajo `/api/v1/whatsapp`, `ClientAdminSessionPrincipal`: Admin del cliente con la sesión del panel. Ni API key ni token
OAuth del MCP (403), Usuario 403 `client_admin_required`; cuenta de otro cliente 404. En modo soporte
(`X-Atentina-Client`), ver QR, renovar y código sí, y el alta da 403 `support_read_only`: el riesgo lo acepta el
cliente (D1). El alta la acepta un usuario del cliente (un Admin del cliente): un admin de la plataforma fuera de
soporte recibe 403 `wa_qr_client_user_required` y la aceptación queda a nombre de ese usuario del cliente. Todo 404
con `WA_QR_ENABLED=false`. El QR, el código y el token no se guardan en la base ni se loguean.
Las altas, renovaciones y códigos tienen `rate_limit` por cliente (`WA_QR_LINKS_PER_HOUR`, default 10, sin medir):
429 `rate_limited` con `Retry-After`.

| Ruta | Qué hace |
|---|---|
| `POST /accounts/qr {agent_id, name, client_id?, accept_risk}` | Alta 201 en `pending`; `accept_risk: true` obligatorio (422 `wa_qr_risk_required`) y registra la aceptación del documento `whatsapp_qr` (`legal_acceptances`, `channel=whatsapp_qr`, texto borrador D1; no entra en `legal_pending`) a nombre de un usuario del cliente (403 `wa_qr_client_user_required` si no). Plan y cupos con `limits.check_wa_qr`: exige WhatsApp en el plan (429 `whatsapp_not_in_plan`), cupo (`max_wa_qr_accounts`: 429 `whatsapp_qr_not_in_plan` con 0, `whatsapp_qr_limit` con las cuentas QR activas del cliente) y tope global (`wa_qr_capacity`, activas de todos contra `WA_QR_MAX_SESSIONS`); `check_agent` y `store.create_account`. Llama a `POST /sessions/{sid}`; si el sidecar no responde, igual 201 con `status_reason=wa_qr_unavailable` |
| `GET /accounts/{id}/qr` | Proxy del `GET` del sidecar (`{status, qr_png, pairing_code, phone, reason}`) y sincroniza estado/teléfono si difiere; si la cuenta está inactiva devuelve `disconnected` con su motivo o `account_deactivated`, sin QR ni código y sin consultar el sidecar (programa el cierre); si está activa y bloqueada por cliente o plan devuelve `disconnected` con el motivo y sin QR, y programa el cierre; 502 `wa_qr_unavailable` si el sidecar no responde (cuenta activa) |
| `POST /accounts/{id}/qr/renew` | `DELETE` de la sesión vieja y `POST` de una nueva; la cuenta vuelve a `pending`; 409 `account_inactive`/`client_inactive`; 429 `whatsapp_not_in_plan`/`whatsapp_qr_not_in_plan` (`qr.ensure_linkable`) |
| `POST /accounts/{id}/qr/pairing-code {phone}` | Pide el código de 8 caracteres al sidecar; 409 `qr_not_ready` si no está en `qr`; 409 `account_inactive`/`client_inactive`; 429 `whatsapp_not_in_plan`/`whatsapp_qr_not_in_plan` (`qr.ensure_linkable`) |
| `GET /config` | Suma `qr: bool` (`WA_QR_ENABLED`), `qr_risk_url` (la versión vigente exacta del aviso) y `qr_risk_statement` (el texto de la casilla) |

`whatsapp.py` además: `_get_managed` responde 409 `account_is_qr` en una cuenta QR (registro, refresh y plantillas);
`PATCH /accounts/{id}` da 409 `account_is_qr` en sus campos de admin (también por MCP `update_whatsapp_account`),
con `active=false` cierra la sesión igual que `POST /accounts/{id}/deactivate`, y con `active=true` pasa por
`qr.ensure_linkable` (409 `client_inactive`) y `limits.check_wa_qr` (429 `whatsapp_not_in_plan` o de cupo).

## UI

En `/whatsapp`, con `config.qr` (`WA_QR_ENABLED=true`) y la función `whatsapp_qr` del plan
(`GET /plan/features`), aparece **Conectar por QR (no oficial)**. Si el plan no la incluye, no se muestra nada de QR
(ni botón ni aviso; D6): si una cuenta QR pierde el cupo, el motivo aparece en el estado de esa cuenta. El modal
(`web/src/features/whatsapp/QrModal.tsx`) muestra el aviso de canal no oficial, pide agente, nombre (opcional) y
una casilla desmarcada con el texto del servidor (`qr_risk_statement`) y link a la versión exacta del aviso
(`qr_risk_url`): sin la casilla **Generar QR** está deshabilitado y el alta manda `accept_risk: true`. En soporte
el alta está oculta con el motivo (la aceptación es del cliente); ver QR, renovar y pedir código sí. Al crear la
cuenta muestra el QR (`qr_png`) en **Con QR** o el formulario de teléfono en **Con código**, que devuelve el código
como `XXXX-XXXX`.
Mientras está abierto consulta `GET /accounts/{id}/qr` cada 2 s (React Query) y frena al conectar.
Con `status=disconnected` (QR vencido `qr_timeout`, desvinculado `logged_out`, `store_unreadable`, etc.) o si el
sidecar no responde, muestra el motivo y **Generar otro** (`POST /qr/renew`). Los errores 429 y 409 en el alta,
la renovación y el código se muestran en lenguaje del cliente (`waQrError` en `labels.ts`: incluye
`client_inactive` y `whatsapp_not_in_plan`).

En la tabla, `source=qr` lleva la insignia **No oficial**, el menú de la fila ofrece **Ver QR** si está `pending`
y **Volver a vincular** si está `disconnected`, y no ofrece plantillas ni registro. En `connection_lost`, **Volver a
vincular** pide confirmación antes de abrir el QR (borra la vinculación y obliga a escanear de nuevo; si se espera,
se reconecta sola). Los motivos de estado se traducen en `labels.ts` (`WA_QR_REASON`: sidecar, `connection_lost`,
`start_failed`, `store_unreadable`, `account_deactivated`, cliente inactivo, plan sin WhatsApp y plan sin WhatsApp
por QR). El cupo por plan se edita como **Números por QR** en Tiers (sección WhatsApp por QR) y en los ajustes de
límites del cliente (grupo WhatsApp).

## Flujo de un mensaje

1. Un texto entrante llega al sidecar como `message`; `/internal/wa-qr/events` lo traduce a `messages` con
   `id = <sid>:<id>` y `metadata.phone_number_id = sid`, y llama a `WhatsAppService.handle_payload`.
2. El service hace dedupe por wamid, debounce, hilo, ruteo, modo `owner`, LLM (falso en tests) y responde por
   `QrClient.send_text` (`POST /sessions/{sid}/messages {to, text}`). El wamid saliente es `<sid>:<id>`.
   Un audio entra como `message_type: audio` (sin texto), el sidecar guarda el mensaje 10 min/100 por sesión, el
   payload lleva `audio.id`, `service.py` lo baja por `GET /sessions/{sid}/media/{id}`, lo transcribe y, en mirror, la
   respuesta sale por TTS -> `upload_media` -> `send_audio` (`POST /sessions/{sid}/audio`). Si no se puede bajar o
   transcribir, respuesta fija en texto. Las imágenes siguen con respuesta fija.
3. El eco del dueño (`echo`) entra al hilo como assistant "Dueño" si hay un hilo abierto; los `status` avanzan
   `sent → delivered → read`.
4. `GET /accounts/{id}/qr` reconcilia el estado si se perdió un evento de `connection`; si la cuenta está inactiva
   devuelve `disconnected` con su motivo o `account_deactivated`, sin QR ni código y sin consultar el sidecar; si está
   activa y bloqueada por cliente o plan devuelve `disconnected` con el motivo, sin QR, y programa el cierre.
   `POST /accounts/{id}/deactivate`
   y `PATCH /accounts/{id}` con `active=false` cierran la sesión (`qr.deactivate`: queda `disconnected` con
   `account_deactivated`; si el sidecar no responde, se loguea). Si el cliente o el plan ya no admiten la cuenta
   activa, el endpoint interno la marca `disconnected` con `cliente inactivo`, `plan sin WhatsApp` o
   `plan sin WhatsApp por QR`, programa el cierre en segundo plano y sigue a `handle_payload` (la fila queda
   `ignored`); una cuenta inactiva conserva `account_deactivated` y solo se cierra. `_why_ignore` también descarta
   entrantes y ecos.

## Configuración

`WA_QR_ENABLED` (false), `WA_QR_URL` (`http://wa-qr:8090`), `WA_QR_TOKEN` (vacíos = el endpoint interno da 404),
`WA_QR_STORE_KEY` (32 bytes en base64, lista con coma para rotar), `WA_QR_DB_PASSWORD`, `WA_QR_MAX_SESSIONS`
(default 4, sin medir) y `WA_QR_LINKS_PER_HOUR` (default 10, sin medir). El sidecar recibe además
`WA_QR_DB_DSN` (`postgresql://wa_qr:<clave>@db:5432/<base>`, armado por el compose) y `APP_URL`, y lee
`WA_AUDIO_MAX_BYTES` (default 4 MB, el mismo de la app) para el tope de bajada y de cuerpo de `POST /audio`. En desarrollo
`scripts/dev_env.sh` genera el token, la clave del store y la de la base en `.env.dev`. En desarrollo lo levanta
`docker-compose.dev.yml`; en producción, `docker-compose.yml` con el perfil `wa-qr` y `make up-wa-qr`.

## Trampas

- No mandar el `wa_id` sin el 9 a una cuenta QR: `recipient()` es solo para Graph.
- El `wamid` siempre lleva `<phone_number_id>:`; sin prefijo dos cuentas QR chocan en `wa_messages`.
- No loguear textos, teléfonos, QR, códigos ni tokens (solo `phone_number_id`, `wamid`, cuenta y estado).
- No usar los dígitos de un `@lid` como `wa_id`: se pide el teléfono con `resolvePn` (`getPNForLID`); sin teléfono no se
  emite el evento y se contesta al jid original (el LID).
- Una cuenta QR no tiene token propio ni WABA: la API de Meta (registro, refresh, plantillas, envío por API) no
  aplica (`_get_managed` y `signup.list_templates` 409 `account_is_qr`, sin llamar a Graph).
- Al conectar con un número que ya usa otra cuenta activa se corta la sesión en el sidecar; no dejar que ese
  `disconnected` posterior pise `numero_ya_conectado`.
- Un número no puede quedar activo en dos cuentas: la comparación de `store.number_in_use`/`check_number_free` ignora
  el 9 argentino (Meta con 9 contra jid de Baileys, en los dos formatos). No comparar `store.digits` a mano.
- Las áreas y las plantillas (campañas y avisos) no usan cuentas QR: `validate_whatsapp` 422 y `not_sent`
  `account_is_qr` sin llamar a Graph.
- `WA_QR_ENABLED=true` sin `WA_QR_TOKEN` deja el endpoint interno en 404 (el sidecar no puede entregar eventos).

## Probar

- Tests (sidecar en `httpx.MockTransport`, LLM falso): `make test ARGS=tests/test_whatsapp_qr.py`; suite completa
  `make test`. Cubren alta, QR, renovación, permisos (API key y OAuth 403, soporte 403 en el alta y lectura,
  Usuario 403, otro cliente 404, casilla obligatoria y aceptación registrada), los 429 de plan, cupo y capacidad
  global, el tope por hora, flag apagado, endpoint interno, mensaje/respuesta con el 9, dedupe, eco, estados, número
  repetido, `_get_managed` 409, `deactivate`, ciclo de vida (PATCH panel y MCP, reactivación con cupo, `renew` y código
  inactivos), coexistencia (alta oficial/app propia/manual y reactivar/cambiar número visible de una oficial, 409 en
  los dos formatos del teléfono), bloqueos (área 422, aviso de área y campaña `not_sent` sin Graph, plantillas de una
  QR 409 sin Meta, `renew`/código en plan 0 o cliente inactivo, `GET qr` bloqueado, mensaje `ignored` y cierre único en
  segundo plano) y notas de voz (audio entrante transcripto con STT falso y respuesta en nota de voz; audio de más
  tamaño con respuesta fija).
- Sidecar (Node): `make wa-qr-test` levanta un `postgres:16-alpine` temporal, prueba el rol `wa_qr` (rotación de
  clave por red y que no lea otra tabla) y corre `node --test`: cifrado (ida y vuelta, rotación, blob movido de
  sesión), store (creds, keys, transacción, borrado, aislamiento, clave equivocada, contactos), cola de eventos con
  servidor HTTP local (orden, tope 1000, 404/400 sin reintento, 500/429/servidor caído con reintento, descarte sin
  datos), reconexión con socket inyectado (error transitorio, corte largo con un solo `connection_lost`, terminales,
  `start_failed`, `create()` durante reintento) y servidor (`/health`, QR, envío, LID resuelto y sin teléfono,
  `logged_out`, media entrante con tope/vencimiento y `POST /audio` con tope propio).
- UI: `make web-afectados ARCHIVOS="web/src/features/whatsapp/WhatsAppPage.tsx web/src/features/whatsapp/QrModal.tsx web/src/features/whatsapp/api.ts web/src/features/whatsapp/labels.ts"` y `make web-check`.
  `WhatsAppPage.test.tsx` cubre el botón oculto sin `config.qr`, el alta con QR, la pestaña Con código, el polling
  hasta conectado, la insignia No oficial, el menú sin plantillas/registro y Generar otro con QR vencido.
- En desarrollo con el sidecar: `make dev-wa-qr-up` crea o actualiza el rol `wa_qr` y levanta el sidecar (requiere
  `make dev-up` antes, para la base migrada). `make dev-login` da la URL y el admin; la cuenta se crea por
  `POST /api/v1/whatsapp/accounts/qr` y el QR se lee por `GET /api/v1/whatsapp/accounts/{id}/qr`. Healthcheck sin
  token: `docker compose --env-file .env.dev -f docker-compose.dev.yml exec -T wa-qr node -e "fetch('http://127.0.0.1:8090/health').then(r=>console.log(r.status))"`.
  En `make dev-psql`, el rol `wa_qr` solo tiene permisos en `wa_qr_auth`: con
  `docker compose --env-file .env.dev -f docker-compose.dev.yml exec -T -e PGPASSWORD="$WA_QR_DB_PASSWORD" db psql -h 127.0.0.1 -U wa_qr -d atentina_dev -c 'select count(*) from wa_accounts'`
  da `permission denied`. La prueba con el celular necesita un número de prueba descartable (WhatsApp puede cerrar
  la sesión o bloquear el número sin apelación).

### Pendiente de verificar con número desechable (store y reinicio)

Lo verificado sin número está en "Estado de la prueba punta a punto". Falta repetir con una sesión real vinculada
(`sid` = `phone_number_id` de la cuenta QR):

1. `make dev-psql` y comprobar que `wa_qr_auth` tiene filas de la sesión y que `value` es ilegible:
   `select kind, key_id, length(value), position(convert_to('<teléfono>', 'UTF8') in value) from wa_qr_auth where session_id = '<sid>' order by kind, key_id;`
   (el teléfono no aparece en claro). `make dev-restart S=wa-qr` y un `kill` del proceso
   (`docker kill --signal KILL atentina-dev-wa-qr-1`): el contenedor vuelve a arrancar (`restart: unless-stopped`) y
   los mensajes siguen entrando y contestándose sin reescanear.
2. Reiniciar `app` 30 s con mensajes entrando:
   `docker compose --env-file .env.dev -f docker-compose.dev.yml stop app`, esperar 30 s,
   `docker compose --env-file .env.dev -f docker-compose.dev.yml start app`; los entrantes se contestan al volver
   (reintento de la cola hasta ~10 min).
3. Restauración: `docker compose --env-file .env.dev -f docker-compose.dev.yml exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -t wa_qr_auth' > scratch/wa-qr-auth.sql`,
   dejar pasar una hora (o mensajes nuevos) y restaurar esa copia en `wa_qr_auth` (truncate y `psql`): anotar acá si
   las claves de Signal viejas descifran y la sesión reconecta o queda `store_unreadable`.
4. Desvincular el celular real por `PATCH /api/v1/whatsapp/accounts/{id}` con `{"active": false}` (y por
   `POST /accounts/{id}/deactivate`): el sidecar recibe el `DELETE`, el celular deja de estar vinculado y la cuenta
   queda inactiva con `disconnected`/`account_deactivated`; con la cuenta inactiva, `renew` y `pairing-code` dan 409
   `account_inactive`.
5. Reconexión (C1): con la sesión real vinculada, `docker compose --env-file .env.dev -f docker-compose.dev.yml stop db`
   ~90 s y después `start db`: la cuenta pasa a `disconnected` con `connection_lost` emitido una sola vez y vuelve a
   `connected` sin reescanear. Si el número de prueba recibe de un contacto con LID, anotar acá que el `from` es el
   teléfono y no los dígitos del LID.

### Estado de la prueba punta a punta

- **Verificado en local con puppeteer headless** (`http://192.168.1.99:8211`, entrando como el cliente Atentina en
  soporte): botón visible, modal con aviso, elección de agente y nombre, alta 201, QR PNG visible en el modal,
  polling cada 2 s (4 `GET /accounts/{id}/qr` en 5 s), pestaña **Con código** con su campo de teléfono, fila en la
  tabla con **No oficial** y estado Pendiente, menú con **Ver QR** y sin plantillas/registro. Sin errores de JS ni
  respuestas 4xx/5xx (salvo el 401 inicial de `/auth/me` antes del login).
- **Verificado con celular real (15-dic-2026, número de prueba vinculado con el agente asignado, PoC con carpeta):**
  escaneo del QR y `connected`, texto entrante contestado por el agente (visibles en Conversaciones/Mensajes),
  reinicio del sidecar (`make dev-restart S=wa-qr`) con la sesión viva: los mensajes siguen entrando y contestándose
  sin reescanear, y desvincular desde el celular deja la cuenta `disconnected`/`logged_out` en la UI (con el store
  borra las filas de `wa_qr_auth`; falta repetir con la sesión real).
  Una desvinculación desde el celular dejó la cuenta trabada en `connected` cuando el evento se perdió por un reinicio
  de `app`; el `GET /accounts/{id}/qr` la resincroniza (404 de sesión → `disconnected`/`session_not_found`).
- **Verificado sin número real (15-dic-2026, store en Postgres):** `make wa-qr-test` (34 tests); en desarrollo con un
  proyecto aislado y la base migrada a 0076: `make dev-wa-qr-up` crea el rol y levanta el sidecar, `GET /health` da
  200 sin token, sesión sin token da 401, `wa_qr` solo tiene permisos en `wa_qr_auth` (`permission denied` en
  `wa_accounts`), el store escribe/lee/borra con el rol y las filas no contienen el teléfono en claro, `SIGTERM` sale
  con código 0, base caída al arrancar reintenta (1 s, 2 s, ...) y vuelve, y `wa_qr_db.sh` es idempotente y sigue
  conectando tras `registros_db.sh` (CONNECT de PUBLIC revocado).
- **Verificado sin número real (15-dic-2026, notas de voz):** `make wa-qr-test` (37 tests) y `tests/test_whatsapp_qr.py`:
  audio entrante servido por `GET /media/{id}` -> STT falso -> `POST /audio` como nota de voz; topes de cantidad,
  vencimiento y tamaño (respuesta fija). Falta la prueba con celular y número desechable.
- **Verificado sin número real (16-dic-2026, C1-C4):** `make wa-qr-test` (50 tests): reconexión con socket inyectado
  (error transitorio, `connection_lost` único, terminales, `start_failed`, `create()` sin duplicar), cola con HTTP
  local (4xx sin reintento, 500/429/servidor caído con reintento), rol `wa_qr` rotando clave por red y LID resuelto y
  sin teléfono. Falta la prueba con celular de la reconexión con la base caída (punto 5 de arriba).

## Desplegar

En server2 (nada de esto toca `agent`: no hace falta `make calls-active`).

1. `.env` (diff enmascarado contra un backup): `WA_QR_TOKEN` (`openssl rand -hex 24`), `WA_QR_STORE_KEY`
   (`openssl rand -base64 32`), `WA_QR_DB_PASSWORD` (`openssl rand -hex 24`, solo letras, números, `_` y `-`),
   `WA_QR_MAX_SESSIONS`, `WA_QR_LINKS_PER_HOUR` y `COMPOSE_PROFILES` con `wa-qr` (o `registros,wa-qr`).
   `WA_QR_ENABLED` sigue en `false`.
2. `make up-app` (migración 0076 y app).
3. `make wa-qr-db`.
4. `make up-wa-qr` (se niega sin `WA_QR_TOKEN`, `WA_QR_STORE_KEY` o `WA_QR_DB_PASSWORD`; corre `wa-qr-db`;
   recrea solo el sidecar).
5. Con D1 resuelto y un plan o cliente con `max_wa_qr_accounts > 0`: `WA_QR_ENABLED=true` y `make up-app`.

Recrear `wa-qr` (`make up-wa-qr` o `make up`) corta las sesiones unos segundos, no llamadas. Volver atrás: primero
desactivar las cuentas QR (logout, `DELETE` de la sesión), después el revert; el downgrade de 0076 borra
`wa_qr_auth` y los celulares siguen mostrando el dispositivo vinculado. Después de restaurar la base, correr
`make wa-qr-db`; nunca dos `wa-qr` con la misma base (`docs/MIGRACION_SERVER.md`). Antes de desplegar: `qa` (nivel 3).

## Pendientes para producción

- Verificar con número desechable el store: vinculación, reinicio/`kill`, `app` caído 30 s y restauración de la tabla
  (comandos en "Pendiente de verificar con número desechable").
- Verificar con número desechable la nota de voz entrante contestada en nota de voz (descarga con `downloadMediaMessage`,
  STT y TTS reales; en simulado y tests ya está cubierto). Imágenes entrantes siguen con respuesta fija.
- Plantillas, derivaciones y campañas por una cuenta QR.
- Medir el RSS con una sesión vinculada y ajustar `mem_limit` y `WA_QR_MAX_SESSIONS` (hoy 512 MiB y 4 son
  provisorios), y `shouldSyncHistoryMessage`/historial.
