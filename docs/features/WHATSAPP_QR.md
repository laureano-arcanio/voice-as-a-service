# WhatsApp por QR (no oficial)

Conexión de un número de WhatsApp por QR o código de 8 caracteres, con Baileys en un sidecar Node (`wa-qr/`), como
otro `source` de `wa_accounts` (`qr`). **Estado: prueba de concepto en la rama `whatsapp-qr-poc`, solo en desarrollo**:
`WA_QR_ENABLED=false` por defecto y sin servicio en `docker-compose.yml` de producción. Es un canal no oficial:
WhatsApp puede bloquear el número sin apelación; usar solo números de prueba (ni el de Atentina ni el de un cliente).

## Riesgos y límites de la PoC

- Las credenciales de la sesión quedan en disco sin cifrar (carpeta 700, usuario no root, volumen `dev_wa_qr`); valen
  lo que la cuenta de WhatsApp entera. Producción necesita un store en Postgres cifrado con `WA_TOKEN_KEY`.
- Sin notas de voz ni imágenes entrantes (respuesta fija), sin notas de voz salientes (texto), sin plantillas,
  campañas, derivaciones ni historial. Un grupo, estado o canal se descarta en el sidecar.
- Un contacto por LID no coincide con `wa_routes`. Campañas y áreas con una cuenta QR fallan cada envío como `failed`.
- La sesión no sobrevive a la pérdida de la carpeta del sidecar; `renew` genera una vinculación nueva. `app` reinicia
  y pierde los mensajes en debounce como en Cloud API.

## Modelo de datos y transporte

Sin migración: `wa_accounts.source` no tiene CHECK y guarda `qr` (además de `manual`, `embedded_signup`,
`coexistence`, `own_app`). `phone_number_id` = `qr` + 30 hex al azar: es único y es también el `sid` (nombre de la
carpeta y de la sesión en el sidecar). `waba_id` y `display_phone_number` quedan vacíos hasta conectar; `status` usa
`pending` (esperando QR), `connected` y `disconnected`; `status_reason` muestra `wa_qr_unavailable`,
`numero_ya_conectado`, `logged_out`, `qr_timeout`, etc.

- `AccountInfo.source` elige el transporte (`WhatsAppService._client`): `QrClient` (`app/whatsapp/qr.py`) para `qr`,
  `GraphClient` para el resto. `QrClient` tiene la firma de `GraphClient` en `send_text` y `mark_read`;
  `get_media`, `download_media`, `upload_media`, `send_audio` y `send_template` levantan `GraphError(status=501)`.
- `recipient()` (quita el 9 de Argentina) se aplica solo a Graph; a una cuenta QR se le manda el `wa_id` tal cual
  (`_to`): WhatsApp Web usa el jid original.
- `wamid` de una cuenta QR: `<phone_number_id>:<id de WhatsApp>`, armado por el backend al entrar (mensaje, eco,
  status) y al salir (`QrClient.send_text`). Los id de Baileys no son únicos entre cuentas y `wa_messages.wamid` es
  único. `mark_read` quita el prefijo antes de pedir `read` al sidecar.

## Contrato del sidecar

`http://wa-qr:8090` (red de compose), `Authorization: Bearer $WA_QR_TOKEN` en todo. `sid` valida `^qr[0-9a-f]{30}$`.

| Pedido | Respuesta |
|---|---|
| `POST /sessions/{sid}` | Crea o reanuda (idempotente). 202 `{status}` |
| `GET /sessions/{sid}` | `{status: starting\|qr\|connected\|disconnected, qr_png, pairing_code, phone, reason}`; 404 si no existe |
| `POST /sessions/{sid}/pairing-code {phone}` | `{code}`; 409 si no está en `qr` |
| `POST /sessions/{sid}/messages {to, text}` | `{id}`; 409 `not_connected` |
| `POST /sessions/{sid}/read {id}` | 204 |
| `DELETE /sessions/{sid}` | Logout en WhatsApp y borra la carpeta. 204 |

Eventos sidecar → `POST /internal/wa-qr/events` (`{session_id, type, ...}`, mismo Bearer, 3 reintentos):
`connection {status, phone?, reason?}`; `message {id, from, name, timestamp, message_type, text?}`;
`echo {id, to, timestamp, message_type, text?}`; `status {id, to, status: sent|delivered|read}`. El endpoint copia
la protección de `/internal/metrics`: 404 sin `WA_QR_ENABLED` o `WA_QR_TOKEN`, con `cf-connecting-ip` o con otro token
(`hmac.compare_digest`). `message`, `echo` y `status` se traducen al payload del webhook de Meta (`messages`,
`smb_message_echoes`, `statuses`, `metadata.phone_number_id = session_id`) y van a `handle_payload` sin tocar la base
ni la red. `connection` actualiza el estado con `store.mark_status`: al conectar guarda `display_phone_number`; si el
número ya tiene otra cuenta activa (cualquier cliente y `source`, por dígitos), la nueva queda `disconnected` con
`numero_ya_conectado` y se pide el `DELETE` al sidecar. Un `connection connected` de una sesión sin cuenta activa
también pide el `DELETE`.

## API

Bajo `/api/v1/whatsapp`, `ClientAdminPrincipal` (un Usuario da 403 `client_admin_required`); cuenta de otro cliente:
404. Todo 404 con `WA_QR_ENABLED=false`. El QR, el código y el token no se guardan en la base ni se loguean.

| Ruta | Qué hace |
|---|---|
| `POST /accounts/qr {agent_id, name, client_id?}` | Alta 201 en `pending`; reusa `limits.check_whatsapp` (429 `whatsapp_not_in_plan`), `check_agent` y `store.create_account`. Llama a `POST /sessions/{sid}`; si el sidecar no responde, igual 201 con `status_reason=wa_qr_unavailable` |
| `GET /accounts/{id}/qr` | Proxy del `GET` del sidecar (`{status, qr_png, pairing_code, phone, reason}`) y sincroniza estado/teléfono si difiere; 502 `wa_qr_unavailable` si no responde |
| `POST /accounts/{id}/qr/renew` | `DELETE` de la sesión vieja y `POST` de una nueva; la cuenta vuelve a `pending` |
| `POST /accounts/{id}/qr/pairing-code {phone}` | Pide el código de 8 caracteres al sidecar; 409 `qr_not_ready` si no está en `qr` |
| `GET /config` | Suma `qr: bool` (`WA_QR_ENABLED`) |

`whatsapp.py` además: `_get_managed` responde 409 `account_is_qr` en una cuenta QR (registro, refresh y plantillas).

## UI

En `/whatsapp`, con `config.qr` (`WA_QR_ENABLED=true`), aparece **Conectar por QR (no oficial)**, con el mismo gating
del plan que **Conectar WhatsApp**. El modal (`web/src/features/whatsapp/QrModal.tsx`) muestra el aviso de canal no
oficial y riesgo de bloqueo, pide agente y nombre (opcional), y al crear la cuenta muestra el QR (`qr_png`) en
**Con QR** o el formulario de teléfono en **Con código**, que devuelve el código como `XXXX-XXXX`.
Mientras está abierto consulta `GET /accounts/{id}/qr` cada 2 s (React Query) y frena al conectar.
Con `status=disconnected` (QR vencido `qr_timeout`, desvinculado `logged_out`, etc.) o si el sidecar no responde,
muestra el motivo y **Generar otro** (`POST /qr/renew`).

En la tabla, `source=qr` lleva la insignia **No oficial**, el menú de la fila ofrece **Ver QR** si está `pending`
y **Volver a vincular** si está `disconnected`, y no ofrece plantillas ni registro. Los motivos de estado se
traducen en `labels.ts` (`WA_QR_REASON`).

## Flujo de un mensaje

1. Un texto entrante llega al sidecar como `message`; `/internal/wa-qr/events` lo traduce a `messages` con
   `id = <sid>:<id>` y `metadata.phone_number_id = sid`, y llama a `WhatsAppService.handle_payload`.
2. El service hace dedupe por wamid, debounce, hilo, ruteo, modo `owner`, LLM (falso en tests) y responde por
   `QrClient.send_text` (`POST /sessions/{sid}/messages {to, text}`). El wamid saliente es `<sid>:<id>`.
3. El eco del dueño (`echo`) entra al hilo como assistant "Dueño" si hay un hilo abierto; los `status` avanzan
   `sent → delivered → read`.
4. `GET /accounts/{id}/qr` reconcilia el estado si se perdió un evento de `connection`. Al desactivar una cuenta QR
   (`POST /accounts/{id}/deactivate`) se pide el `DELETE` al sidecar (si no responde, se loguea) y queda
   `disconnected` con `account_deactivated`; los entrantes igual quedan `ignored` por `_why_ignore`.

## Configuración

`WA_QR_ENABLED` (false), `WA_QR_URL` (`http://wa-qr:8090`), `WA_QR_TOKEN` (vacíos = el endpoint interno da 404).
En desarrollo las genera `scripts/dev_env.sh` en `.env.dev`; solo `docker-compose.dev.yml` levanta `wa-qr`.

## Trampas

- No mandar el `wa_id` sin el 9 a una cuenta QR: `recipient()` es solo para Graph.
- El `wamid` siempre lleva `<phone_number_id>:`; sin prefijo dos cuentas QR chocan en `wa_messages`.
- No loguear textos, teléfonos, QR, códigos ni tokens (solo `phone_number_id`, `wamid`, cuenta y estado).
- Una cuenta QR no tiene token propio ni WABA: la API de Meta (registro, refresh, plantillas, envío por API) no
  aplica (`_get_managed` 409 `account_is_qr`).
- Al conectar con un número que ya usa otra cuenta activa se corta la sesión en el sidecar; no dejar que ese
  `disconnected` posterior pise `numero_ya_conectado`.
- `WA_QR_ENABLED=true` sin `WA_QR_TOKEN` deja el endpoint interno en 404 (el sidecar no puede entregar eventos).

## Probar

- Tests (sidecar en `httpx.MockTransport`, LLM falso): `make test ARGS=tests/test_whatsapp_qr.py`; suite completa
  `make test`. Cubren alta, QR, renovación, seguridad (otro cliente, Usuario, flag apagado), endpoint interno,
  mensaje/respuesta con el 9, dedupe, eco, estados, número repetido, `_get_managed` 409 y `deactivate`.
- UI: `make web-afectados ARCHIVOS="web/src/features/whatsapp/WhatsAppPage.tsx web/src/features/whatsapp/QrModal.tsx web/src/features/whatsapp/api.ts web/src/features/whatsapp/labels.ts"` y `make web-check`.
  `WhatsAppPage.test.tsx` cubre el botón oculto sin `config.qr`, el alta con QR, la pestaña Con código, el polling
  hasta conectado, la insignia No oficial, el menú sin plantillas/registro y Generar otro con QR vencido.
- En desarrollo con el sidecar: `make dev-wa-qr-up`, `make dev-login`, crear la cuenta por
  `POST /api/v1/whatsapp/accounts/qr`, `GET /api/v1/whatsapp/accounts/{id}/qr` y obtener `qr_png`. La prueba con el
  celular necesita un número de prueba descartable (WhatsApp puede cerrar la sesión o bloquear el número sin apelación).

### Estado de la prueba punta a punta

- **Verificado en local con puppeteer headless** (`http://192.168.1.99:8211`, entrando como el cliente Atentina en
  soporte): botón visible, modal con aviso, elección de agente y nombre, alta 201, QR PNG visible en el modal,
  polling cada 2 s (4 `GET /accounts/{id}/qr` en 5 s), pestaña **Con código** con su campo de teléfono, fila en la
  tabla con **No oficial** y estado Pendiente, menú con **Ver QR** y sin plantillas/registro. Sin errores de JS ni
  respuestas 4xx/5xx (salvo el 401 inicial de `/auth/me` antes del login).
- **Verificado con celular real (15-dic-2026, número de prueba vinculado con el agente asignado):** escaneo del QR y
  `connected`, texto entrante contestado por el agente (visibles en Conversaciones/Mensajes), reinicio del sidecar
  (`make dev-restart S=wa-qr`) con la sesión viva: los mensajes siguen entrando y contestándose sin reescanear, y
  desvincular desde el celular deja la cuenta `disconnected`/`logged_out` en la UI con la carpeta de la sesión borrada.
  Una desvinculación desde el celular dejó la cuenta trabada en `connected` cuando el evento se perdió por un reinicio
  de `app`; el `GET /accounts/{id}/qr` la resincroniza (404 de sesión → `disconnected`/`session_not_found`).

## Pendientes para producción

- Store de autenticación cifrado en Postgres con `WA_TOKEN_KEY` (hoy `useMultiFileAuthState` en disco del sidecar).
- Media entrante/saliente (audios e imágenes), plantillas y avisos al equipo; derivaciones y campañas por una cuenta QR.
- Servicio en el compose de producción (hoy solo `docker-compose.dev.yml`), límites de memoria por sesión y
  `shouldSyncHistoryMessage`/historial medidos.
- Unificar la desactivación por `PATCH active=false` con el cierre de sesión en el sidecar.
- Contactos por LID contra `wa_routes`, coexistencia QR + Cloud API y recuperación tras borrar la carpeta de sesión.
