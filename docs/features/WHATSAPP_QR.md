# WhatsApp por QR (no oficial)

Conexión de un número de WhatsApp por QR o código de 8 caracteres, con Baileys en un sidecar Node (`wa-qr/`), como
otro `source` de `wa_accounts` (`qr`). **Estado: los mensajes están en producción desde el 19-dic-2026 (plan Interno); las llamadas de voz
están hechas y apagadas** (`WA_QR_CALLS_ENABLED=false`) hasta la prueba con celular. `WA_QR_ENABLED=false` por defecto; el gateway `wa-qr-gw` está en `docker-compose.yml` detrás del perfil
`wa-qr-gw` (apagado por defecto, no arranca con `make up`) y el sidecar corre en el stack del VPS
(`deploy/wa-qr-vps/`, proyecto `waqr`). Es un canal no oficial:
WhatsApp puede bloquear el número sin apelación; usar solo números de prueba (ni el de Atentina ni el de un cliente).

## Riesgos y límites

- Las credenciales de la sesión valen lo que la cuenta de WhatsApp entera. Quedan cifradas con AES-256-GCM en
  `wa_qr_auth` (Postgres, rol `wa_qr`); sin `WA_QR_STORE_KEY` no se descifran y hay que volver a vincular.
- Notas de voz entrantes y salientes sí (OGG/Opus, con `WA_AUDIO_MAX_BYTES`), e imágenes y videos salientes por
  `POST /sessions/{sid}/media` (JPEG/PNG o mp4, con `WA_QR_MEDIA_MAX_BYTES`, default 16 MB); imágenes entrantes siguen
  con respuesta fija. Sin plantillas de Meta ni historial; las campañas, los seguimientos por WhatsApp y el envío por
  API usan texto.
  Un grupo, estado o canal se descarta en el sidecar.
- Los contactos que llegan por LID se resuelven a teléfono (`getPNForLID`) antes de armar el evento: el `wa_id`
  siempre es el teléfono, coincide con `wa_routes`, y si no hay teléfono el mensaje, eco o estado se descarta con un
  aviso sin datos. El mapa de contactos guarda teléfono→jid y las respuestas a un chat LID van al jid original (el
  LID). Los lotes de `messages.upsert`/`messages.update` se procesan en orden de llegada por sesión (`session.inbound`),
  también los que no traen LID; un cierre transitorio no descarta un lote ya recibido (solo una sesión borrada), y si
  la resolución de LID falla el lote se aplica con los LID descartados y su aviso.
- **Áreas con cuenta QR.** Un área usa la cuenta QR con un texto por momento (`whatsapp.template = {"text": "..."}`,
  1 a 1000 caracteres, con las variables de los mensajes del área) en lugar de una plantilla de Meta: al guardar, una
  plantilla en una cuenta QR da 422 (`validate_whatsapp`) y un texto en una cuenta Cloud también. El aviso y la rotación
  salen por el sidecar con `detail.body` en `wa_messages` y `template` nulo en el evento; la forma que no corresponde
  a la cuenta corta con `account_is_qr` o `template_unsupported`. La rotación no tiene botón: la persona la toma
  respondiendo un texto, con la última rotación enviada a su número por esa cuenta sin contestar y todavía vigente.
  `send_limit`, `not_connected`, `channel_unavailable`
  y el plan sin QR (`whatsapp_qr_not_in_plan`) van a `ACCOUNT_REASONS` y cortan la lista sin probar con la siguiente
  persona. El tope del sidecar (100 por hora y 600 por día por sesión, `wa-qr/behavior.mjs`) lo comparten las
  respuestas del agente, los avisos y la API: un área que lo agote deja sin respuesta a quien le conteste, y el riesgo
  de bloqueo es del cliente. El envío por API por QR manda `text` (1 a 4096 caracteres); un 429 del sidecar da 429
  `send_limit`, una sesión no vinculada o un canal no disponible, 503 `channel_unavailable`, y un plan que ya no
  incluye WhatsApp por QR, 403 `whatsapp_qr_not_in_plan` (sin fila `failed`).
- **Campañas y seguimiento por WhatsApp con cuenta QR.** Una campaña de WhatsApp o el `followup` de una de voz usan
  `text` (1 a 1000 caracteres, `{{1}}..{{n}}` seguidas desde 1) en una cuenta QR y `template_name` en una de Meta; la
  forma que no corresponde da 422 al crear y al iniciar (si una fila vieja no coincide, el envío no sale: `not_sent`
  con `template_unsupported`). El plan y el cliente activo se chequean con `service.block_reason` al crear y al
  iniciar campañas o seguimientos (422) y en cada vuelta del sender, que pausa con «Tu plan no incluye WhatsApp por
  QR» (los seguimientos esperan `HOLD_SECONDS`). Salen por el sidecar con el texto renderizado en `detail.body`, tipo
  `template`. Antes de cada tanda el sender cuenta en `wa_messages` los envíos de campaña y seguimiento
  (`detail.purpose` `campana` o `seguimiento`, estados `sent`/`delivered`/`read`) de la cuenta en la última hora y el
  último día: si llega a `WA_QR_CAMPAIGN_PER_HOUR` (60) o `WA_QR_CAMPAIGN_PER_DAY` (400) espera sin pausar, y la
  tanda sale como máximo con lo que queda de reserva (`min(rate_per_minute, reserva horaria, reserva diaria)`); dos
  campañas de la misma cuenta comparten el conteo. La reserva deja lugar para las respuestas del agente, los avisos y
  la API, que comparten el tope del sidecar (100 por hora y 600 por día). `send_limit` (429) y
  `channel_unavailable` (5xx/401) devuelven el contacto a `pending` y esperan un minuto; `not_connected` pausa la
  campaña con «El número de WhatsApp por QR no está vinculado»; un 400, un timeout o una respuesta del sidecar sin id
  dejan ese contacto `failed` sin reintento (el mensaje pudo haber salido), y los seguimientos esperan `HOLD_SECONDS`
  ante un problema de la cuenta o quedan `failed` en esos casos. La respuesta abre la conversación con el texto
  renderizado y la baja por palabra clave funciona.
- `renew` o un desvinculado desde el celular borran las credenciales y generan una vinculación nueva. `app` reinicia
  y pierde los mensajes en debounce como en Cloud API.

## Túnel

El sidecar `wa-qr` corre en un VPS y llega a la base de server2 por un túnel WireGuard entre dos contenedores
gateway (`deploy/wa-qr-gw/`, imagen `waqr-gw`, Alpine fijada por digest con `wireguard-tools`, `iproute2`, nginx
con el módulo `stream` y `su-exec`). La misma imagen sirve a las dos puntas; el rol llega por `WA_QR_GW_ROLE`
(`server2` o `vps`). WireGuard vive dentro del netns de cada gw, no en el host.

- **Direcciones y quién inicia.** `10.77.0.1` es server2 y `10.77.0.2` el VPS (`WA_QR_GW_ADDR_SERVER2`,
  `WA_QR_GW_ADDR_VPS`), cada uno /32 con `AllowedIPs` /32 del peer y ruta /32 por `wg0`. **Inicia server2** con
  `WA_QR_GW_PEER_ENDPOINT` (`IP:puerto` literal, sin DNS) y `persistent-keepalive 25`; el VPS solo escucha en
  `WA_QR_GW_LISTEN_PORT` (default 51820, el único UDP publicado en el VPS). Claves `base64` de 32 bytes
  (`WA_QR_GW_PRIVATE_KEY`, `WA_QR_GW_PEER_PUBLIC_KEY`); `make wa-qr-wg-keys` imprime un par generado en la imagen.
  El entrypoint valida claves y endpoint antes de escribir la privada 0600 en `/run` (tmpfs), la borra tras
  `wg set`, la saca del entorno antes de dejar nginx como PID 1 y nunca imprime claves, token ni DSN en logs.
- **Puertos.**

| Rol | Escucha | Acepta de | Reenvía a | Reglas |
|---|---|---|---|---|
| server2 | `10.77.0.1:8091` (wg0) | `10.77.0.2` | `http://app:8011` | Solo `POST /internal/wa-qr/events`, cuerpo hasta 1 MB; resto 404 |
| server2 | `0.0.0.0:8090` (compose) | red de compose; `deny 10.77.0.0/24` | `http://10.77.0.2:8090` | Cuerpo hasta `max(WA_AUDIO_MAX_BYTES, WA_QR_MEDIA_MAX_BYTES)` + 1 MB, sin buffering de pedido ni respuesta, lectura y envío 60 s |
| server2 | `10.77.0.1:8091` (wg0) | `10.77.0.2` | `http://app:8011` | Además `POST /internal/wa-qr/calls/offer` (oferta de llamada), cuerpo hasta 4 KB, lectura 5 s |
| server2 | `10.77.0.1:8092` (wg0, stream TCP) | solo `10.77.0.2` | `wa-qr-media:8092` | Audio de las llamadas; connect 5 s, `proxy_timeout` 5 min. Sin el puente (perfil `wa-qr-calls` apagado) la conexión se cierra y el gw sigue sano |
| server2 | `10.77.0.1:5432` (wg0, stream TCP) | solo `10.77.0.2` | `db:5432` | Connect 5 s, `proxy_timeout` 1 h |
| vps | `10.77.0.2:8090` (wg0) | solo `10.77.0.1` | `http://wa-qr:8090` | Mismos topes y tiempos que `:8090` de server2 |
| vps | `0.0.0.0:8091` (red link) | red link | `http://10.77.0.1:8091` | Solo `POST /internal/wa-qr/events`, 1 MB; resto 404 |
| vps | `0.0.0.0:8091` (red link) | red link | `http://10.77.0.1:8091` | Además `POST /internal/wa-qr/calls/offer`, 4 KB, connect 3 s, lectura 4 s (el sidecar no reintenta) |
| vps | `0.0.0.0:8092` (red link, stream TCP) | red link | `10.77.0.1:8092` | Audio de las llamadas; connect 5 s, `proxy_timeout` 5 min |
| vps | `0.0.0.0:5432` (red link, stream TCP) | red link | `10.77.0.1:5432` | Connect 5 s, `proxy_timeout` 1 h |
| ambos | `127.0.0.1:8099/health` (loopback) | local | (local) | 200 si `wg0` está armada y nginx corre, haya handshake o no; si no 503 con el motivo (`reason`) |

- **Upstreams y headers.** Los nombres (`app`, `db`, `wa-qr`) se resuelven con `resolver 127.0.0.11` y variable en
  `proxy_pass`: el gw arranca aunque todavía no resuelvan. nginx no agrega `cf-connecting-ip` (la app responde 404
  a eventos con ese header).
- **Aislamiento.** `allow`/`deny` por IP del túnel, `deny 10.77.0.0/24` en el `:8090` de server2 y `:5432` sin
  publicar. `ip_forward=0` y `conf/all/forwarding=0` (sysctls del contenedor; el entrypoint además intenta forzarlos
  en su netns y no arma `wg0` si no quedan en 0) y WireGuard descarta destinos fuera de `AllowedIPs` del peer.
  Contenedor `read_only: true` con tmpfs `/run`, `/tmp` y `/var/lib/nginx`, `cap_drop: [ALL]` más `NET_ADMIN`,
  `SETUID` y `SETGID`, `no-new-privileges`, 64m y 64 pids.
- **Fallas y módulo del kernel.** Si no puede armar `wg0` (clave o endpoint inválidos, forwarding activo, módulo
  `wireguard` ausente), el entrypoint loguea el motivo (código sin valores), nginx sirve 503 en `/health` con un
  servidor mínimo y reintenta cada 30 s sin salir; el contenedor queda vivo. El módulo se carga en el host, no desde
  el contenedor: `modprobe wireguard` al instante y `wireguard` en `/etc/modules-load.d/` para cada arranque. Prueba
  aislada del gw (red Docker temporal, limpia todo al terminar): `make wa-qr-gw-test`.

## Modelo de datos y transporte

Migración 0076: `wa_qr_auth(session_id String(32), kind String(32), key_id String(255), value bytea, updated_at)` con
PK `(session_id, kind, key_id)`, para el store cifrado de credenciales de Baileys y contactos (`kind=contact`) del
sidecar; `tiers.max_wa_qr_accounts` (`Integer`, nullable, `server_default 0`: ningún plan lo incluye).
`wa_accounts.source` no tiene CHECK y guarda `qr` (además de `manual`, `embedded_signup`, `coexistence`, `own_app`).
`phone_number_id` = `qr` + 30 hex al azar: es único y es también el `sid` (id de la sesión en el sidecar).
`waba_id` y `display_phone_number` quedan vacíos hasta conectar; `status` usa `pending` (esperando QR),
`connected` y `disconnected`; `status_reason` muestra `wa_qr_unavailable`, `numero_ya_conectado`, `logged_out`,
`qr_timeout`, `store_unreadable`, etc.

- `AccountInfo.source` elige el canal (`WhatsAppService._channel`, `app/whatsapp/channel.py`): `QrChannel` para `qr`
  y `CloudChannel` (`GraphClient`) para el resto. El `Channel` tiene capacidades (`templates`, `quick_reply`,
  `window_24h`: Cloud las tiene, QR ninguna), envía texto, nota de voz, imagen o video (`send_media`) y plantilla,
  marca leído, baja un audio (`fetch_audio`) y clasifica una falla de la cuenta (`account_reason`: `token_rejected`
  en Cloud; en QR `send_limit`, `not_connected` o `channel_unavailable`). `service.recipient` queda re-exportado
  desde `channel`.
- `QrClient` (`app/whatsapp/qr.py`) es el cliente HTTP del sidecar: `send_text`, `send_audio(bytes)` (`POST /audio`
  con el OGG/Opus directo), `send_media(bytes, kind, mime, caption)` (`POST /media` con el cuerpo crudo, el pie en
  `X-Wa-Caption` base64url UTF-8 y también en la query `caption` durante una versión de transición, recortado a
  1024 unidades UTF-16 y timeout de 60 s),
  `download(media_id, max_bytes)` (`GET /media/{id}`, corta en `max_bytes`, `MediaTooLarge`), `mark_read` y
  la sesión. No simula respuestas de Meta: el wamid lo arma `QrChannel`.
- `recipient()` (quita el 9 de Argentina) se aplica en `CloudChannel`; `QrChannel` manda el `wa_id` tal cual:
  WhatsApp Web usa el jid original.
- `wamid` de una cuenta QR: `<phone_number_id>:<id de WhatsApp>`, armado por el backend al entrar (mensaje, eco,
  status) y al salir (`QrChannel.send_text`, `QrChannel.send_voice_note`, `QrChannel.send_media`). Los id de Baileys
  no son únicos entre cuentas y `wa_messages.wamid` es único. `QrChannel.mark_read` quita el prefijo antes de pedir
  `read` al sidecar.

## Ciclo de vida, coexistencia y bloqueos

- **Desactivar y reactivar.** `POST /accounts/{id}/deactivate` y `PATCH /accounts/{id}` con `active=false` usan
  `qr.deactivate`: la cuenta queda inactiva y `disconnected` con `account_deactivated`, se commitea y se pide el
  `DELETE` al sidecar (si no responde, solo se loguea). Para `renew` y `pairing-code`, `qr.ensure_linkable` rechaza:
  cuenta inactiva 409 `account_inactive`; cliente inactivo 409 `client_inactive`; plan sin WhatsApp 429
  `whatsapp_not_in_plan`; plan sin QR 429 `whatsapp_qr_not_in_plan`. `PATCH active=true` de una cuenta QR pasa por
  `qr.ensure_linkable` (409 `client_inactive`) y `limits.check_wa_qr` (429 `whatsapp_not_in_plan` si el plan no
  incluye WhatsApp, o de cupo/tope global), y la deja `disconnected` hasta volver a vincular; no crea la sesión en el
  sidecar.
- **Archivar.** `POST /accounts/{id}/archive` ([WHATSAPP.md](WHATSAPP.md#archivar-un-número)) deja la cuenta
  `disconnected`/`account_archived` y pide el `DELETE` de la sesión al sidecar con `qr.close_later` (logout y borrado de
  `wa_qr_auth`). Libera el cupo `max_wa_qr_accounts` y el número; una cuenta nueva usa otro `sid`. Si el sidecar no
  responde, el próximo evento `connection` de esa sesión no encuentra cuenta y vuelve a pedir el cierre.
- **Campos.** En una cuenta QR, `PATCH` de campos fuera de `CLIENT_PATCH_FIELDS` (`display_phone_number`,
  `access_token`) da 409 `account_is_qr`; agente, nombre, atención, `show_owner_messages` y `active` se editan.
- **Cliente o plan que deja de admitirla.** `service.block_reason` (lo usan `_why_ignore`, el sender de campañas,
  `template_for`, `check_start_template` y `api_send.check_account`) devuelve `cliente inactivo`, `plan sin WhatsApp`
  o `plan sin WhatsApp por QR` (`max_wa_qr_accounts=0`). `GET /accounts/{id}/qr` de una cuenta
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
- **Bloqueado.** `handoff.validate_whatsapp` acepta una cuenta QR con textos por momento y rechaza una plantilla de
  Meta en ella (422 `whatsapp.<clave>`). `signup.list_templates` da 409 `account_is_qr` antes de armar el cliente de
  Graph: bloquea `templates_or_none` (validar plantillas de un área de Meta).
  `CampaignSender` y `team_notify` envían por el sidecar con `QrChannel`; una campaña de plantilla en una cuenta QR
  (o de texto en una de Meta) no sale: `not_sent` con `reason=template_unsupported` (y el contacto/campaña con ese
  error) sin marcarla `token_invalid`. Las campañas usan `_get_sender` (con QR, `_get`; con Meta, `_get_managed`). El
  envío por API por QR (`api_send.py`) acepta la cuenta sin token y manda `text`; `template` en una QR y `text` en una
  de Meta dan 422 `template_not_supported` / `text_not_supported`; `check_account` solo exige token propio en Meta.

## Contrato del sidecar

La app lo llama en `http://wa-qr-gw:8090` (red de compose de server2; el gw lo reenvía por el túnel al sidecar, que
en el VPS escucha en `http://wa-qr:8090`, red `link`), con `Authorization: Bearer $WA_QR_TOKEN` en todo salvo
`GET /health`. `sid` valida `^qr[0-9a-f]{30}$`.

| Pedido | Respuesta |
|---|---|
| `GET /health` | 200 `{status: "ok"}`, sin token ni datos (healthcheck) |
| `POST /sessions/{sid}` | Crea o reanuda (idempotente). 202 `{status}` |
| `GET /sessions/{sid}` | `{status: starting\|qr\|connected\|disconnected, qr_png, pairing_code, phone, reason}`; 404 si no existe |
| `POST /sessions/{sid}/pairing-code {phone}` | `{code}`; 409 si no está en `qr` |
| `POST /sessions/{sid}/messages {to, text}` | `{id}`; 409 `not_connected`, 429 `send_limit` |
| `GET /sessions/{sid}/media/{id}` | Bytes del audio entrante (Content-Type del mensaje, `downloadMediaMessage`), cortados en `WA_AUDIO_MAX_BYTES`; 404 `media_not_found` si venció o no está, 409 `not_connected`, 413 `media_too_large` |
| `POST /sessions/{sid}/audio?to=<wa_id>&voice=1\|0` | Cuerpo crudo OGG/Opus (tope `WA_AUDIO_MAX_BYTES`, no los 64 KB del JSON); `{id}`; 409 `not_connected`, 413 `audio_too_large`, 429 `send_limit`, 400 sin `to` o cuerpo vacío |
| `POST /sessions/{sid}/media?to=<wa_id>&type=image\|video` | Cuerpo crudo con `Content-Type` `image/jpeg`, `image/png` o `video/mp4` (tope `WA_QR_MEDIA_MAX_BYTES`); pie en `X-Wa-Caption` (base64url UTF-8, hasta 1024 unidades UTF-16) o en la query `caption`; si vienen los dos, gana el header (`QrClient` manda ambos durante una versión de transición); `{id}`; 409 `not_connected`, 413 `media_too_large`, 429 `send_limit`, 400 parámetros, tipo o caption inválidos o cuerpo vacío |
| `POST /sessions/{sid}/read {id}` | 204 enseguida; la lectura sale tras un azar y un envío al chat la adelanta |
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
  -> `channel.fetch_audio` (en QR, `GET /media/{id}` por `QrClient.download`) -> STT -> turno (nota de voz) -> TTS ->
  `QrChannel.send_voice_note` (`POST /audio` con cuerpo OGG/Opus). Si el audio pasa el tope, `QrClient.download`
  levanta `MediaTooLarge` y sale la respuesta fija `wa_audio_too_long_reply`; si la descarga falla (p. ej. el sidecar
  ya no lo tiene), `wa_audio_error_reply`.
- `POST /audio` usa `readBinary` con tope propio (`WA_AUDIO_MAX_BYTES`): no comparte los 64 KB de `readJson`. Manda nota
  de voz (`ptt: true` con `voice=1`, default) o audio común (`voice=0`). `QrChannel.send_voice_note` manda los bytes del
  OGG directo a `POST /audio`, sin subida previa.
- `POST /media` usa `readBinary` con tope propio (`WA_QR_MEDIA_MAX_BYTES`, default 16 MB) y código `media_too_large`:
  valida `type` (`image` o `video`), que `Content-Type` sea `image/jpeg`, `image/png` o `video/mp4` acorde, y caption
  de hasta 1024 unidades UTF-16 (el largo de string JS que cuenta Baileys, no code points): `QrClient` recorta a ese
  tope sin partir pares surogados y lo manda en `X-Wa-Caption` como base64url UTF-8 (máximo ~4 KB de header, dentro
  del buffer de 8 KB de nginx) y, durante una versión de transición, también en la query `caption` (un sidecar viejo
  solo lee la query); si llegan las dos, el sidecar usa el header. Toma cupo del tope por sesión, manda presencia
  `composing` con demora fija de 400 ms (`MEDIA_SEND_DELAY_MS`, si el escribiendo está activo) y el driver llama
  `sock.sendMessage` con `{image|video: bytes, caption, mimetype}`.
- **Imágenes y videos salientes de la respuesta:** los medios de las herramientas (`conversation_media`) van
  después del texto o la nota de voz, uno por mensaje; `QrChannel.send_media` llama a `QrClient.send_media`
  (`POST /sessions/{sid}/media?to=&type=image|video` con `X-Wa-Caption` y la query `caption` de transición, cuerpo
  crudo y timeout de 60 s). Cada medio
  consume cupo del tope por sesión (100/h, 600/día). Un 429, 409, 413 o 502 del sidecar queda como fila
  `image`/`video` `failed` en `wa_messages` y `conversation_media` `fallido`, sin cortar los medios siguientes ni
  cambiar `answered` (ver [WHATSAPP.md](WHATSAPP.md#imágenes-y-videos-de-respuesta)).

## Store cifrado, cola de eventos y caídas

- **Store (`wa-qr/src/store.mjs`, `crypto.mjs`).** Baileys guarda `creds` (`kind=creds`, `key_id=creds`) y las claves
  de Signal (`kind=<tipo de Baileys>`, `key_id=<id>`) en `wa_qr_auth`; los contactos van en `kind=contact`
  (`key_id=<waId>`). Cada valor es JSON de Baileys (`BufferJSON`) cifrado con AES-256-GCM, nonce al azar y dato
  asociado `session_id|kind|key_id`: un blob movido a otra sesión, tipo o id no descifra. Las claves salen de
  `WA_QR_STORE_KEY` (32 bytes en base64 separados por coma): la primera cifra, todas descifran; el valor cifrado lleva
  la huella de la clave que lo cifró. `keys.set` va en una transacción y las escrituras de una sesión se serializan;
  la lectura usa `makeCacheableSignalKeyStore`. Nada de la sesión queda en el disco del sidecar (sin
  `useMultiFileAuthState`, sin `jids.json`, sin volumen `dev_wa_qr`).
- **Base y rol.** El store sigue en la base de server2: el sidecar del VPS conecta por el túnel con
  `WA_QR_DB_DSN` (`postgresql://wa_qr:<clave>@gw:5432/<base>` en `deploy/wa-qr-vps/docker-compose.yml`) y el rol
  `wa_qr` (`make wa-qr-db`, idempotente): `CONNECT` en la base principal, `USAGE` en `public` y
  SELECT/INSERT/UPDATE/DELETE solo en `wa_qr_auth`. Es compatible con `registros_db.sh`, que quita el `CONNECT` de
  `PUBLIC`, porque el rol tiene `GRANT CONNECT` propio. `make wa-qr-db` toma siempre `WA_QR_DB_PASSWORD` por stdin y
  actualiza la clave del rol (`ALTER ROLE`), así que rotarla es cambiar `.env` en server2 y en `~/waqr/.env`, correr
  `make wa-qr-db` y reiniciar el sidecar del VPS (recrear el gw no corta llamadas). Si el sidecar arranca con la
  clave vieja, `waitForDb` loguea el rechazo `28P01` sin mostrarla. La tabla va en el backup de la base y el rol no:
  después de restaurar hay que correr `make wa-qr-db`. `WA_QR_STORE_KEY` vive solo en el `.env` del VPS
  (`~/waqr/.env`); no está en el compose ni en el `.env` de server2.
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
| `GET /config` | Suma `qr: bool` (`WA_QR_ENABLED`), `qr_calls: bool` (llamadas habilitadas, [Llamadas](#llamadas)), `qr_risk_url` (la versión vigente exacta del aviso) y `qr_risk_statement` (el texto de la casilla) |

`whatsapp.py` además: `_get_managed` responde 409 `account_is_qr` en una cuenta QR (registro, refresh y plantillas);
`_get_sender` (campañas) usa `_get` con una QR y `_get_managed` con una de Meta;
`PATCH /accounts/{id}` da 409 `account_is_qr` en sus campos de admin (también por MCP `update_whatsapp_account`),
`answer_calls` solo en una cuenta QR (409 `account_is_not_qr`; con las llamadas apagadas, `true` da 409 `calls_disabled` y `false` pasa),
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

**Uso (UI).** Con `config.qr_calls` (`WA_QR_CALLS_ENABLED=true`), el Admin del cliente ve en el menú de la cuenta QR
**Llamadas** (`QrCallsModal`): el interruptor **Atender llamadas** manda `PATCH {answer_calls}`. El texto avisa que las
llamadas que el agente no atiende siguen sonando en el celular y que las atendidas gastan minutos entrantes. En la
lista de conversaciones y en el detalle, `via = "whatsapp_qr"` muestra la insignia **WhatsApp (QR)**; los motivos `wa_*`,
`wa_qr_busy`, `wa_qr_capacity` y `blocked_number` se traducen en `web/src/lib/labels.ts` (`CALL_END_REASON`).

**Reportes.** Son llamadas `entrante` sin número de la plataforma (`phone_number_id` nulo): suman en los totales de
consultas, minutos y entrantes, pero no aparecen en "por línea" (`by_line` une con los números de la plataforma) ni en el filtro
por línea de Reportes.

## Flujo de un mensaje

1. Un texto entrante llega al sidecar como `message`; `/internal/wa-qr/events` lo traduce a `messages` con
   `id = <sid>:<id>` y `metadata.phone_number_id = sid`, y llama a `WhatsAppService.handle_payload`.
2. El service hace dedupe por wamid, debounce, hilo, ruteo, modo `owner`, LLM (falso en tests) y responde por
   `QrChannel.send_text` (`POST /sessions/{sid}/messages {to, text}`). El wamid saliente es `<sid>:<id>`.
   Un audio entra como `message_type: audio` (sin texto), el sidecar guarda el mensaje 10 min/100 por sesión, el
   payload lleva `audio.id`, `service.py` lo baja por `channel.fetch_audio` (`GET /sessions/{sid}/media/{id}`), lo
   transcribe y, en mirror, la respuesta sale por TTS -> `QrChannel.send_voice_note` (`POST /sessions/{sid}/audio`).
   Si no se puede bajar o transcribir, respuesta fija en texto. Las imágenes siguen con respuesta fija. Si la
   respuesta trae medios de una herramienta, van después del texto o el audio con `QrChannel.send_media`
   (`POST /sessions/{sid}/media`), uno por mensaje.
3. El eco del dueño (`echo`) entra al hilo como assistant "Dueño" si hay un hilo abierto; los `status` avanzan
   `sent → delivered → read`. El sidecar solo emite `status` de mensajes `fromMe` y fuera del chat propio; la app
   ignora un `status` de wamid `qr…:` sin fila (no crea filas `other` huérfanas).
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

## Comportamiento

- **Dispositivo.** `WA_QR_BROWSER` (default `Chrome`) se usa en `Browsers.macOS(...)`. No se manda `available`
  (`markOnlineOnConnect: false`); falta verificar con celular si el "escribiendo" se ve igual.
- **Escribiendo/grabando.** En `sendText` manda `composing` y espera
  `clamp(largo × WA_QR_TYPING_MS_PER_CHAR, WA_QR_TYPING_MIN_MS, WA_QR_TYPING_MAX_MS)` (techo duro 5000 ms); en audio
  manda `recording` y espera con la duración estimada `bytes/3` ms × 0,5 (mismo clamp); en `sendMedia` manda
  `composing` con 400 ms fijos. Después envía y manda `paused` cuando terminan los envíos en curso de ese chat.
  `WA_QR_TYPING_MAX_MS=0` apaga la presencia y la espera. Si la presencia falla, el envío sigue;
  si la sesión se desconecta durante la espera, responde 409 `not_connected`.
- **Lectura.** `POST /read` responde 204 enseguida y la lectura sale tras un azar entre
  `WA_QR_READ_DELAY_MIN_MS` y `WA_QR_READ_DELAY_MAX_MS`; un envío a ese chat la adelanta, también cuando el chat
  llegó por LID (`session.jids`). Los timers se cancelan al cerrar, borrar o apagar la sesión.
- **Reconexión.** La espera de reconexión se multiplica por un azar en [0,5; 1,5]; `connection_lost` sigue siendo
  único. En `resume()`, cada sesión arranca tras un azar en [0, `WA_QR_RESUME_SPREAD_MS`] con
  `session.reconnectTimer`, que cancelan `remove`, `shutdown` y `create` (este último la arranca ya).
- **Versión de WhatsApp Web.** Se pide con `fetchLatestWaWebVersion` y `AbortSignal.timeout(5000)` al arrancar (en
  paralelo con `waitForDb`) y cada 12 h, y se usa en los sockets nuevos. Solo se acepta `[2, 3000, n]` con `n` ≥ la
  fija de Baileys; si no, queda la fija. `WA_QR_FETCH_WA_VERSION=false` lo apaga. No se usa
  `fetchLatestBaileysVersion`, que pide a GitHub.
- **Tope por sesión.** Ventanas móviles de 1 h y 24 h, en memoria: `WA_QR_SENDS_PER_HOUR` (default 100, sin medir) y
  `WA_QR_SENDS_PER_DAY` (default 600, sin medir); 0 = sin tope. Excedido, `/messages`, `/audio` y `/media` responden
  429 `send_limit`: el envío por API da 429 `send_limit` sin fila, las campañas devuelven el contacto a `pending` y
  esperan, los avisos quedan `failed` y cortan la lista, y la respuesta del agente queda `failed` sin reintento. Un
  envío que falla (409 o 502) devuelve el cupo.

## Llamadas

El agente de la cuenta atiende las llamadas de voz de WhatsApp al número vinculado, por el mismo camino que las demás
(room, worker, registro, análisis, minutos). **Estado: la app (decisión, registro, minutos, `call_end`), el puente `wa-qr-media` y el
sidecar (`wa-qr/src/calls.mjs`) están hechos y probados sin celular; falta la prueba con celular (T7).** Con `WA_QR_CALLS_ENABLED=false` (default)
no corre nada nuevo: la oferta da 404, `call_end` se descarta sin tocar la base, `PATCH answer_calls=true` da 409
`calls_disabled` y `GET /config` trae `qr_calls=false`.

**Modelo (0081).** `wa_accounts.answer_calls` (bool, default false) y `call_logs.wa_account_id` (FK `SET NULL`, con
índice). La API las expone como `answer_calls` (`WaAccountOut`, `PATCH`, también por el MCP `update_whatsapp_account`) y
`via: "whatsapp_qr"` en las llamadas (lista y detalle). Sin modo nuevo: es `entrante`, y cuenta en minutos y reportes.

**Contrato A, oferta.** `POST /internal/wa-qr/calls/offer` (Bearer `WA_QR_TOKEN`; 404 sin `WA_QR_ENABLED`,
`WA_QR_CALLS_ENABLED`, sin token o con `cf-connecting-ip`; 400 con el cuerpo mal formado). Cuerpo `{session_id, call_id,
from, is_video, is_group}`. Respuesta 200 `{action: "accept", conversation_id, room, token, livekit_url, max_seconds}` o
`{action: "ignore", reason}`. La cuenta sale de `session_id` en la base (`calls.start_wa_qr`): el cliente, el agente
(`wa_routes` o el de la cuenta), los bloqueados y los minutos son los de ese cliente. El token de LiveKit sirve solo
para esa room (identidad `wa-<conversation_id[:8]>`, TTL = espera + duración + 60 s). Metadata del worker: `{conversation_id,
wa_qr: true, caller, join_timeout_seconds, max_duration_seconds, handoff}`, nunca `phone` (con `phone` el worker marca por SIP).

`ignore` sin registro (la llamada sigue sonando en el celular): `no_account` (sin cuenta QR viva con esa sesión),
`group`, `video`, `account_inactive`, `disconnected`, `attendance_owner`, `answer_calls_off`, `blocked_by_plan`,
`agent_unavailable` y `dispatch_failed` (la llamada queda `fallida`). `ignore` con la llamada `rechazada` y su motivo en
`ended_reason`: `blocked_number`, `concurrency_limit` y `inbound_minutes`/`calls_per_*` (los de `quota.admit`),
`wa_qr_busy` (1 llamada activa por cuenta) y `wa_qr_capacity` (`WA_QR_MAX_CALLS` activas en total). La reserva usa el lock
del cliente de `quota.admit` y, en la misma transacción, un `pg_advisory_xact_lock` para el tope global (el lock del
cliente no ordena clientes distintos); las activas se cuentan con el mismo vencimiento que `busy_channels`.
`busy_channels` no cuenta las QR: no usan canal de Anura (sí cuentan en la concurrencia del plan).

**Contrato B, fin sin conexión.** Evento `{session_id, type: "call_end", conversation_id, reason}` por
`/internal/wa-qr/events` (no pasa por `handle_payload`). `reason`: `missed`, `ended_elsewhere`, `accept_failed`,
`not_active`, `bridge_failed` o `shutdown`. Si la llamada es de una cuenta de esa sesión y sigue `pendiente` o `sonando`,
queda `fallida` con `ended_reason = wa_<reason>` y se cierra la room; es idempotente y no toca una `en_curso`, de otra
sesión ni con otro motivo. Siempre 204.

**Contrato C, puente `wa-qr-media`** (`app/wa_qr_media/`, imagen de `app`, aiohttp, `:8092`). El sidecar abre
`ws://gw:8092/calls/{conversation_id}` con Bearer `WA_QR_MEDIA_TOKEN` y manda `{livekit_url, room, token}`; el puente entra
a la room como la persona (`rtc.AudioSource` y `rtc.AudioStream` a 16 kHz mono), contesta `{"type":"ready"}` y pasa
binarios s16le de 60 ms en los dos sentidos: hacia el sidecar un cuadro cada 60 ms (el player del sidecar no escribe
silencio, así que el puente lo manda), con cola de 3 cuadros que descarta el más viejo; hacia LiveKit, cola de 300 ms.
Cierres: 1000 normal, 1001 apagado del puente, 4001 Bearer inválido, 4002 primer frame inválido, no pudo entrar en 10 s,
`livekit_url` distinta de `LIVEKIT_URL` o más de 4 llamadas (el puente no arranca sin `LIVEKIT_URL`), 4003 room cerrada o salió el agente. Endurecido: no importa
`app.config`, sin `env_file`, base ni clave de LiveKit (el token llega por llamada y sirve solo para su room), `read_only`,
`cap_drop: ALL`. Medido en el prototipo (24-dic-2026): RSS 56 MB con 1 llamada y 60 MB con 2, CPU 6 % y 10-16 % de 1 vCPU;
`mem_limit: 192m` y `cpus: 1.0` en el compose. Retardo que suma: ~40 ms hacia el agente y ~120 ms hacia el sidecar, más
2 x 33 ms de RTT del túnel. Tests: `make wa-qr-media-test` (LiveKit de desarrollo, rooms `qa-wa-media-*`) y
`make wa-qr-gw-test` (rutas del gw).

**Sidecar** (`wa-qr/src/calls.mjs`). Con `WA_QR_CALLS_ENABLED=true` y `WA_QR_MEDIA_TOKEN`, `openSocket` importa `baileys-voip`
(0.1.3 exacta) y crea un manager por socket (`createCallManager(sock, {dialRelay: createNodeDatachannelDialer()})`, con `node-datachannel` 0.33.7 exacta),
que se destruye con el socket. Una sesión por QR es un companion tipo WhatsApp Web: su relay habla DTLS + SCTP + data channel (ICE ufrag = `auth_token`), así que el dialer UDP (`createUdpDialer`, solo para identidad Android) no sirve: medido en producción el 26-dic-2026, el canal al relay no abría y a los 10 s la llamada caía (`call media failed`). El binario musl de `node-datachannel` (imagen `node:22-alpine`) enlaza OpenSSL 1.1.1w (issue #463 de node-datachannel): riesgo aceptado. Un error de medios o un cierre antes de `Active` sin aviso del manager (`missed`, `endedElsewhere`) encola `call_end` `not_active` (o `accept_failed` si falla el `accept`), no `missed`; el log lleva el mensaje de la librería, sin teléfonos. Apagado (default), o prendido sin token, no se importa la librería ni se crea el manager: la
llamada suena en el celular como siempre. Ciclo de una oferta, todo con `try/catch` (un fallo corta esa llamada, nunca el
proceso; sin `reject()`, que cortaría en todos los dispositivos):
1. `from`: `callerPn` o, con un LID, `resolvePn` (tope 2 s); sin teléfono, no hace nada. Contrato A con 4 s de tope; cualquier
   fallo o `ignore` deja sonar el celular.
2. `accept` -> `offer.accept()` -> `Active` en 30 s -> recién ahí WebSocket a `ws://<host de APP_URL>:8092/calls/{conversation_id}`
   (Bearer `WA_QR_MEDIA_TOKEN`, primer frame `{livekit_url, room, token}`) y espera `ready` (15 s).
3. Audio: de quien llama (`call.receiver.subscribe()`) al puente, descartando si el WebSocket acumula más de 8 cuadros; del
   puente al player (`createAudioPlayer` + `createAudioResource` raw) con búfer de 3 cuadros que descarta el más viejo; el
   player no escribe silencio, lo manda el puente.
4. Fin. Antes de conectar: `missed`/`endedElsewhere` (también durante la oferta o el `accept`), `accept` fallido, sin `Active` o puente
   que no contesta encolan `call_end` (`missed`, `ended_elsewhere`, `accept_failed`, `not_active`, `bridge_failed`) y cuelga. Con
   la llamada viva: cuelga quien llama -> cierra el WebSocket (1000) y el worker corta por la salida del participante; cierre
   4003 del puente -> `call.hangup()`; otro cierre o caída -> `hangup` y `bridge_failed`; corte propio a `max_seconds` + 30 s.
5. SIGTERM: primero las llamadas (`hangup` y `call_end shutdown`, que la cola entrega antes de salir), después las sesiones.
Logs sin teléfonos, ids de WhatsApp ni audio. Tests: `make wa-qr-test` (`wa-qr/test/calls.test.mjs`: la oferta se guiona en el
borde de `baileys-voip`; app y puente son servidores locales reales). Medido el 24-dic-2026 con el puente real y el LiveKit de
desarrollo (agente falso, `baileys-voip` falso): 98 de ~100 cuadros llegan en 6 s, 99 suben y borrar la room cuelga la llamada (4003).
Sin comprobar hasta T7: oferta real, códec, relay por data channel desde el VPS, CPU de una llamada real y reconexión 515 en plena llamada.

**Perfil y operación.** El servicio `wa-qr-media` tiene perfil `wa-qr-calls`, fuera de `COMPOSE_PROFILES`: no lo levantan
`make up`, `up-wa-qr-gw` ni `boot.sh` salvo con `WA_QR_CALLS_ENABLED=true`, y con el flag apagado el gw recibe la oferta
en un 404 y `:8092` en un upstream que no resuelve. `make up-wa-qr-media` lo levanta (exige el flag y `WA_QR_MEDIA_TOKEN`).
Recrear el puente, un gw o el sidecar corta las llamadas QR en curso: `up-wa-qr-gw`, `up-wa-qr-media` y `wa-qr-vps-deploy`
se niegan si `make wa-qr-calls-active` ve alguna (ventana `CALL_MAX_DURATION_SECONDS` + 600 s, la de `busy_channels`; `FORCE=1` lo saltea). Los límites del `wa-qr` del VPS y
`WA_QR_MAX_CALLS=1` son provisorios hasta medir una llamada real (T7).

**Config.** `WA_QR_CALLS_ENABLED` (false), `WA_QR_MEDIA_TOKEN` (el mismo en server2 y en `~/waqr/.env`), `WA_QR_MAX_CALLS` (1, sin medir) y `WA_QR_CALL_JOIN_SECONDS` (45, lo que
espera el worker al puente).

## Configuración

En server2 (`.env`): `WA_QR_ENABLED` (false), `WA_QR_URL` (`http://wa-qr-gw:8090`), `WA_QR_TOKEN` (vacíos = el
endpoint interno da 404), `WA_QR_DB_PASSWORD`, `WA_QR_MAX_SESSIONS` (default 4, sin medir), `WA_QR_LINKS_PER_HOUR`
(default 10, sin medir), el par WireGuard propio `WA_QR_WG_PRIVATE_KEY`, la pública del VPS
`WA_QR_VPS_WG_PUBLIC_KEY`, el endpoint `WA_QR_VPS_ENDPOINT` (`IP:puerto` del VPS) y, para los targets del VPS,
`WA_QR_VPS_SSH` y `WA_QR_VPS_SSH_KEY`, y opcional `WA_QR_MEDIA_MAX_BYTES` (default 16 MB, para el gateway). En el `.env` del VPS (`deploy/wa-qr-vps/.env.example`): `WA_QR_TOKEN` y
`WA_QR_DB_PASSWORD` (los mismos de server2), `WA_QR_DB_NAME`, `WA_QR_STORE_KEY` (32 bytes en base64, lista con coma
para rotar), `WA_QR_VPS_WG_PRIVATE_KEY`, `WA_QR_WG_PUBLIC_KEY`, `WA_QR_WG_PORT` (default 51820),
`WA_AUDIO_MAX_BYTES` y `WA_QR_MEDIA_MAX_BYTES` (default 16 MB). El sidecar recibe además `WA_QR_DB_DSN` (`postgresql://wa_qr:<clave>@gw:5432/<base>`, armado
por `deploy/wa-qr-vps/docker-compose.yml`) y `APP_URL` (`http://gw:8091`), y lee `WA_AUDIO_MAX_BYTES` (default 4 MB,
el mismo de la app y del gw) para el tope de bajada y de cuerpo de `POST /audio`, y `WA_QR_MEDIA_MAX_BYTES` (default
16 MB) para el cuerpo de `POST /media`. El gw toma el cuerpo de `:8090` como `max(WA_AUDIO_MAX_BYTES,
WA_QR_MEDIA_MAX_BYTES)` + 1 MB. Variables opcionales del sidecar:
`WA_QR_BROWSER` (`Chrome`), `WA_QR_TYPING_MS_PER_CHAR` (`20`), `WA_QR_TYPING_MIN_MS` (`400`), `WA_QR_TYPING_MAX_MS`
(`2000`, techo 5000, 0 apaga), `WA_QR_READ_DELAY_MIN_MS` (`300`), `WA_QR_READ_DELAY_MAX_MS` (`1500`),
`WA_QR_RESUME_SPREAD_MS` (`15000`), `WA_QR_FETCH_WA_VERSION` (`true`; `false` apaga el pedido de versión),
`WA_QR_SENDS_PER_HOUR` (`100`, sin medir, 0 sin tope) y `WA_QR_SENDS_PER_DAY` (`600`, sin medir, 0 sin tope). En
desarrollo `scripts/dev_env.sh` genera los dos pares WireGuard, el token, la store key y la clave del rol al crear
un `.env.dev` nuevo: lo de server2 en `.env.dev` y lo del VPS local en `deploy/wa-qr-vps/.env.dev-local`. En un
`.env.dev` existente, `make dev-wa-qr-env` agrega solo las variables `WA_QR_*` que faltan sin tocar las demás y
crea o actualiza `.env.dev-local` con el mismo token, clave del rol y par WireGuard. El bucle local lo levanta
`make dev-wa-qr-up`; en producción, `make up-wa-qr-gw` levanta el gateway (`docker-compose.yml`, perfil `wa-qr-gw`) y
el stack del VPS corre en `~/waqr/` (`deploy/wa-qr-vps/`). En el stack del VPS, `link` es interna (solo gw y sidecar)
y `egress` da salida; el gw también está en `egress` porque necesita responder el UDP del túnel (con solo una red
interna no tendría ruta de vuelta hacia el endpoint de server2). `wa-qr-gw` tiene perfil propio fuera de
`COMPOSE_PROFILES`: `deploy/boot.sh` lo levanta al final, sin `--wait`, solo si `WA_QR_VPS_ENDPOINT` está cargado (su
falla no cuenta ni traba el boot ni `cloudflared`), y `scripts/ops/healthcheck.sh` chequea gw, handshake y `/health`
del sidecar por el túnel cuando esa clave está. En server2: `make wa-qr-vps-deploy`, `wa-qr-vps-status`,
`wa-qr-vps-down` y `wa-qr-tunnel-status` (los cuatro con `solo-principal`); desde .99, sus equivalentes
`dev-wa-qr-vps-deploy`, `dev-wa-qr-vps-status`, `dev-wa-qr-vps-down` y `dev-wa-qr-tunnel-status` leen `.env.dev`. Con las
llamadas prendidas, `boot.sh` levanta también `wa-qr-media` (perfil `wa-qr-calls`) y `healthcheck.sh` lo chequea.

## Trampas

- No mandar el `wa_id` sin el 9 a una cuenta QR: `recipient()` es solo para Graph.
- El `wamid` siempre lleva `<phone_number_id>:`; sin prefijo dos cuentas QR chocan en `wa_messages`.
- No loguear textos, teléfonos, QR, códigos ni tokens (solo `phone_number_id`, `wamid`, cuenta y estado).
- No usar los dígitos de un `@lid` como `wa_id`: se pide el teléfono con `resolvePn` (`getPNForLID`); sin teléfono no se
  emite el evento y se contesta al jid original (el LID).
- Una cuenta QR no tiene token propio ni WABA: la API de Meta (registro, refresh, plantillas) no aplica
  (`_get_managed` y `signup.list_templates` 409 `account_is_qr`, sin llamar a Graph); el envío por API por QR manda
  `text` sin token (`api_send.py`).
- Al conectar con un número que ya usa otra cuenta activa se corta la sesión en el sidecar; no dejar que ese
  `disconnected` posterior pise `numero_ya_conectado`.
- Un número no puede quedar activo en dos cuentas: la comparación de `store.number_in_use`/`check_number_free` ignora
  el 9 argentino (Meta con 9 contra jid de Baileys, en los dos formatos). No comparar `store.digits` a mano.
- Las áreas usan cuentas QR con textos por momento (`{"text"}`) y rechazan una plantilla de Meta; las campañas y
  seguimientos por QR usan `text` (una plantilla de Meta en una QR no sale: `not_sent` `template_unsupported` sin
  llamar a Graph) y el envío por API por QR manda `text` (una plantilla en una QR da 422 `template_not_supported`).
- `WA_QR_ENABLED=true` sin `WA_QR_TOKEN` deja el endpoint interno en 404 (el sidecar no puede entregar eventos).
- `WA_QR_STORE_KEY` vive solo en `~/waqr/.env` del VPS (0600, a mano) y en el gestor de secretos de operaciones, nunca
  en el `.env` de server2, su compose ni su backup. El `.env` del VPS nunca se copia del de server2: `make wa-qr-vps-deploy`
  copia solo `docker-compose.yml`, `Makefile` y `.env.example` a `~/waqr/` y deja `.env` intacto; el repo no va al VPS.
- **Nunca dos sidecars con el mismo store** (`wa_qr_auth` / `WA_QR_STORE_KEY`): no levantar el stack de producción del VPS
  mientras el de desarrollo esté arriba. Antes del alta de producción: `make dev-wa-qr-vps-down` y borrar `~/waqr/.env`
  de desarrollo en el VPS.
- `wa-qr-gw` no va en `COMPOSE_PROFILES`: `make up` y el `--wait` de `boot.sh` nunca lo esperan; `boot.sh` lo levanta al
  final, sin `--wait`, si `WA_QR_VPS_ENDPOINT` está cargado, y su falla no traba `cloudflared`.
- En el VPS, `make wa-qr-vps-deploy` falla con mensaje claro si no hay Docker o falta `~/waqr/.env` con permisos 0600.
  Los procesos del gw y de los targets no imprimen claves, token ni DSN.

## Probar

- Tests (sidecar en `httpx.MockTransport`, LLM falso): `make test ARGS=tests/test_whatsapp_qr.py`; suite completa
  `make test`. Cubren alta, QR, renovación, permisos (API key y OAuth 403, soporte 403 en el alta y lectura,
  Usuario 403, otro cliente 404, casilla obligatoria y aceptación registrada), los 429 de plan, cupo y capacidad
  global, el tope por hora, flag apagado, endpoint interno, mensaje/respuesta con el 9, dedupe, eco, estados, número
  repetido, `_get_managed` 409, `deactivate`, ciclo de vida (PATCH panel y MCP, reactivación con cupo, `renew` y código
  inactivos), coexistencia (alta oficial/app propia/manual y reactivar/cambiar número visible de una oficial, 409 en
  los dos formatos del teléfono), bloqueos (área QR con plantilla 422, aviso y rotación por QR con texto al sidecar
  falso, campaña y seguimiento QR por el sidecar, forma de campaña no soportada `not_sent` sin Graph, plantillas de una
  QR 409 sin Meta, `renew`/código en plan 0 o cliente inactivo, `GET qr` bloqueado, mensaje `ignored` y cierre único en
  segundo plano), envío por API por QR (texto, baja, idempotencia, 429, 503, plan sin QR y otro cliente) y notas de voz (audio
  entrante transcripto con STT falso y respuesta en nota de voz; audio de más tamaño con respuesta fija).
- Sidecar (Node): `make wa-qr-test` levanta un `postgres:16-alpine` temporal, prueba el rol `wa_qr` (rotación de
  clave por red y que no lea otra tabla) y corre `node --test`: cifrado (ida y vuelta, rotación, blob movido de
  sesión), store (creds, keys, transacción, borrado, aislamiento, clave equivocada, contactos), cola de eventos con
  servidor HTTP local (orden, tope 1000, 404/400 sin reintento, 500/429/servidor caído con reintento, descarte sin
  datos), reconexión con socket inyectado (error transitorio, corte largo con un solo `connection_lost`, terminales,
  `start_failed`, `create()` durante reintento) y servidor (`/health`, QR, envío, LID resuelto y sin teléfono,
  `logged_out`, media entrante con tope/vencimiento, `POST /audio` con tope propio y `POST /media` con tipo,
  content-type, caption (header base64url, emojis al límite de 1024 unidades UTF-16, base64/UTF-8 inválidos, query
  legacy y header + query juntos con prioridad del header) y tope propios).
- UI: `make web-afectados ARCHIVOS="web/src/features/whatsapp/WhatsAppPage.tsx web/src/features/whatsapp/QrModal.tsx web/src/features/whatsapp/api.ts web/src/features/whatsapp/labels.ts"` y `make web-check`.
  `WhatsAppPage.test.tsx` cubre el botón oculto sin `config.qr`, el alta con QR, la pestaña Con código, el polling
  hasta conectado, la insignia No oficial, el menú sin plantillas/registro y Generar otro con QR vencido.
- En desarrollo con el bucle local: `make dev-wa-qr-up` crea o actualiza el rol `wa_qr`, levanta el stack del VPS
  como proyecto `waqr-dev` (gw y sidecar, con `deploy/wa-qr-vps/.env.dev-local`) y el gw de dev en el proyecto
  `atentina-dev` (requiere `make dev-up` antes, para la base migrada). `make dev-wa-qr-down` baja los dos y
  `make dev-wa-qr-logs` sigue los logs. `make dev-login` da la URL y el admin; la cuenta se crea por
  `POST /api/v1/whatsapp/accounts/qr` y el QR se lee por `GET /api/v1/whatsapp/accounts/{id}/qr`. Healthcheck sin
  token en el sidecar: `docker compose -p waqr-dev --env-file deploy/wa-qr-vps/.env.dev-local -f deploy/wa-qr-vps/docker-compose.yml exec -T wa-qr node -e "fetch('http://127.0.0.1:8090/health').then(r=>console.log(r.status))"`.
  En `make dev-psql`, el rol `wa_qr` solo tiene permisos en `wa_qr_auth`: con
  `docker compose --env-file .env.dev -f docker-compose.dev.yml exec -T -e PGPASSWORD="$WA_QR_DB_PASSWORD" db psql -h 127.0.0.1 -U wa_qr -d atentina_dev -c 'select count(*) from wa_accounts'`
  da `permission denied`. La prueba con el celular necesita un número de prueba descartable (WhatsApp puede cerrar
  la sesión o bloquear el número sin apelación).
- **Contra el VPS real desde .99:** `.env.dev` con `WA_QR_VPS_ENDPOINT=64.176.22.8:51820` (y el gw de dev levantado), el
  `~/waqr/.env` de desarrollo en el VPS con el mismo token, store key, clave del rol, base de desarrollo y el puerto
  51820; `make dev-wa-qr-vps-deploy`, `make dev-wa-qr-tunnel-status` (0 desde .99 por el NAT de la oficina) y
  `make dev-wa-qr-vps-down`. Al terminar, borrar `~/waqr/.env` del VPS (las imágenes quedan cargadas) y bajar el gw de
  dev: nunca dos sidecars con el mismo store.

### Pendiente de verificar con número desechable (store y reinicio)

Lo verificado sin número está en "Estado de la prueba punta a punto". Falta repetir con una sesión real vinculada
(`sid` = `phone_number_id` de la cuenta QR):

1. `make dev-psql` y comprobar que `wa_qr_auth` tiene filas de la sesión y que `value` es ilegible:
   `select kind, key_id, length(value), position(convert_to('<teléfono>', 'UTF8') in value) from wa_qr_auth where session_id = '<sid>' order by kind, key_id;`
   (el teléfono no aparece en claro). `docker compose -p waqr-dev --env-file deploy/wa-qr-vps/.env.dev-local -f deploy/wa-qr-vps/docker-compose.yml restart wa-qr` y un `kill` del proceso
   (`docker kill --signal KILL waqr-dev-wa-qr-1`): el contenedor vuelve a arrancar (`restart: unless-stopped`) y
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

## Alta del VPS

El sidecar corre en `gw-scl-01` (`64.176.22.8`, Vultr Santiago, Ubuntu x86_64, 1 vCPU, 950 MB de RAM + 2,3 GB de
swap). Lo que tiene que cumplir el host (ya configurado en este VPS):

- SSH como `linuxuser` solo con clave (`~/.ssh/id_ed25519_waqr_vps` en server2 y .99), sudo sin contraseña; sin
  contraseña ni root por SSH.
- Firewall de Vultr y `ufw`: solo 22/tcp y 51820/udp.
- Módulo `wireguard` cargado y persistente (`/etc/modules-load.d/wireguard.conf`), NTP sincronizado y swap.
- Docker instalado una vez: `sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2`, y `linuxuser`
  en el grupo `docker` (`sudo usermod -aG docker linuxuser`; vale para las sesiones SSH nuevas). Verificar con
  `docker --version` y `docker compose version`. No va el repo al VPS.

En el VPS, `~/waqr/` (0700) con `.env` creado a mano y permisos 0600, **nunca copiado del de server2**: desde
`deploy/wa-qr-vps/.env.example` (`cp .env.example .env && chmod 600 .env`) completar `WA_QR_TOKEN` (el mismo de
server2), `WA_QR_DB_PASSWORD` (la misma clave del rol `wa_qr` en server2), `WA_QR_DB_NAME` (`POSTGRES_DB` de server2),
`WA_QR_STORE_KEY` (`openssl rand -base64 32`; guardar una copia en el gestor de secretos de operaciones antes de
vincular: sin ella hay que volver a vincular), el par WireGuard del VPS (`WA_QR_VPS_WG_PRIVATE_KEY` y
`WA_QR_WG_PUBLIC_KEY`, la pública de server2), `WA_QR_WG_PORT=51820` y `WA_AUDIO_MAX_BYTES` igual que en la app.

Las claves WireGuard se generan con `make wa-qr-wg-keys` (imprime privada y pública; un par para cada punta):

- Server2: `WA_QR_WG_PRIVATE_KEY` = privada del par de server2; `WA_QR_VPS_WG_PUBLIC_KEY` = pública del par del VPS;
  `WA_QR_VPS_ENDPOINT=64.176.22.8:51820`; `WA_QR_VPS_SSH=linuxuser@64.176.22.8`; `WA_QR_VPS_SSH_KEY` (default
  `~/.ssh/id_ed25519_waqr_vps`).
- VPS (`~/waqr/.env`): `WA_QR_VPS_WG_PRIVATE_KEY` = privada del par del VPS; `WA_QR_WG_PUBLIC_KEY` = pública del par
  de server2.

En server2, cargar el módulo del kernel (el contenedor no puede) y hacerlo persistente:
`sudo modprobe wireguard` y `echo wireguard | sudo tee /etc/modules-load.d/wireguard.conf`.

## Desplegar

No toca `agent` ni corta llamadas. `WA_QR_ENABLED` sigue en `false` hasta que el usuario lo decida.

1. Alta del VPS (arriba): Docker, `~/waqr/.env` 0600 a mano y módulo `wireguard` en server2.
2. `.env` de server2 (diff enmascarado contra un backup): `WA_QR_TOKEN`, `WA_QR_DB_PASSWORD`, `WA_QR_MAX_SESSIONS`,
   `WA_QR_LINKS_PER_HOUR`, `WA_QR_WG_PRIVATE_KEY`, `WA_QR_VPS_WG_PUBLIC_KEY`, `WA_QR_VPS_ENDPOINT`, `WA_QR_VPS_SSH` y
   `WA_QR_VPS_SSH_KEY`; sin `WA_QR_STORE_KEY` ni `COMPOSE_PROFILES=wa-qr`.
3. `make up-app` (migración 0076 y app).
4. `make up-wa-qr-gw` (corre `make wa-qr-db` y levanta `wa-qr-gw` con `--no-deps`; exige `WA_QR_TOKEN`,
   `WA_QR_WG_PRIVATE_KEY`, `WA_QR_VPS_WG_PUBLIC_KEY` y `WA_QR_VPS_ENDPOINT`).
5. `make wa-qr-vps-deploy` (construye `waqr-gw` y `waqr-sidecar`, `docker save | ssh … docker load`, copia
   `deploy/wa-qr-vps/{docker-compose.yml,Makefile,.env.example}` a `~/waqr/` y corre `make up` en el VPS; falla si falta
   `~/waqr/.env` 0600 o Docker en el VPS) y `make wa-qr-tunnel-status` (handshake, `/health` del sidecar por el túnel y
   TCP a db desde el VPS; sale distinto de 0 si algo falla). Estado y baja: `make wa-qr-vps-status`,
   `make wa-qr-vps-down`.
6. Con D1 resuelto y un plan o cliente con `max_wa_qr_accounts > 0`: `WA_QR_ENABLED=true` y `make up-app`.

Con la transición a `X-Wa-Caption` (Python manda header y query; el sidecar acepta ambos y prioriza el header), el
VPS va antes que server2: primero `make wa-qr-vps-deploy` y después `make up-app`, salvo que `wa-qr-calls-active` consulta `call_logs.wa_account_id`: con una migración nueva, `make up-agent` (migra) va antes de `make wa-qr-vps-deploy`. Al revés, cuando la app deje de
mandar la query, un server2 nuevo contra un sidecar viejo pierde el pie de foto; con la doble escritura actual no se
pierde en ningún orden, pero se mantiene VPS primero.

Recrear `wa-qr-gw` o el sidecar del VPS corta las sesiones unos segundos y, con las llamadas prendidas, las llamadas QR en
curso (los targets se niegan: `make wa-qr-calls-active`, `FORCE=1`). Prender las llamadas, solo después de T7: los dos
`WA_QR_CALLS_ENABLED=true` (server2 y `~/waqr/.env`) y `WA_QR_MEDIA_TOKEN`, `make up-wa-qr-media`, `make up-agent` (migra; `wa-qr-calls-active` lee `call_logs.wa_account_id`), `make up-app` y `make wa-qr-vps-deploy`. **Vuelta atrás:** primero
desactivar las cuentas QR (logout, `DELETE` de la sesión), `make wa-qr-vps-down`, `docker compose rm -sf wa-qr-gw` en
server2, revert y deploy. El downgrade de 0076 borra `wa_qr_auth` y los celulares siguen mostrando el dispositivo
vinculado. Después de restaurar la base, correr `make wa-qr-db`; nunca dos sidecars con el mismo store
(`docs/MIGRACION_SERVER.md`). El VPS no se migra con server2. Antes de desplegar: `qa` (nivel 3).

## Pendientes para producción

- Verificar con número desechable el store: vinculación, reinicio/`kill`, `app` caído 30 s y restauración de la tabla
  (comandos en "Pendiente de verificar con número desechable").
- Verificar con número desechable la nota de voz entrante contestada en nota de voz (descarga con `downloadMediaMessage`,
  STT y TTS reales; en simulado y tests ya está cubierto). Imágenes entrantes siguen con respuesta fija.
- Campañas, envío por API y toma de la derivación (rotación) respondiendo por una cuenta QR.
- Medir el RSS con una sesión vinculada y ajustar `mem_limit` y `WA_QR_MAX_SESSIONS` (hoy 512 MiB y 4 son
  provisorios), y `shouldSyncHistoryMessage`/historial.
