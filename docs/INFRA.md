# Infraestructura

Agente de voz con inferencia propia: LLM, STT y TTS corren en GPUs propias, sin proveedores externos. Este doc
cubre los hosts, los servicios del compose, el reparto de GPU, la telefonía, el arranque, los backups y la
exposición a internet.

**Dos servers (desde el 2-nov-2026):** server2 (`192.168.1.98`) es el principal y corre todo, y atiende solo la
inferencia de producción: sin respaldo de inferencia. El otro (`192.168.1.99`) es el entorno de desarrollo, en un stack
aparte ([`DESARROLLO.md`](DESARROLLO.md)); sus tres modelos no reciben producción: su réplica está en `disabled` en el
balanceador ([`features/LLM_REPLICAS.md`](features/LLM_REPLICAS.md)). Salvo que se indique, "este host" en este doc es server2.

Docs relacionados: [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md) (Anura, Asterisk, LiveKit),
[`MIGRACION_SERVER.md`](MIGRACION_SERVER.md) (server nuevo, router, corte),
[`OBSERVABILIDAD.md`](OBSERVABILIDAD.md) (métricas y alertas), [`capacity/`](capacity/README.md)
(capacidad medida), [`TTS_FINETUNE.md`](TTS_FINETUNE.md) (voces).

## Host y hardware

| Pieza | server2 (`atentina-region-2`), principal | 192.168.1.99, desarrollo (modelos fuera del reparto) |
|---|---|---|
| CPU, RAM, placa | Ryzen 7 5700 (8/16), 30 GB, Gigabyte B550 Eagle WIFI6 (PCIe Gen3) | Ryzen 7 5700X (8/16), 64 GB, ASRock B550M Pro SE |
| GPU del LLM | RTX 3090 24 GB, índice 0, `01:00.0`, Gen3 x16, 350 W | RTX 3090 24 GB, índice 1, `07:00.0`, Gen4 x16, 350 W; también dibuja el escritorio |
| GPU de TTS + STT | RTX 3080 Ti 12 GB, índice 1, `05:00.0`, slot del chipset **x1** (Gen3), 350 W | RTX 3080 Ti 12 GB, índice 0, `04:00.0`, Gen3 x4, 350 W |
| Red | LAN `192.168.1.98` (reserva DHCP). IP pública `181.104.113.28`: los reenvíos del router van acá | LAN `192.168.1.99` (reserva DHCP) |
| Discos | NVMe de 477 GB en `/` (Docker, repo, base); HDD 750 GB en `/mnt/storage-server-region-2` (audios y backups); HDD 1 TB con datos personales, sin montar al arrancar | NVMe de 465 GB en `/` y NVMe de 1,8 TB en `/home` |

- **Enlace x1 de la 3080 Ti de server2:** 0 replays PCIe en la prueba de 5 llamadas (2-nov-2026); falta medirlo con
  carga. Un enlace x1 con errores ya tiró el TTS (CAP-004): vigilar `nvidia-smi -q | grep -i replay`.
- **RAM de server2:** 13,5 GB usados con todo arriba y 17,6 GB disponibles con 3 llamadas (2-nov-2026); sin medir con carga.
- En la réplica corren contenedores de otros proyectos (`app-sugym-gestion`, `delinquency-postgres`): no tocarlos.
- La 5060 Ti de CAP-002 y CAP-004 fue una prueba: no se usa.

**Reglas de hardware (para un server nuevo):**
- Sin tensor parallel el PCIe casi no importa: por el bus viajan IDs de tokens y audio (~1 MB/s con 32
  llamadas). El ancho del slot solo cambia cuánto tarda en cargar el modelo. El LLM corre en Gen3 x4 y alcanza.
- En una B550 la topología es fija: un x16 de la CPU, un x4 del chipset (Gen3, con el enlace del chipset
  compartido) y un M.2 de la CPU que con adaptador sirve de segundo x4.
- Risers: alimentados por PCIe de 6 pines, nunca por SATA; los de minería por USB fallan en Gen4 (forzar
  Gen3 en la BIOS). Una 5060 Ti por riser x1 tuvo errores de enlace y el TTS se cayó (CAP-004). Verificar
  con `nvidia-smi -q | grep -i -A2 replay` y `sudo dmesg | grep -iE 'aer|xid'`.
- El orden de las GPUs sigue el bus PCI. El reparto vigente toma los índices de `GPU_LLM_ID` (3090, con el
  escritorio) y `GPU_TTS_ID` (3080 Ti) en `.env`, por `docker-compose.gpu-3080ti.yml`.

## Servicios

`COMPOSE_FILE=docker-compose.yml:docker-compose.livekit.yml:docker-compose.gpu-3080ti.yml:docker-compose.llm-lb.yml`
en el `.env` de server2: todos los targets de `make` usan el compose principal (con el LLM Qwen3.5-9B), LiveKit propio, el reparto de GPU y el balanceador.
La réplica usa `docker-compose.yml:docker-compose.gpu-3080ti.yml:docker-compose.replica.yml`
y `STACK_ROLE=replica`: solo levanta los modelos y `make up*` se niega. En server2, `make up` levanta todo y
termina con `make livekit-sip`. Por partes: `make up-agent`, `make up-app`, `make up-inference`, `make up-stt`,
`make up-nginx`, `make up-pbx`, `make up-wa-qr-gw`, `make up-tools`, `make up-tunnel`, `make up-monitoring`, `make crm-up`,
`make registros-up`.

| Servicio | Qué es | Imagen | Puerto host | GPU |
|---|---|---|---|---|
| `db` | PostgreSQL 16 (base de la app y bases `crm` y `registros`) | postgres:16-alpine | 127.0.0.1:5432 | — |
| `migrate` | Una vez antes de `app`/`agent`: `alembic upgrade head` + seed idempotente (`app/cli.py`) | build | — | — |
| `app` | FastAPI: API `/api/v1`, UI (`web/dist`), MCP, webhooks y loops de fondo | build | 8011 (todas las interfaces) | — |
| `agent` | Worker de LiveKit Agents (STT → LLM → TTS) contra el LiveKit propio | build | — | — |
| `crm` | CRM de ventas: API y UI ([`features/CRM.md`](features/CRM.md)) | build | 127.0.0.1:8030 | — |
| `registros` | App de fichas (`apps/registros/`, [`features/REGISTROS.md`](features/REGISTROS.md)): perfil de compose `registros`, sin `.env` de la plataforma, rol y base propios, pool de 7 conexiones | build (`apps/registros/`) | 127.0.0.1:8040 | — |
| `wa-qr-gw` | Gateway WireGuard/nginx del sidecar de WhatsApp por QR (`deploy/wa-qr-gw/`, [`features/WHATSAPP_QR.md`](features/WHATSAPP_QR.md)): perfil `wa-qr-gw` fuera de `COMPOSE_PROFILES`, rol server2 (el VPS corre el sidecar en `~/waqr/`), sin puertos publicados; `read_only`, `cap_drop: ALL`, 64 MB / 64 pids | build (`deploy/wa-qr-gw/`) | — | — |
| `wa-qr-media` | Puente de audio de las llamadas de WhatsApp por QR (`app/wa_qr_media/`, [`features/WHATSAPP_QR.md`](features/WHATSAPP_QR.md)): imagen de `app`, perfil `wa-qr-calls` fuera de `COMPOSE_PROFILES` (`boot.sh` lo levanta solo con `WA_QR_CALLS_ENABLED=true`; `make up-wa-qr-media`), sin puertos ni `env_file`, `read_only`, `cap_drop: ALL`; RSS 56-60 MB y 6-16 % de 1 vCPU con 1-2 llamadas (prototipo, 24-dic-2026) -> `mem_limit: 192m`, `cpus: 1.0`. Recrearlo corta las llamadas QR | build | — | — |
| `tools-runner` | Sandbox de las herramientas de código: un proceso Deno por función, solo en la red interna `atentina-tools` | build (`tools-runner/`) | — | — |
| `tools-egress` | Única salida de `tools-runner`: Smokescreen, niega IPs privadas, loopback y metadata | build | — | — |
| `vllm-llm` | LLM `RedHatAI/Qwen3.5-9B-quantized.w4a16`, parser de herramientas `qwen3_coder` | vllm/vllm-openai:latest | 127.0.0.1:8101 | 0 |
| `stt-parakeet` | STT `nvidia/parakeet-tdt-0.6b-v3`, servidor propio (`stt/server.py`) | build | 127.0.0.1:8102 | 1 |
| `vllm-tts` | TTS Qwen3-TTS 1.7B-Base fine-tuneado, 41 voces (`multi41`) | vllm/vllm-omni:v0.28.0 | 127.0.0.1:8103 | 1 |
| `proxy` | nginx (`proxy/nginx.conf`) que rutea `/llm`, `/stt` y `/tts`: entrada del entorno de desarrollo y del modo remoto, solo LAN y rutas de la API | nginx:alpine | 0.0.0.0:8100 (`PROXY_PORT`) | — |
| `asterisk` | Puente SIP Anura ↔ LiveKit y Meta (WhatsApp, TLS 5061) ↔ LiveKit; teléfonos IP del equipo por TLS 5062; grabación completa en `${RECORDINGS_DIR}/line-spool` | build (`network_mode: host`) | 5080, 5081, 5061, 5062, RTP 10000–10199 | — |
| `livekit`, `livekit-sip`, `livekit-redis` | LiveKit propio (`docker-compose.livekit.yml`): rooms, despacho del agente y SIP | livekit-server v1.13.7, sip v1.17.0, redis:7-alpine | 7880, 7881, 7882/udp, 5060, RTP 20000–20199; Redis 127.0.0.1:6380 | — |
| `tunnel` | Cloudflare Tunnel (`docker-compose.tunnel.yml`, `make up-tunnel`) | cloudflare/cloudflared:2026.12.0 | — | — |
| `prometheus`, `node-exporter`, `blackbox`, `alertmanager` | Observabilidad (`docker-compose.monitoring.yml`) + colector `atentina-hostmon` (systemd) | prom/* fijadas | 127.0.0.1:9090, :9093 | — |

- La inferencia habla API OpenAI y exige `Authorization: Bearer $VLLM_API_KEY`. Los 810x son para debug local.
- Entrada por la LAN (`proxy`): el entorno de desarrollo de .99 ([`DESARROLLO.md`](DESARROLLO.md)) y el modo remoto
  (`app` + `agent` en otra PC, `make up-agent`) usan `http://192.168.1.98:8100/{llm,stt,tts}/v1`. Deja pasar solo
  `health`, `v1/models` y el endpoint de cada modelo (`chat/completions`, `audio/transcriptions`, `audio/speech`) y
  `GET /tts/v1/audio/voices`; el resto da 404, porque la clave de vLLM y del STT solo cubre `/v1/*` (sin la lista, `/metrics`,
  `/load` o `/tokenize` quedan abiertos) y con clave se llega a crear o borrar voces y a dormir el TTS. Solo acepta loopback y
  rangos privados (otra IP, 403): un loadtest por la IP pública no pasa. Es HTTP plano con `VLLM_API_KEY`; el 8100 no se
  reenvía en el router ([`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 6). `make up-nginx` lo recrea (relee el config) sin
  cortar llamadas: `app` y `agent` no pasan por él.

**WhatsApp por QR (no oficial).** El sidecar (`wa-qr/`, Baileys) corre en el VPS `gw-scl-01` (`64.176.22.8`, Vultr
Santiago, 1 vCPU, 950 MB de RAM + 2,3 GB de swap, Docker): stack `deploy/wa-qr-vps/` (proyecto `waqr`, `~/waqr/`), solo
`gw` (`waqr-gw`, rol vps, 64 MB) y `wa-qr` (`waqr-sidecar`, `read_only`, `cap_drop: ALL`, `no-new-privileges`, 512 MB /
128 pids, provisorio), sin base, sin volúmenes y sin `env_file`; el único puerto publicado es 51820/udp. En server2 queda
`wa-qr-gw` (mismo `waqr-gw`, rol server2, perfil `wa-qr-gw` **fuera de `COMPOSE_PROFILES`**: `make up` y el `--wait`
de `boot.sh` nunca lo esperan; `deploy/boot.sh` lo levanta al final, sin `--wait`, solo si `WA_QR_VPS_ENDPOINT` está
cargado, y su falla no cuenta; `scripts/ops/healthcheck.sh` chequea gw, handshake y `/health` por el túnel si la clave
está). `make up-wa-qr-gw` (se niega sin `WA_QR_TOKEN`, `WA_QR_WG_PRIVATE_KEY`, `WA_QR_VPS_WG_PUBLIC_KEY` o
`WA_QR_VPS_ENDPOINT`; corre `make wa-qr-db` y levanta `wa-qr-gw` con `--no-deps`) se niega con llamadas QR en curso (`make wa-qr-calls-active`, `FORCE=1`). Del VPS: deploy con
`make wa-qr-vps-deploy` (construye `waqr-gw` y `waqr-sidecar`, `docker save | ssh docker load`, copia
`deploy/wa-qr-vps/{docker-compose.yml,Makefile,.env.example}` a `~/waqr/` y corre `make up`; falla si falta `~/waqr/.env`
0600 o Docker en el VPS), `make wa-qr-vps-status`, `make wa-qr-vps-down` y `make wa-qr-tunnel-status` (handshake,
`/health` del sidecar por el túnel y TCP a db desde el VPS); en desarrollo, `dev-wa-qr-vps-*` y `dev-wa-qr-tunnel-status`
leen `.env.dev`. SSH con `WA_QR_VPS_SSH` y `WA_QR_VPS_SSH_KEY`; ningún target ni log imprime claves, token ni DSN.
La base sigue en server2: el sidecar conecta por el túnel a `gw:5432` con `WA_QR_DB_DSN` del rol `wa_qr` (solo
`wa_qr_auth`; `make wa-qr-db`, idempotente, con `CONNECT` explícito compatible con `registros_db.sh`). Las sesiones se
cifran con `WA_QR_STORE_KEY`, que vive solo en `~/waqr/.env` del VPS (0600, a mano, nunca copiado de server2) y en el
gestor de secretos de operaciones: sin ella hay que volver a vincular; el backup de server2 no la lleva. Rotar
`WA_QR_DB_PASSWORD` es cambiar la clave en server2 y en el VPS, correr `make wa-qr-db` y reiniciar el sidecar del VPS
(`docker compose restart wa-qr` en `~/waqr`); recrear el gw no corta llamadas. `wa_qr_auth` va en el `pg_dump` de la
base; después de restaurar, `make wa-qr-db` y nunca dos sidecars con el mismo store. Memoria del VPS: sidecar 512 MB + gw
64 MB + dockerd ~100 MB entra en 950 MB + swap. RSS en reposo 39 MiB y 47 MiB con una sesión esperando QR (medido el
15-dic-2026 con `docker stats`); **con sesión vinculada queda PENDIENTE DE MEDIR**: fijar `mem_limit` y
`WA_QR_MAX_SESSIONS` (hoy 4, provisorio) con `docker stats --no-stream waqr-wa-qr-1` en el VPS tras vincular una cuenta de
prueba; el número va también en el comentario de `deploy/wa-qr-vps/docker-compose.yml`. Recrear `wa-qr` en el VPS corta las
sesiones unos segundos y las llamadas QR en curso (`wa-qr-vps-deploy` se niega con alguna). Apagar: `WA_QR_ENABLED=false` y `make up-app`; antes de revertir la migración 0076 o
retirar el sidecar, desactivar las cuentas QR (logout, `DELETE` de la sesión): el downgrade borra `wa_qr_auth` y los
celulares quedan mostrando el dispositivo vinculado sin servicio. El VPS no se migra con server2
([`MIGRACION_SERVER.md`](MIGRACION_SERVER.md)).

**Overrides en la raíz** (se suman a `COMPOSE_FILE` o con `-f`):

| Archivo | Para qué |
|---|---|
| `docker-compose.gemma4-26b.yml` | LLM alternativo: Gemma 4 26B-A4B AWQ-INT4 desde `/home/laureano/Models`, flags fijos, parser `gemma4` y muestreo de Gemma para `app`/`agent` |
| `docker-compose.livekit.yml` | LiveKit propio (vigente) |
| `docker-compose.tunnel.yml` | Túnel de Cloudflare (`make up-tunnel`, también lo levanta `deploy/boot.sh`) |
| `docker-compose.monitoring.yml` | Prometheus, node-exporter, blackbox y Alertmanager (`make up-monitoring`) |
| `docker-compose.gemma4-e4b.yml` | Prueba: Gemma 4 E4B (Google QAT w4a16) en lugar del LLM vigente |
| `docker-compose.llm-defaults.yml` | Prueba: defaults de muestreo y sin razonamiento en el servidor (para clientes que no los mandan), con Qwen |
| `docker-compose.gpu-3080ti.yml` | Reparto vigente: LLM en la 3090 (`GPU_LLM_ID`), TTS + STT en la 3080 Ti (`GPU_TTS_ID`), con una fracción de memoria por etapa del TTS |
| `docker-compose.llm-lb.yml` | Balanceador de LLM, STT y TTS (server2) |
| `docker-compose.replica.yml` | Host réplica: publica los modelos en la LAN y deja el resto fuera con un perfil |
| `docker-compose.gpu-5060.yml` | Reparto con una 5060 Ti 8 GB para el TTS (CAP-002, CAP-004); no vigente |
| `docker-compose.e2e-sip.yml` | Prueba SIP aislada (`make e2e-sip`): LiveKit, Asterisk (con su spool de grabación), un Anura falso y un teléfono IP falso, sin puertos del host |
| `docker-compose.e2e-sip-lan.yml` | Override de la anterior para un teléfono IP real de la LAN (`make e2e-sip-telefono`): publica 5062/tcp y el RTP en el host |

## Reparto de GPU y capacidad

| GPU | Servicios | Memoria |
|---|---|---|
| 3090 (`GPU_LLM_ID`: 0 en server2, 1 en .99) | `vllm-llm` (en .99, + escritorio) + `vllm-embed` | LLM 0.82, 128 secuencias, contexto 32768; 11,4 GB de pesos, KV de ~215k tokens (con 0.90 eran ~276k, EXP-013). Embed 0.10 (Qwen3-Embedding-0.6B, 2,4 GB reales). Placa en 21,6 de 24,6 GB (LLM 18,9 + embed 2,4) |
| 3080 Ti (`GPU_TTS_ID`: 1 en server2, 0 en .99) | `vllm-tts` + `stt-parakeet` | talker 0.40 (6,0 GB reales, KV de 6.096 tokens, largo 2048, batches de 512) + Code2Wav 0.28 (3,5 GB), 128 por etapa; STT 1,6 GB; 11,1 de 12,3 GB (31-oct-2026) |

- **Reparto vigente sin medir con carga.** server2 atiende solo, sin test de capacidad por decisión del usuario
  (5-nov-2026): ver [`capacity/`](capacity/README.md). El KV del talker (6.096 tokens) cubre el máximo medido en la 3090
  (~3.700 con 96 llamadas); queda ~1,1 GB libre en la 3080 Ti para el STT bajo carga. Las fracciones del TTS
  van escritas en `docker-compose.gpu-3080ti.yml`; `VLLM_TTS_GPU_MEMORY_UTILIZATION` no rige.

- **`vllm-embed`** (embeddings de la base de conocimiento): sin puerto de host, alcanzable en `http://vllm-embed:8000/v1`
  y dado de alta en Administración > Modelos como servidor "Embeddings propio" (`inference_internal_hosts` lo admite).
  Depende de `vllm-llm` sano: los que comparten GPU no arrancan a la vez. `make up-embed` lo recrea sin cortar
  llamadas. Mide 17-20 ms por consulta. Con `VLLM_EMBED_GPU_MEMORY_UTILIZATION` menor a 0.10 no arranca (KV de
  8.192 tokens). **El test de capacidad del LLM con 0.82 está pendiente.** El override de Gemma fija 0.90 y con
  él no entra `vllm-embed` en la misma GPU.
- Capacidad del LLM: `VLLM_LLM_MAX_NUM_SEQS` y `VLLM_LLM_GPU_MEMORY_UTILIZATION`. El override de Gemma
  fija los suyos (`--gpu-memory-utilization=0.90`, `--max-num-seqs=32`, `--max-cudagraph-capture-size=32`,
  `--max-model-len=16384`) y con él esas dos variables no rigen.
- Las del STT y el TTS: `STT_MAX_BATCH`, `STT_MAX_BATCH_SECONDS`,
  `VLLM_TTS_GPU_MEMORY_UTILIZATION` y `VLLM_TTS_MAX_NUM_SEQS` (las dos etapas, por `--stage-overrides`). Se
  aplican con `make up-inference`, parando antes los tres (el LLM nuevo no entra si el TTS viejo sigue arriba).
- **Capacidad del reparto vigente: sin medir.** CAP-001 midió el Qwen3.5-9B en 2 × 3090 con los topes: ~20
  llamadas con p95 ≤ 2,4 s y ~32 con p95 ≤ 3 s (codo, saturan las dos GPUs); con 64 también la CPU del host (~0,12 cores por llamada) y el
  servicio colapsa; potencia de las dos GPUs, 559 W de pico.
- Con sobrecarga (~110 llamadas, CAP-002) el talker del TTS se cae y no se recupera solo: recrear
  `vllm-tts` y calentarlo. Docker lo sigue viendo `running`. Con server2 solo, HAProxy cicla (503 para todos, 500 en
  los pedidos que pasan) y **nadie avisa**: riesgo aceptado por el usuario (5-nov-2026); ciclo medido y respuesta
  operativa en [`features/LLM_REPLICAS.md`](features/LLM_REPLICAS.md).
- Todo cambio de modelo, reparto de GPU, flags de memoria o hardware se mide con el test de capacidad
  y se registra en [`capacity/`](capacity/README.md) (`CAP-NNN`), con un override `docker-compose.<nombre>.yml`.
  Volver a lo vigente: `make up-inference` sin `-f` extra.

## Inferencia: reglas y trampas

**General**
- **El TTS no comparte GPU con el LLM ni con otra réplica** (EXP-001 a 004). Con el STT sí: hasta ~48
  llamadas el STT no se resiente; con 64 sube a ~0,5–0,6 s (EXP-013). Escalar TTS es sumar GPUs.
- `--gpu-memory-utilization` es fracción de la memoria **total**: los que comparten GPU suman menos de
  ~0.95, descontando el escritorio.
- Los que comparten GPU no arrancan a la vez (compiten por la memoria libre): `depends_on` encadena
  `stt-parakeet` detrás de `vllm-tts`.
- Los comentarios del compose explican el porqué medido de cada flag: mantenerlos al día.

**LLM (`vllm-llm`)**
- `VLLM_LLM_MODEL` es el `--served-model-name` de `vllm-llm` (los overrides lo fijan en los tres servicios) y el
  modelo que siembra el catálogo cuando la tabla está vacía. Con el catálogo cargado, el id del modelo se edita en
  Administración > Modelos y tiene que coincidir con el servido; cambiarlo en el `.env` ya no cambia el default.
- `--enable-auto-tool-choice --tool-call-parser=qwen3_coder`: sin el parser del modelo, todo agente da 400
  (`end_call` va siempre). Qwen3.5 escribe las llamadas en el XML de `qwen3_coder` (`<tool_call><function=…>`).
- `--max-cudagraph-capture-size` igual a las secuencias evita que la VRAM crezca con el tráfico.
  `--limit-mm-per-prompt` en 0: el modelo trae encoders de imagen y video que no se usan.
- El muestreo del modelo en uso sale de sus `defaults` en Administración > Modelos, no del código.
  `LLM_TEMPERATURE`/`TOP_P`/`TOP_K`/`MIN_P` es el del seed (catálogo vacío) y el respaldo sin base; el
  generation_config del w4a16 no trae muestreo, así que sin esas variables rige el de vLLM (1.0 / 1.0).
- `vllm/vllm-openai:latest` no está fijada: un pull trae otra versión que la medida (digest probado en
  [`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 5.1).
- **Probar otro modelo:** sumar su override de `vllm-llm` (id servido, parser y flags medidos con capacidad) y, en
  Administración > Modelos, un servidor con su URL (host de `INFERENCE_INTERNAL_HOSTS` o el de `VLLM_LLM_BASE_URL`) y
  un modelo con su id, `reasoning`, `params` y `defaults`; Probar y, si reemplaza al vigente, marcarlo default. Para
  Gemma 4 26B: `docker-compose.gemma4-26b.yml` en `COMPOSE_FILE`, pesos en `~/Models`
  ([`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 4.4), `VLLM_LLM_MODEL=cyankiwi/gemma-4-26B-A4B-it-qat-AWQ-INT4`
  (el seed y el `--served-model-name`) y su parser `gemma4` (con `qwen3_coder` todo agente da 400). Volver: el
  servidor/modelo default anterior y `VLLM_LLM_MODEL=RedHatAI/Qwen3.5-9B-quantized.w4a16`.

**STT (`stt-parakeet`, `stt/server.py`)**
- Batching dinámico hasta `STT_MAX_BATCH` (8): un pedido solo tarda ~60 ms; con 16 clientes en paralelo
  rinde ×4,7 (76 contra 16 req/s) y la p50 baja de 996 a 204 ms.
- Expone `/metrics` con nombres de vLLM para el sampler y Prometheus.
- Prefijo de idioma: con `language=es` antepone "A ver, te cuento." (`stt/primers/es.wav`) y lo saca del
  texto. Respuestas cortas: WER 28,7 % → 0 %; +9 ms de p50. Se apaga con `STT_PRIMER_WAV=` vacío y
  `make up-stt` (que se niega con llamadas en curso).

**TTS (`vllm-tts`)**
- `vllm/vllm-omni` fijada en v0.28.0: `latest` no arranca. Deja `num_requests_running` en 1 sin tráfico:
  la actividad se mide por los contadores de tokens.
- Sirve el checkpoint de `TTS_FT_CKPT` (default `multi41`, lr 2e-6, época 2) como `qwen3-tts-ft`, con 41
  voces de OpenSLR 61 con nombres argentinos (catálogo en `tts/finetune/voces.tsv`). Las voces están
  dentro del checkpoint (`tts/finetune/work/`, no versionado): si se pierde, hay que reentrenar.
- **Un pedido sin `voice` o con `voice="default"` mata el engine** (busca `vivian`) y todo da 500 hasta
  reiniciarlo. Una voz no servida da 400 por frase. El agente usa la voz elegida para la llamada, si no
  `agent.voice`, si no `VLLM_TTS_VOICE`.
- Al cambiar de checkpoint, los nombres de voz tienen que coincidir con `VLLM_TTS_VOICE`, con `agent.voice`
  y con cualquier host que use este TTS por el proxy; y borrar `storage/openings/` (aperturas pregeneradas).
- El primer pedido después de arrancar tarda 0,8 s en la 3090 (más de 20 s en la 5060 Ti):
  `deploy/boot.sh` lo calienta con `VLLM_TTS_VOICE`.

## LiveKit y telefonía

Anura → Asterisk → `livekit-sip` → `livekit` → room + `agent`, todo en este host. LiveKit propio es el de
producción: LiveKit Cloud no se usa. Detalle, formatos de número, síntomas y seguridad SIP en
[`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md).

- `livekit-redis` corre sin persistencia (`--save ""`): cada reinicio borra los trunks SIP y la dispatch
  rule, y las entrantes dan 486 `flood` hasta `make livekit-sip` (lo corren `make up`, `deploy/boot.sh` y, si falta
  alguno, el cron cada 5 min). Actualiza por ID, sin recrear: correrlo con llamadas en curso no las corta.
- `LIVEKIT_SIP_TRUNK_ID` va vacío: el ID cambia en cada recreación y el agente busca el trunk saliente
  por nombre (`anura-asterisk-outbound`).
- Los navegadores entran por `wss://rtc.atentina.com.ar` (`DEMO_LIVEKIT_URL`, túnel); el audio WebRTC va
  por UDP 7882 / TCP 7881 reenviados en el router, con `LIVEKIT_NODE_IP` = IP pública.
- Llamadas de WhatsApp: Meta → `sip.atentina.com.ar:5061` (TLS) → Asterisk → LiveKit, SRTP (SDES) y PCMA
  sin transcodificar. Certificado de Let's Encrypt (`make sip-cert`), renovado por cron. Ver
  [`features/WHATSAPP.md`](features/WHATSAPP.md).
- Teléfonos IP del equipo: el teléfono → `sip.atentina.com.ar:5062` (TLS + SRTP) → Asterisk; solo reciben
  derivaciones (`to-telefono`), no sacan llamadas (`from-telefono`). No pasan por Anura ni ocupan un canal. La app
  escribe las cuentas en `${RECORDINGS_DIR}/line-spool/phones/accounts` y un bucle del contenedor renderiza
  `pjsip_telefonos.conf` y escribe `phones/status`. Una derivación a un teléfono IP son 4 patas RTP: el rango
  10000–10199 alcanza para ~25 a la vez. Ver [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md), 1.
- Grabación completa: `MixMonitor` de Asterisk en el spool `${RECORDINGS_DIR}/line-spool` (módulos
  `app_mixmonitor`, `format_sln`, `func_env`; contrato en [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md), 1); `app` lo
  convierte a `<RECORDINGS_DIR>/<conversation_id>/llamada.ogg`, en el disco de datos (espacio:
  [`capacity/ESPACIO_GRABACIONES.md`](capacity/ESPACIO_GRABACIONES.md)). Un
  cambio en `modules.conf`, `entrypoint.sh` o el volumen pide recrear `asterisk` (`make up-pbx`), que corta
  todas las llamadas.
- Antes de recrear algo que corta llamadas (`agent`, `asterisk`, `stt-parakeet`): `make calls-active`.

## Arranque, backup y cron

**Arranque** (`sudo deploy/install.sh` instala las unidades de `deploy/systemd/` y, salvo en la réplica o con `--sin-cron`, el cron del usuario):
- `atentina-stack.service` (`deploy/boot.sh`): `docker compose up -d --wait` sin build (hasta 15 min; si falla, un
  segundo `up` de hasta 5 min levanta lo que quedó sin crear por una dependencia que Docker reinició), el
  túnel, `make livekit-sip` (hasta 4 intentos), el calentamiento del TTS (solo con `vllm-tts` healthy, espera hasta 5 min) y, si el `.env`
  tiene `REGISTROS_HEALTH_URL`, Registros (sin `--wait`), y si tiene `WA_QR_VPS_ENDPOINT`, `wa-qr-gw` (perfil `wa-qr-gw`,
  sin `--wait`, a lo último; su falla no cuenta ni traba `cloudflared`) y, con `WA_QR_CALLS_ENABLED=true`, `wa-qr-media` (perfil `wa-qr-calls`). Un paso que falla no corta los siguientes: al final sale con 1 y la
  unidad queda `failed` con la lista en `journalctl -u atentina-stack`. En la réplica, solo los modelos y el calentamiento.
- `atentina-hostmon.service`: colector del host para Prometheus (`make monitoring-host-install`), solo server2.
- El monitoreo, el CRM y Registros vuelven por `restart: unless-stopped`.
- **Disco de datos de server2** (`DATA_DISK`, ext4, `/etc/fstab` por UUID, antes de Docker, `nofail`): `audios/`
  (`RECORDINGS_DIR`, con el spool `line-spool/` de Asterisk, el Estudio en `studio/`, el contenido de la API de inferencia en
  `api/`, los medios de las herramientas en `media/` y los de la base de conocimiento en `knowledge/`; todo menos
  `line-spool/` y `media/` se sincroniza sin cifrar a R2; con menos de `API_CONTENT_MIN_FREE_GB` libres no se guarda
  contenido de la API ni medios) y `backups/` (`BACKUP_DIR`).
  `media/` vive solo en el disco de datos: queda fuera de R2 y del backup y lo vence el barrido de la app (30 días).
  `knowledge/` (`<cliente>/<sha256>.<ext>`) va al espejo de R2 sin cifrar, como los audios; no lo vence ningún
  barrido y no se borra en R2 al borrarse en el server.
  `/etc/hdparm.conf` le saca el reposo: la grabación escribe en el
  event loop del worker. Sin montar, el backup falla a propósito y el chequeo avisa.

**Cron del usuario, solo en server2** (`deploy/crontab`, `make cron-install`; logs en `~/atentina-ops/`):

| Cuándo | Qué |
|---|---|
| 00:00 y 12:00 | `scripts/ops/backup.sh`: base (`pg_dump`), `crm` si existe y las de `BACKUP_EXTRA_DBS` (`registros`), `.env`, `storage/`, certificado SIP, agentes en JSON, embeddings del TTS y checkpoint del TTS, 30 días, en `BACKUP_DIR` (el disco de datos, otro que Docker). Con `BACKUP_R2_BUCKET` en `.env`, sube además una instantánea cifrada y espeja audios y checkpoint a R2 |
| cada 2 min | `scripts/ops/healthcheck.sh`: contenedores, app local, dashboard y webhook por el túnel, certificado SIP (< 14 días), backup completo en 14 h, Registros si hay `REGISTROS_HEALTH_URL` y gw/túnel de WhatsApp por QR (handshake y `/health` del sidecar) si hay `WA_QR_VPS_ENDPOINT`; avisa por ntfy (`ALERT_NTFY_TOPIC`) |
| cada 5 min | `scripts/ops/livekit-sip-reconcile.sh`: si el Redis de LiveKit perdió los trunks SIP o la dispatch rule, `make livekit-sip`; si están, solo los lista. Escribe en `livekit-sip.log` solo al crear algo o fallar |
| 04:15 | `scripts/ops/sip-cert-renew.sh`: renueva a 30 días del vencimiento y reinicia Asterisk solo sin llamadas en curso |

- **Copia externa a Cloudflare R2: implementada; bucket `atentina-backups` y token creados, y
  `BACKUP_R2_*` en el `.env` de server2.** El lifecycle de 30 días para `daily/` está configurado en el
  bucket. `make backup-key` deja el par GPG (la privada, fuera del server). Falta deployar la rama y
  correr `make cron-install` para que las corridas de 00:00 y 12:00 usen el código nuevo. `backup.sh` sube a `r2://<bucket>/daily/<STAMP>/` la base, `crm` y las extra, `.env`,
  agentes en JSON, `storage/`, `secrets/` (Google Analytics del CRM y clave del registro MCP),
  certificado SIP y embeddings, cifrados con `deploy/backup-key.asc`, y
  `latest` apunta al último completo. Los **audios** (`RECORDINGS_DIR`, sin `line-spool/` ni `media/`, incluido el
  Estudio, `api/` y los medios de la base en `knowledge/`) y el **checkpoint del TTS** van como espejo incremental bajo `audios/` y `tts/`, sin
  cifrar: no se re-suben ni se borran al borrarse en el server. Restaurar: `make backup-fetch TTS=1 AUDIOS=1`.
  `make backup-list` lista los últimos. Costo hoy ~5 GB (checkpoint 4,3 GB, audios 254 MB y 60
  instantáneas): dentro del plan gratuito de R2 (10 GB y egress 0). Los audios crecen ~27 MB/día, así que
  en ~medio año se pasa del plan gratuito; después, USD 0,015/GB-mes (egress 0).
  **Mientras no esté activa** los backups quedan solo en server2: perder ese server es perder base,
  audios, `.env` (con `WA_TOKEN_KEY`) y backups. El token de R2 puede leer, escribir y borrar: acotarlo al
  bucket y no habilitar acceso público; audios y checkpoint viajan sin cifrar en el bucket.
- Restauración probada en un Postgres limpio, desde disco y desde un bucket compatible de prueba; falta el ensayo desde R2.

## Exposición a internet

- **Túnel de Cloudflare** (`atentina-demo`): `api.` → `/api/v1/demo/*`, `rtc.` → LiveKit (7880), `wa.` →
  `/wa/webhook`, `app.` → todo `app` (dashboard), `llamar.` y `telefono.` → `app`, `registros.` → `http://127.0.0.1:8040` (Registros; la ruta la crea el usuario al desplegarlo). No hace falta 443
  en el router. Registros se expone sin tope de cuerpo ni límite de login por IP ([`features/REGISTROS.md`](features/REGISTROS.md)).
- `app.atentina.com.ar` es público sin Cloudflare Access: la app se defiende sola (sesión revocable, límites
  de login por IP real desde `TRUSTED_PROXY_CIDRS`, CSRF por `Origin`, CSP, HSTS). Detalle en
  [`ARQUITECTURA.md`](ARQUITECTURA.md).
- **Router:** reenvía solo RTP de Asterisk (UDP 10000–10199), SIP/TLS de Meta (TCP 5061), SIP/TLS de los
  teléfonos IP (TCP 5062) y WebRTC (UDP 7882, TCP 7881). El 5080 (SIP de LiveKit) no se reenvía: abierto
  permitía fraude telefónico, y el endpoint `livekit` de Asterisk solo acepta loopback y la LAN. El 8100
  tampoco. Tabla completa y SIP ALG en [`MIGRACION_SERVER.md`](MIGRACION_SERVER.md), 6.
- Nunca dos Asterisk registrados con la misma terminal de Anura ni dos `cloudflared` con el mismo token.

## Límites para escalar

Hechos del código que atan la plataforma a **un solo `app` y un solo server**:

- **Loops de fondo en el proceso HTTP:** el `lifespan` de `app/main.py` arranca el barrido de WhatsApp
  (`sweep_loop`), las campañas (`campaign_loop`), los webhooks de campañas (`callback_loop`), los
  vencimientos de planes (`billing_loop`), el post-call de los agentes (`post_call_loop`) y la rotación de
  derivaciones por WhatsApp (`handoff_loop`). Cada copia de
  `app` los correría todos.
- **Webhook de WhatsApp sin persistencia previa:** `app/whatsapp/webhook.py` devuelve 200 después de
  agendar tareas en memoria (`WhatsAppService.handle_payload`), sin guardar el evento. Un reinicio en ese
  momento pierde el mensaje, y también el que está en debounce, transcripción o LLM; debounce y locks por contacto viven en
  memoria. Solo sobrevive una derivación ya reservada ([`features/WHATSAPP.md`](features/WHATSAPP.md)).
- **Campañas:** el dialer de voz reclama contactos con `FOR UPDATE SKIP LOCKED`, pero el crédito de ritmo
  vive en memoria (`app/campaigns/dialer.py` supone un solo worker de uvicorn). El envío de WhatsApp
  (`app/whatsapp/sender.py`) lleva el ritmo en memoria y `recover()` marca `failed` todo lo `in_progress`
  al arrancar: una segunda instancia invalidaría envíos vivos de la primera.
- **Limitadores en memoria:** `RateLimiter` (`app/services/ratelimit.py`) guarda los hits en un dict del
  proceso (login, demo, previews, API de inferencia). No hay Redis para la app (el único Redis es el de LiveKit).
- **Admisión:** `quota.admit` cuida los límites del cliente con lock de fila, pero nada tope la capacidad
  total de las GPUs; el worker no declara una función de carga propia a LiveKit.
- **`/health` responde siempre `{"ok": true}`:** no mira base, worker ni inferencia. Un TTS o LLM caído con
  el contenedor `running` lo detectan Prometheus y sus alertas, no el health.
- **Base local:** el worker usa Postgres varias veces por turno; una base remota sumaría idas y vueltas.
- Con dos servers iguales, la capacidad vendible sigue siendo la de uno (N+1), y `app` iría activo-pasivo
  por todo lo anterior.

## Pendientes de producción

- **Copia externa del backup:** deployar la rama `backup-r2`, correr `make cron-install` y guardar la
  privada de `make backup-key` y las claves de R2 fuera del server (sin ellas no se restaura desde R2).
- **Energía:** UPS senoidal de 1500–2200 VA (≥ 1000 W reales; el pico de las GPUs bajo carga no está medido) con
  apagado ordenado por NUT.
- **Internet:** segunda conexión; confirmar si la IP fija es plan de empresa y si Anura admite un segundo destino.
- **Host dedicado:** hoy comparte con Dify, sim-poc, desarrollo y sesiones de agentes; el escritorio usa la GPU 1.
- **Firewall del host:** `ufw` apagado y `app` escucha en `0.0.0.0:8011` (la LAN lo ve sin túnel); el
  proxy, en `0.0.0.0:8100`. Dejar solo localhost, el túnel y la LAN de administración, y SIP solo desde Anura.
  El 5062/tcp expuesto lo protege el fail2ban de los teléfonos (`deploy/fail2ban/`, lo instala el agente `server2`).
- **CSP estricta:** hoy `CSP_REPORT_ONLY=true`.
- **Vigilante externo:** `HEALTHCHECKS_PING_URL` vacía.
- **Capacidad del reparto vigente:** medir (CAP-NNN) antes de vender un número de llamadas simultáneas.
- **Versiones fijas:** `vllm/vllm-openai` (compose y `stt/Dockerfile`) y el `apk` de Asterisk.
