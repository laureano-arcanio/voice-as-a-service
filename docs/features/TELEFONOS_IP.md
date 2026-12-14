# Teléfonos IP del equipo

Un teléfono IP del equipo (Fanvil V50P/V60P, Grandstream GXP1405) se registra en **nuestro** Asterisk y recibe las
derivaciones del agente y las entrantes de un número que atiende el equipo (`answer_mode=team`), sin pasar por Anura:
costo cero de línea, sin cuenta de Anura y sin número nuevo. El teléfono **solo recibe**: no puede sacar llamadas. Es un
dato de la persona, igual que su celular.

Estado: en el código y verificado en `make e2e-sip` (13-dic-2026): la cuenta, la API, el archivo de cuentas, el
registro en Asterisk, el dialplan `to-telefono`, la derivación desde el worker y la entrante al equipo (con el
teléfono o apagado). Falta la primera prueba con un teléfono real en producción; la arquitectura de telefonía es
[`TELEFONIA_ANURA.md`](../TELEFONIA_ANURA.md).

## Modelo de datos

| Tabla / columna | Qué es | Migración |
|---|---|---|
| `team_members.ip_phone_user` | Usuario SIP que genera la plataforma: `tel` + 12 hex (15 caracteres), único parcial (índice `uq_team_members_ip_phone_user`). Es la marca de que la persona tiene teléfono IP | 0074 |
| `team_members.ip_phone_md5` | `md5_cred` de PJSIP: `md5("<user>:atentina:<clave>")` (realm `atentina`). Nunca se guarda la clave, solo su md5 | 0074 |
| `handoff_legs.ip_phone` | El tramo fue a un teléfono IP: no ocupa canal de Anura; los minutos salientes se descuentan igual que a un celular | 0074 |

- La **clave** (24 caracteres alfanuméricos, `secrets`) se muestra **una sola vez**, al crear o regenerar la cuenta, y no
  se guarda: si se pierde, se regenera. Lo guardado (`ip_phone_md5`) basta para autenticar y no permite armar la clave.
- El teléfono es un destino más de la persona: la derivación suena ahí aunque tenga celular (el celular queda para
  WhatsApp); también vale para la persona de «si nadie atiende» y para el respaldo `member` del número.
- No hay tabla `sip_phones`: la cuenta vive en la persona y el cliente se deduce de `team_members.client_id`.

## API

Todo bajo `/api/v1`. La escritura es de un **Admin del cliente** y las dos rutas del teléfono exigen además la sesión
del panel (ni API key ni OAuth): la clave no sale de ahí.

| Ruta | Qué hace |
|---|---|
| `POST /team` con `ip_phone: true` | Crea la persona con su cuenta de teléfono IP (y `phone` y/o `email` si vienen). Cuenta para `max_team_members` |
| `POST /team/{id}/ip-phone` | Crea o **regenera** la cuenta y devuelve los datos para cargar en el equipo **una vez**: `{host, port, transport: "tls", srtp: true, user, password, codec: "PCMA"}`. Regenerar deja el teléfono fuera de línea hasta recargar la clave |
| `DELETE /team/{id}/ip-phone` | Quita el teléfono IP. Si a la persona no le queda celular ni acceso al panel: 422 `no_destination`; si no tenía: 422 `no_ip_phone` |
| `GET /team` | Cada persona trae `ip_phone: {user, status}` o `null`. `status`: `online`, `offline` o `unknown` (sin datos). El MCP lo ve con `list_team` |

`host` y `port` salen de `IP_PHONES_HOST` (`sip.atentina.com.ar`) e `IP_PHONES_PORT` (5062).

## Archivo de cuentas (app → Asterisk)

En el spool de la grabación completa, bajo `RECORDINGS_DIR`: la app escribe
`line-spool/phones/accounts`, y dentro del contenedor de Asterisk es `/var/spool/atentina/phones/accounts`.

- Una línea por cuenta: `<user> <md5>`, solo de clientes **activos**. Vacío = ningún teléfono.
- Se escribe **atómico** (tmp + `mv`) al cambiar el equipo o el cliente (activarlo, desactivarlo o borrarlo) y en el
  reconcile del minuto (`line_spool_loop`), como los marcadores de grabación (`app/services/line_spool.py`). Si el spool
  no se puede escribir, se registra y el reconcile reintenta; no corta el pedido.
- La app solo escribe líneas con el formato `^tel[0-9a-f]{12}$` y `^[0-9a-f]{32}$`. Asterisk valida lo mismo antes de
  renderizar `pjsip_telefonos.conf` y corre `pjsip reload` solo si el archivo cambió.
- `phones/status` lo escribe el bucle de Asterisk: `<user> online|offline` por cuenta. La app lo lee y, si tiene más de
  60 s sin actualizar (o no existe), reporta `unknown`: no hay dato.

## Datos para cargar en el teléfono

Hay que abrir la web del teléfono (su IP en la LAN) y cargar la cuenta SIP a mano:

| Campo | Valor |
|---|---|
| Servidor SIP / SIP Server | `sip.atentina.com.ar` |
| Puerto / SIP Port | `5062` |
| Transporte | TLS |
| SRTP | Activado (solo cifrado) |
| Usuario / User ID / Authenticate ID | el `user` de la respuesta (`tel…`) |
| Clave / Password | la `password` de la respuesta (una sola vez) |
| Códec | PCMA (G.711 A-law) |

- **Fanvil V50P/V60P:** en la cuenta de la línea (Line → SIP), servidor, puerto, transporte TLS, usuario y clave; activar
  SRTP y dejar PCMA como único códec.
- **Grandstream GXP1405:** en Accounts → Account 1, SIP Server, SIP User ID, Authenticate ID y Authenticate Password;
  SIP Transport TLS, SRTP activado y PCMA habilitado.
- Los nombres de menú cambian con el firmware. Un equipo que no confíe en el certificado de Let's Encrypt se configura
  **sin validar el certificado** (sigue cifrado con TLS).

En el panel, el Admin genera estos datos desde **Tu equipo**, en el ícono de teléfono de la persona o en su **Editar**
(sección **Teléfono IP**), y se muestran una sola vez ([`GUIA_UI.md`](../GUIA_UI.md#tu-equipo-team)).

## Derivación al teléfono IP

El worker marca el teléfono por el trunk de siempre, con `sip_call_to=<ip_phone_user>`; el dialplan `to-telefono`
valida el formato y que el endpoint sea un teléfono antes de marcar (sin contacto, 480 en menos de 1 s; ocupado, 486).
No hay canal de Anura.

- **Destino de la persona:** con teléfono IP la derivación suena ahí aunque tenga celular (el celular le queda para
  WhatsApp). Vale para los miembros de un área, para la persona de «Si nadie atiende» (`no_answer_member_id`) y para
  el respaldo `member` del número y las personas del número en la entrante al equipo.
- **Offline:** `services/handoff.candidates` lee `phones/status` (frescura de 60 s) y saltea a la persona cuyo teléfono
  Asterisk da `offline`; si el área queda sin nadie llamable, pasa a `no_answer_area_id` con `no_members`, sin el aviso de
  «no pude comunicarte» en el pase. Sin estado (`unknown`) se marca: si el teléfono no está, el 480 es `no_answer` y
  sigue la cadena.
- **Tramo:** `handoff_legs` con `ip_phone=true` y `phone=<user>`. Descuenta minutos salientes igual que un celular
  (desde que atiende, por minuto iniciado) y no ocupa canal de Anura.
- **Canales de Anura llenos** (`quota.channels_full`): se sacan los celulares de la lista y se llama solo a los teléfonos
  IP; si no queda ninguno, `no_channel` y pasa a `no_answer_area_id` como `no_members`. La misma regla vale para la
  entrante al equipo (`Transfer.run_team`). Sin minutos salientes no se intenta, tampoco al teléfono IP.
- **Todo lo demás igual:** whisper y tecla 1 (o `connect_on_answer`), detección de contestador, vuelta a la IA con
  `return_digits`, plantillas de WhatsApp y la grabación completa sobre el canal de Anura ([EQUIPO_TELEFONIA.md](EQUIPO_TELEFONIA.md)).

## Entrante al equipo

En un número `answer_mode=team` ([EQUIPO_TELEFONIA.md](EQUIPO_TELEFONIA.md#entrante-al-equipo)), el teléfono IP
reemplaza al celular en la etapa `phone` de `ring_first`, en el orden del número (`strategy` y `round_robin`):

- **Personas del número:** `services/calls.number_people` incluye a la persona activa con celular, teléfono IP o
  usuario del panel; su `TeamPerson` lleva `ip_phone_user`. El worker arma cada pasada con los que tienen destino y
  **saltea los que `phones/status` da `offline`**, sin marcarlos ni avisar; sin estado (`unknown`) los marca y el 480
  del dialplan decide. Si no queda nadie llamable, la pasada termina enseguida y sigue el panel, los reintentos o el
  respaldo; un reintento vuelve a leer el estado (un teléfono que volvió a registrarse suena).
- **Panel:** sigue solo por `user_id` (la app `telefono.` también): una persona con teléfono IP y usuario del panel
  suena en el teléfono en la etapa `phone` y en el panel en la otra, nunca a la vez. Si atiende en el teléfono, la
  llamada queda a su nombre y como la última del número, igual que con el celular.
- **Respaldo `member`:** `_check_fallback_member` acepta una persona solo con teléfono IP y se la llama ahí; si su
  teléfono está apagado, se toma el mensaje (`voicemail`).
- **Minutos (D1):** el tramo al teléfono IP exige y descuenta minutos salientes como un celular; sin minutos la
  pasada queda `stuck` (`outbound_minutes`) y sigue el panel o el respaldo.
- **Canales:** la regla de `Transfer.run_team` (heredada de la derivación) vale también acá: con los canales de Anura
  llenos se sacan los celulares y se llama solo a los teléfonos IP; sin ninguno, `no_channel`.

## Trampas

- **El teléfono solo recibe.** El dialplan de `from-telefono` corta cualquier llamada que salga del equipo: no puede
  marcar hacia Anura, LiveKit ni Meta aunque tenga una credencial válida.
- **Clave regenerada:** el teléfono queda fuera de línea hasta cargarla de nuevo; no se puede volver a mostrar.
- **Una cuenta por persona:** el usuario SIP es único. Borrar la persona borra la cuenta; un cliente inactivo sale del
  archivo de cuentas (su teléfono deja de registrarse).
- **Sin `status` fresco, `unknown`:** la app no adivina si el teléfono está en línea.
- **Minutos:** el tramo a un teléfono IP descuenta minutos salientes como un celular; lo que no ocupa es canal de Anura.
- **Un teléfono en dos llamadas:** el dialplan da ocupado (486) al segundo intento y la derivación sigue con el siguiente.
