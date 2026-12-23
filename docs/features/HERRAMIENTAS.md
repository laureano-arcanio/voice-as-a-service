# Herramientas

Lo que un agente puede hacer durante la conversación: llamar a una API del cliente (`http`) o correr una función
JavaScript suya en un sandbox (`code`), con secretos cifrados y credenciales del cliente, más las herramientas de
plataforma `end_call` y `transfer_call`. Todo por function calling nativo. Además, dos herramientas automáticas que el
modelo no ve: antes y después de la conversación (ver Workflows). Estado: en producción desde el
26-oct-2026 (secretos del cliente y credenciales, desde el 27-oct-2026). Plan: `tiers.max_tools` y
`tiers.code_tools` (claves `custom_tools` y `code_tools` de `services/features.TIER_HAS`).

## Modelo de datos

| Tabla (migración) | Columnas clave |
|---|---|
| `tools` (0032) | `client_id`, `slug` (único por cliente), `type` (`http` \| `code`), `definition` (JSON), `revision`, `last_test_at`/`_ok`/`_detail` |
| `tool_versions` (0033) | `tool_id`, `revision`, `type`, `definition`, `created_by`, `created_at`: una fila por cada versión guardada |
| `client_secrets` (0035) | `client_id`, `name` (único por cliente), `value_enc`, `last4`, `description` |
| `agent_secrets` (0032) | `agent_id`, `name`, `value_enc`, `last4`, `description`: valor propio del agente, pisa al del cliente |
| `credentials` (0035) | `client_id`, `slug`, `name`, `description`, `auth` (JSON de un `Auth`, sin valor: `auth.secret` es el nombre del secreto) |
| `tool_runs` (0036) | una fila por ejecución en una conversación: `slug`, `type`, `ok`, `status_code`, `ms`, `error` (reportes del admin) |
| `tiers` (0032, 0078) | `max_tools` (`NULL` = sin tope, `0` = no incluido), `media_storage_mb` (espacio para imágenes y videos en MB; `NULL` sin tope, `0` no incluido, default 200), `code_tools` |
| `conversation_media` (0078) | una fila por medio y llamada (rechazados incluidos, sin archivo): `client_id`, `conversation_id`, `turn`, `tool_slug`, `tool_revision`, `sha256`, `mime`, `bytes`, `width`, `height`, `duration_ms`, `caption`, `status` (`ok`, `rechazado`, `enviado`, `fallido`), `reason`, `source_host`, `created_at`, `expires_at` (30 días) |
| `conversations.post_call_status`, `_attempts`, `_next_at`, `_note` (0048) | Estado del post-call de la conversación (ver Workflows) |

- Secretos: nombre `^[A-Z][A-Z0-9_]{1,63}$`, valor hasta 10.000 caracteres, cifrado con Fernet y `WA_TOKEN_KEY`
  (`app/whatsapp/crypto.py`, el mismo de `llm_connections`). La API nunca devuelve el valor (solo `last4`).
  Topes: 100 por cliente, 50 por agente, 50 credenciales por cliente (`app/services/tools.py`).
- Valores de una conversación: los del cliente pisados por los propios del agente (`services/tools.secret_values`).
- En el agente (definición versionada): `tools: [{"tool": "<slug>"}]` y
  `tool_settings: {"max_calls_per_turn": 3, "limit_message": "Disculpá, no pude completar eso."}` (1 a 10). Un
  agente con `external` no lleva `tools` (las herramientas son de su agente; ver [LLM_CONEXIONES.md](LLM_CONEXIONES.md)).
- El agente referencia la herramienta por slug: editarla cambia todos los agentes que la usan sin versión nueva del
  agente. La traza de cada ejecución guarda `revision`.
- Valores de plan en la base hoy (editables en Tiers): Free `0`; Mostrador `3` con código; Sucursal `10` con código;
  Interno sin tope, con código.

## Herramienta `http`

Formato en `app/tools/schema.py` (`HttpTool`), ejecución en `app/tools/runtime.py`.

```json
{
  "description": "Busca turnos libres de una sucursal para una fecha.",
  "http": {
    "method": "GET",
    "url": "https://api.acme.com/v1/sucursales/{sucursal}/turnos",
    "path":  {"sucursal": {"type": "string", "enum": ["centro", "norte"], "description": "Sucursal elegida"}},
    "query": {"fecha": {"type": "string", "format": "date", "description": "AAAA-MM-DD", "required": true},
              "telefono": {"type": "string", "value": "{{call.from}}"}},
    "headers": {"X-Tenant": "acme"},
    "body": null,
    "content_type": "application/json",
    "auth": {"type": "credential", "credential": "api_acme"},
    "timeout_ms": 8000, "retries": 0, "sign": false
  },
  "response": {"pick": ["turnos", "sucursal.nombre"], "max_chars": 4000},
  "assign": [{"var": "turno_id", "path": "turnos[0].id", "hide": false}],
  "messages": {"start": "Dame un segundo.", "delayed": {"after_ms": 3000, "text": "Sigo buscando."},
               "failed": "No pude consultar los turnos ahora."}
}
```

**Parámetros.** `path` y `query` son mapas de parámetros escalares (`string`, `integer`, `number`, `boolean`; en
query también `array`). `body` es un JSON Schema de tipo `object` (anidados permitidos; con `x-www-form-urlencoded`,
solo valores simples). Cada parámetro tiene un solo origen:

- con `description` y sin `value`: lo llena el modelo; es lo único que entra en el esquema que ve;
- con `value`: fijo, literal o template; el modelo no lo ve ni lo puede pisar (límite contra inyección de prompt).

Los de `path` son siempre obligatorios; los de query, con `"required": true`; los del body, por su `required`. Las
`{variables}` de la URL y `path` tienen que coincidir, y un mismo nombre no puede repetirse entre path, query y body
(se valida al guardar). Los argumentos del modelo se validan con `jsonschema` antes de ejecutar; si no valen, vuelve
`{"ok": false, "error": "argumentos inválidos: ..."}` y el modelo decide.

**Templates** (en URL, valores fijos, headers, `auth.username`, `auth.client_id`):

| Template | Valor |
|---|---|
| `{{x}}` | variable de la conversación (`progress.variables`, ocultas incluidas): default del agente, contacto o columna de la campaña, `variables` del pedido, pre-call o `assign` de otra herramienta ([ARQUITECTURA](../ARQUITECTURA.md#definición-de-un-agente)) |
| `{{secrets.NOMBRE}}` | secreto del cliente o del agente |
| `{{call.id}}`, `{{call.channel}}`, `{{call.mode}}`, `{{call.direction}}`, `{{call.from}}`, `{{call.to}}`, `{{call.phone}}` | conversación, canal, modo (`entrante`, `saliente`, `web`, `prueba`, `whatsapp`, `api`...), `inbound`/`outbound`, números E.164; `phone` es siempre la otra punta. Los fija quien crea la conversación (`progress.call`) |
| `{{call.summary}}` | resumen del análisis (`progress.summary`; vacío si no hay) |
| `{{call.messages}}` | los mensajes de la conversación como lista JSON (post-call); solo como valor completo de un campo del body JSON |
| `{{channel}}` | `voice`, `whatsapp` o `webchat` |
| `{{agent.slug}}`, `{{agent.version}}` | agente |
| `{{now}}`, `{{today}}` | fecha y hora en `AGENT_TIMEZONE`, al ejecutar |
| `{{fields.x}}` | dato del análisis |

**`{{call.messages}}` va sola, como valor completo de un campo del body JSON.** Una propiedad de primer nivel con
`"value": "{{call.messages}}"` (se permiten espacios dentro de las llaves), `content_type` `application/json` y, si
declara `type`, tiene que ser `array`. El valor se reemplaza por la lista antes de `json.dumps`, así que llega como
array y la serialización hace el escapado. Cualquier otro uso (embebida en texto, en una lista de valores, en un
formulario, o en URL, path, query, headers o `auth`) se rechaza al guardar con
«{{call.messages}} va sola, como valor completo de un campo del body JSON». Las demás plantillas como valor entero
(`{{fields.x}}`) siguen siendo texto.

`{{vars.x}}` y `{{contact.x}}` se rechazan al guardar (el error dice `usá {{x}}`); el mensaje de error de un template
desconocido lista las válidas del catálogo (`GET /variables/catalog`). En el editor, `{{` en un valor fijo, un header,
la URL (después del host) o `auth.username`/`auth.client_id` abre la lista de variables de una herramienta. El host de
la URL no puede tener variables:
una columna de campaña o un pedido de la API no eligen a qué servidor se llama (SSRF). Un parámetro de path o uno fijo obligatorio sin valor da
`missing_variable` sin llamar; un secreto que falta, `missing_secret`.

**Autenticación** (`http.auth`):

| `type` | Campos | Qué manda |
|---|---|---|
| `none` | | nada |
| `credential` | `credential` (slug) | lo de la credencial del cliente, resuelta al ejecutar (`schema.resolve`); sin ella, `missing_credential` |
| `bearer` | `secret`, `header` (default `Authorization`), `prefix` (default `Bearer `) | `<header>: <prefix><secreto>` |
| `api_key` | `secret`, `in` (`header` \| `query`), `name` | header o parámetro de query |
| `basic` | `username` (literal o template), `secret` | `Authorization: Basic base64(user:clave)` |
| `oauth2_client_credentials` | `token_url`, `client_id`, `secret`, `scope`, `audience`, `client_auth` (`body` \| `basic`) | pide el token (RFC 6749 4.4), lo cachea en memoria hasta `expires_in − 60 s` y lo vuelve a pedir una vez ante un 401 |

**Headers.** Los propios aceptan templates. No se permiten `Host`, `Content-Length`, `Transfer-Encoding`,
`Connection`, `User-Agent`, `Idempotency-Key`, `X-Atentina-*` ni el que ya pone `auth`. La plataforma manda siempre
`User-Agent: Atentina-Tools/1`, `X-Atentina-Conversation-Id`, `X-Atentina-Tool` y, en todo método que no es GET,
`Idempotency-Key: <conversation_id>:<tool_call_id>`.

**Firma** (`sign: true`): `X-Atentina-Signature: t=<unix>,v1=<hex>`, HMAC-SHA256 de `"<t>.<cuerpo crudo>"` con el
secreto `ATENTINA_SIGNING_SECRET` (formato de Stripe). Es un secreto más: tiene que estar cargado.

**Pedido.** GET y DELETE sin body. `timeout_ms` 500 a 30.000 (default 8000). `retries` 0 a 2, con backoff
300 ms × 2ⁿ, ante error de red, timeout, 429 o 5xx. No se siguen redirects (un 3xx es error). Respuesta leída hasta
1 MB.

**Respuesta al modelo.** 2xx: `{"ok": true, "status": 200, "data": ...}`. Error: `{"ok": false, "status": 404,
"error": "<cuerpo recortado a 500>"}` o `"error": "timeout"`. Orden: `assign` (guarda la variable `{{var}}`, fuente
`tool:<slug>`; con `hide` se saca del resultado; `var` no puede ser `today`, `now` ni `channel`), `response.pick` (rutas con puntos y `[i]`), tachado de secretos y recorte a `response.max_chars`
(200 a 15.000, default 4000).

**Red (SSRF).** Solo https, puertos 443 u 8443. El host se resuelve y se conecta a esa misma IP, validada como
pública, en un pool de httpcore con backend propio (`SafeBackend`): un DNS que cambia entre el chequeo y la conexión no
burla el filtro. Sin proxies del entorno. `runtime.PRIVATE_HOSTS` deja pasar hosts internos solo en tests y e2e (no
hay configuración para habilitarlo).

**Imágenes y videos (`media`).** Un bloque opcional en la definición (`MediaConfig`, `app/tools/schema.py`) declara
qué parte de los datos (`data`) son medios descargables:

```json
"media": {
  "items": "fotos",
  "url": "archivo.url",
  "type": "tipo",
  "caption": "descripcion",
  "max": 5
}
```

- `items` es la ruta en `data` a una lista u objeto (un objeto se toma como un solo medio). `url`, `type` y `caption`
  son rutas relativas a cada item, con el mismo regex que `response.pick`; `items` y `url` son obligatorios.
- `type` es opcional: el valor de esa ruta en el item puede ser `image` o `imagen`, o `video`. Si falta o viene vacío,
  decide el contenido; si no coincide con el contenido, el medio se rechaza.
- `max` es 1 a 5 (default 5): se extraen como mucho esos items; las URLs de todos los items (también los que quedan
  afuera del tope) se borran de una copia de `data` antes de `assign`, `pick` y de lo que ve el modelo.
- Al descargar: GET sin seguir redirecciones, todos en paralelo con un tope total de 10 s y lectura binaria cortada a
  16 MB. Usa `SafeHttp` y `check_destination` (mismas reglas SSRF de arriba).
- **Auth:** en `http`, la autenticación de la herramienta (headers o parámetro de query) se manda al medio solo si
  `scheme://host:puerto` es exactamente el mismo de `http.url` (puerto por defecto incluido). Otro host, puerto o
  esquema no lleva credencial. En `code` el medio no lleva autenticación y su host (con puerto si no es 443) tiene que
  estar en `allowed_hosts`.
- La URL del medio no se guarda ni se loguea: en la traza y en la respuesta solo va el host y un estado fijo.
- **Validación** en un hilo (`asyncio.to_thread`, no bloquea el event loop):
  - Imagen con Pillow (JPEG, PNG, WebP o GIF del primer cuadro): tope de 40 M píxeles antes de decodificar (`images.py`),
    `exif_transpose`, lado máximo 1600, recodificada a JPEG (PNG si tiene alfa), hasta 5 MB.
  - Video con PyAV: contenedor de la familia mp4, un solo stream H.264 y a lo sumo uno AAC, hasta 16 MB; se
    reempaqueta con copia de streams sin metadatos y con `faststart`. Si el remux falla, se rechaza.
- **Lo que ve el modelo:** si el resultado tiene medios, `llm` es
  `{"ok": true, "status": ..., "media": [...], "data": ...}` (con `media` antes de `data`, así `max_chars` recorta el
  final). Cada entrada es `{"id": "m1", "tipo": "imagen"|"video", "descripcion": "<caption hasta 200>", "estado": ...}`.
  Los estados y motivos son constantes de `app/tools/media.py` (`STATE_*`, `REASON_*`) y se listan en el catálogo
  `GET /variables/catalog -> protocol` (`app/llm/protocol.py`): `"se envía con tu respuesta"`,
  `"este canal no muestra imágenes ni videos"` y `"no se pudo obtener: <motivo>"` con motivos fijos (no respondió a
  tiempo, `HTTP <n>`, redirección, dirección no permitida, pasa el tamaño máximo, no es una imagen ni un video
  válido, sin espacio, el plan no incluye imágenes ni videos, tope de 5 por respuesta). Nunca se reenvía el texto de la
  respuesta ajena ni la URL.
- La descripción de una herramienta con `media` suma `MEDIA_NOTE` después de `RESULT_NOTE` solo en los canales que
  muestran medios (WhatsApp y chat web); en voz va sin la nota (`schema.openai_tool`, `shows_media`; lo sabe
  `TurnTools` por el canal).
- **Sumidero por canal (`ToolContext.media`):** con `None` (voz y workflows) no se descarga nada y cada medio queda con
  el estado de canal. Si hay sumidero con `shows` y `admit(n) -> (cuántos, motivo | None)` que admite menos que los
  extraídos, los no admitidos quedan con ese motivo sin descargarse. `save(origin, item)` devuelve el estado final;
  `origin` tiene `slug` y `revision` (un `ToolSpec`, o `media_store.MediaOrigin` con `knowledge:<base>` para los medios
  de la base de conocimiento). La prueba de herramienta usa `TrialSink` sea cual sea el canal del ejemplo: descarga y
  valida, pero no guarda ni cuenta cuota. `ToolResult.media` (traza y prueba) lleva
  `{tipo, descripcion, host, bytes, estado}`, sin URL.

**¿Fotos en la base de conocimiento o herramienta con `media`?** No compiten; para el contenido fijo de la pyme
(menú, precios en imagen, mapa, fotos del salón) se usa la base de conocimiento, donde el agente elige foto por
foto con `send_media` ([CONOCIMIENTO.md](CONOCIMIENTO.md), "Medios"); la herramienta con `media` queda para lo que
cambia y vive en el sistema del cliente:

| | Fotos en la base | Herramienta con `media` |
|---|---|---|
| Contenido | Fijo, lo sube el cliente | Dinámico, sale de su sistema |
| Cómo lo encuentra | `search_knowledge` por texto y descripción | Parámetros de la herramienta |
| Quién decide enviar | El modelo, foto por foto (`send_media`) | Se envía todo lo que trae |
| Guardado | Permanente, con backup | 30 días, se puede volver a bajar |
| Cliente | Sube el archivo y escribe la descripción | Programa o configura una API |

## Herramienta `code`

```json
{
  "description": "Busca la deuda de una persona por DNI.",
  "parameters": {"type": "object", "properties": {"dni": {"type": "string", "description": "DNI sin puntos"}},
                 "required": ["dni"]},
  "code": "export default async function ({ args, secrets, call, vars }) { ... }",
  "secrets": ["CRM_TOKEN"],
  "allowed_hosts": ["api.crm-ejemplo.com"],
  "timeout_ms": 5000
}
```

- Módulo ES (JavaScript o TypeScript, hasta 50.000 caracteres) con `export default async function`. Recibe `args`
  (validados contra `parameters`), `secrets` (solo los declarados en `secrets`), `call` (`id`, `channel`, `mode`,
  `direction`, `from`, `to`, `phone`, `summary`, `agent`) y `vars` (todas las variables, ocultas incluidas). La plantilla sale de
  `GET /tools/code-template`.
- Retorno: cualquier valor JSON → `{"ok": true, "data": ...}`. Una excepción o `return {ok: false, error}` →
  `{"ok": false, "error": ...}`. `console.*` va a la traza y a la prueba (hasta 200 líneas de 2000 caracteres), no al
  modelo. Un bloque `media` opcional funciona igual que en `http`, salvo que la descarga del medio no lleva
  autenticación y el host tiene que estar en `allowed_hosts` (ver arriba).
- `allowed_hosts`: dominios exactos, con puerto si no es 443; sin comodines ni IPs (hasta 20).
- `timeout_ms` 500 a 30.000 (default 5000). Mismo `response`, `assign` y `messages` que `http`.

**Sandbox** (`tools-runner/`, Deno 2.8.3 fijado):

- `app` y `agent` llaman `POST $TOOLS_RUNNER_URL/run` (`http://tools-runner:8080`) con `Bearer $TOOLS_RUNNER_TOKEN`.
  Sin `TOOLS_RUNNER_URL`, la herramienta devuelve `runner_unavailable`; `GET /tools/status` le avisa a la UI.
- `server.ts` lanza un proceso Deno nuevo por función: `deno run --no-prompt --no-config --no-npm --no-remote
  --v8-flags=--max-old-space-size=64 --allow-net=<allowed_hosts> runner.js`, con el entorno vacío. Sin permisos de
  lectura, env, procesos ni FFI. El código entra por stdin y se importa desde un `data:` URL; se mata con SIGKILL al
  pasar `timeout_ms`.
- `runner.js` envuelve `fetch` con tope de 1 MB por respuesta.
- Concurrencia: `TOOLS_RUNNER_CONCURRENCY` (8); el resto espera hasta su timeout y si no entra devuelve "sandbox
  ocupado".
- Contenedor `read_only`, `tmpfs /tmp` de 128 MB, `cap_drop: ALL`, `no-new-privileges`, 1 GB, 2 CPU, 256 pids.
- **Red, dos capas:** `--allow-net` de Deno a los `allowed_hosts`, y la red `atentina-tools` es interna: la única
  salida es `tools-egress` (Smokescreen v0.1.0, por `HTTPS_PROXY`), que niega IPs privadas, loopback, link-local y
  metadata.
- Los secretos llegan como valor (no como placeholder): solo pueden salir hacia los `allowed_hosts` que declaró el
  mismo cliente que los cargó.

## Secretos y credenciales

- Referencia por nombre: `{{secrets.X}}` en `http`, `secrets.X` en `code`. Los secretos que pide una herramienta se
  deducen de sus templates, de `auth` (o de la credencial) y de `sign`; en `code`, de `secrets`.
- El modelo nunca ve un secreto: no están en el prompt, el esquema ni el resultado. Antes de devolver el resultado y
  de guardar la traza se reemplaza todo valor de secreto (literal, URL-encoded y base64) y el token OAuth2 por
  `[secreto:NOMBRE]`.
- Se descifran al ejecutar, con caché de 30 s por agente (`app/tools/conversation.py`): rotar rige en ≤ 30 s.
- Una credencial (`bearer`, `api_key`, `basic` u `oauth2_client_credentials`) es la autenticación de una API del
  cliente; la herramienta la usa con `{"type": "credential", "credential": "<slug>"}`. Cambiarla rige en todas las
  herramientas que la usan sin subir su `revision`. Al crearla o editarla con `value`, el valor va al secreto
  `auth.secret` (lo crea o lo reemplaza).

**Reglas al guardar o borrar** (`app/services/tools.py`):

- Agente: cada herramienta existe, es del cliente, el plan la incluye y cada secreto que pide está en el cliente o en
  el agente (`invalid_definition` con `path` `tools.N.tool`).
- Herramienta o credencial que pasa a pedir un secreto nuevo: cada agente que la usa lo tiene, o 422 `missing_secret`.
  La credencial tiene que existir y su header no puede chocar con los de la herramienta.
- Borrar un secreto del cliente: 409 si lo usa una credencial o una herramienta de un agente sin valor propio. Borrar
  el propio de un agente: vuelve al del cliente; 409 solo si el cliente no lo tiene y una herramienta lo usa.
- Borrar una credencial: 409 si una herramienta la usa (el secreto queda). Borrar una herramienta: 409
  `tool_in_use` si la usa un agente no archivado.
- Pasar al cliente (`promote`): crea el secreto del cliente con el valor del agente y borra el propio de todos los
  agentes con ese mismo valor; 409 si el cliente ya tiene uno con otro valor.
- Plan: crear con `max_tools = 0` → 429 `tools_not_in_plan`; código sin `code_tools` → `code_tools_not_in_plan`;
  al llegar al tope → `tools_limit`.

## Herramientas de plataforma

`app/llm/platform_tools.py`. Las ve el modelo junto con las del cliente. `end_call`, `transfer_call`,
`repeat_last_reply` y `send_media` no se ejecutan: cambian el estado del turno y el worker corta o deriva después de
decir el texto de ese mensaje. `search_knowledge` (la base de conocimiento, ver
[CONOCIMIENTO.md](CONOCIMIENTO.md)) sí se ejecuta y vuelve al modelo con el resultado, como una herramienta del
cliente pero sin `tool_runs`. Sus nombres están reservados para los slugs del cliente (`schema.RESERVED` =
`platform_tools.NAMES` + `SEARCH_KNOWLEDGE`: `end_call`, `transfer_call`, `repeat_last_reply`, `send_media` y
`search_knowledge`): una herramienta del cliente con esos slugs da 422 al crearse o guardarse. Las guardadas antes con
esos nombres se leen, pero no se vuelven a guardar.

| Herramienta | Cuándo | Parámetros | Efecto |
|---|---|---|---|
| `end_call` | siempre | `motivo`: `terminada` \| `fuera_de_tema` | `status = completed`; `fuera_de_tema` → `ended_reason=off_topic` y resultado "Fuera de tema" |
| `transfer_call` | llamada de voz con áreas de derivación (`progress.handoff_areas`), o WhatsApp de texto con áreas con plantilla | `area` (enum de las áreas; la descripción dice cuándo pasar a cada una y si atiende ahora) | `AgentTurn.handoff`; si también vino `end_call`, gana cortar |
| `search_knowledge` | el agente tiene `knowledge`, el plan del cliente incluye la base (`max_knowledge_entries != 0`, se mira en la conversación) y sus bases del cliente se resuelven por `(client_id, slug)` en cada turno | `query` (obligatorio) y, con más de una base, `base` (enum de slugs); `max_results` (1 a 5) es de la definición | busca solo en las bases del agente y devuelve `{"results": [{"base", "title", "content"}]}` (más `media` en WhatsApp y chat web) o `{"results": [], "error": "base desconocida" \| "no se pudo buscar"}`; `Message.tools` lo guarda y el turno siguiente lo ve (prefix cache) |
| `send_media` | agente con `knowledge` y plan, canal que muestra medios (WhatsApp o chat web) y alguna base con medios: decidido en el primer turno (`progress.knowledge_send_media`) | `ids`: lista de 1 a 5 ids de `knowledge_media` que devolvió `search_knowledge`; la descripción empieza con `knowledge.media_when` | `AgentTurn.knowledge_media`; el motor valida cada id contra lo ofrecido en la conversación, la base del agente, la entrada habilitada y el archivo, y guarda los medios por el `StoreSink` con origen `knowledge:<base>`; `Message.knowledge_media` (`[{id, estado}]`) reconstruye la llamada y su resultado en el historial y en el análisis |

## Workflows: antes y después de la conversación

Herramientas del cliente que corre la plataforma sola, **sin que el modelo las vea**. Sirven para traer datos de la
persona al empezar y para registrar algo al terminar, sin que dependan de lo que el modelo decida. En la definición
del agente (versionada):

```json
"workflows": {
  "pre_call":  {"tool": "buscar_ficha", "timeout_ms": 1500},
  "post_call": {"tool": "registrar_cobro", "when": "handoff_accepted"}
}
```

- `timeout_ms`: 200 a 5000 (1500). `when`: `handoff_accepted` (una persona del equipo aceptó la derivación) o `always`. Un solo
  post-call por agente. Sin el bloque, todo sigue igual. Un agente con «tu propio agente» también los lleva.
- **Reglas al guardar** (`check_agent_tools`, errores con `path` `workflows.<pre_call|post_call>.tool`): la herramienta
  existe, es del cliente, el plan la incluye y sus secretos están; **no tiene parámetros que complete el modelo** (todos
  sus valores van fijos); no está también en `tools`; no es la misma en el pre-call y el post-call; y el post-call tiene que
  ser `http` con método distinto de `GET`, porque es lo único que lleva `Idempotency-Key`. Borrar una herramienta que usa
  un workflow: 409 `tool_in_use`.
- **Ejecución:** `ConversationTools.run_workflow`, con `Idempotency-Key` fija `<conversación>:pre_call` o
  `<conversación>:post_call`. Deja una fila en `tool_runs` y el evento `workflow.pre_call` o `workflow.post_call` (`ok`,
  `status`, `ms`, `slug`; `reason` `not_executable` si no se pudo ejecutar o `max_attempts`). **La respuesta no se guarda**
  en mensajes, traza ni eventos; `tool_runs.error` y `tools[].last_error` de un workflow traen solo el diagnóstico
  (`herramienta automática: <código> | HTTP <n> | falla de conexión: sí/no`). El texto de error de las herramientas que
  llama el modelo sigue guardándose (hasta 255 caracteres; solo el admin lo ve, en `/reports/technical`).
- **`{{call.phone}}`:** siempre la otra punta de la conversación (el teléfono de quien llama, o el de la persona en una
  saliente; en WhatsApp, `+wa_id`). `{{call.from}}` en una saliente es el número de la empresa, así que no sirve para
  identificar a la persona. En las pruebas del panel es el número simulado (`caller_phone`, abajo); sin él, va vacío.
- **Pruebas del panel con número simulado:** `caller_phone` (E.164) en `POST /calls` sin teléfono y en
  `POST /conversations`. En voz va a la llamada (`call_logs.phone`, modo `prueba`) y no a la metadata del worker: no
  se marca ni se miran las bajas. Por texto queda en `progress.caller_phone` (sin llamada); con «tu propio agente», en
  `X-Atentina-From`. En los dos es `{{call.phone}}`. `workflows: true` es el opt-in de las herramientas
  automáticas en esas pruebas (`progress.test_workflows`). Los dos solo con la sesión del panel: con API key u OAuth
  (el MCP), 403 `panel_test_only`; el MCP no los ofrece. Con `phone`, `contact_id` o `loadtest`, 422. Una prueba con el
  número de un contacto aparece con su nombre en Conversaciones y en el filtro por teléfono.

**Pre-call.** Reutiliza `assign`: cada valor es una variable de la conversación (`progress.variables`, fuente
`pre_call:<slug>`; [ARQUITECTURA](../ARQUITECTURA.md#definición-de-un-agente)), disponible para herramientas, mensajes
del área y plantillas, y en el prompt donde se nombre `{{x}}` (con «tu propio agente», en el header
`X-Atentina-Variables`). Los de `hide: true` nunca llegan al LLM (prompt, análisis, headers del agente externo); sí a
las herramientas y a los mensajes de derivación y plantillas al equipo, que no pasan por el LLM. Pisa a los datos del contacto y del pedido. El primer
mensaje se renderiza con las variables visibles, también si el pre-call falló (no se lee `{{nombre}}`); por WhatsApp
no hay primer mensaje: el prompt dice cómo saludar con sus variables. Lo que asigna una herramienta durante la
conversación (fuente `tool:<slug>`) llega a las herramientas siguientes, no al prompt, que ya se armó en el primer
turno.

| Canal | Cuándo corre | Quién espera |
|---|---|---|
| Voz (todos los modos salvo `loadtest`) | En el worker, antes de `session.start` y de marcar | Una entrante o una llamada de WhatsApp: la persona, hasta `timeout_ms`. Una saliente: nadie |
| WhatsApp de texto | Solo al crear la conversación, antes del primer turno | Nadie, pero retiene el lock de ese contacto hasta `timeout_ms` |
| Prueba por texto (`POST /conversations`) | Solo con `workflows: true`, al crearla | El que prueba: la respuesta del alta espera hasta `timeout_ms` y trae la apertura renderizada |

Si falla o vence, la conversación sigue sin datos: la tarea no se cancela (queda su fila en `tool_runs`) y su resultado
tardío se ignora. Si la persona corta durante la espera, la llamada termina sin apertura, sin pasar a `en_curso` y sin
armar el post-call.

**Post-call.** Durable: el worker o WhatsApp marcan en
`conversations.post_call_*` y un loop de `app` (`post_call_loop`, cada `WORKFLOW_TICK_SECONDS`, 10) lo ejecuta, porque el
worker puede morir con la llamada. Corre **una sola vez por conversación**.

| `post_call_status` | Significa | Pasa a |
|---|---|---|
| `null` | No corresponde o todavía no | `armed` o `pending` |
| `armed` | Se cumplió la condición con la llamada en curso. Si el worker muere, el loop lo toma al vencer `next_at` (duración máxima + 600 s) | `pending` |
| `pending` | Listo para correr, desde `next_at` | `running` |
| `running` | Corriendo; si `app` muere, se retoma al vencer `next_at` (180 s) | `done`, `pending` o `failed` |
| `done` | La herramienta respondió 2xx, diga lo que diga | Final |
| `failed` | Respondió otra cosa, no se pudo ejecutar o se agotó el transporte | Final, con evento |

- **Qué se reintenta (solo transporte):** timeout o error de conexión, 429 y 5xx, también del servidor de tokens. Hasta 4
  intentos en 11 minutos (esperas de 0, 1 y 10 minutos), con la misma `Idempotency-Key`. Un 2xx (incluido `charged: false`),
  un 3xx o un 4xx **nunca** se reintentan. Sin pedido hecho (URL bloqueada, secreto o variable faltante, herramienta
  borrada o editada después a `code` o `GET`): `failed` sin llamar a nada. Cada intento tiene tope de 150 s y el claim
  es condicional, así que dos retomas no corren a la vez.
- **Espera al análisis:** con `conversations.analysis_status` en `armed`, `pending` o `running` (la extracción final de
  una llamada de voz sin terminar, [ARQUITECTURA](../ARQUITECTURA.md#agentes-conversaciones-y-llamadas)) el loop no
  lo toma ni un intento lo corre, aunque esté `pending` o vencido; así `{{fields.x}}` y `{{call.summary}}` llegan con
  el dato.
- **Cuándo se arma.** Por voz, `handoff_accepted`: al marcar 1 la persona y conectarse; `always`: con la llamada
  conectada. `finalize` pasa `armed` a `pending` después de la extracción. Por texto, `handoff_accepted` corre al aceptar el
  operador, como paso (b) de la entrega ([WHATSAPP.md](WHATSAPP.md#derivación-a-personas-del-equipo)): antes corre el
  análisis (`engine.analyze`), con lo que queda de `POST_CALL_WAIT_SECONDS`, así `{{fields.x}}` y `{{call.summary}}` llegan
  con el dato; si vence, el post-call corre igual con lo que haya. `always` sin aceptación se arma en la transacción que
  cierra el hilo y pasa a `pending` después de la extracción. No se arma en `loadtest` ni `celular`; en `prueba`, solo si la
  prueba es del panel con `workflows: true` (`progress.test_workflows`): la demo de la landing, Inicio y una API key no lo
  traen.
- **Pruebas del panel (`workflows: true`):** corren el post-call de verdad; si registra o cobra, lo hace. Cada prueba es una
  conversación, así que cada una es un cobro distinto (la `Idempotency-Key` no cambia). Por voz se arma como en cualquier
  llamada. Por texto (`TEXT_TEST_IDLE`, `app/conversation/workflows.py`), `always` se arma al crear la conversación con
  vencimiento a 10 min, que cada turno corre: si el turno termina la conversación (`completed`), pasa a `pending` después de
  la extracción; si nadie escribe en 10 min (abandono o «Empezar de nuevo»), el loop lo corre con lo extraído hasta ahí.
  Un turno que llega después de que el loop lo tomó no cambia nada. `handoff_accepted` no corre por texto: el chat de
  prueba no deriva.
- **Nota para el operador (solo por texto):** si la respuesta es un objeto con `operator_message` de tipo texto no vacío,
  se guarda en `post_call_note` (hasta 1000 caracteres) y va en el mensaje con el contacto. Es lo único de la respuesta que
  se conserva; no se expone en la API ni el MCP. En voz, el operador no oye si se cobró.
- **Mensajes (`{{call.messages}}`):** la lista de `{"role": "user" | "assistant", "text", "at", "person"}` de la
  conversación, solo en el post-call (en las otras herramientas la lista llega vacía). `text` va tal cual (las teclas
  son `Marcó 1` y una nota de voz llega como su transcripción); `at` es ISO 8601 en UTC o `null` en los mensajes
  anteriores al 23-oct-2026; `person` es la persona del equipo en una llamada derivada o `Dueño` en un eco de WhatsApp,
  si no `null`. Solo esas cuatro claves: nunca `llm`, `tools`, `recording` ni datos del análisis. Tope
  `MESSAGES_MAX_CHARS` = 50.000 sobre el `json.dumps(..., ensure_ascii=False)`: si se pasa, saca mensajes enteros del
  principio y pone primero la marca `{"role": "omitted", "text": "Se omitieron los N mensajes anteriores", "at": null,
  "person": null}`; un único mensaje que no entra se recorta con `clip` (` […]`). Queda el final, que es lo que llevó
  al post-call. El pedido con los mensajes no se guarda en ningún lado (ni `tool_runs`, ni eventos, ni mensajes): la
  prueba de herramienta lo devuelve a quien lo arma.
- **Momento por canal:** voz y chat web corren el post-call con la conversación cerrada, después de la extracción
  final; en voz entra el último turno y el tramo con la persona del equipo (cada turno se guarda al terminar en
  `engine.process_turn` y cada mensaje de la derivación al agregarse en `worker.py`; si el worker muere, `armed` vence
  y corre con lo guardado). En WhatsApp `always`, al cerrar el hilo. En WhatsApp `handoff_accepted`, al aceptar el
  operador: trae la conversación **hasta la aceptación**, no lo que sigue con el operador. En las pruebas por texto,
  al completar o a los 10 min sin mensajes.
- **Reintentos:** cada intento relee la conversación; en WhatsApp con derivación pueden haberse sumado avisos a la
  persona, así que un reintento puede traer más mensajes con la misma `Idempotency-Key`. La deduplicación sigue siendo
  por la clave.
- **Límites aceptados:** si `app` muere durante el post-call, la herramienta se vuelve a llamar con la misma clave y evitar
  el doble efecto depende de que la API del cliente la respete; un `kill -9` en ese momento deja al operador leyendo «No se
  pudo confirmar» aunque el cobro haya salido. Un `failed` asíncrono de Meta después de un post-call hecho no lo deshace.
  Con `POST_CALL_WAIT_SECONDS` de 20 o más, el lease de la entrega vence durante una espera sana.

## Flujo de un turno

1. `ConversationTools.turn` (`app/tools/conversation.py`) lee las herramientas del agente de la base en cada turno
   (con las credenciales resueltas), arma el contexto (`call.*` de `progress.call`, `fields`, `progress.summary`,
   las variables, secretos) y devuelve un `TurnTools`.
2. El cliente del LLM (`app/llm/client.py` para OpenAI compatible y vLLM; `app/llm/anthropic_client.py` con
   `tool_use`/`tool_result`) manda `platform_tools.offered` (las de la plataforma y después las del cliente) en formato OpenAI
   (`schema.openai_tool`: la descripción suma el protocolo `{"ok": true, "data"}`/`{"ok": false, "error"}`), con
   `tool_choice: auto`, en streaming:
   `delta.content` va al TTS y `delta.tool_calls` se acumulan.
3. Si el modelo pide herramientas del cliente: se dice `messages.start` de la primera que lo tenga (si el modelo no
   habló en esa vuelta), se ejecutan en paralelo, se dice `messages.delayed` si alguna pasa su `after_ms`, y se agregan
   el `assistant` con `tool_calls` y un `tool` por resultado. Se vuelve a llamar al LLM.
4. `messages.failed` lo dice la plataforma por el TTS cuando la herramienta falla (solo voz).
5. Tope: `tool_settings.max_calls_per_turn` cuenta **vueltas** al LLM con herramientas del cliente; al llegar, el
   turno termina con `limit_message` (no se fuerza al modelo a contestar); si en esa vuelta pidió `transfer_call`, la
   derivación se respeta (un `end_call` no). Una herramienta que el turno no tiene (nombre desconocido) vuelve al
   modelo como `{"ok": false, "error": "No existe la herramienta X"}` y cuenta como vuelta; si el agente no tiene
   herramientas, no se vuelve a llamar al LLM: el turno sigue con lo que dijo el modelo, o `limit_message` si no dijo
   nada. Las dos quedan en la traza como `kind: control` ("herramienta no disponible en el turno").
6. Cada ejecución queda en la traza del mensaje (`Message.llm`: `kind: herramienta`, argumentos, ms, resultado y
   `tool: {slug, type, revision, ok, status, ms}`) y en `tool_runs`.
7. Las herramientas del cliente del turno quedan en el mensaje (`Message.tools`: `{id, name, arguments, result}`) y
   el turno siguiente las ve en el historial: el `assistant` con sus llamadas (los ids del proveedor, guardados; no
   se regeneran), un `tool` por resultado y después el texto de esa respuesta (`prompt.classic_history`; con un LLM
   de Anthropic, bloques `tool_use`/`tool_result`). Así el modelo no repite una consulta que ya hizo ni inventa el
   dato. `end_call` y `transfer_call` no van ahí: la derivación va por `Message.handoff` y el cierre por
   `Message.end_call`; `send_media` va por `Message.knowledge_media` (llamada con `ids` y resultado
   `{"enviados": [...], "no_enviados": [{"id", "motivo"}]}`). El análisis sí ve cada herramienta con su resultado
   (`prompt.render_analysis_conversation`): una línea `herramienta {name}({arguments}) → {result}`, con los
   argumentos a 500 caracteres y el resultado a 1.500, 20.000 en total de la más nueva a la más vieja (las que no
   entran, `[resultado omitido por tamaño]`), más la repetición, la derivación, `send_media` y el cierre. El resumen
   para la persona del equipo no las ve
   (`prompt.render_conversation`). Los argumentos
   se guardan hasta 2.000 caracteres y el resultado hasta 4.000, con el mismo texto de recorte: el historial sale
   igual en cada turno, que es lo que mantiene el prefix cache de vLLM. Si el turno se deshace
   (`retract_last_turn`, interrupción), sus herramientas pasan a `progress.carry_tools` y el turno siguiente las
   pone en su respuesta: una que ya tuvo efecto (reservar, cobrar) no se pierde ni se repite.
   Los medios que guardó el turno pasan igual a `progress.carry_media`; los ids de los medios de cada respuesta
   van en `Message.media` (ver "Guardado, cuota y vencimiento de medios"). El turno rehecho recibe en `StoreSink`
   los `sha256` de `carry_media`: un medio con ese `sha256` reutiliza el id llevado sin reservar cupo y solo el
   contenido nuevo reserva. `TurnTools._media_reserved` arranca en `len(progress.carry_media)` y, al combinar
   `carry_media` con `TurnTools.media`, se descartan los ids nuevos cuyo `sha256` ya está en `carry_media` (gana el
   primero): cada medio sale una vez y el turno no pasa de 5 entre los dos intentos.
8. Con un LLM BYOK y respaldo propio: si el proveedor falla después de ejecutar una herramienta, no hay respaldo (la
   repetiría; `app/llm/resolver.py`).
9. Si la persona interrumpe mientras corre una herramienta, la herramienta sigue: el pedido ya salió.

## Guardado, cuota y vencimiento de medios

- **Sumidero por canal:** `ConversationTools.turn` arma un `StoreSink` (`app/services/media_store.py`) solo en
  `whatsapp` y `webchat` con cliente; en voz, workflows y casos de prueba no hay sumidero y no se descarga nada.
  El tope es de 5 medios por turno entre todas las llamadas y los medios de la base que pide `send_media` (corren en
  el mismo turno), reservado sin `await` entre chequeo y suma; los que no entran quedan rechazados con "tope de 5
  por respuesta". Cada fila guarda `tool_slug`/`tool_revision` del origen: el slug de la herramienta o
  `knowledge:<base>` y la revisión de la base para `send_media`.
- **Guardado:** un archivo por `(cliente, sha256)` en `RECORDINGS_DIR/media/<client_id>/<sha256>.<ext>`
  (`client_id` UUID y `sha256` hex validados al armar la ruta), siempre por temporal + `os.replace` (renueva el
  mtime; dos escritores del mismo sha no se pisan a medias). Una fila de `conversation_media` por medio y llamada
  (`turn` = 1 + mensajes de usuario del turno), con `expires_at = created_at + 30 días`; los rechazados también
  dejan fila, sin archivo, con el motivo fijo en `reason`.
- **Cuota y disco:** suma de `bytes` por `sha256` distinto de las filas vivas no rechazadas del cliente y de los
  medios de la base de conocimiento (`knowledge_media`, que no vencen; el mismo `sha256` en las dos tablas cuenta
  una vez) contra `media_storage_mb` efectivo (ajustes por cliente incluidos; `NULL` sin tope, `0` no incluido). El mismo
  contenido pedido dos veces no suma. La cuota se serializa por cliente con `pg_advisory_xact_lock` (el mismo lock
  del barrido). Antes de descargar se mira el plan, `api_content.has_room()`, los lugares del tope de 5 del turno
  y, con la cuota llena y sin `carry_media`, se corta con "sin espacio". Con `carry_media` se admite para poder
  deduplicar por `sha256`: `save` reutiliza el id llevado sin reservar cupo y lo nuevo que no entra queda con
  "sin espacio". El plan sin medios queda con "el plan no incluye imágenes ni videos".
- **Respuesta:** `TurnTools.media` junta los ids aceptados y el motor los pone en `Message.media` (y en
  `AgentTurn.media`); la API los devuelve en `MessageOut.media`. No van al LLM ni a `{{call.messages}}`. En el
  turno rehecho, `TurnTools._media_reserved` arranca en `len(progress.carry_media)`. Si el segundo intento falla en
  la derivación por WhatsApp, se vacía `carry_media` al enviar los medios del turno deshecho para no repetirlos.
- **Vencimiento:** un barrido en el lifespan de `app` cada 3600 s (`media_store.sweep`) borra las filas vencidas
  de medios y la caché `wa_media_uploads` de más de 25 días (Meta guarda 30), y los devuelve y loguea por
  separado; también los archivos sin fila viva con mtime de más de 1 h (gracia para un escritor que todavía no
  insertó su fila) y las carpetas de clientes que quedan vacías. Guardado y barrido de un cliente se serializan con
  `pg_advisory_xact_lock` por cliente; la carpeta vacía se saca dentro del lock, antes del commit, y `_write_file`
  reintenta el `mkdir` una vez si desapareció. El barrido vuelve a comprobar que no haya fila viva justo antes de
  borrar el archivo: un guardado nuevo del mismo `sha256` no queda borrado.
  `RECORDINGS_DIR/media/` está en el disco de datos, fuera del espejo
  a R2 y del backup. `media_store` expone además `get(s, client_id, id)`, `path_of(row)`, `live(row)` y
  `set_status(s, client_id, id, status, reason=None)` para el envío de WhatsApp y el servidor de medios.

No hay confirmación de plataforma: el pedido de confirmar con la persona va escrito en la `description` y decide el
modelo. `confirm` está deprecado y se acepta un ciclo más (`ToolBase._without_confirm`): se quita y, con `true`, suma
"Antes de usarla, confirmá con la persona lo que vas a hacer." a la descripción si no termina ya así; si con eso pasa
de 1.000 caracteres, 422 en `definition.description`. La migración 0075 hizo lo mismo con las guardadas.

## API

`app/api/routers/tools.py` (prefijo `/api/v1`). Cliente: las suyas; admin: las de cualquier cliente.

| Ruta | Qué hace |
|---|---|
| `GET /tools/schema` | JSON Schema de la definición (para validar del lado del cliente) |
| `GET /tools/code-template` | la función de ejemplo |
| `GET /tools/status` | `{"code_runner": bool}`: si el sandbox está configurado |
| `GET/POST /clients/{id}/tools` | listar (con `used_by`, última prueba) / crear |
| `GET/PUT/DELETE /clients/{id}/tools/{slug}` | ver / reemplazar (sube `revision`, guarda en `tool_versions`) / borrar (409 si un agente la usa) |
| `GET /clients/{id}/tools/{slug}/versions` | historial |
| `POST /clients/{id}/tools/{slug}/test` | ejecutar con `{args, agent_id?, secrets?, call?, variables?}` (`variables`: valores de ejemplo de `{{x}}`, con las reglas de `POST /calls`) → `{ok, status, ms, data, error, llm, request, logs, assigned}` (secretos tachados) |
| `POST /clients/{id}/tools/test` | lo mismo con una definición sin guardar (`type`, `definition`) |
| `GET/POST /clients/{id}/secrets`, `PATCH/DELETE /clients/{id}/secrets/{name}` | secretos del cliente |
| `GET/POST /clients/{id}/credentials`, `GET/PUT/DELETE /clients/{id}/credentials/{slug}` | credenciales |
| `GET/POST /agents/{id}/secrets`, `PATCH/DELETE /agents/{id}/secrets/{name}` | valores propios del agente; el GET dice `source` (`agent` \| `client` \| null = falta), `overrides`, `missing`, `used_by` |
| `POST /agents/{id}/secrets/{name}/promote` | pasar al cliente |

- Las pruebas gastan lo mismo que una ejecución real: 30 por minuto por cliente (`rate_limit`). Sin `agent_id` usan
  los secretos del cliente; `agent_id` suma los propios; `secrets` pisa todo y no se guarda.
- Errores de validación con `details[].path` para marcar el campo.

**MCP** (`app/mcp/catalog.py`, `features: ["custom_tools"]`): `list_tools`, `get_tool`, `get_tool_schema`,
`create_tool`, `update_tool`, `delete_tool`, `list_tool_versions`, `test_tool`, `test_tool_draft`,
`list_client_secrets`, `set_client_secret`, `update_client_secret`, `delete_client_secret`, `list_agent_secrets`,
`set_agent_secret`, `update_agent_secret`, `delete_agent_secret`, `promote_agent_secret`, `list_credentials`,
`create_credential`, `update_credential`, `delete_credential`. Los que llevan un valor de secreto lo pasan por el
agente de IA que usa el MCP (lo dice su descripción). Catálogo en [`../MCP_HERRAMIENTAS.md`](../MCP_HERRAMIENTAS.md).

## UI

`web/src/features/tools/`, según [`../DESIGN_GUIDELINE_APP.md`](../DESIGN_GUIDELINE_APP.md).

- **Agentes > Herramientas** (`/tools`, `ToolsPage`): lista (tipo, agentes que la usan, última prueba) y "Nueva":
  "Llamar a una API" o "Escribir código". Bloqueada por plan con `useFeatureLock` (`custom_tools`; `code_tools` para
  código).
- **Editor** (`/tools/new`, `/tools/:slug`, `ToolEditorPage`): HTTP con método, URL y pestañas de parámetros
  (`ParamsEditor`: "lo completa el agente", valor fijo o variable), headers, body, Autenticación (desplegable
  Credencial: ninguna, las del cliente o "Configurada en esta herramienta (avanzado)"; Nueva/Editar credencial en
  `CredentialModal`), respuesta y voz; código con CodeMirror, parámetros, secretos que usa, hosts permitidos y timeout.
  Los campos con templates (`VariableField`: URL después del host, valores fijos, headers, `auth.username` y
  `auth.client_id`) abren la lista al tipear `{{`: las del sistema de una herramienta, los secretos del cliente por
  nombre y las que declaran los agentes que la usan o asignan otras; el campo del secreto de Autenticación mantiene el
  botón **Variables** (`SecretInput`) con los secretos y "Nuevo secreto". "Secretos que pide" con Cargado/Falta.
  "Lo que ve el modelo" (esquema generado). **Probar** (`ToolTestPanel`, con un valor de ejemplo por variable que
  nombra la definición) e historial de versiones (`ToolHistory`).
- **Agentes > Secretos** (`/secrets`, `SecretsPage`): Credenciales y Secretos del cliente (`••••last4`, quién los usa,
  agentes con otro valor, **Falta**).
- **Editor del agente, sección Herramientas** (`web/src/features/agents/`): elegir herramientas, aviso **Falta X**, y
  la tabla de secretos con Del cliente / Propio / Falta, Cargar valor, Usar otro valor acá, Pasar al cliente y Volver
  al del cliente.
- **Editor del agente, sección «Antes y después de la conversación»** (pestaña Herramientas, también con «tu propio
  agente»): elige la herramienta del pre-call, su tiempo máximo de espera, la del post-call y **Cuándo corre**. Solo ofrece
  herramientas con todos sus valores fijos, y avisa si la elegida ya no sirve o si el post-call es `handoff_accepted` y el
  agente no tiene áreas (esa condición nunca se cumple; no mira áreas inactivas ni sin plantilla).
- **Traza** en el chat de prueba y el detalle de la conversación (`web/src/features/calls/ChatView.tsx`): argumentos,
  estado, ms y resultado de cada ejecución.

## Reglas y trampas

- **El LLM propio necesita el parser de herramientas:** `vllm-llm` corre con `--enable-auto-tool-choice
  --tool-call-parser=qwen3_coder` (Qwen3.5-9B, `docker-compose.yml`; Gemma usa `gemma4` en su override). Sin ellos un
  pedido con `tools` da 400, y como `end_call` va siempre, **todo agente** da 400. Si se cambia de modelo, el parser
  tiene que ser el suyo.
- Un proveedor BYOK tiene que soportar `tools` (ver [LLM_CONEXIONES.md](LLM_CONEXIONES.md)).
- Un turno con herramienta son 2 o más pedidos al LLM, con más contexto. La capacidad del reparto vigente no está
  medida ([`capacity/`](../capacity/README.md)).
- Sandbox medido (26-oct-2026): una función simple ~25 ms; bucle infinito cortado en el timeout; 64 MB de heap; sin
  acceso a archivos, variables, subprocesos ni imports remotos; host no declarado bloqueado por Deno; `localtest.me` y
  metadata por DNS, 407 del proxy.
- `eval-tools` corrido desde el host toma el muestreo del `.env`, no el del override de Gemma (`LLM_TEMPERATURE=1.0`,
  `LLM_TOP_P=0.95`, `LLM_TOP_K=64`, solo en los contenedores): con Gemma, pasarlas en el entorno.
- **Resultado con `media`:** las entradas van antes de `data` (el recorte de `max_chars` corta por el final) y la
  descripción de la herramienta suma `MEDIA_NOTE` en los canales que muestran medios; una herramienta sin `media`
  produce el mismo resultado que antes.
- **Medios y SSRF:** la URL del medio es dato de la API del cliente o la arma su código: se valida en cada conexión
  con `SafeBackend`, sin redirects, solo https 443/8443, y `code` exige host en `allowed_hosts`. La auth de `http`
  solo va al mismo origen exacto (`scheme://host:puerto`); una URL firmada de otro host no recibe el secreto. La URL
  nunca va al modelo, la traza ni los logs: solo el host. Los estados y motivos son fijos (no se filtra texto ajeno).
- **Medios y CPU/memoria:** Pillow y PyAV corren en `asyncio.to_thread`; cada llamada puede descargar hasta 5 × 16 MB
  en memoria y los videos se procesan uno por hilo. Una bomba de píxeles (más de 40 M) se corta por cabecera antes de
  decodificar; un mp4 se reempaqueta sin metadatos (un `udta` con GPS no sobrevive) y sin transcodificar.
- **Medios en voz y workflows:** sin sumidero (`ToolContext.media = None`) no se descarga nada, el modelo recibe
  "este canal no muestra imágenes ni videos" y la descripción de la herramienta va sin `MEDIA_NOTE`. La prueba de
  herramienta usa `TrialSink` y no guarda archivos ni cuenta cuota.
- **Pruebas de herramientas con `media`:** usan `scripts/tools/mock_api.py` (`/media/...` con JPEG con EXIF, PNG con
  alfa, bomba de píxeles, mp4 H.264/AAC, H.265, 302, 500, lento, 17 MB y auth). `make test` corre
  `tests/test_tool_media.py`, `test_tools_http.py`, `test_tools_code.py`, `test_motor_tools.py`,
  `test_platform_tools.py` y `test_tools_api.py`.
- Privacidad: los datos de la conversación que use una herramienta salen hacia los endpoints que configura el
  cliente; él es responsable del destino (condiciones `2026-10-28`, "sistemas conectados").
- Backup: herramientas, secretos y credenciales están en la base (cifrados), ya cubiertos.

## Desplegar y probar

- Sandbox: `make tools-runner-token` (agrega `TOOLS_RUNNER_TOKEN` al `.env`; revisar el diff enmascarado) y
  `make up-tools` (`tools-runner` y `tools-egress`; no corta llamadas). Recrear `app` y `agent` para que lo lean:
  `make calls-active && make up-agent`.
- Migraciones: `make migrate-test` antes de `make migrate`.
- `make test`: `tests/test_tools_http.py`, `test_tools_api.py`, `test_tools_secrets.py`, `test_motor_tools.py`,
  `test_platform_tools.py`, `test_workflows.py` (workflows) y `test_voice_wiring.py` (el worker), con LLM falso.
- `make test-tools-code`: `tests/test_tools_code.py` contra un sandbox de prueba aislado (`scripts/tools/runner_test.sh`,
  lo levanta y lo baja; `make tools-runner-test` lo deja arriba).
- `make e2e-tools`: `tests/test_tools_e2e.py`, todo por la API y por el MCP con LLM falso, la API falsa
  (`scripts/tools/mock_api.py`, exige Bearer y verifica la firma) y el sandbox de prueba. Bloquea si se rompe el código.
- `make eval-tools LLM=local|openrouter REPS=3`: LLM real, agente `app/agents/reference/eval_tools.json`, 15
  escenarios (`scripts/tools/eval.py`), reporte en `scratch/tools-eval/`. Solo informa (termina en 0).
- `make web-check` para la UI; `make mcp-docs` al tocar el catálogo.

## Pendientes

- `make eval-tools LLM=local REPS=3` con el LLM propio y su `EVAL-NNN` (las tasas anteriores no valen: eran con
  reglas de prompt que ya no existen).
- Un CAP con un perfil que use herramientas, antes de ofrecerlas en voz con tráfico.
- Una llamada real con cada tipo de herramienta por un número propio (cuánto agrega a la respuesta y que la frase de
  inicio suene antes del silencio).
- La política de privacidad no nombra las herramientas: solo las condiciones las cubren como "sistemas conectados".
- UI: aviso de cambios sin guardar en el editor de herramientas.
- Borrar la compatibilidad con `confirm` (`_without_confirm` y `CONFIRM_NOTE` en `app/tools/schema.py`) en el próximo
  ciclo; `scripts/tools/eval.py` todavía lo manda.
