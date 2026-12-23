# Base de conocimiento

Contenido de la empresa que los agentes buscan antes de responder (precios, horarios, sucursales, requisitos), con
bases por cliente, fotos y videos, y un circuito de preguntas sin respuesta que el equipo revisa. Estado: en
desarrollo; fase 1 (bases, entradas, búsqueda híbrida, `search_knowledge`, huecos, medios y pantalla). Cada tarea
llena su sección. Afuera de la fase 1: documentos PDF/URL, modo `every_turn`, aviso por mail, pgvector y
transcodificar video.

Decisiones tomadas el 22-dic-2026:

- **Privacidad:** los embeddings se activan con OpenRouter desde el deploy sin cambiar la política vigente (ver
  Pendientes).
- **Soporte:** el admin entrando como el cliente edita bases, entradas, huecos y medios, como agentes y
  herramientas; `support_read_only` sigue solo en cuenta, plan y cobros.
- **Planes:** `tiers.max_knowledge_entries` editable en Tiers; Free 0, Mostrador 10, Sucursal 50, Central 100,
  Interno sin tope.

## Modelo de datos y plan

Migración `0079_knowledge` (solo agrega): las cinco tablas y `tiers.max_knowledge_entries`. En PostgreSQL crea la
extensión `unaccent`, la función `IMMUTABLE` `knowledge_unaccent` (envuelve `unaccent` con el diccionario
`public.unaccent`) y la columna generada `knowledge_entries.tsv` con índice GIN. En SQLite (tests) no hay `tsv`:
el ORM no la declara (`app/models/knowledge.py`).

| Tabla | Claves y reglas |
|---|---|
| `knowledge_bases` | Del cliente (`client_id`, CASCADE), `slug` único por cliente (`uq_knowledge_bases_client_slug`), `name` (hasta 100), `description` (hasta 500, la lee el modelo), `revision` (sube con cualquier cambio de entradas; invalida el caché de matrices). Hasta 20 bases por cliente. |
| `knowledge_entries` | `base_id` (CASCADE), `client_id` (CASCADE), `title` (hasta 300), `content` (hasta 4.000; vacío si tiene medios), `enabled`, `source` (`manual`, `gap` o `import`), `media_text` (texto de las descripciones de sus medios), `embedding` (`bytea`: float32 normalizado, `np.frombuffer`), `embedding_model` (huella `atentina:<slug>:<model>` del embedder que generó el vector; NULL = pendiente), `updated_by` (SET NULL). |
| `knowledge_media` | Hasta 5 por entrada: `client_id` y `entry_id` (CASCADE), `sha256`, `mime`, `bytes`, `width`, `height`, `duration_ms`, `description` (obligatoria, hasta 200), `position`. Índices por `client_id`, `entry_id` y `(client_id, sha256)`. El archivo va en `RECORDINGS_DIR/knowledge/<client_id>/<sha256>.<ext>`. |
| `knowledge_gaps` | Pregunta sin respuesta agrupada por cliente: `agent_id` y `base_id` sugerida (SET NULL), `question` y `question_norm` (minúsculas, sin tildes ni espacios de más), `team_answer` (borrador de una persona del equipo), `occurrences`, `last_seen_at`, `status` (`pending`, `answered` o `dismissed`), `answered_at` (cuándo se respondió o fusionó), `entry_id` y `similar_entry_id` (SET NULL), `embedding` y `embedding_model` (huella). Hasta 500 `pending` por cliente. |
| `knowledge_gap_conversations` | Vínculo del hueco con sus conversaciones (CASCADE en `gap_id` y `conversation_id`) y `excerpt` (la pregunta de esa conversación). |
| `knowledge_search_minutes` | Contadores por minuto y origen (`atentina` o `cliente`): PK `(minute, source)`, `ok` y `failed`. Los escribe la búsqueda para la alerta de búsquedas que fallan. |

`knowledge_entries.tsv` es `to_tsvector('spanish', knowledge_unaccent(title || ' ' || content || ' ' || media_text))`.
`knowledge_unaccent` es `IMMUTABLE`, `PARALLEL SAFE` y `STRICT` porque el de la extensión es `STABLE` y no entra en
una columna generada.

`tiers.max_knowledge_entries` (entrada, salida y ajuste en la API; Tiers en la UI): NULL = sin tope, 0 = no incluido;
default 0, igual que la migración. Semilla por nombre de tier: Free 0, Mostrador 10, Sucursal 50, Central 100,
Interno NULL; cualquier otro queda en 0. El techo de la fase 1 es 2.000 entradas por cliente. Es ajustable por
cliente (`LIMIT_FIELDS` en `app/services/limits.py`) y la función `knowledge` de `plan_features`/`TIER_HAS` es
`max_knowledge_entries != 0`.

## Búsqueda

Híbrida, sin respaldo, en `app/services/knowledge.py`: en paralelo el embedding de la consulta (800 ms) y, en
`asyncio.to_thread` (el worker no puede trabar el loop del audio), la léxica y las matrices del caché. La fusión es
RRF (k=60): las `max_results` mejores.

- **Modelo y keys:** un solo modelo de embeddings para todos: el default `task='embedding'` del catálogo de
  Atentina (`app/llm/catalog.py`; `qwen/qwen3-embedding-8b`; ver [LLM_CONEXIONES.md](LLM_CONEXIONES.md), "Modelos
  de Atentina"). `resolve(client_id)` en `app/llm/embeddings.py` lo lee en memoria y usa la key propia del cliente
  en ese servidor (`inference_server_clients`) si la tiene, o la global; una fila con key ilegible no cae a la
  global. Sin respaldo: sin modelo de embeddings, key ilegible (`key ilegible (WA_TOKEN_KEY)`), circuito abierto,
  timeout (800 ms) o error, la búsqueda devuelve `ok=False`, `results` vacío y el motivo (`embedding: timeout` o
  `embedding: error`) en la traza, sin búsqueda léxica. El `query_prefix` del catálogo se antepone solo a la
  consulta y a las preguntas de los huecos (`query=True`), no a las entradas, y no entra en la huella.
- **Semántica:** `embedding_model` guarda la huella `atentina:<slug>:<model>` del embedder que generó ese vector.
  Coseno del embedding de la consulta contra las entradas `enabled` de la misma huella, con coseno ≥
  `KNOWLEDGE_MIN_SIMILARITY` (0,5). El texto embebido es título, contenido y `media_text`. Las matrices se cachean
  por proceso (`(base_id, revision, huella)`, LRU por `KNOWLEDGE_CACHE_MB`), toman solo la dimensión más común y
  `_semantic` saltea una matriz de otra dimensión sin fallar; cualquier cambio de entradas sube `revision` e
  invalida el caché, igual que el barrido (`embed_pending`).
- **Léxica:** Postgres, `to_tsquery('spanish', knowledge_unaccent(:q))` con las palabras unidas por `or` (con AND cinco
  palabras casi nunca encuentran) contra `tsv`; SQLite (tests), `LIKE` por palabra. Solo se usa si la consulta se
  pudo embeber.
- **Consulta:** cliente HTTP keep-alive por `(loop, url, sha256 de la key)` (hasta 64), así una key propia no
  comparte conexiones ni cookies con la global; guardar y barrido usan un cliente por llamada. Circuito por huella
  y key (`huella|global` o `huella|client:<id>`) con `resolver.Breaker` y `counts_for_breaker` (3 fallas del
  servicio seguidas, 30 s): la key de un cliente no corta a los demás. La key nunca va a logs, traza ni `repr`.
- **Contadores:** cada búsqueda suma `ok` o `failed` al minuto actual y `source` (`atentina` o `cliente`) en
  `knowledge_search_minutes` (upsert en Postgres y SQLite), en un hilo sin esperar; un error se loguea y no toca la
  búsqueda.
- **Config:** `EMBEDDINGS_URL` (`https://openrouter.ai/api/v1`), `EMBEDDINGS_API_KEY`, `EMBEDDINGS_MODEL`
  (`qwen/qwen3-embedding-8b`, el default del catálogo de Atentina que siembra el seed; ver
  [LLM_CONEXIONES.md](LLM_CONEXIONES.md), "Modelos de Atentina"), `EMBEDDINGS_QUERY_PREFIX` (prefijo de la consulta
  con el formato de Qwen3-Embedding), `KNOWLEDGE_EMBED_TIMEOUT_MS` 800, `KNOWLEDGE_MIN_SIMILARITY` 0,5,
  `KNOWLEDGE_GAP_SIMILARITY` 0,85, `KNOWLEDGE_ENTRY_SIMILARITY` 0,75, `KNOWLEDGE_CACHE_MB` 128,
  `KNOWLEDGE_EMBED_TICK_SECONDS` 300 y `KNOWLEDGE_EMBED_PACE_SECONDS` 1.
- **Barredor:** un solo barredor en la app, `knowledge_embed_loop` (`app/services/knowledge.py`, en el lifespan),
  que despierta cada 300 s o al instante con `knowledge.kick()` (seguro desde otro hilo): guardar entradas, importar
  CSV, cambiar medios y cambiar el default de embeddings (ver abajo). Mientras haya pendientes (`embedding` NULL,
  `embedding_model` NULL u otra huella) hace una ronda (`embed_pending`) tras otra: por cliente con pendientes,
  hasta `EMBED_BATCH` (100) filas, primero huecos y después entradas, cada cliente con su key (la propia si tiene),
  huecos con `query=True` y entradas con `query=False`; espera `KNOWLEDGE_EMBED_PACE_SECONDS` (1 s) entre tandas
  (unos 6.000 textos por minuto). Un error (o un cliente sin embedder/key ilegible) espera 30 s; tres seguidos pasan
  al tick de 300 s; se loguea sin la key y sigue con el próximo cliente. Cada tick limpia las filas de
  `knowledge_search_minutes` de más de un día. El vector se guarda con
  `UPDATE ... WHERE id = :id AND updated_at = :visto`: si la entrada cambió mientras el proveedor respondía, no se
  pisa el texto nuevo y la ronda siguiente la toma (la huella se guarda con el vector).
- **Cambio de modelo:** al marcar otro default de embeddings o cambiar el `model`/servidor del default, el admin
  refresca el catálogo en el acto y despierta al barredor. Todos los vectores de otra huella quedan pendientes y se
  recalculan solos (con la key de cada cliente); `GET /admin/llm-models` muestra el avance `index: {done, total}` del
  default y `GET /admin/llm-models/{id}/reindex-preview?model=` estima filas, tokens y costo con el precio público de
  OpenRouter. Mientras dura, la semántica ve solo lo recalculado y la léxica ve todo. Una pregunta nueva de un hueco
  solo se compara por vector con huecos de la huella nueva: contra uno viejo cae a `question_norm` y puede crear un
  `pending` duplicado que se ve y se descarta a mano (no se fusiona solo). `make knowledge-reindex` corre rondas
  hasta vaciar (o tres sin avance) e imprime cuántos textos reembebió; es idempotente.

## Motor

La base se ofrece al agente como una herramienta de plataforma más, `search_knowledge`, que **sí se ejecuta** (a
diferencia de `end_call` y `transfer_call`): reusa el bucle de herramientas, `Message.tools`, el historial estable
(prefix cache), "Lo que recibe el modelo", la traza y los tres canales sin código nuevo. No se ofrece con `external`
(tu propio agente), igual que `tools`.

- **Definición** (`Workflow.knowledge`, versionada; sin el bloque, nada cambia): `bases` (1 a 10 slugs de bases del
  cliente), `when` (hasta 300, sugerido `KNOWLEDGE_WHEN`; sin la puntuación final), `media_when` (hasta 300, sugerido
  `KNOWLEDGE_MEDIA_WHEN`; descripción de `send_media`), `max_results` (1 a 5, default 3) y `gaps` (T6). Un agente sin
  el bloque o cuyas bases no se resuelven ofrece exactamente las herramientas de siempre.
- **Resolución por turno:** `ConversationTools.turn` lee las bases del agente por `(client_id, slug)` en cada turno
  (`services/knowledge.agent_bases`): una base borrada o de otro cliente no entra, así que no se ofrece ni se busca.
  El plan del cliente se mira en la conversación (`limits.effective_limits(...).max_knowledge_entries == 0`, por tier
  o ajuste): con plan 0 no se resuelven las bases y no se ofrecen ni `search_knowledge` ni `send_media` (una consulta
  de límites por turno).
- **Herramienta:** `query` obligatorio y, con más de una base, `base` enum de slugs (como las áreas de
  `transfer_call`); la descripción es `{when}, buscá en la base de conocimiento de la empresa.` + las bases (nombre y
  descripción) + el protocolo del resultado. `TurnTools._one` la resuelve antes de buscar un spec, solo si el turno
  tiene bases del agente (si no, el nombre es una herramienta desconocida): busca siempre en `[b["slug"] for b in
  self.knowledge]`; con `base` que no es del agente devuelve `{"results": [], "error": "base desconocida"}` sin
  buscar (`protocol`), y `query`/`base` que no son texto se ignoran. `services/knowledge.search` exige `bases` no
  vacío (sin bases no busca; la prueba de la API pasa todas las del cliente si no se piden). Una falla de la búsqueda
  no tira el turno: si `outcome.ok` es falso o lanza, devuelve `{"results": [], "error": "no se pudo buscar"}`, queda
  en la traza `{kind: herramienta, tool: {slug: search_knowledge, type: knowledge, results, ok, ms}}` (con `ok:
  false`, `error` y `reason` con el motivo concreto cuando `outcome.ok` es falso) y se loguea con el id de
  conversación si lanza; sin `tool_runs`. Qué decir sin resultados va en el prompt de las plantillas.
- **Validación al guardar** (`services/agents._check_knowledge`, errores por ruta): el plan incluye la base
  (`max_knowledge_entries != 0`, si no `knowledge.bases.0`) y cada base es del cliente (`knowledge.bases.<i>`). Los
  nombres de las herramientas de plataforma (`end_call`, `transfer_call`, `repeat_last_reply`, `send_media` y
  `search_knowledge`) están reservados en `schema.RESERVED`: una herramienta del cliente con esos slugs da 422 al
  crearse o guardarse ([HERRAMIENTAS.md](HERRAMIENTAS.md)).
- **Vista previa y casos de prueba:** `POST /agents/prompt` ofrece `search_knowledge` con las bases del agente; en los
  casos de prueba, `RecordedTools` devuelve lo grabado (no llama a la búsqueda).

## Huecos

Preguntas que el agente no supo responder o derivó, y las que contestó una persona del equipo, para que el cliente
las convierta en entradas. Se activan por agente en `Workflow.knowledge.gaps` (`enabled`, `base` sugerida y
`instructions` editable, sugerido `GAPS_INSTRUCTIONS`); sin el bloque o con `enabled` falso, el esquema, el prompt y
el análisis no cambian.

- **Esquema del extractor** (`app/llm/client.py`): con `gaps.enabled`, `extraction_schema` agrega `knowledge_gaps`
  requerido (array, sin `maxItems`), cada ítem `{question, kind, team_answer}` con `kind` en `sin_respuesta`,
  `derivada` o `respondida_por_equipo` y `team_answer` nulo salvo cuando lo contestó el equipo.
  `gaps.instructions` se suma al system message del extractor (`analysis_system_prompt`).
- **Parseo** (`parse_extraction`): corta a 5 menciones, `question` a 300 y `team_answer` a 2.000 caracteres; descarta
  tipos inválidos y preguntas vacías sin fallar el análisis.
- **Registro** (`app/services/knowledge_gaps.py`, lo llama `ConversationEngine._run_extraction` después de guardar el
  análisis, en try/except con log, nunca en `loadtest`): saca los vínculos de esta conversación de los huecos
  `pending` (y borra los que quedan en 0), así re-analizar reemplaza y no duplica. Los embeddings de las preguntas se
  calculan fuera de la transacción, con `query=True` (prefijo del catálogo) y la key del cliente; dentro, en
  PostgreSQL toma un advisory lock por cliente (SQLite serializa). Una pregunta parecida (coseno ≥
  `KNOWLEDGE_GAP_SIMILARITY` 0,85 contra huecos de la misma huella, o `question_norm` exacto) a un `pending`
  suma vínculo y ocurrencia (y actualiza `team_answer` si viene). A un `answered`: si la conversación empezó después
  de `answered_at`, el hueco vuelve a `pending` conservando `entry_id` y `answered_at`, suma vínculo y ocurrencia y
  desde ahí se trata como un pendiente (`team_answer`, `similar_entry_id`); si empezó antes o igual, o `answered_at`
  es NULL, suma el vínculo y la ocurrencia sin reabrirlo (C3: re-analizar nunca reabre). Reabrir no crea filas, así
  que no lo frena el tope de 500 pendientes. A un `dismissed` suma el vínculo sin reabrir; si no
  hay parecido crea un `pending` con `similar_entry_id` (la entrada `enabled` de las bases del agente de la misma
  huella con coseno ≥ `KNOWLEDGE_ENTRY_SIMILARITY` 0,75) y la base sugerida (`gaps.base` o la primera del agente).
  Sin embedder o si falla, agrupa solo por `question_norm`; `_cosine` da -1 con largos distintos. Hasta 500
  `pending` por cliente. El barrido (`embed_pending`) completa y recalcula los huecos con la huella del embedder
  usado.
- **Revisión** (API y MCP de abajo): listar por ocurrencias, responder creando una entrada (`source="gap"`, con las
  reglas de plan, tope, revisión y embedding del servicio), fusionar con una entrada existente (reemplazando su
  contenido si se pide, se reembebe) o descartar. `answer_gap` y `merge_gap` ponen `answered_at`; responder o
  fusionar un hueco reabierto pisa `entry_id` y `answered_at` con los nuevos.

## API y MCP

Bajo `/api/v1/clients/{client_id}/` (`app/api/routers/knowledge.py`), con las reglas de plan y topes en
`services/knowledge.py`; cada ruta resuelve el cliente con `get_client` y la base por `(client_id, slug)`: una base,
entrada o búsqueda de otro cliente responde 404.

- **Bases** (`GET|POST /knowledge-bases`, `PATCH|DELETE /knowledge-bases/{slug}`): leer y escribir, solo
  `ClientAdminPrincipal` (`client_admin_required` para un Usuario). Borrar una base que usa un agente vigente da 409
  `knowledge_base_in_use`. La salida incluye `has_media`: true si alguna entrada habilitada de la base tiene medios
  (lo usa el editor del agente para mostrar `media_when`).
- **Entradas** (`GET|POST /knowledge-bases/{slug}/entries`, `PATCH|DELETE .../{entry_id}`, `POST .../import`): Admin y
  Usuario leen, crean, editan, activan/desactivan y borran. El GET acepta `q` y paginado (`offset`, `limit`).
- **Import CSV** (`POST .../import`): texto en el cuerpo JSON (`{"csv": "..."}`, lo usa el MCP; un JSON inválido
  o fuera de rango da 422 `invalid_knowledge`) o archivo `file` multipart en UTF-8 con o sin BOM o en cp1252 (como lo
  guarda Excel; si no decodifica con ninguna de las dos, 422 `invalid_knowledge` «El CSV tiene que estar en UTF-8»).
  Coma o punto y coma, encabezado opcional, hasta 2.000 filas. Columnas `base,pregunta,respuesta` o
  `pregunta,respuesta`: la columna `base` elige la base de cada fila (si no viene, la de la ruta); las filas
  inválidas o con base inexistente vuelven en `errors` con su número de línea del archivo (`reader.line_num`; los
  registros vacíos se saltean después de parsear y una respuesta entre comillas con una línea en blanco conserva el
  párrafo). Las válidas se crean en una transacción, con un solo `flush` y un solo `_bump_revision` por base tocada;
  el parseo, la inserción y el commit corren en un hilo con su propia sesión (la API no se frena) y los embeddings
  corren después de responder.
- **Prueba de búsqueda** (`POST /knowledge/search`): `query`, `bases` opcional (slugs), `max_results` y `channel`;
  devuelve `{results, ok, reason}`: los resultados con `semantic_score`, `lexical_score` y `score`, `ok` falso con
  `results` vacío y `reason` si no se pudo embeber la consulta (sin modelo, key ilegible, circuito abierto, timeout
  o error). Tope de 30 por minuto por cliente.
- **Huecos** (`GET /knowledge-gaps?status=`, `POST .../{gap_id}/answer`, `/merge`, `/dismiss`): Admin y Usuario
  leen y revisan. El GET ordena por ocurrencias y devuelve las conversaciones de origen de la más nueva a la más
  vieja, el borrador del equipo, la entrada parecida, `answered_at`, `answered_entry` (`id`, `title`, `base`,
  `enabled`, `in_agent` si la base de la entrada está en la versión vigente del agente del hueco; null si la entrada
  se borró) y `pending` (contador); `answer` crea la entrada `source="gap"` en la base indicada, devuelve `entry_id`
  y pone `answered_at`; `merge` la vincula a una entrada del cliente, reemplaza su contenido si viene y pone
  `answered_at`; `dismiss` la descarta sin reabrir. Solo un hueco `pending` se opera (409
  `knowledge_gap_not_pending`); otro cliente da 404.
- **Medios** (`GET|POST /knowledge-bases/{slug}/entries/{entry_id}/media`, `PATCH|DELETE /knowledge-media/{media_id}`,
  `GET /knowledge-media/{media_id}/file`): ver "Medios". Admin y Usuario leen, suben, editan y borran; el archivo se
  sirve al panel con la sesión. `media_storage_mb == 0` da 403 `media_not_in_plan`; el sexto medio da 409
  `knowledge_media_limit`.
- **Plan:** `max_knowledge_entries == 0` da 403 `knowledge_not_in_plan`; pasar el tope (o el techo de 2.000) da 429
  `knowledge_limit`. El soporte escribe como en agentes y herramientas (D2), sin `require_not_support`.
- **MCP** (`app/mcp/catalog.py`, grupo `knowledge` en `DEFAULT`; `features=("knowledge",)`): `list_knowledge_bases`,
  `create_knowledge_base`, `update_knowledge_base`, `delete_knowledge_base` (estas tres `admin_only`), `list_knowledge_entries`,
  `create_knowledge_entry`, `update_knowledge_entry`, `delete_knowledge_entry` (`destructive`), `import_knowledge_entries`,
  `search_knowledge` (lectura), `list_knowledge_gaps` y `answer_knowledge_gap`, `merge_knowledge_gap`,
  `dismiss_knowledge_gap`; `list_knowledge_media`, `upload_knowledge_media` (`data_base64` o `url` https pública),
  `update_knowledge_media`, `delete_knowledge_media` (`destructive`). `make mcp-docs` regenera
  `docs/MCP_HERRAMIENTAS.md` y la landing.

## Medios

Fotos y videos de una entrada (hasta 5), en `app/services/knowledge_media.py`; las descripciones son lo que la
búsqueda ve (`media_text`, que arma `knowledge.refresh_media`).

- **Archivos:** `RECORDINGS_DIR/knowledge/<client_id>/<sha256>.<ext>` (`media_store.knowledge_root()`;
  `media_store._write_file(root, client_id, sha, ext, data)`). La extensión sale del mime normalizado (`jpg`, `png`,
  `mp4`). El barrido de `media_store` solo mira `media/`: estos archivos viven hasta que se borra el medio, la
  entrada, la base o el cliente.
- **Subida** (`POST .../entries/{entry_id}/media`): multipart con `file` y `description` (el panel) o JSON con
  `data_base64` o `url` (el MCP). Se normaliza en un hilo con `tool_media._normalize(data, None)` (mismos formatos y
  topes que los medios de las herramientas: imagen hasta 5 MB y 40 Mpx, lado de 1600; video hasta 16 MB solo
  H.264 + AAC → si no, 422 `media_invalid`; también 422 `media_too_large`). La `description` es obligatoria
  (hasta 200) y hasta 5 por entrada (409 `knowledge_media_limit`). Un `url` se baja con `runtime.SafeHttp` y el
  chequeo de destino `runtime.check_destination` (10 s, 16 MB, sin redirects): un host privado da 422
  `media_blocked`.
- **Cuota compartida:** `media_storage_mb` (0 → 403 `media_not_in_plan`) cuenta por `sha256` distinto los medios de
  las herramientas (`conversation_media` vivas) y los de la base (`knowledge_media`, que no vencen): el mismo
  `sha256` en las dos tablas cuenta una vez (`media_store.used_bytes` y `_already_saved`). Subir y borrar archivos
  se serializan con `media_store._lock_client`; con la cuota llena o sin disco (menos de `API_CONTENT_MIN_FREE_GB`),
  422 `media_no_space`.
- **Editar, borrar y servir:** `PATCH|DELETE /clients/{id}/knowledge-media/{media_id}` (descripción y `position`);
  `GET .../knowledge-media/{media_id}/file` sirve el archivo al panel (`FileResponse` con `nosniff` y
  `Cache-Control: private`), 404 de otro cliente o sin archivo. Cualquier cambio de medios rehace `media_text`, sube
  la `revision` de la base y deja el `embedding` en NULL, **sin llamar al proveedor dentro del lock**: subir, editar
  y borrar guardan la fila, el archivo y hacen commit sin red; una tarea en `BackgroundTasks` (después de responder)
  o el barrido `knowledge_embed_loop` embebe la entrada fuera de `media_store._lock_client`. La búsqueda léxica ya ve
  la descripción nueva tras el commit (`tsv` es generada). Borrar un medio, una entrada, una
  base o el cliente borra el archivo si ningún `knowledge_media` del cliente usa ese `sha256` (bajo el lock y
  después del commit); al borrar el cliente se saca su carpeta (`knowledge_media.drop_client`, junto a
  `api_content.drop_client`).
- **Búsqueda:** con un `channel` que muestra medios (`S.channel_shows_media`: WhatsApp y chat web; en voz no),
  `search` suma `media: [{id, tipo, descripcion}]` a cada resultado, en una consulta; `POST /knowledge/search` lo
  devuelve con `url` (la del panel, `.../knowledge-media/{id}/file`) para la miniatura.
- **Backup:** `knowledge/` entra al espejo incremental de R2, sin cifrar, como los audios: el espejo excluye solo
  `line-spool/` y `media/` ([`INFRA.md`](../INFRA.md), "Arranque, backup y cron"). Restaurar con `AUDIOS=1`
  ([`MIGRACION_SERVER.md`](../MIGRACION_SERVER.md), 1).
- **Envío (`send_media`):** herramienta de plataforma (`app/llm/platform_tools.py`, en `NAMES`: no se ejecuta, como
  `end_call`) que manda con la respuesta las fotos o videos de la base, solo en WhatsApp y chat web. Se decide una vez
  en el primer turno (`Progress.knowledge_send_media`: canal que muestra medios y alguna base del agente con medios en
  entradas habilitadas, `knowledge.bases_have_media`) y queda fijo en la conversación (prefix cache). Descripción:
  `{knowledge.media_when}, mandá con tu respuesta las imágenes o videos de la búsqueda (ids de media).`; `ids` es una
  lista de 1 a 5 strings. `platform_tools.apply` junta los ids sin repetir en `AgentTurn.knowledge_media` y el bucle
  corta; un id que no es texto se rechaza con el motivo fijo (`no salió de una búsqueda de esta conversación`).
- **Validación y guardado:** `search_knowledge` devuelve `media: [{id, tipo, descripcion}]` por resultado (solo en
  canales que muestran medios) y `TurnTools` suma esos ids a `Progress.knowledge_media_offered` (últimos 200, sin
  repetir). En `process_turn`, antes de `_merge_media`, `knowledge_media.resolve_for_send` corre en un hilo: un id
  tiene que estar en lo ofrecido (`no salió de una búsqueda de esta conversación`) y ser de una entrada habilitada de
  una base actual del agente, del cliente, con archivo (`no disponible`). El `MediaItem` (sha, mime, medidas,
  `caption` = descripción) va por el `StoreSink` del turno con origen `knowledge:<base>` y la revisión de la base
  (`media_store.MediaOrigin`): tope de 5 del turno compartido con los medios de las herramientas, cuota (el `sha256`
  ya está en `knowledge_media`, así que la copia en `media/` no suma), `Message.media`, caché de WhatsApp y URL
  firmada del chat web. Los rechazos de `StoreSink` usan su motivo fijo ("tope de 5 por respuesta", "sin espacio",
  "el plan no incluye imágenes ni videos"). `Message.knowledge_media` guarda `[{id, estado}]` (estado `enviado` o el
  motivo); `classic_history` reconstruye la llamada `send_media` y su resultado
  `{"enviados": [...], "no_enviados": [{"id", "motivo"}]}` (id fijo `call_send_media_<i>`),
  `render_analysis_conversation` agrega su línea entre `transfer_call` y `end_call`, y la traza deja una entrada
  `kind: control` por id con `origen: knowledge`, `entrada` y `base`. La copia en `media/` vence a 30 días y borrar el
  medio de la base no la borra. Una respuesta solo con medios sale sin texto: WhatsApp no manda mensaje vacío y el
  chat web no arma un globo de texto vacío. El catálogo `GET /variables/catalog` expone `defaults.knowledge_media_when`
  y las entradas de protocolo del resultado y los motivos.

## UI

En el panel del cliente, **Agentes > Conocimiento** (`/knowledge`), solo con la función en el plan (`PlanGate`
con `useFeatureLock('knowledge')`: aviso y contenido deshabilitado sin ella). Dos pestañas:

- **Entradas:** selector de base. Crear y borrar base solo para un Admin del cliente (un Usuario elige la base y
  edita sus entradas); una base usada por un agente vigente no se puede borrar. Tabla con buscador (`q`), alta y
  edición en modal (pregunta y respuesta), activar/desactivar, borrar con confirmación e **Importar CSV** (texto o
  archivo, columnas `base,pregunta,respuesta` o `pregunta,respuesta`) con el resultado y los errores por fila.
  **Probar búsqueda** consulta como el agente (`channel=webchat`) y muestra `score`, `semantic_score` y
  `lexical_score`; si no se pudo buscar, avisa **No se pudo buscar: <motivo>**. Cada resultado muestra las
  miniaturas de sus fotos y videos con la URL del archivo que devuelve la API.
  El modal de la entrada suma **Fotos y videos** (hasta 5): arrastrar y soltar o elegir archivos (imagen hasta 5 MB,
  video MP4 H.264 hasta 16 MB), con miniatura, **Descripción** obligatoria (hasta 200), subir/bajar y quitar; los ya
  guardados se ven con el archivo del panel, la descripción se guarda por fila y se borran con confirmación. En una
  entrada nueva los archivos quedan pendientes y se suben después de crearla; si una subida falla, la entrada ya
  creada queda visible con su alerta y el archivo pendiente para reintentar. Los errores de la API (motivo de un 422,
  cuota, tope de 5) se muestran en el modal.
- **Pendientes:** preguntas sin respuesta por ocurrencias, con enlaces a sus conversaciones (`/calls/<id>`), el
  borrador del equipo, la entrada parecida y, solo en pendientes, **Responder y agregar** (base, pregunta,
  respuesta y **Fotos y videos** opcionales con descripción obligatoria: crea la entrada y después sube cada archivo;
  si falla una subida avisa y deja **Subir medios** para reintentar sin volver a responder), **Fusionar con
  entrada** (una entrada del cliente; respuesta opcional para reemplazarla) y **Descartar** (con confirmación). Un
  pendiente que volvió muestra la insignia **Volvió**, **Respondida el <fecha> con «<título>» (<base>)** y el motivo
  probable (la entrada está desactivada, la base no está en el agente, la búsqueda no la encontró o la entrada ya no
  existe); **Fusionar con entrada** viene elegida con esa entrada.

El contador de pendientes se ve en el menú (junto a **Conocimiento**) y en la tarjeta de **Inicio**, solo si el
plan incluye la función. En soporte la escritura queda habilitada (como en agentes y herramientas). La sección
**Conocimiento** del editor del agente está en [`GUIA_UI.md`](../../GUIA_UI.md): elige las bases, **Cuándo
buscar**, **Cuándo mandar fotos y videos** (visible si alguna base elegida tiene medios), **Resultados por
búsqueda** y los huecos del agente.

## Pendientes

- **Privacidad:** los embeddings salen a OpenRouter (entradas con las descripciones de sus medios, la consulta del
  modelo y las preguntas de los huecos) sin cambiar la política de privacidad vigente; queda revisarla.
- **Medición de `qwen/qwen3-embedding-8b` (paso 0 de E1): bloqueada por la key.** Con la `EMBEDDINGS_API_KEY` de dev,
  `POST https://openrouter.ai/api/v1/embeddings` devolvió **401 «User not found»** (key inválida): no se pudieron
  medir p50/p95 en frío (cliente por pedido) ni en caliente (keep-alive), ni confirmar la dimensión (4.096 esperadas,
  16 KB por vector). El tope de `KNOWLEDGE_EMBED_TIMEOUT_MS` (800) y el default (`qwen/qwen3-embedding-8b`) no se
  cambiaron sin medir.
- **pgvector** si un cliente supera el tope de la fase 1: 2.000 entradas por cliente.
