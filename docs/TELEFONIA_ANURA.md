# Telefonía: Anura, Asterisk y LiveKit

Cómo llegan y salen las llamadas telefónicas: la troncal SIP de [Anura](https://kb.anura.com.ar/es/)
se conecta por un Asterisk en Docker con el LiveKit propio de este host, que despacha el agente.
Estado: en producción desde el 2-oct-2026. Infraestructura general en [`INFRA.md`](INFRA.md); puertos
del router en [`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 6.

## 1. Arquitectura

```
                 ENTRANTE: alguien llama a un número de la cuenta
 Teléfono ── PSTN ── Anura ──────────► Asterisk ──────────► livekit-sip ──► livekit ──► room anura-*
                    (grancentral) SIP  :5081 (Anura)   SIP  127.0.0.1:5060   :7880       + agent
                    :55090/udp         :5080 (LiveKit)
                                   ◄──────────────     ◄──────────────
                 SALIENTE: el agente marca (create_sip_participant)

                 DERIVACIÓN A UN TELÉFONO IP DEL EQUIPO: sin Anura
 Teléfono IP ── TLS/SRTP :5062 ──────► Asterisk ◄──── livekit-sip ◄── LiveKit (sip_call_to=tel…)
```

Todo menos el tramo de Anura queda dentro del host: `asterisk`, `livekit` y `livekit-sip` corren con
`network_mode: host` y se hablan por `127.0.0.1`.

**Por qué Asterisk.** La troncal de Anura funciona por *registro*: un equipo se registra con usuario y
clave, y Anura le manda las entrantes a la dirección registrada. LiveKit no se registra contra
proveedores, solo recibe INVITEs. Asterisk hace el registro, traduce los formatos de número (Anura usa
nacional, LiveKit E.164) y controla quién usa la troncal.

**Entrante:**
1. Asterisk se registra en `ANURA_DOMAIN:55090` con `ANURA_USER`/`ANURA_PASSWORD` (`expiration=120`).
2. Anura manda el INVITE al 5081 por el agujero que abrió el registro; Asterisk lo reconoce por IP
   (las redes de Anura).
3. `from-anura` lo reenvía a `LIVEKIT_SIP_HOST` (`127.0.0.1:5060`) con destino `+54<número marcado>`
   (o `+54<ANURA_DID>` si no llega uno válido), autenticado con usuario `livekit` y `LIVEKIT_SIP_PASSWORD`.
   El caller ID va en E.164 (`+54...`): es el teléfono que guarda la llamada.
4. El inbound trunk de LiveKit la acepta; la dispatch rule crea una room `anura-*` y despacha el agente
   (`LIVEKIT_AGENT_NAME`).
5. El worker (`app/voice/worker.py`) busca el número marcado (`sip.trunkPhoneNumber`) en `phone_numbers`
   y atiende con su agente (o con el equipo, si el número está en `answer_mode=team`; ver
   [`features/EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md)). Número libre o sin agente: corta. Sin
   lugar o sin minutos: avisa y corta (queda `rechazada`). Número bloqueado: corta sin atender.

**Número marcado:** con varios DIDs en la cuenta, Anura manda el número marcado en la Request-URI y en
`P-Asserted-Identity`, en formato nacional con 0 (`sip:03517003976@…`). `from-anura` lo pasa como `+54`
+ 10 dígitos. Un número que no está en el inbound trunk da 404.

**Saliente:**
1. UI, API (`POST /api/v1/calls`), campaña, derivación o llamada directa → `create_sip_participant` con el
   trunk `LIVEKIT_SIP_TRUNK_ID`, o, vacío (lo vigente), el que se llama `anura-asterisk-outbound`, y el
   número en E.164.
2. `livekit-sip` manda el INVITE a `127.0.0.1:5080`; Asterisk responde 401 y LiveKit reintenta con
   usuario `livekit` y la clave (el endpoint tiene que llamarse igual que el usuario).
3. `from-livekit` pasa el número a formato Anura y marca con el número del cliente como caller ID: el
   agente lo manda como `sip_number` y Asterisk lo pone en `P-Asserted-Identity` como `0` + 10 dígitos
   (Anura lo toma de ahí). Tiene que ser un número de la cuenta de Anura; sin uno válido sale con `ANURA_DID`.

**Grabación completa** (`line-record` en `extensions.conf`): `MixMonitor` sobre el canal de Anura, antes
del puente con LiveKit, así queda el audio de la troncal aunque falle el worker. Estéreo crudo (`D` +
`.sln`: 8 kHz, 16 bits con signo little-endian, intercalado, sin encabezado): canal 1 lo que dice la
persona del teléfono, canal 2 lo que oye (agente, música, equipo). Sin encabezado, un Asterisk que se
cae a mitad deja el archivo legible hasta ese punto, en `rec/`.

| | Entrante | Saliente |
|---|---|---|
| Graba si | existe `numbers/+54<DID>` | el INVITE de LiveKit trae `X-Atentina-Rec: <id de la conversación>` (solo hex, 32 caracteres sin guiones; si no, no graba) |
| Archivo | `in-<UNIQUEID>.sln` (`UNIQUEID` del canal de Anura, `<epoch>.<n>`) | `out-<id en 32 hex>.sln` |
| Vínculo | header `X-Atentina-Line: <UNIQUEID>` hacia LiveKit, siempre (`line-predial`): atributo `atentina.line` del participante | el nombre |

Spool: `${RECORDINGS_DIR}/line-spool`, en `/var/spool/atentina` dentro del contenedor. Graba en `rec/` y al
cerrar el canal lo mueve a `done/` (comando de `MixMonitor`). Una entrante que nadie atiende o una
saliente sin respuesta dejan un archivo de 0 bytes en `done/`. `entrypoint.sh` crea `rec/`, `done/`,
`numbers/` y `phones/` con dueño `asterisk`, grupo `SPOOL_GID` (el `GID` de la imagen de `app`) y `2770`: la app
escribe los marcadores y las cuentas de los teléfonos IP y lee y borra los archivos. Los marcadores los escribe `app` según `phone_numbers.record_full_call`
(`app/services/line_spool.py`, [`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md#grabación-completa)); el header de
las salientes lo manda el worker si el número de origen tiene la opción; sin marcador ni header no se graba. `app` toma
`done/`, lo convierte y lo deja en la conversación (`app/services/line_recordings.py`). Las llamadas de WhatsApp no pasan por `line-record`. Con la grabación, el puente deja
de ser RTP nativo y el audio y el DTMF pasan por el core; `make e2e-sip` comprueba que el DTMF sigue
pasando en los dos sentidos.

**Números nuevos:** se cargan en la UI (Números > Cargar números), se asignan a un cliente y se rutean.
La API los agrega al inbound trunk en caliente (`app/services/livekit.py`), sin reiniciar nada. Si falla
(queda en el log de `app`), `make livekit-sip`.

**Teléfonos IP del equipo** (`tel` + 12 hex, [`features/TELEFONOS_IP.md`](features/TELEFONOS_IP.md)): una persona del
equipo puede tener un teléfono IP (Fanvil V50P/V60P, Grandstream GXP1405) registrado en este Asterisk, sin cuenta de
Anura, sin número nuevo y sin ocupar un canal de Anura. Solo recibe: no puede sacar llamadas.

1. La app escribe `phones/accounts` en el spool (`<usuario> <md5>` por línea, solo clientes activos) al cambiar el
   equipo y en el reconcile del minuto (`app/services/ip_phones.py`).
2. Un bucle del contenedor (`asterisk/telefonos-sync.sh`, root, cada 5 s) valida esas líneas y renderiza
   `/etc/asterisk/pjsip_telefonos.conf` desde la plantilla fija `asterisk/conf/telefonos/`: un transporte TLS 1.2 en
   `PHONES_SIP_PORT` (5062) con el certificado de `WA_SIP_HOST` y un endpoint por cuenta con `context=from-telefono`,
   `allow=alaw`, `media_encryption=sdes` y la clave en `md5_cred`. Recarga PJSIP solo si el archivo cambió
   (`module reload res_pjsip.so`; `pjsip reload` no existe en Asterisk 22) y no corta las llamadas en curso
   (medido en `make e2e-sip`). Cada 10 s escribe `phones/status` (`<usuario> online|offline`) con
   `pjsip show contacts`; la app lo lee y muestra En línea / Fuera de línea / Sin datos.
3. Una derivación a `tel…` llega desde LiveKit a `from-livekit` → `to-telefono`: exige el formato y que el endpoint
   sea un teléfono (`PJSIP_ENDPOINT(…,context) = from-telefono`), admite una derivación por teléfono (`GROUP_COUNT`
   responde 486), da 480 al instante si no tiene contacto registrado y marca con `Dial`. El timbre lo corta LiveKit
   (`ringing_timeout`); el whisper y el 1 son los de la derivación.
4. `from-telefono` corta con 403 y un aviso en el log cualquier llamada que el teléfono intente originar: el teléfono
   solo recibe. La grabación completa sigue sobre el canal de Anura (`line-record`): incluye lo que dice el equipo.

No usa Anura: el tramo va de Asterisk al teléfono. Con `WA_SIP_HOST` sin certificado no hay transporte y ningún
teléfono registra.

## 2. Formatos de número

Anura marca en formato nacional de 10 dígitos (característica + abonado), sin 0, sin 15 y sin 54; los
celulares también sin 15 ([KB de Anura](https://kb.anura.com.ar/es/articles/4723117-llamadas-salientes-desde-twilio-usando-anura)).
`asterisk/conf/extensions.conf`, contexto `from-livekit`:

| Lo que manda el agente | Qué es | A Anura |
|---|---|---|
| `+5491155551234` | celular en E.164 | `1155551234` |
| `+541152630000` | fijo en E.164 | `1152630000` |
| `5491155551234` / `541152630000` | E.164 sin `+` | 10 dígitos |
| `01152630000` / `1152630000` | nacional | 10 dígitos |
| cualquier otro (internacional, cortos) | — | rechazada (SIP 403, "Saliente RECHAZADA") |

**Audio:** las dos patas negocian solo G.711 A-law (PCMA), el único códec de Anura; Asterisk reenvía el
RTP sin transcodificar.

## 3. LiveKit propio

`docker-compose.livekit.yml` (en `COMPOSE_FILE`, así todos los targets lo incluyen):

| Servicio | Imagen | Puertos (host) |
|---|---|---|
| `livekit` | `livekit/livekit-server:v1.13.7` | 7880/tcp señalización, 7881/tcp y 7882/udp WebRTC |
| `livekit-sip` | `livekit/sip:v1.17.0` | 5060/udp+tcp SIP, RTP 20000–20199/udp |
| `livekit-redis` | `redis:7-alpine` | 127.0.0.1:6380, canal entre `livekit` y `livekit-sip` |

Variables de `.env`:
- `LIVEKIT_URL=ws://<IP de la LAN>:7880` y `LIVEKIT_LOCAL_NODE_IP=<IP de la LAN>`; `LIVEKIT_NODE_IP` = IP
  pública (la anuncia para WebRTC).
- `LIVEKIT_API_KEY` y `LIVEKIT_API_SECRET` (`API` + `openssl rand -hex 6`, `openssl rand -hex 32`): con ellas
  arranca el server.
- `LIVEKIT_SIP_HOST=127.0.0.1:5060`, `LIVEKIT_SIP_PASSWORD` (48 hex, la misma en Asterisk y en los trunks).
- `LIVEKIT_SIP_TRUNK_ID=` **vacío**: el ID del trunk saliente cambia cada vez que se recrea y el agente lo
  busca por nombre (`livekit_sip_outbound_trunk_name` en `app/config.py`, default `anura-asterisk-outbound`).

**`make livekit-sip`** (`scripts/livekit_sip_setup.py`, idempotente) crea o actualiza tres objetos, y solo
toca los que tienen estos nombres:

| Objeto | Nombre | Qué hace |
|---|---|---|
| Inbound trunk | `anura-asterisk-inbound` | Acepta `+54<ANURA_DID>` y los números de `phone_numbers`, con usuario `livekit` y la clave. Mapea los headers `X-WA-Meta-Wacid` al atributo `wa.wacid` (ruteo por contacto de WhatsApp) y `X-Atentina-Line` a `atentina.line` (grabación completa) |
| Dispatch rule | `anura-asterisk-dispatch` | Una room `anura-*` por llamada y despacho del agente |
| Outbound trunk | `anura-asterisk-outbound` | Salientes a `127.0.0.1:5080/udp` |

Lee `phone_numbers`: con la base vacía crea el inbound trunk sin los números.

**Redis sin persistencia:** `livekit-redis` corre con `--save "" --appendonly no`, así que cada reinicio
del host (o de Redis) borra los tres objetos y las entrantes dan 486 `flood` en `livekit-sip` hasta
recrearlos. `make up` termina con `make livekit-sip`, `deploy/boot.sh` lo corre en el arranque y el cron
lo repone en menos de 5 min si falta alguno (`scripts/ops/livekit-sip-reconcile.sh`, [`INFRA.md`](INFRA.md)).

**Otros datos:**
- Turn detector local: `turn-detector-v1-mini` de `livekit-local-inference`, fijado en `app/voice/worker.py`;
  ~27 ms por CPU, sin gateway externo.
- Navegadores (demo, link para llamar, teléfono del panel, `join_url` de la API): necesitan `wss://` y entran
  por `DEMO_LIVEKIT_URL` (`wss://rtc.atentina.com.ar`, túnel); el audio va por UDP 7882 / TCP 7881.
- Loadtest desde otra PC: copiar `LIVEKIT_URL`, `LIVEKIT_API_KEY` y `LIVEKIT_API_SECRET` a su `.env` y
  correr con `--base-url http://<IP>:8011`. **No levantar su `agent`:** se registraría en este LiveKit y
  atendería llamadas reales.
- Por qué no Cloud: en su plan gratuito el despacho dejaba jobs en `JS_PENDING` con ~20–24 llamadas
  simultáneas ([EXP-011](archive/experiments/EXP-011-agente-en-server-despacho-livekit/)).

## 4. Anura

### Datos de la cuenta

En la KB de Anura aparecen como string de registro
(`USUARIO@DOMINIO.grancentral.com.ar:CLAVE@iptrunk.grancentral.com.ar:55090/NUMERO`):

| Dato | Variable | Ejemplo |
|---|---|---|
| Dominio de la cuenta | `ANURA_DOMAIN` | `miempresa.grancentral.com.ar` |
| Usuario de la terminal | `ANURA_USER` | `100` |
| Contraseña de la terminal | `ANURA_PASSWORD` | |
| Número por defecto (10 dígitos) | `ANURA_DID` | `1152630861` |

**Asterisk se registra como una terminal de la cuenta dueña del número, no como una "Troncal".** En el
panel (`panel.anura.com.ar`) las entrantes siguen el plan de llamada de la cuenta que tiene el número
(*Configuración → Cuentas → la cuenta → Núm Externos*), y ese plan hace sonar sus terminales. Las
credenciales están en *Terminales → lápiz → Obtener credenciales*. Las cuentas de *Configuración →
Troncales* son la conexión con *otro* proveedor: no aceptan números de Anura y registrarse con una no
hace llegar las entrantes (probado).

### Canales

La cuenta tiene **10 canales** (`anura_channels` en `app/config.py`; el rango RTP de `rtp.conf` sobra).
Una llamada por Anura ocupa 1; una derivada a una persona por Anura, o una entrante que atiende alguien del
equipo en su celular, ocupa 2. Sin canal libre, la derivación no se intenta. **El tramo a un teléfono IP del
equipo no ocupa canal de Anura**: el teléfono cuelga de este Asterisk. La alerta de 9 de 10 canales está
en [`OBSERVABILIDAD.md`](OBSERVABILIDAD.md). RTP: una derivación a un teléfono IP son 4 patas en Asterisk (Anura,
LiveKit de la llamada y LiveKit y el teléfono del tramo): 10000–10199 alcanzan para ~25 a la vez
([`INFRA.md`](INFRA.md)).

### DTMF

`dtmf_mode=rfc4733` en los endpoints. **Marcar `*` en una llamada hace que Anura corte la otra llamada
activa de la cuenta** (`*9`: ~0,3 s, 4 de 4), y a veces el `*` no llega. Los códigos de teclado que se le
piden a una persona van con `#` (`#9` probado).

## 5. Puesta en marcha

1. **`.env`**, bloque "Telefonía": `ANURA_DOMAIN`, `ANURA_USER`, `ANURA_PASSWORD`, `ANURA_DID`,
   `LIVEKIT_SIP_HOST=127.0.0.1:5060`, `LIVEKIT_SIP_PASSWORD` (pegar el valor de `openssl rand -hex 24`) y
   `ASTERISK_PUBLIC_ADDRESS=` (vacío: se autodetecta con api.ipify.org al arrancar). Más las `LIVEKIT_*`
   de la sección 3.
2. **Router:** reenvíos de [`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 6 (RTP 10000–10199/udp; el 5080
   y el 5081 no) y **SIP ALG apagado** ("SIP Helper", "SIP Passthrough"): reescribe los paquetes y es la
   causa más común de llamadas sin audio o que se cortan a los 30 s.
3. **Asterisk y registro:** `make up-pbx` y `make pbx-status` → `anura/sip:...  Registered`.
4. **LiveKit:** `make up` (o `make livekit-sip` si ya estaba arriba).
5. **Entrante:** llamar a un número de la cuenta desde un celular; seguir con `make logs S=asterisk`
   ("Entrante de Anura: … -> +54…") y `make logs S=agent`.
6. **Saliente:** desde la UI, o `POST /api/v1/calls` con `{"agent_id": "<id>", "phone": "+5491155551234"}`
   y una API key; en el log de Asterisk, `Saliente a Anura: 1155551234`.
7. **Teléfonos IP del equipo:** `PHONES_SIP_PORT` (default 5062) y el reenvío **TCP 5062** del router. El
   certificado es el de `WA_SIP_HOST` (`make sip-cert`); `entrypoint.sh` lo copia al arrancar, así que una
   renovación se toma con `make restart S=asterisk` (corta llamadas: antes `make calls-active`). Si la copia
   vence, un teléfono que valida el certificado deja de registrar hasta ese reinicio (el cron renueva el archivo,
   no la copia). En la UI, Equipo > la persona > Teléfono IP crea la cuenta y muestra servidor, puerto, TLS, SRTP
   y la clave una sola vez; se cargan a mano en el teléfono (servidor `sip.atentina.com.ar` — el mismo
   `WA_SIP_HOST` del certificado: por IP no valida —, 5062, TLS, SRTP/SDES, PCMA). Un equipo que no confíe en
   Let's Encrypt se configura sin validar el certificado. Comprobar:
   `make logs S=asterisk` ("telefonos: N telefonos, PJSIP recargado" y el REGISTER), `docker compose exec asterisk
   asterisk -rx 'pjsip show transports'` (`transport-telefonos tls 5062`) y `phones/status` en el spool. Prueba en
   local con un teléfono real de la LAN: `make e2e-sip-telefono` (la red del e2e, sin `network_mode: host`); con el
   teléfono falso, `make e2e-sip`. En ese override el contenedor vive en un bridge Docker y su IP no es alcanzable
   desde la LAN: el render agrega `media_address=$LAN_IP` al endpoint (env `PHONES_MEDIA_ADDRESS`, solo en
   `docker-compose.e2e-sip-lan.yml`) para que el SDP anuncie 192.168.1.99; medido con el Fanvil V50P (audio en los
   dos sentidos, 0 % pérdida, MOS 4,3 y DTMF 1; el target manda una voz y espera el 1). En producción
   (`network_mode: host`) no hace falta; un teléfono detrás de otro NAT (4G) sigue pendiente de su primera prueba
   real.

Si cambia la IP pública: con `ASTERISK_PUBLIC_ADDRESS` vacío, `make up-pbx` la vuelve a detectar
(`LIVEKIT_NODE_IP` y `PUBLIC_HOST` se cambian a mano; ver [`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 7).

Cambios en `asterisk/conf/`: `make restart S=asterisk` (`entrypoint.sh` vuelve a renderizar, sin rebuild);
si cambió `.env`, `make up-pbx` (`docker compose restart` no relee `.env`). Las dos cortan llamadas en
curso: antes, `make calls-active`. Prueba aislada de la señalización, la grabación completa, la
transferencia, las llamadas directas y los teléfonos IP, sin puertos del host ni llamadas reales:
`make e2e-sip`; con un teléfono real de la LAN, `make e2e-sip-telefono`.

## 6. Si algo falla

SIP crudo: `make pbx-cli` y `pjsip set logger on` (`off` para cortar). Durante una llamada,
`pjsip show channelstats` muestra los paquetes recibidos por pata.

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| Registro `Rejected` | Usuario, clave o dominio incorrectos | Revisar `ANURA_*` y `make up-pbx` |
| Registro `Unregistered` o "No response received" | No llega a `ANURA_DOMAIN:55090` | `getent hosts $ANURA_DOMAIN`; la red tiene que dejar salir UDP 55090 |
| Registrado, suena y no aparece "Entrante de Anura" | Anura no manda la llamada a la terminal | El plan de llamada de la cuenta dueña del número tiene que llamar a esa terminal (sección 4); una *Troncal* no sirve |
| Registrado, pero las entrantes no llegan | Anura no entra por el NAT | Entra por el 5081 gracias al registro: SIP ALG apagado, registro renovándose, IP pública correcta |
| Llega a Asterisk y LiveKit responde 404 | El número no está en el inbound trunk | Cargarlo en Números; si no entró, `make livekit-sip`. `ANURA_DID` igual en Asterisk y LiveKit |
| Llega, suena y corta; `make logs S=livekit-sip` dice `486, reason: flood` | LiveKit sin inbound trunk (se reinició y Redis no persiste); `lk sip inbound list` vacío | `make livekit-sip` |
| LiveKit sigue respondiendo 401/407 | Clave distinta entre Asterisk y LiveKit | `make livekit-sip` y `make up-pbx` con el mismo `LIVEKIT_SIP_PASSWORD` |
| Saliente fallida por timeout (408) | LiveKit no llega a Asterisk en `127.0.0.1:5080` | `make pbx-status`; Asterisk caído o transporte `transport-livekit` sin levantar |
| Saliente: SIP 403 y "Saliente RECHAZADA" | Número no argentino o formato desconocido | Cargarlo en E.164 (`+549...` o `+54...`) |
| Saliente: Anura responde 403/404 | Número o caller ID que Anura no acepta | Consultar a Anura. Si piden el `From` con el usuario de la cuenta: `from_user=${ANURA_USER}` en el endpoint `anura` |
| Conecta sin audio o en un solo sentido | El RTP de Anura no pasa por el NAT | Reenvío de 10000–10199/udp, SIP ALG apagado, IP pública correcta en el log de arranque de Asterisk |
| Se corta a los ~30 s | El ACK no llega (SIP ALG o NAT) | SIP ALG apagado |
| El teléfono IP no registra | Sin cuenta en `phones/accounts`, sin certificado o sin el reenvío TCP 5062 | `make logs S=asterisk`: "telefonos: N telefonos, PJSIP recargado" o "apagados"; regenerar la cuenta en Equipo; `make restart S=asterisk` si se renovó el certificado |
| El teléfono IP registra pero la derivación da 480 | Sin contacto: apagado, o el NAT no deja el qualify (30 s) | `pjsip show contacts` y `phones/status`; revisar el reenvío del puerto y el SIP ALG |
| La derivación a `tel…` da 403 | El nombre no es `tel` + 12 hex o el endpoint no es un teléfono | El log de Asterisk dice "Derivacion a telefono IP RECHAZADA" |
| El teléfono IP registra y no hay audio | El RTP del rango no llega al host | Reenvío 10000–10199/udp y SIP ALG apagado; `pjsip show channelstats` |

Es normal ver `No matching endpoint found` con un 401 antes de cada saliente (el primer INVITE de
LiveKit, sin credenciales), antes de cada llamada de WhatsApp (el primero de Meta) y con los escaneos de
internet, que no pasan del 401.

## 7. Seguridad

- Tres endpoints SIP. **Anura**: por IP (sus cuatro redes de AS52275, sacadas de su KB). **LiveKit**: por
  usuario y clave (48 hex) y ACL que solo acepta loopback y la LAN (`deny=0.0.0.0/0`,
  `permit=127.0.0.0/8` y `192.168.1.0/24` en `pjsip.conf`). **Meta** (llamadas de WhatsApp): usuario y la
  clave de Meta, solo por TLS en el 5061; su contexto solo llega a LiveKit, nunca a Anura. Cualquier otro
  request recibe 401 y no llega al dialplan.
- **Teléfonos IP del equipo**: solo TLS (transporte en 5062, un puerto propio reenviado) y SRTP (SDES). El endpoint
  se identifica por el usuario del From y exige digest con `md5_cred`; la clave no se guarda en la base. Su contexto
  es `from-telefono`, que solo corta con 403: un teléfono no puede sacar llamadas ni llegar a Anura, LiveKit o Meta.
  La config de cada endpoint sale de una plantilla fija (transporte, contexto, códec, NAT); del archivo que escribe
  la app solo se toman las líneas `<user> <md5>` validadas, y el trabajo va sin entorno: una app comprometida no
  puede crear un endpoint con salida. Un REGISTER sin clave a otro endpoint no agrega contactos (`anura`, sin auth de
  entrada, responde 403; `livekit` pide su clave). Los eventos SECURITY van a
  `${RECORDINGS_DIR}/line-spool/security.log` (`logger.conf`).
- **fail2ban de los teléfonos** (`deploy/fail2ban`, jail `asterisk-telefonos`): mira ese log y cuenta solo
  `ChallengeResponseFailed` en el transporte TLS de 5062, la respuesta al challenge con credenciales inválidas.
  El primer 401 sin credenciales (el INVITE de Meta, el de LiveKit, los escaneos) no deja ese evento y no cuenta,
  ni el challenge de un registro bueno. 5 fallas en 10 min banean la IP 1 h en iptables (entrada 5062/tcp); no
  se banean loopback ni la LAN. Filtro y jail fijan 5062: si cambia `PHONES_SIP_PORT`, cambian los dos. El
  `security.log` no tiene rotación: con fail2ban a las 5 fallas el volumen es bajo; si alguna vez hace falta,
  `asterisk -rx "logger rotate"` (T5 lo dejó anotado sin resolver).
- El 5080 no se reenvía en el router: abierto, alguien podría probar claves del endpoint `livekit` y
  hacer salientes por Anura a nuestro cargo.
- Las salientes solo aceptan números argentinos: aunque se filtre la clave de LiveKit, no hay llamadas
  internacionales por la troncal.
- AMI, ARI y HTTP de Asterisk apagados; solo se cargan los módulos del puente (`modules.conf`).
- El contenedor recibe solo las variables que usa, no todo `.env`.

## 8. Archivos

| Archivo | Qué tiene |
|---|---|
| `asterisk/Dockerfile` | Alpine 3.24 + Asterisk 22 (LTS) y asterisk-srtp; el `apk add` no fija versión (probado con 22.9.0-r0) |
| `asterisk/entrypoint.sh` | Valida `.env`, detecta la IP pública, renderiza `asterisk/conf/*.conf` en `/etc/asterisk`, copia el certificado de WhatsApp y el de los teléfonos IP y prepara el spool de la grabación completa (`rec/`, `done/`, `numbers/`, `phones/`) |
| `asterisk/telefonos-sync.sh` | Bucle de los teléfonos IP: valida `phones/accounts`, renderiza `pjsip_telefonos.conf`, recarga PJSIP si cambió y escribe `phones/status` |
| `asterisk/conf/telefonos/` | Plantilla fija del transporte TLS y los endpoints (contexto, códec, SRTP, NAT) y de cada cuenta |
| `asterisk/conf/pjsip.conf` | Transportes, registro y endpoint de Anura, endpoint de LiveKit; `#tryinclude pjsip_telefonos.conf` |
| `asterisk/conf/logger.conf` | Log de eventos SECURITY en `${RECORDINGS_DIR}/line-spool/security.log` (fail2ban de los teléfonos IP) |
| `deploy/fail2ban/` | Filtro y jail que banean por IP las claves SIP erradas contra los teléfonos IP (5062) e `install-host.sh` para el host |
| `asterisk/conf/whatsapp/pjsip_whatsapp.conf` | Transporte TLS y endpoint de Meta; se incluye solo con `WA_SIP_PASSWORD` y certificado |
| `asterisk/letsencrypt/` | Certificado de `sip.atentina.com.ar` (`make sip-cert`, renovado por cron; no versionado) |
| `asterisk/conf/extensions.conf` | Ruteo entrante y saliente, formatos de número, `whatsapp-predial`, grabación completa (`line-record`, `line-predial`) |
| `asterisk/conf/rtp.conf` | Rango RTP 10000–10199 (tiene que coincidir con el reenvío del router) |
| `asterisk/conf/modules.conf` | Lista mínima de módulos |
| `scripts/livekit_sip_setup.py` | Trunks y dispatch rule (`make livekit-sip`) |
| `app/services/livekit.py` | Alta y baja de números en el inbound trunk en caliente |
| `tests/e2e_sip/fake-telefono/` | Teléfono IP falso del e2e (Asterisk registrado por TLS/SRTP) y su AMI |
| `tests/e2e_sip/telefonos.py`, `telefono_real.py` | Casos de `make e2e-sip` (registro, dialplan, estado) y la prueba con el teléfono real |
| `docker-compose.e2e-sip-lan.yml` | Override para probar un teléfono real de la LAN: publica 5062/tcp y el RTP en el host, sin `network_mode: host` |

## Apéndice: LiveKit Cloud (respaldo, no se usa)

Para volver a Cloud: pasar `LIVEKIT_CLOUD_URL`, `_API_KEY`, `_API_SECRET`, `_SIP_TRUNK_ID` y `_SIP_HOST`
de `.env` a las `LIVEKIT_*`, sacar `docker-compose.livekit.yml` de `COMPOSE_FILE` y `make up`.
`LIVEKIT_SIP_HOST` es el SIP URI del proyecto (Settings → Project → SIP URI, `xxxxxxxx.sip.livekit.cloud`,
sin `sip:`).

Lo que cambia con Cloud:
- **Hay que reenviar el UDP 5080** en el router (el saliente de LiveKit apunta a `<IP pública>:5080`,
  desde São Paulo) y sacar el ACL del endpoint `livekit` en `pjsip.conf`, porque Cloud no sale con IPs fijas.
- **NAT, un transporte por lado:** el router cambia el puerto de origen de lo que sale. Si Asterisk le
  manda audio a LiveKit antes del primer paquete de LiveKit, el router descarta el audio de vuelta y el
  cliente no escucha al agente (0 paquetes recibidos contra ~300). Cloud contesta a la dirección de
  origen (RTP simétrico) solo si el SDP trae una IP privada; por eso `transport-livekit` anuncia la IP de
  la LAN (sin `external_media_address`) y `transport-anura` la pública.
- Con IP dinámica, un hostname de DDNS en `ASTERISK_PUBLIC_ADDRESS`; si la IP cambia, `make up-pbx` y
  `make livekit-sip`.
- El despacho del plan gratuito se traba con ~20–24 llamadas (EXP-011).
