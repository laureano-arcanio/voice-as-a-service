# Conexiones de LLM y tu propio agente

El cliente conecta su proveedor de LLM con su key (BYOK) y cada agente elige qué LLM contesta desde qué turno, con
el servidor propio de respaldo; o conecta su propio agente (un endpoint compatible con OpenAI) y Atentina pone la voz,
la telefonía y los minutos. También: los hiperparámetros de generación por agente, el catálogo de modelos de Atentina
que administra el admin y su uso en el agente (por etapa y en la extracción). Estado: conexiones en producción desde
el 15-oct-2026; "Tu propio agente", desde el 26-oct-2026; el catálogo de modelos y el agente por slug (fase B). Plan: las conexiones BYOK, en todos los
planes; "Tu propio agente", con `tiers.external_agent` (clave `external_agent` de `TIER_HAS`; hoy Sucursal e Interno).

## Modelo de datos

- `llm_connections` (migración 0016): `client_id`, `name`, `kind` (`openai_compatible` \| `openrouter` \|
  `anthropic`), `base_url`, `api_key_enc` (Fernet con `WA_TOKEN_KEY`), `last4`, `default_model`, `json_mode`,
  `created_by`, `last_test_at`/`_ok`/`_detail`, `revoked_at` (baja lógica).
- `tiers.external_agent` (migración 0030): booleano del plan, sin ajuste por cliente.
- En la definición versionada del agente (`app/conversation/models.py`):

```json
"llm": {
  "stages": [
    {"from_turn": 1},
    {"from_turn": 2, "model": "atentina-conversational-v1"},
    {"from_turn": 4, "connection": "<id>", "model": "gpt-4.1-mini", "generation": {"params": {"temperature": 0.3}}},
    {"from_turn": 8, "connection": "<id openrouter>", "model": "deepseek/deepseek-v4.1-flash-1017",
     "provider": {"only": ["nebius/fp4"], "allow_fallbacks": false, "require_parameters": true}}
  ],
  "fallback_local": true
},
"generation": {"params": {"temperature": 0.7, "max_tokens": 400}},
"external": {
  "connection": "<id>", "model": null, "system": null,
  "first_token_timeout_ms": 4000, "error_message": "Disculpá, se me cortó. ¿Me lo repetís?",
  "max_errors": 2, "on_errors": "hang_up"
}
```

- `llm` (`LlmPlan`): hasta 3 etapas; la primera empieza en el turno 1 y `from_turn` crece. Sin `connection` ni
  `model` es el modelo default de la plataforma; sin `connection` y con `model`, un modelo de Atentina por slug
  (catálogo, "Modelos de Atentina"); con `connection`, una conexión del cliente y `model` obligatorio. Sin `llm`, el
  propio en todos los turnos. Cada tramo es un `LlmTarget` (`app/conversation/models.py`).
- **Turno** = el N-ésimo mensaje del usuario (la apertura no cuenta), derivado de `state.messages`: sobrevive a
  reinicios y es igual en voz, WhatsApp y campañas. En WhatsApp cuenta por conversación.
- Cambiar etapas o modelo es una versión nueva del agente; las conversaciones en curso siguen con la suya.
- `analysis.llm` (`LlmTarget`, opcional): el modelo de la extracción. Sin él usa la etapa del turno que la lanza;
  con él, ese modelo de Atentina (`model` por slug) o esa conexión, con sus defaults y su `generation` (no la del
  agente, pensada para conversar).
- `provider` (`OpenRouterProvider`, `app/llm/openrouter.py`), **exclusivo de una etapa con conexión
  OpenRouter**: fija qué proveedores atienden esa etapa. No está en `llm_connections`: el enrutado es de la
  etapa, no de la conexión (al guardar, 422 si la conexión no es `openrouter`; `provider` sin `connection`
  es error de modelo).
  - `only`: hasta 10 tags, minúsculas/números/guiones con 0 a 3 barras (`baseten`, `openai/flex`,
    `deepinfra/fp8/priority`); se normalizan (espacios y mayúsculas afuera, sin duplicados) y un tag inválido
    es error de guardado. Sin tags se normaliza a `None` (no se guarda un objeto vacío). Los tags no se validan
    contra la API al guardar: asiste el catálogo de la UI y OpenRouter termina de validar en el pedido.
  - `allow_fallbacks` (default `true`): si los fijados fallan, OpenRouter puede elegir otros.
  - `require_parameters` (default `true`): solo proveedores con todo lo que pide el pedido (json_schema, tools).
- `external` (`ExternalConfig`): `model` vacío = `default_model` de la conexión; `system` (hasta 20.000) se antepone
  si está; `first_token_timeout_ms` 500 a 20.000; `max_errors` 1 a 10; `on_errors` `hang_up` o `transfer:<área>`
  (el área tiene que estar en `handoff.areas`). Un agente con `external` no lleva `tools` del cliente. Sí lleva `workflows` (antes y después de la conversación; [HERRAMIENTAS.md](HERRAMIENTAS.md#workflows-antes-y-después-de-la-conversación)): el pre-call llega al endpoint por `X-Atentina-Variables`, no como prompt, y el panel los conserva y edita.

## API

`app/api/routers/llm_connections.py`, prefijo `/api/v1/clients/{client_id}/llm-connections`. Cliente: las suyas
(sesión o API key `calls`/`mcp`; `mcp_read` solo lee); admin: las de cualquiera.

| Ruta | Qué hace |
|---|---|
| `GET` | conexiones vigentes, con `used_by` (agentes que la usan) |
| `POST` | crea: `name`, `kind`, `base_url` (solo `openai_compatible`), `api_key`, `default_model` |
| `PATCH /{id}` | renombra, cambia URL o modelo, rota la key |
| `POST /{id}/test` | `{model?, mode}`. `mode: llm`: pedido real con salida `json_schema` (tope 2048 tokens); guarda el resultado y `json_mode`. `mode: external`: un turno en streaming con `end_call`, mide el primer texto ("streaming · primer texto N ms") |
| `GET /{id}/models` | modelos del proveedor |
| `DELETE /{id}` | baja (`revoked_at`); los agentes que la usan caen al propio si tienen `fallback_local`, si no el turno falla |

- `GET /api/v1/llm/params` (`app/api/routers/llm_params.py`): catálogo de parámetros por proveedor, los defaults del
  modelo default del catálogo y `models` (los de Atentina que puede usar el cliente), para el editor.
- `GET /api/v1/llm/models` (mismo router): los modelos de Atentina que puede usar el cliente, el default primero:
  `{slug, label, description, is_default, params, defaults, thinking_defaults}`. El `slug` va en `model` de una etapa
  sin `connection` y en `analysis.llm.model`. Nunca el servidor, la key ni el id del modelo en el proveedor. Requiere
  sesión del panel (no API key).
- `GET /api/v1/llm/openrouter-providers?model=<autor/nombre>` (mismo router): los proveedores de OpenRouter que
  atienden un modelo —`[{tag, provider_name, quantization, supports_json_schema, supports_tools}]`, deduplicados por
  `tag`— para el selector de `provider.only` del editor. Requiere sesión del panel (no API key); llama a la API
  pública de OpenRouter sin la clave del cliente, con caché de 5 min por modelo y validación del slug antes de armar
  la URL. Modelo inválido, de red caído o inexistente → 422 (`Invalid`); la UI deja escribir el tag a mano.
- Al guardar un agente (`app/services/agents.py`): cada `llm.stages.N.connection` y `analysis.llm.connection` es del
  cliente y está vigente; cada `model` sin `connection` (etapa o `analysis.llm.model`) es un slug que existe, está
  habilitado y está disponible para el cliente (`get_catalog().available`, 422 en `llm.stages.N.model` o
  `analysis.llm.model`). `external.connection` además es `openai_compatible`, y el plan incluye la función (429
  `external_agent_not_in_plan`). Los parámetros de `generation` se validan contra el catálogo.
- MCP (`app/mcp/catalog.py`): `list_llm_connections`, `create_llm_connection`, `update_llm_connection`,
  `delete_llm_connection`, `test_llm_connection` (con `mode: external`), `list_llm_connection_models`,
  `list_llm_params` y `list_llm_models` (solo OAuth); `external`, `llm` y `analysis.llm` entran por
  `create_agent`/`update_agent`. Los evals del agente aceptan `{connection_id: null, model: <slug>}` como variante
  (etiqueta `LLM de Atentina · <label del catálogo>`).
- La API de inferencia (`/api/v1/inference`, [`../API_INFERENCIA.md`](../API_INFERENCIA.md)) es solo del servidor
  propio. STT y TTS son siempre propios.

## Modelos de Atentina

El admin da de alta los servidores de inferencia y sus modelos; hay un default de **chat** (contesta sin plan y es el
respaldo de todos) y uno de **embeddings** (lo usan todos los clientes en la base de conocimiento, sin respaldo: ver
[CONOCIMIENTO.md](CONOCIMIENTO.md)). El catálogo vive en la base y lo leen el motor, la API de inferencia, el editor,
el worker y el embedder a través de `get_catalog()` (`app/llm/catalog.py`). El cliente elige un modelo de chat del
catálogo en una etapa (`model` sin `connection`) y en `analysis.llm`; los ve en `GET /llm/models`, que nunca lista los
de embeddings. Las conexiones BYOK del cliente no cambian.

### Modelo de datos

- `inference_servers` (migración 0069): `name`, `kind` (`openai_compatible` | `openrouter`), `base_url`,
  `api_key_enc` (Fernet con `WA_TOKEN_KEY`; NULL = clave interna `VLLM_API_KEY`), `last4`, `affinity`, `retries`,
  `timeout`, `enabled`.
- `inference_models` (0069, 0080): `slug` inmutable, `label`, `description`, `server_id`, `model` (el id en el
  servidor), `task` (`chat` | `embedding`, inmutable), `provider` (solo OpenRouter), `reasoning`
  (`template` | `effort` | `none`), `params` (los parámetros que acepta), `defaults` y `thinking_defaults`,
  `query_prefix` (hasta 500 caracteres; prefijo que se antepone solo a la consulta de embeddings, no a las entradas),
  `is_default` (índice único parcial por `task`: uno de chat y uno de embeddings), `enabled` y la última prueba.
  Un modelo `embedding` no lleva `params`, `defaults`, `thinking_defaults`, `provider` ni razonamiento.
- `inference_server_clients` (0070): un cliente habilitado en un servidor restringido, PK `server_id` + `client_id`,
  `api_key_enc` (NULL = la key global del servidor), `last4`, `created_by`.
- Un servidor es **restringido** si es `openrouter` o si su host no está en `INFERENCE_INTERNAL_HOSTS` (más el host
  de `VLLM_LLM_BASE_URL`). El default de chat tiene que estar en un servidor `openai_compatible` no restringido; el de
  embeddings puede estar en OpenRouter (restringido) y lo usan todos los clientes. Ningún default se puede deshabilitar
  ni des-marcar sin marcar otro, y el servidor de un default no se deshabilita; rotar la key de un servidor restringido
  con el default de embeddings está permitido (solo restringe el default de chat).

### Catálogo

- `DbCatalog` carga las tres tablas una vez en forma sincrónica al crear el catálogo (antes de la primera
  lectura: un CLI o los primeros pedidos ya ven el default de la base, no el del `.env`) y después las refresca
  cada 30 s en un hilo, fuera del turno: el turno lee lo último cargado. Si la carga falla al arrancar, o si no hay
  default, responde el `EnvCatalog` del `.env`.
- **Chat y embeddings por separado:** `default()`, `get(slug)`, `entries()`, `access(slug, client_id)` y `stamp` son
  solo de chat (los leen el resolver, `_check_llm` de `services/agents.py`, `GET /llm/models` y el editor). Los
  embeddings tienen `embedding_default()` (`EmbeddingSpec`: URL, key global, headers de OpenRouter, modelo,
  `query_prefix` y slug; la key no se imprime), `embedding_entries()`, `embedding_access(client_id)` y
  `embedding_stamp`. Si la base no tiene default de embeddings (o no cargó), rige el del `.env` con slug fijo
  `atentina-embeddings-v1` (el mismo que siembra el seed: sembrar no cambia la huella); sin `EMBEDDINGS_API_KEY` no
  hay default de embeddings.
- **Keys por cliente en el default de embeddings:** si el cliente tiene fila en el servidor del default, sus textos
  usan su key propia (o la global si la fila no tiene key); si no tiene fila, la global. Una fila con key ilegible no
  cae a la global (la búsqueda de ese cliente vuelve con error). Es el mismo modelo, así que los vectores se comparan
  igual.
- Cada fila de chat se traduce a `ModelSpec` (`app/llm/spec.py`): `Server` con la key (cifrada o interna) y los
  headers de OpenRouter; `Dialect` con `params`, `reasoning`, `affinity`, `retries`, `provider` y `tokens_field`
  (`max_completion_tokens` en `api.openai.com`); los defaults del modelo. La generación del agente y la etapa se
  suman como en las BYOK. Una fila de embeddings se traduce a `EmbeddingSpec` (sin dialecto ni defaults).
- `entries()` da los metadatos de cada modelo de chat (slug, label, description, enabled, is_default, server_id);
  `access(slug, client_id)` dice si el cliente lo puede usar y con qué key, y `available(slug, client_id)` es su
  `allowed`. Los modelos de un servidor restringido, solo para los clientes con fila; los de un servidor propio,
  para todos. El admin de la plataforma (`client_id=None`) no se restringe.
- Las keys por cliente se descifran en el mismo refresco, en el hilo: el turno lee la key de memoria, como el resto
  del catálogo. Una fila sin `WA_TOKEN_KEY` o con una key que no descifra **no sirve**: sus agentes pasan al default
  con el motivo en la traza, sin caer a la key global del servidor (ver "Disponibilidad y keys por cliente").
- El seed (`app/cli.py`, corre en `make migrate`) crea, si no hay modelos de chat, el servidor `vLLM propio`
  (`http://vllm-llm:8000/v1`, clave interna, afinidad, 2 reintentos) y `atentina-conversational-v1` (el modelo de
  `env_spec()`, `template`, sus defaults) como default de chat. Con `EMBEDDINGS_API_KEY` y si no hay ningún modelo
  `embedding`, crea el servidor `Embeddings` (`openrouter` si `EMBEDDINGS_URL` es la de OpenRouter; si no,
  `openai_compatible` con `check_server_url`) con la key cifrada y el modelo `atentina-embeddings-v1` default
  (`EMBEDDINGS_MODEL`, default `qwen/qwen3-embedding-8b`, y `EMBEDDINGS_QUERY_PREFIX`). Sin key o sin `WA_TOKEN_KEY`
  no crea nada (lo loguea). Todo es idempotente.

### Disponibilidad y keys por cliente

Los modelos de un servidor **restringido** (OpenRouter o un host público, como una GPU alquilada) son solo de los
clientes habilitados: el admin agrega una fila en `inference_server_clients` desde Administración > Modelos. La fila
usa la key global del servidor; con `api_key`, la propia del cliente (cifrada con `WA_TOKEN_KEY`, solo se ve `last4`).
Rotar la key es otro `PUT`; quitarla es otro `PUT` sin `api_key`. En un servidor no restringido las filas no tienen
efecto: sus modelos son de todos y se usa la key del servidor.

- `GET /llm/models` (y el guardado del agente) listan solo lo disponible para el cliente del principal; en runtime,
  un modelo no disponible o con la key ilegible lo contesta el default con `fallback_reason` en la traza.
- El cliente no ve, edita ni sabe que existe su key: `GET /llm/models` no la menciona y las rutas son del admin
  (`AdminPrincipal`: un cliente y un admin en "ver como cliente" reciben 403). Tampoco sale el texto cifrado.
- El límite de gasto se pone en la key del proveedor (OpenRouter), no en la plataforma: al llegar, el pedido falla y
  el turno lo contesta el default si la etapa tiene `fallback_local`. El circuito es por
  `atentina:<slug>|<cliente o global>`: la key de un cliente que llega a su límite no corta el modelo a los demás, y
  los que comparten la global comparten el circuito.
- Deshabilitar a un cliente deja sus agentes con el default en el turno siguiente al refresco (≤ 30 s).
- El default de chat no puede quedar en un servidor restringido, ni al marcarlo ni al editar la URL del servidor; el
  de embeddings sí puede (OpenRouter). El servidor de cualquiera de los dos no se deshabilita.

### API del admin

`app/api/routers/admin_llm.py`, prefijo `/api/v1/admin`. Todo pide sesión de admin: un cliente, una API key o un admin
en "ver como cliente" reciben 403. La key no se devuelve nunca: solo `last4` y `has_key` (o `has_own_key` por cliente).

| Ruta | Qué hace |
|---|---|
| `GET /llm-servers` | servidores, con `last4`, `has_key` y `restricted` |
| `POST /llm-servers` | alta: `name`, `kind`, `base_url` (solo compatible), `api_key` opcional, `affinity`, `retries`, `timeout` |
| `PATCH /llm-servers/{id}` | nombre, URL, rotar o quitar la key, afinidad, reintentos, timeout, `enabled` |
| `POST /llm-servers/{id}/test` | lee los modelos que sirve (`GET /models`) y devuelve `{ok, detail, models}`; no guarda |
| `GET /llm-servers/{id}/clients` | clientes habilitados: `client_id`, `name`, `last4`, `has_own_key` |
| `PUT /llm-servers/{id}/clients/{client_id}` | habilita al cliente: `api_key` opcional (sin ella, la global del servidor; rotar es otro PUT) |
| `DELETE /llm-servers/{id}/clients/{client_id}` | le quita el cliente al servidor |
| `GET /llm-models` | modelos, con `used_by` (agentes vigentes que usan el slug; 0 en los de embeddings) y, en el default de embeddings, `index: {done, total}` (entradas y huecos con la huella actual sobre el total) |
| `POST /llm-models` | alta: `slug`, `label`, `server_id`, `model`, `task` (`chat` o `embedding`), `provider`, `reasoning`, `params`, `defaults`, `thinking_defaults`, `query_prefix`, `is_default`, `enabled` |
| `PATCH /llm-models/{id}` | edita; el `slug` y el `task` no cambian (`slug_immutable`, `task_immutable`) |
| `POST /llm-models/{id}/test` | la prueba del modelo y guarda el resultado: en chat, salida JSON guiada (`json_schema`); en embeddings, embebe dos textos y devuelve «N dimensiones · M ms» |
| `GET /llm-models/{id}/reindex-preview?model=` | para un modelo de embeddings: `{entries, gaps, tokens, cost_usd}` que quedarían con otra huella si se pone `model` (sin él, el actual); tokens estimados (caracteres / 4); `cost_usd` con el precio por token de la API pública de OpenRouter (caché de 5 min; `null` si el servidor no es OpenRouter o no trae precio) |

- Reglas: `base_url` con host en `INFERENCE_INTERNAL_HOSTS` (o el de `VLLM_LLM_BASE_URL`) o `check_base_url`
  (https y host público); `params` solo los del protocolo del servidor; `defaults` y `thinking_defaults` con
  `params.validate_params` y dentro de `params`; `provider` solo en OpenRouter; un solo default por `task` (marcar otro
  des-marca el anterior de ese tipo); un `embedding` no lleva `params`, `defaults`, `thinking_defaults`, `provider` ni
  razonamiento (`invalid_embedding`), y `query_prefix` admite hasta 500 caracteres.
- **Cambiar el default de embeddings:** al crear un `embedding` default o editar uno que deja otro default, otro
  `model` u otro servidor del default, la ruta refresca el catálogo en el acto (sin esperar los 30 s) y llama a
  `knowledge.kick()` después del commit para que el barredor recalcule todo sin esperar el tick; ver
  [CONOCIMIENTO.md](CONOCIMIENTO.md), "Búsqueda".
- `POST /llm-models/{id}/test` en chat es la misma prueba que `POST /llm-connections/{id}/test` (`mode: llm`): tope
  2048 y `json_schema` obligatorio; un modelo que no lo soporta no sirve para extraer.

## Avisos al validar y guardar

`app/services/llm_warnings.py`. `POST /agents/validate` (`ValidationOut.warnings`) y `POST /agents` /
`PUT /agents/{id}/definition` (`AgentDetail.warnings`) devuelven `[{path, code, message}]`; no bloquean nada.
`GET /agents/{id}` no los calcula. `path` es el tramo: `llm.stages.N.connection`, `llm.stages.N.model`,
`analysis.llm.connection` o `analysis.llm.model`.

| Código | Cuándo |
|---|---|
| `connection_test_failed` | la conexión tiene `last_test_ok=false`; el mensaje lleva `last_test_detail` (todos los kinds) |
| `model_missing` | una etapa OpenRouter sin `model` |
| `free_model` | el modelo termina en `:free`: el tope por minuto de OpenRouter da 429 con dos turnos a la vez y suele exigir compartir los datos |
| `model_not_found` | el catálogo público (`provider_catalog`) da 404 |
| `model_no_endpoints` | el catálogo responde una lista vacía |
| `invalid_model` | no cumple `MODEL_PATTERN` |
| — | `openai_compatible` y `anthropic`: solo el aviso de la conexión; no hay catálogo público y consultarlo con la clave del cliente sería pegarle a su endpoint en cada tecla |

Con un sufijo (`x:nitro`) se prueba el slug base antes de decir que no existe. Si el catálogo no responde
(`catalog_unreachable`), no hay aviso. Los aciertos y los 404 se cachean `CATALOG_TTL` (5 min): la validación
del editor pega en cada tecla (debounce de 500 ms) y la primera consulta de un modelo nuevo espera hasta
`CATALOG_TIMEOUT` (5 s). Aislamiento: en validate solo se miran conexiones vigentes con
`p.can_access(row.client_id)`; al guardar, las del cliente del agente. La de otro cliente no da aviso ni
detalle. Descartado bloquear el guardado: OpenRouter puede no responder, el catálogo puede no listar un slug
que sí enruta y el circuito es por conexión + modelo, así que un modelo mal puesto ya no tumba a los demás
agentes.

## Flujo: LLM por etapa (modelos de Atentina y BYOK)

`app/llm/resolver.py`, `LLMResolver.for_turn(workflow, turn, client_id)` y `for_analysis(workflow, turn, client_id)`:

1. Sin plan o etapa sin `connection` ni `model`: el `LLMClient` del modelo default del catálogo
   (`app/llm/catalog.py`) con los parámetros del turno (cacheado por combinación y `stamp` del catálogo, porque las
   opciones se hornean al construirlo).
2. Etapa con `model` y sin `connection`: el `LLMClient` de ese modelo de Atentina (`LLMClient.of` de su `ModelSpec`),
   cacheado por slug, `stamp`, generación y key. Con una fila en `inference_server_clients`, se le habla con la key
   del cliente si tiene; si no, con la global del servidor. La traza es `{provider: "atentina", model: <slug>}`. Un
   slug inexistente, deshabilitado, no disponible para el cliente o con la key ilegible lo contesta el default
   **siempre** (lo rompió Atentina, no el cliente), con `provider: "local"`, `fallback_from` y `fallback_reason` en la
   traza. El circuito es por `atentina:<slug>|<cliente o global>` (la key usada): la de un cliente que llega a su
   límite no corta el modelo a los demás.
3. Etapa externa: un `TurnLLM` con el cliente del proveedor y el propio de respaldo.
   - `openai_compatible` y `openrouter` (URL fija `https://openrouter.ai/api/v1`): `LLMClient` con el dialecto de
     la conexión (`byok_spec`, `app/llm/spec.py`); sin reintentos del SDK; `max_completion_tokens` en `api.openai.com`.
   - `anthropic` (URL fija): `AnthropicClient` (`app/llm/anthropic_client.py`) sobre la Messages API: `system` aparte,
     la conversación empieza siempre con el usuario, herramientas como `tool_use`/`tool_result`, salida JSON por
     `output_config.format`, streaming con `messages.stream`.
   - En una etapa `openrouter` con `provider`, ese objeto viaja en **cada pedido de la etapa** (turno, extracción y
     `structured`): el resolver lo pasa a `LLMClient`, que lo manda por `extra_body` (el SDK lo fusiona al body). Las
     demás conexiones no lo mandan: el resolver solo lo pasa si `kind == "openrouter"`, y la cache del cliente incluye
     el `provider` para que dos etapas con distinto enrutado no compartan cliente.
4. El texto va al TTS a medida que llega; las herramientas (de plataforma y del cliente) van por function calling
   nativo (ver [HERRAMIENTAS.md](HERRAMIENTAS.md)). La extracción de datos usa `analysis.llm` si está (su modelo y su
   `generation`, sin la del agente) o, sin él, la etapa del turno que la lanza (`for_analysis`).
5. **Respaldo** (`fallback_local`): si el proveedor falla, ese turno lo contesta el propio y la traza lo marca
   (`provider: local`, `fallback_from`, `fallback_reason`). El motivo lleva el código HTTP cuando lo hay
   («BadRequestError 400»); sin código, el tipo del error. No hay respaldo si ya empezó a hablar (sonaría doble) ni
   si ya ejecutó una herramienta del cliente (la repetiría): el error sube.
6. **Circuito:** la llave (`breaker_key`) es conexión + modelo + `provider.only` ordenados: 3 errores del servicio
   seguidos en esa llave (turnos y extracciones) la saltean 30 s. Cuentan los errores del servicio: sin código HTTP
   (timeout, conexión, `refusal` de Anthropic) o 401, 403, 408, 429 y ≥ 500. No cuentan los del pedido —400, 404,
   409, 413, 422—: son de un agente (modelo inválido, parámetros, herramientas, contexto largo) y son rápidos, así que
   saltearlos no ahorra latencia. Timeout de 20 s por pedido externo.
7. Una conexión revocada, de otro cliente o con la key ilegible no se usa (con respaldo contesta el propio; sin él,
   `LlmUnavailable`). Los cambios llegan a `app` y `agent` en ≤ 30 s (caché de conexiones y refresco del catálogo).

La traza de cada turno y de cada extracción (`Message.llm`) dice proveedor y modelo: `atentina` con el slug para un
modelo de Atentina, `local` con `fallback_from` para el respaldo, y el kind de la conexión (`openrouter`,
`openai_compatible`, `anthropic`) para una BYOK. La UI los muestra en el detalle de la conversación y el reporte
técnico (`by_provider`).

## Hiperparámetros por agente

- `Workflow.generation` es el default del agente; `LlmStage.generation` lo pisa en su tramo (también en una etapa
  local). El `temperature` suelto de una etapa vieja se pliega ahí.
- Catálogo en `app/llm/params.py`; `Param.wire` dice dónde viaja cada uno (es del protocolo, no del modelo):

| Parámetro | Dónde viaja | Lo ofrece la UI para |
|---|---|---|
| `temperature`, `top_p`, `max_tokens` | body (`max_tokens` con el nombre del dialecto) | todos (Anthropic: `max_tokens` con piso de 2048, porque el razonamiento adaptativo cuenta contra él) |
| `presence_penalty` | body | servidor propio, `openai_compatible`, `openrouter` |
| `repetition_penalty` | `extra_body` | servidor propio, `openrouter` |
| `top_k`, `min_p`, `thinking_token_budget` | `extra_body` | servidor propio |
| `enable_thinking` | `extra_body.chat_template_kwargs` | servidor propio |
| `reasoning_effort` (`low`/`medium`/`high`) | body | `openai_compatible`, `openrouter` |
| `effort` (`low`/`medium`/`high`) | `output_config` | `anthropic` (default `low`) |

- El pedido lo arma `LLMClient` (`app/llm/client.py`) con las capacidades del modelo, no con el nombre del
  proveedor: un `ModelSpec` (`app/llm/spec.py`: servidor, id del modelo, generación por defecto sin y con
  razonamiento) y su `Dialect`:

| Capacidad | Servidor propio (`env_spec`) | `openai_compatible` / `openrouter` (`byok_spec`) |
|---|---|---|
| `params` (lo que no está, se descarta) | los de vLLM de la tabla | `temperature`, `top_p`, `presence_penalty`, `max_tokens`, `reasoning_effort` (OpenRouter suma `repetition_penalty`) |
| `reasoning` | `template`: `chat_template_kwargs.enable_thinking` y, prendido, `thinking_token_budget` | `effort`: `reasoning_effort` |
| `affinity` (header `X-Atentina-Conversation-Id`) | sí | no |
| `retries` del SDK | 2 | 0 |
| `provider` (enrutado en `extra_body`) | no | solo `openrouter` |
| `tokens_field` | `max_tokens` | `max_completion_tokens` en `api.openai.com` |

- Generación efectiva: la del modelo (la de razonamiento si `enable_thinking` queda prendido) → `thinking` del
  pedido (el resumen de una derivación lo apaga) → agente → etapa. El tope de salida: etapa → el de la llamada →
  el del modelo.
- Anthropic: `output_config.effort` solo en los 4.6+ y 5.x; `temperature`/`top_p` solo en los anteriores a 4.7 (los
  4.7+ y 5.x los rechazan); no se manda `thinking` (algunos modelos no admiten apagarlo); un `refusal` es un error del
  turno (lo toma el respaldo).
- La generación por defecto del modelo en uso sale de sus `defaults` y `thinking_defaults` en Administración >
  Modelos. El seed los arma con `LLM_TEMPERATURE`/`LLM_TOP_P`/`LLM_TOP_K`/`LLM_MIN_P`/`LLM_THINKING` con tope
  `LLM_THINKING_BUDGET` del `.env` (`env_spec`), que también es el respaldo sin base; lo no definido no se manda. Una
  conexión externa no trae generación propia: solo usa lo de `generation`.

## Flujo: tu propio agente

`app/llm/external.py` (`ExternalAgents`) y `_external_turn` en `app/conversation/engine.py`. El agente del cliente
contesta cada turno; Atentina pone número, telefonía, VAD, turnos, interrupciones, STT, TTS, apertura (de la
definición, puede ir pregenerada), grabación, minutos, eventos y derivación. Vale en todos los
canales que pasan por el motor (llamadas, WhatsApp, link para llamar, campañas, `/api/v1/conversations`).

**Pedido** (Atentina → cliente): `POST {base_url}/chat/completions` con `Authorization: Bearer <key de la conexión>`,
`stream: true`, `model`, `messages` (historial completo en cada turno, sin prompt nuestro salvo `external.system`;
lo que dijo una persona del equipo va como `assistant` con `name`), `tools` y `user: <conversation_id>`.

- Herramientas: `end_call` con `motivo` (`terminada`, el cierre normal, o `fuera_de_tema`: la conversación no tenía
  que ver con el objetivo) y,
  en una llamada de voz con áreas (o un WhatsApp de texto con áreas con plantilla), `transfer_call` con `area`
  (`app/llm/platform_tools.py`). Un argumento desconocido (ej. un `outcome` de un endpoint viejo) se ignora sin error.
  Con `turn_attention`, también `repeat_last_reply`, con `turn_attention.repeat_when` en su descripción.
- Textos de la definición: aplican `turn_attention.repeat_when` y `handoff.summary_prompt` (el resumen para la persona
  del equipo lo pide el LLM de la plataforma); `channels` y `analysis.summary_instructions` no (no hay system prompt
  nuestro ni extracción).
- Datos de la llamada **solo en headers** (el cuerpo lleva solo campos estándar: un endpoint que reenvía a OpenAI
  rechazaría los desconocidos): `X-Atentina-Conversation-Id`, `-Channel`, `-Mode`, `-Direction` (`inbound` u
  `outbound`), `-From`, `-To`, `-Agent`, `-Turn` (1 = primer mensaje de la persona) y, si hay, `-Variables`: JSON
  ASCII de las variables visibles de la conversación (defaults, datos del contacto o de la campaña, `variables` del
  pedido y lo que trajo el pre-call), siempre válido y de hasta 2000 caracteres (lo que no entra se deja afuera; un
  texto largo, recortado). Las ocultas (`hide`) y los secretos nunca van. Los vacíos no van.

**Respuesta** (cliente → Atentina): SSE de chat completions. `delta.content` va al TTS a medida que llega;
`delta.tool_calls` con `end_call` corta después de decir lo escrito, con `transfer_call` deriva. Otras herramientas
se ignoran y quedan en la traza. Los tokens de `usage`, si vienen, se guardan.

**Errores** (sin respaldo con el LLM propio: no tiene el prompt del cliente):

| Caso | Qué pasa |
|---|---|
| Sin primer texto ni herramienta en `first_token_timeout_ms`, error HTTP o respuesta que no es SSE | se dice `error_message`, la traza guarda el error; tope del turno entero 30 s |
| Respuesta sin texto ni herramientas | `empty_response`, igual que un error |
| `max_errors` seguidos (`progress.external_errors`, vuelve a 0 con un turno bueno) | `on_errors`: cortar (`ended_reason=external_error`) o derivar al área |
| Se corta después de empezar a hablar | queda lo dicho, el error va a la traza y no cuenta |
| Conexión revocada, de otro cliente o key ilegible | `connection_unavailable`, cuenta como error |
| El plan ya no incluye la función | dice `error_message` y corta (`ended_reason=external_agent_not_in_plan`) |

Conexión y plan se cachean 30 s. No hay circuito por conexión. Turnos deshechos: si la persona sigue hablando y la
respuesta no llegó a sonar, el turno se deshace y el siguiente pedido trae el mensaje completo; el historial que manda
Atentina es la fuente de verdad (el endpoint que guarde estado lo indexa por `conversation_id` y tolera turnos
repetidos con otro texto). Si la persona interrumpe, se cierra el stream.

**Ejemplo:** `examples/agente-externo/server.py` (FastAPI): antepone su prompt y reenvía a cualquier LLM compatible
con OpenAI, pasando `end_call`/`transfer_call` tal cual. La documentación pública está en la landing
(`/desarrolladores/docs/tu-propio-agente`).

## UI

- **Agentes > Modelos** (`/models`, `web/src/features/llm/ModelsPage.tsx`) y la pestaña Modelos de la ficha del
  cliente para el admin (`LlmConnectionsSection.tsx`): alta con prueba automática, rotar la key, baja.
- Editor del agente (`web/src/features/agents/`): sección "Modelo de lenguaje" (`LlmSection.tsx`, etapas por turno y
  respaldo; `GenerationEditor.tsx` para los parámetros) y sección "Tu propio agente" (`ExternalSection.tsx`, dentro de
  `PlanGate` `external_agent`): el switch agrega o quita `external`; se elige la conexión `openai_compatible`, modelo,
  prompt opcional, mensaje de error, espera, errores seguidos y qué hacer después. Con `external` se ocultan Modelo de
  lenguaje, Prompt y las variables y los datos del análisis.
- **Modelos de Atentina en una etapa** (`GET /llm/models`): el selector "Contesta" lista los modelos disponibles para
  el cliente, el default primero y con "(predeterminado)", y después las conexiones BYOK. Con un modelo de Atentina no
  hay campo de modelo ni `connection`: se guarda su `slug` en `model`. Sus `params` y `defaults` arman "Parámetros de
  esta etapa" (`web/src/features/llm/models.ts`); con una conexión, los del `kind`. Un slug guardado que el cliente ya
  no tiene se muestra como "Modelo no disponible" y avisa que en el turno contesta el default. Elegir un modelo de
  Atentina limpia el modelo del proveedor y los tags de OpenRouter.
- **Modelo de la extracción** (`AnalysisLlmEditor.tsx`, en Análisis al terminar): "El de la conversación" (sin
  `analysis.llm`, el de la etapa del turno) o un modelo de Atentina (slug sin `connection`) o una conexión, con sus
  defaults y "Parámetros de la extracción" (no la generación del agente). Elegirlo ya manda el análisis a la
  definición aunque no haya datos ni prompt.
- **Proveedores de OpenRouter por etapa** (solo en la sección "Modelo de lenguaje", nunca en el modal de conexión):
  con una etapa `kind=openrouter`, el selector "Proveedores de OpenRouter" (`TagsInput`, hasta 10 tags) autocompleta
  del catálogo del modelo de esa etapa (`GET /llm/openrouter-providers`) y admite texto libre si el catálogo falla o
  no hay modelo; los chips guardan en `provider.only`. Debajo, los switches "Permitir otros proveedores"
  (`allow_fallbacks`) y "Solo proveedores que soportan todo lo que pedimos" (`require_parameters`), deshabilitados sin
  tags. Un tag del catálogo sin `structured_outputs` o sin `tools` se marca en rojo; uno que no aparece (texto libre o
  modelo cambiado), con un aviso suave — al cambiar el modelo los tags se mantienen. Cambiar la conexión a una no
  OpenRouter o a un modelo de Atentina limpia los tags.
- **Avisos del modelo** (`LlmWarnings.tsx`): al validar, un `Alert` amarillo con los `warnings` de la API (solo si la
  validación no está vencida); al guardar, `confirmAction` «Guardar igual» / «Revisar» antes de la confirmación de los
  evals. Cada aviso lleva a su campo (`llm.stages.N.model` → Modelo › etapa N › modelo).
- **Evals y trazas:** en «Probar con otros modelos» (`ModelRunModal.tsx`) cada variante es una conexión o un modelo
  de Atentina (el default va sin `model`). La traza del turno y la de la extracción dicen `provider: "atentina"` y el
  `slug` en `model`; las corridas (`RunResults.tsx`) y el reporte técnico (`TechnicalTab.tsx`) lo muestran como
  "Atentina" y el label del catálogo.
- La API devuelve `AgentOut.own_agent` para saber si un agente usa su propio agente.

## Reglas y trampas

- **Requisitos de un proveedor BYOK:** `tools` (function calling nativo; `end_call` va en todo pedido) y salida JSON
  guiada `json_schema` (extracción de datos). Sin `json_schema` la prueba de la conexión falla; no hay modo con el
  esquema en el prompt.
- **La prueba de una conexión** (`POST /{id}/test`, `mode: llm`) manda un tope de 2048 tokens: un modelo que razona
  gasta tokens pensando y con un tope chico devolvía vacío (medido: qwen3.6-35b-a3b OK en ~8 s, deepseek-v4.1-flash
  en 0,6 s). El detalle distingue respuesta vacía (tope agotado razonando), respuesta que no es JSON y 400 del
  proveedor ("el proveedor no soporta lo que pide la plataforma: \<causa\>"). Prueba la conexión con el modelo
  indicado (o su por defecto) y el enrutado por defecto de OpenRouter: no ejerce el `provider` de una etapa.
- **Enrutado de proveedores por etapa** (medido el 25-nov-2026 en el entorno local): `deepseek-v4.1-flash` con
  `only: ["nebius/fp4"]`, `allow_fallbacks: false` y `require_parameters: true` contestó un turno en 0,98 s; un
  `only` inexistente devolvió el 404 de OpenRouter ("No allowed providers...") y el turno cayó al modelo propio
  (respaldo). La prueba de esa conexión dio 1,5 s.
- `base_url` de `openai_compatible`: https y un host que resuelve solo a IPs públicas, para todos (también el admin);
  se valida al crear, editar y probar. No cubre un DNS que cambia después del alta.
- La key nunca sale en respuestas, logs ni trazas; aislamiento entre clientes al guardar el agente y de nuevo al
  resolver en runtime.
- Latencia: se suma el RTT y el primer token del proveedor o del endpoint; con tu propio agente, más de ~1 s al
  primer token ya se siente en voz. Medido con el ejemplo y DeepSeek V4.1 Flash por OpenRouter: 1.672 ms el primer
  turno, 482 ms el segundo.
- Capacidad: un agente BYOK o propio no carga la GPU 0 (sí STT y TTS). Los minutos del tier se cuentan igual; los
  tokens los paga el cliente a su proveedor.
- Privacidad: con un proveedor externo o tu propio agente la conversación sale del server (el texto, no el audio).
  Cubierto en la política de privacidad `2026-10-28` (`app/legal/texts/privacidad/`): "Excepción: modelo de lenguaje
  del cliente" (con el posible respaldo de nuestro modelo) y "Excepción: agente del cliente" (`#agente-propio`: texto,
  números, canal y datos de campaña; sin respaldo).
- Calidad: los prompts de los agentes de referencia se afinaron con modelos propios; medir con `make eval-llm` antes
  de recomendar un modelo externo o valores de `generation`.

## Desplegar y probar

- Requiere `WA_TOKEN_KEY` en `.env`. Cambios de código: `make calls-active && make up-agent` (`app` con `web/dist` y
  `agent`). Las migraciones 0069 y 0070 crean el catálogo y las habilitaciones por cliente; el seed deja el
  servidor y el default del `.env` solo si está vacío.
- `make test`: `tests/test_llm_byok.py`, `test_llm_anthropic.py` (SDK simulado), `test_llm_generation.py`,
  `test_external_agent.py` (endpoint simulado con `httpx.MockTransport`), `test_platform_tools.py`,
  `test_llm_openrouter_provider.py` y `test_llm_provider_routing.py` (el provider de una etapa, del modelo al
  pedido), `test_openrouter_providers.py` (el catálogo de la UI, con `httpx.MockTransport`),
  `test_llm_catalog.py` / `test_inference_catalog.py` (catálogo, seed, SSRF, keys, default único, clientes
  habilitados y su key) y
  `test_llm_warnings.py` (los avisos al validar y guardar); `test_llm_atentina_models.py` (el agente por slug,
  `analysis.llm`, `GET /llm/models` y el default en runtime). Los dorados (`test_llm_dialect.py` + `golden_llm.py`)
  no se editan: fijan el pedido exacto de cada modelo.
- `make web-check`: `LlmConnectionsSection.test.tsx`, `LlmSection.test.tsx`, `ExternalSection.test.tsx`, `draft.test.ts`.
- `make eval-llm` (ver [`../eval/README.md`](../eval/README.md)) para comparar modelos.

## Pendientes

- La pantalla Administración > Modelos (servidores, modelos y clientes habilitados con su key) y el selector del
  editor llegan con las tareas siguientes de la fase B.
- Probar Anthropic con una key real: primer token en voz y un `make eval-llm`.
- Una llamada real con tu propio agente (con `examples/agente-externo/` expuesto por https) y medir la latencia
  agregada frente al LLM de Atentina con el mismo modelo detrás. El ejemplo con el LLM propio detrás, sin probar.
- Verificar que el evento `call.ended` (`app/services/events.py`) le alcance al integrador (transcripción o link).
