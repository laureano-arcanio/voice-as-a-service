# AGENTS.md

Atentina: agentes de voz (teléfono, web y WhatsApp) con **inferencia propia**: LLM, STT y TTS corren en GPUs
locales. Plataforma multi-cliente (clientes, tiers, agentes versionados en JSON, números) con API `/api/v1`,
UI React en `web/`, worker de voz LiveKit y MCP. En producción desde el 28-oct-2026. **Producción: server2 (192.168.1.98), siempre en `main`.**
El host `192.168.1.99`, donde se trabaja con el repo, es el **entorno de desarrollo** ([`docs/DESARROLLO.md`](docs/DESARROLLO.md)); sus tres modelos no reciben producción: server2 atiende solo ([`docs/INFRA.md`](docs/INFRA.md)).

## Dónde está cada cosa

| Tema | Doc |
|---|---|
| Qué es, levantar, claves de `.env` | [`README.md`](README.md) |
| Entorno de desarrollo y deploy | [`docs/DESARROLLO.md`](docs/DESARROLLO.md) |
| Arquitectura: componentes, código, modelo de datos, definición del agente, flujos, planes, auth, API | [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md) |
| Infraestructura: host, GPUs, servicios del compose, reglas de inferencia, backup, límites para escalar | [`docs/INFRA.md`](docs/INFRA.md) |
| Cada función de la plataforma (modelo, API, flujo, trampas, cómo desplegar, pendientes) | [`docs/features/`](docs/features/) |
| Cómo se usa la UI | [`docs/GUIA_UI.md`](docs/GUIA_UI.md) |
| API de inferencia para clientes | [`docs/API_INFERENCIA.md`](docs/API_INFERENCIA.md) |
| Telefonía (Anura ↔ Asterisk ↔ LiveKit) | [`docs/TELEFONIA_ANURA.md`](docs/TELEFONIA_ANURA.md) |
| Monitoreo y alertas | [`docs/OBSERVABILIDAD.md`](docs/OBSERVABILIDAD.md) |
| Server nuevo o migración | [`docs/MIGRACION_SERVER.md`](docs/MIGRACION_SERVER.md) |
| Capacidad, evals, benchmark de GPU | [`docs/capacity/`](docs/capacity/README.md), [`docs/eval/`](docs/eval/README.md), [`docs/gpubench/`](docs/gpubench/README.md) |
| Voces del TTS | [`docs/TTS_FINETUNE.md`](docs/TTS_FINETUNE.md) |
| Diseño: landing / dashboard | [`docs/DESIGN_GUIDELINE.md`](docs/DESIGN_GUIDELINE.md) / [`docs/DESIGN_GUIDELINE_APP.md`](docs/DESIGN_GUIDELINE_APP.md) |
| Comercial (mercado, prospectos, competencia) y marketing (videos, PDFs) | [`comercial/`](comercial/), [`marketing/`](marketing/README.md) |

Docs de features en `docs/features/`: [`WHATSAPP`](docs/features/WHATSAPP.md), [`WHATSAPP_QR`](docs/features/WHATSAPP_QR.md) (por QR, no oficial, PoC en desarrollo), [`META_APP_REVIEW`](docs/features/META_APP_REVIEW.md),
[`CAMPANAS`](docs/features/CAMPANAS.md), [`EQUIPO_TELEFONIA`](docs/features/EQUIPO_TELEFONIA.md) (derivaciones y llamadas
directas), [`TELEFONOS_IP`](docs/features/TELEFONOS_IP.md) (teléfonos del equipo registrados en nuestro Asterisk),
[`ATENCION_TURNO`](docs/features/ATENCION_TURNO.md) (la persona no responde: avisos, repetición, corte),
[`LINK_LLAMADA`](docs/features/LINK_LLAMADA.md), [`CHAT_WEB`](docs/features/CHAT_WEB.md) (chat por texto embebible
en el sitio del cliente), [`HERRAMIENTAS`](docs/features/HERRAMIENTAS.md),
[`LLM_CONEXIONES`](docs/features/LLM_CONEXIONES.md) (BYOK y tu propio agente), [`MCP`](docs/features/MCP.md),
[`REPORTES`](docs/features/REPORTES.md), [`LLM_REPLICAS`](docs/features/LLM_REPLICAS.md) (segundo server y
balanceo del LLM), [`COBROS`](docs/features/COBROS.md), [`LEGAL`](docs/features/LEGAL.md),
[`LANDING`](docs/features/LANDING.md), [`ESTUDIO`](docs/features/ESTUDIO.md) (texto a voz y transcripción), [`PRIMERA_VEZ`](docs/features/PRIMERA_VEZ.md) (asistente de primera vez,
Inicio y llamada de prueba al celular), [`CRM`](docs/features/CRM.md), [`CRM_API`](docs/features/CRM_API.md),
[`REGISTROS`](docs/features/REGISTROS.md) (app de fichas, `apps/registros/`),
[`CASOS_DE_PRUEBA`](docs/features/CASOS_DE_PRUEBA.md) (conversaciones grabadas con chequeos por agente),
[`FILTRO_ANALISIS`](docs/features/FILTRO_ANALISIS.md) (filtrar conversaciones por los datos del análisis) y
[`CONOCIMIENTO`](docs/features/CONOCIMIENTO.md) (base de conocimiento: bases, entradas, búsqueda, huecos y medios).

Cada doc dice su estado y sus pendientes; este archivo no repite estados. Al cambiar una función, se actualiza su
doc (y ARQUITECTURA si cambia el modelo o la API) en el mismo commit.

## Ciclo de desarrollo

Todo cambio de código o de configuración versionada (`app/`, `web/`, `landing/`, `migrations/`, `stt/`, `crm/`, `apps/`, `tools-runner/`, `deploy/`,
`asterisk/`, compose, `Makefile`) sigue este ciclo. La **sesión principal orquesta**: lanza los agentes, les pasa la ruta del plan y las
correcciones; no implementa por su cuenta. No es una cadena de revisores: cada desarrollador es dueño de su tarea de punta a punta.

1. [`technical-leader`](.claude/agents/technical-leader.md) (modelo alto): analiza, clasifica, ataca su propio diseño contra el código ("Qué
   rompería") y escribe el plan en `scratch/planes/<slug>.md`, en tareas. Devuelve un resumen de 30 líneas; el plan queda en el archivo.
   Si trae decisiones para el usuario, se le preguntan antes de seguir.
2. [`desarrollador`](.claude/agents/desarrollador.md): una instancia por tarea, con el modelo del nivel de esa tarea, en serie dentro
   del worktree del plan. Cada uno implementa, escribe los tests, **verifica en el entorno local** (navegador con Chrome DevTools si
   hay UI; si no, API, MCP o código) y **actualiza la documentación** de su tarea. Recibe su tarea y las secciones "Diseño" y "Qué
   rompería", no el plan entero. Una corrección posterior (otra tarea la rompió, el usuario encontró algo, QA falló) vuelve al
   mismo agente, que ya tiene el contexto; no se lanza uno nuevo. Si la falla es del diseño, vuelve al `technical-leader`, que edita la
   sección afectada del plan.
3. [`qa`](.claude/agents/qa.md) (modelo medio), **opcional**: verificación independiente de la función completa, solo si el usuario la pide o
   antes de desplegar un nivel 3. Recibe los criterios del plan, no el plan. Cada falla dice de qué tarea es.

Commit, merge y deploy siguen siendo pedidos del usuario. Una tarea verificada es un punto de commit, con su documentación.

**Ramas, sin sobras:** una rama y un worktree por plan o pedido, desde `development`; el checkout principal queda en
`development` y no se edita código ahí. `main` avanza solo por fast-forward desde `development`.

1. `make rama-nueva SLUG=<slug>` (el slug del plan): crea `scratch/wt-<slug>` con `.env`, `.venv`, `node_modules`,
   `storage/` y la imagen listos. La sesión principal pasa esa ruta a cada agente; nadie más crea ramas ni worktrees.
2. Commit en la rama, cuando el usuario lo pide; "commiteá y cerrá" vale por los dos pasos. `make rama-cerrar SLUG=<slug>`: merge a `development`, push y borra
   worktree, rama local y remota, recursos Docker `wt-<slug>` y `scratch/planes/<slug>.md`.
3. `make promover`: corre la suite sobre `development` y lo lleva a `main` (fast-forward, push); después, el agente `deploy`.

Al cerrar cada pedido, la sesión principal corre `make sobras` (solo lectura): con la lista vacía el pedido está cerrado; si
no, limpia lo suyo con los comandos que imprime. En `make promover` las sobras son aviso; lo frenan los tests.

**Carril directo:** hasta 5 archivos, sin migración ni cambio de contrato (API, MCP, definición del agente). La sesión principal no lanza
al `technical-leader`: escribe el pedido con archivos, qué reutilizar y "listo cuando", y lanza un `desarrollador` (medio; alto si toca
voz, seguridad o plata). Si al implementar aparece una decisión de diseño, el desarrollador para y el pedido entra al ciclo completo.
El usuario también puede saltear el análisis para un pedido más grande ("sin plan", "directo a desarrollo"); no vale para el siguiente.

**Fuera del ciclo:** preguntas e investigación; cambios que son solo docs o que no tocan el producto (`comercial/`, `marketing/`, `.claude/`,
`opencode.json`, este archivo); y el trabajo de los agentes `deploy`, `server2`, `ventas`, `videos`, `documentos` y `tts-finetune`; tests de capacidad y evals.
Lo de fuera del ciclo se hace en el checkout principal. `ventas`, `videos` y `documentos` commitean en `development`, sin
push, solo su carpeta y su registro al cerrar cada versión (única excepción a que el commit lo pide el usuario); el resto
lo commitea la sesión principal cuando el usuario lo pide.

### Clasificación por impacto

Gana el nivel más alto de cualquier fila, no el promedio. En la duda, el de arriba. El nivel mide el radio de impacto: define el modelo del
desarrollador, cuánto se intenta romper y el cuidado del deploy, no cuánta ceremonia hay. El nivel de cada tarea se calcula igual; el del
plan es el de su tarea más alta.

| Factor | Nivel 1 | Nivel 2 | Nivel 3 |
|---|---|---|---|
| Alcance | Un área, pocos archivos, sin decisiones de diseño | Varias capas de una función (API + UI) | Varios componentes, o una pieza que usan muchas funciones |
| Datos | Sin cambio de esquema | Migración que solo agrega | Migración que transforma o borra datos existentes |
| Contratos (API, MCP, definición del agente) | Sin cambios | Agrega, compatible | Cambia o quita algo que ya se usa |
| Seguridad y clientes | No toca | Permisos o tier de una función | Login, sesión, CSRF/CSP, SSRF, sandbox, secretos, aislamiento entre clientes |
| Plata | No toca | Muestra importes o consumos | Cobros, reserva o descuento de minutos |
| Voz | No toca | Worker, fuera de la llamada en vivo | Camino de la llamada: `app/voice/`, STT, TTS, LLM, Asterisk, LiveKit, compose, GPU |
| Vuelta atrás | `git revert` y deploy | `git revert` y deploy, en orden | No alcanza con un revert |

| Nivel | Modelo del desarrollador | Qué verifica el desarrollador | Antes de desplegar |
|---|---|---|---|
| 1 | Chico si es mecánica y está especificada; si no, medio | Lo pedido y los tests | Nada más |
| 2 | Medio | Los criterios de la tarea y lo cercano que pudo romperse | Nada más |
| 3 | Alto | Además, intentar romperlo: otro cliente, otro tier, concurrencia | `qa` independiente de la función completa |

El `technical-leader` siempre corre en el alto, porque clasifica antes de que se conozca el nivel. El modelo es por tarea, no por
plan: el nivel de una tarea sale de lo que toca su propio diff (archivos y comportamiento), no de la función a la que
pertenece. Una línea de configuración o una pantalla dentro de un plan de nivel 3 sigue siendo nivel 1 o 2; el factor
"Voz" cuenta solo si la tarea toca el camino de la llamada.

### Claude Code y OpenCode

Los agentes son los mismos en los dos harnesses y su texto vive en `.claude/agents/<nombre>.md`. Claude Code lo lee con su cabecera
(`tools`, `model`, `hooks`); OpenCode, desde [`opencode.json`](opencode.json), que carga el mismo texto con `{file:...}` y fija los
permisos de cada agente; las skills de `.claude/skills/` las toma por `skills.paths`. Al cambiar las herramientas de un agente, se
cambian los dos lugares.

| Modelo | Claude Code |
|---|---|
| Alto | `opus` |
| Medio | `sonnet` |
| Chico | `haiku` |

En OpenCode ningún agente fija modelo: todos corren con el de la sesión que los lanza (`model` de `opencode.json`,
`opencode-go/glm-5.3`, o el que se elija en la sesión); `small_model` (`opencode-go/deepseek-v4.1-flash`) es para los resúmenes
internos. `desarrollador-n1`, `-n2` y `-n3` quedan como el mismo agente con el nivel en el nombre.

| Paso | Claude Code | OpenCode |
|---|---|---|
| Desarrollador del nivel N | `desarrollador`, con `model` en el lanzamiento | `desarrollador-n1`, `-n2` o `-n3`, con el modelo de la sesión |
| Corrección al mismo agente | `SendMessage` | `task` con el `task_id` que devolvió |
| Solo lectura del `technical-leader` | Hook `.claude/hooks/solo-lectura.py` | Permisos `edit` y `bash` de `opencode.json` |
| Herramientas de cada agente | `tools` de la cabecera | `permission` de `opencode.json`; el MCP `atentina` (producción) está negado a todos los subagentes |

### Reglas que mantienen el ciclo barato

Medido el 5-nov-2026 sobre las primeras 36 corridas del ciclo: la implementación fue el 40 % del costo; plan, validación y QA, el 60 %.

- **Plan corto y por tareas:** hasta 150 líneas más 40 por tarea; se edita por secciones, nunca se regenera. Lo que no entra es más de un plan.
- **Cada agente recibe lo que necesita**, no el plan entero: la tarea y dos secciones al desarrollador; los criterios al `qa`.
- **Un agente por tarea, de principio a fin:** las correcciones vuelven al mismo agente; un agente nuevo relee todo desde cero.
- **Tests los corre el desarrollador**; `qa` no los repite.
- **Tests:** los afectados mientras se implementa y al cerrar cada tarea (`make test-afectados`, `make web-afectados`). La
  suite completa (`make test` ~2:20, `make web-check` ~1 min) corre por tarea solo en nivel 3; en niveles 1 y 2, una vez
  al cerrar el plan, en la última tarea. `make promover` la vuelve a correr sobre `development`.
- **Navegador guionado:** `evaluate_script` que complete, guarde, recargue y lea, no un clic por turno.

## Pedidos frecuentes

| Pedido | Qué hacer |
|---|---|
| Test de capacidad ("registralo") | [`docs/capacity/README.md`](docs/capacity/README.md): límites de GPU, `make capacity-monitor PERFIL=<perfil>` antes de la carga, el usuario corre `make capacity` en la laptop, después `make capacity-monitor-stop`, `make capacity-analyze` y registrar `docs/capacity/CAP-NNN-<slug>/`. |
| Probar otro modelo o reparto de GPU | Override `docker-compose.<nombre>.yml` ([`docs/INFRA.md`](docs/INFRA.md)); confirmar antes de reiniciar; medir con capacidad y eval. |
| Evaluar un LLM | [`docs/eval/README.md`](docs/eval/README.md): `make eval-llm`, `make eval-llm-juez`, registrar `docs/eval/EVAL-NNN-<slug>/`. |
| Entrenar una voz del TTS | Agente [`tts-finetune`](.claude/agents/tts-finetune.md) ([`docs/TTS_FINETUNE.md`](docs/TTS_FINETUNE.md)). El 1.7B necesita parar `vllm-tts`: confirmar antes. |
| Crear cliente, tier, agente o número | Por la UI o la API (`/api/v1`, OpenAPI en `/api/v1/docs`). Los agentes de la landing y del número propio son del cliente `atentina`; el admin los edita entrando como el cliente. |
| Consultar o editar la base de producción | Permitido, **en server2**: `ssh server2`, `cd voice-as-a-service`, `make psql`, o `docker exec -i voice-as-a-service-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'` para scripts. |
| Admin / "ver como cliente" | [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md), "Soporte del admin": `/admin/*`, header `X-Atentina-Client`, 403 `support_read_only` en cuenta, plan y cobros. |
| Una función: texto a voz o transcripción, WhatsApp, campañas, derivaciones, llamadas directas, link para llamar, herramientas, BYOK, MCP, reportes, cobros, términos, landing, fichas (Registros) | Su doc en [`docs/features/`](docs/features/). |
| Llamada que queda muda, la persona no responde, "no te escuchó" | [`docs/features/ATENCION_TURNO.md`](docs/features/ATENCION_TURNO.md): avisos y corte por silencio, repetición de la última respuesta; se activa por agente, sin deploy de código. |
| Cambiar la UI del dashboard | React + Mantine en `web/` (`make web-check`), [`docs/DESIGN_GUIDELINE_APP.md`](docs/DESIGN_GUIDELINE_APP.md). Lo nuevo se resuelve en `web/src/theme.ts` y `web/src/components/`. |
| Cambiar la landing | Astro + Tailwind en `landing/` ([`docs/features/LANDING.md`](docs/features/LANDING.md)), [`docs/DESIGN_GUIDELINE.md`](docs/DESIGN_GUIDELINE.md). |
| Monitoreo, alertas, "¿por qué hubo un pico?" | [`docs/OBSERVABILIDAD.md`](docs/OBSERVABILIDAD.md): pantalla Sistema del admin, `make monitoring-status`, reglas en `deploy/monitoring/rules.yml` (anotar el porqué de cada umbral). |
| Server nuevo o migración | [`docs/MIGRACION_SERVER.md`](docs/MIGRACION_SERVER.md), en orden. Nunca dos Asterisk ni dos `cloudflared` a la vez. |
| Réplica de inferencia, balanceador, "¿qué réplica atiende?" | [`docs/features/LLM_REPLICAS.md`](docs/features/LLM_REPLICAS.md): en server2, `make llm-lb-status`, `make up-llm-lb` (recrea y se niega con llamadas en curso; ventana y usuarios que no cubre en el doc). |
| Función, bug o cambio de código | [Ciclo de desarrollo](#ciclo-de-desarrollo): `make rama-nueva` → `technical-leader` → `desarrollador` por tarea (implementa, verifica y documenta); `qa` opcional → `make rama-cerrar`. Cambios chicos, por el carril directo. |
| Probar un cambio | Entorno local: `make dev-up`, http://192.168.1.99:8211, sirve el checkout principal; desde un worktree, `make dev-wt-up` (stack propio sin voz) ([`docs/DESARROLLO.md`](docs/DESARROLLO.md)). |
| Desplegar a producción | `make promover` y el agente [`deploy`](.claude/agents/deploy.md), solo desde `main` y después de probar en local. `make deploy-status` muestra lo pendiente. |
| Operar el server principal (server2, 192.168.1.98), salvo deploys | Agente [`server2`](.claude/agents/server2.md): SSH por clave como `atentina-ops`, `sudo -n`. Es producción. Para el usuario, `make server2-ssh CMD='...'`. |
| Prospectos, mails, seguimiento | Agente [`ventas`](.claude/agents/ventas.md); el registro es el CRM ([`docs/features/CRM_API.md`](docs/features/CRM_API.md), `make crm-up`). Propuesta con PDF y video: skill [`propuesta-prospecto`](.claude/skills/propuesta-prospecto/SKILL.md). |
| Video o PDF | Agentes [`videos`](.claude/agents/videos.md) ([`marketing/VIDEOS.md`](marketing/VIDEOS.md)) y [`documentos`](.claude/agents/documentos.md) ([`marketing/DOCUMENTOS.md`](marketing/DOCUMENTOS.md)). |

## Reglas de desarrollo

- **Sin parches de modelo.** No se corrige por código ni por prompt lo que un modelo (LLM, STT o TTS) hace mal: nada
  de listas de palabras para interpretar respuestas, reintentos o filtros sobre la salida del modelo, ni reglas de
  prompt nacidas de una falla medida. Si un modelo falla, se reporta (eval), se prueba otro modelo o lo resuelve el
  cliente en la definición de su agente. Sí son de la plataforma: el protocolo (herramientas y su resultado), los
  límites de recursos (topes, timeouts), la seguridad (SSRF, secretos, sandbox) y el formato del canal (normalizar
  el texto para el TTS).
- **Lo que recibe el modelo está en la definición del agente o es protocolo a la vista.** Lo que cambia cómo se
  comporta el agente (el `prompt`, las instrucciones de cada canal, el resumen del análisis, el resumen para la persona
  del equipo, cuándo repetir) vive en la definición, escrito con un texto sugerido y editable; un texto sugerido no se
  cambia sin migración. Lo que queda en el código es protocolo (descripción de las herramientas de la plataforma,
  marcas, formato de errores y de las respuestas JSON) y se ve en "Lo que recibe el modelo". Las instrucciones de cada
  caso van en el prompt de las plantillas (`app/agents/templates/`) y de los agentes de referencia
  (`app/agents/reference/`). Nada de un cliente en el código.
- **Tests sin modelo real.** `make test` usa un LLM falso con respuestas grabadas; ningún test depende de un servicio
  real ni valida lo que contesta un modelo.
- **Los evals informan, no bloquean.** Terminan en 0. Los escenarios no se ajustan para que pase un modelo; una
  expectativa se corrige solo si estaba mal escrita, y se anota por qué.
- **Sin acople a un modelo.** El código funciona con cualquier modelo compatible (API de OpenAI o Anthropic con
  `tools` y salida JSON guiada). Lo propio de un modelo (muestreo, razonamiento, parser de herramientas, primer del
  STT) vive en su configuración (`.env`, override de compose, `stt/`).
- **Esquema por migraciones** (`migrations/`, `make migrate`; antes de una migración nueva, `make migrate-test`).
  Los agentes viven en la base, versionados.
- **Todo cambio de modelo, reparto de GPU, flags de memoria o hardware se mide** con el test de capacidad y se
  registra en `docs/capacity/`. Los comentarios del compose explican el porqué medido de cada flag: mantenerlos al día.

## Cómo trabajar en este server

- **Todo desarrollo se prueba primero en el entorno local** (`make dev-up`) y llega a producción solo por `development` → `main`
  (`make promover`) y el agente `deploy`. Nunca se edita código en server2.
- El stack de producción está **en server2**; `make up*` se niega en este host (`STACK_ROLE=replica`) y, en server2, fuera de `main`
  o con cambios locales. Puede haber otras
  sesiones de agente en el repo y en los contenedores: mirar `git status` y `docker ps` antes de cambiar algo, y no revertir
  cambios ajenos.
- Un script que prueba un agente contra producción (`engine.new_conversation` en el contenedor `app`) borra al
  terminar lo que creó, con `delete_conversations` de `app/services/calls.py` en un `finally`: si no, suma en
  Reportes y, con canal `whatsapp` y sin hilo, no se ve ni en Conversaciones ni en Mensajes. Para probar sin
  script: el chat de prueba del panel o los casos de prueba.
- No reiniciar servicios ni lanzar pruebas que nadie pidió. Antes de recrear algo que corta llamadas:
  `make calls-active` (falla si hay alguna). Ej.: `make calls-active && make up-agent`.
- **Comandos para el usuario, siempre con `make`.** Si un paso no tiene target, se agrega al `Makefile` con
  `## descripción`.
- Al editar `.env`: diff enmascarado contra un backup antes de reiniciar.
- Archivos temporales (audios, scripts de prueba, descargas, clones): en `scratch/` del repo, nunca en `/tmp`.
- Docs y comentarios en español, breves y con datos medidos. Sin historia en los docs: lo que se quita, se borra
  (queda en git).

## Trampas que rompen producción

Detalle y resto en [`docs/INFRA.md`](docs/INFRA.md).

- **Pedido al TTS sin `voice` o con `voice="default"` mata el engine de `vllm-tts`** (todo da 500 hasta reiniciarlo).
  Mandar siempre una voz del checkpoint (`multi41`, catálogo en `tts/finetune/voces.tsv`).
- **El nombre del modelo** en `VLLM_LLM_MODEL` es el `--served-model-name` de `vllm-llm` y el del seed del catálogo
  de inferencia (solo si la tabla está vacía); con el catálogo cargado, el id se edita en Administración > Modelos y
  tiene que coincidir con el servido. El parser de herramientas de `vllm-llm` tiene que ser el del modelo, o todo
  agente da 400.
- **TTS no comparte GPU con el LLM ni con otra réplica.** `--gpu-memory-utilization` es fracción de la memoria total;
  los que comparten GPU no arrancan a la vez (`depends_on` los encadena).
- **Redis de LiveKit no persiste**: tras reiniciar el host, `make livekit-sip` (lo hacen `make up`, el arranque y el cron cada 5 min).
- **DTMF `*` en Anura corta otra llamada activa de la cuenta**: los códigos para personas van con `#`.
- **`/api/v1/demo` es la única parte pública sin login**; el dashboard (`app.atentina.com.ar`) se defiende solo
  (sesión revocable, CSRF por `Origin`, CSP con hash): no relajar CSP, `APP_ORIGINS` ni `TRUSTED_PROXY_CIDRS` sin
  medir con `CSP_REPORT_ONLY=true`.
- **Al cambiar un tier, un reporte o el MCP**, actualizar `/desarrolladores/docs/api` y `/docs/mcp` de la landing
  (`make mcp-docs` regenera el catálogo).
- **Registros (`apps/registros/`) comparte el `db`** y puede tener datos de salud: `make registros-db` quita `CONNECT` de `PUBLIC` en la
  base principal y en `crm` (si `crm` se restaura o se crea después, volver a correrlo); su backup es `BACKUP_EXTRA_DBS=registros`
  y se restaura con `make registros-restore`, no con el superusuario ([`docs/features/REGISTROS.md`](docs/features/REGISTROS.md)).
