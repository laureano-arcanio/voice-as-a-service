# Makefile — AIVA Validate (voice-as-a-service)
#
# Atajos sobre `docker compose`. Stack por defecto (docker-compose.yml):
#   agente:     db + migrate + app (UI y API :8011) + agent (worker de LiveKit)
#   inferencia: vllm-llm (Qwen3.5-9B w4a16; alternativa Gemma 4 26B con docker-compose.gemma4-26b.yml)
#               + stt-parakeet (Parakeet TDT 0.6B v3)
#               + vllm-tts (Qwen3-TTS 1.7B, 41 voces fine-tuneadas)
#   proxy:      nginx en :PROXY_PORT, entrada a la inferencia por la LAN (desarrollo, modo remoto)
#   asterisk:   puente SIP Anura <-> LiveKit (docs/TELEFONIA_ANURA.md)
#
# Primera vez: `make setup`, completar .env y `make up` (la primera carga de
# pesos tarda varios minutos). Requiere NVIDIA Container Toolkit
# (scripts/install-nvidia-toolkit.sh). En una PC sin GPU (ej. la del
# loadtest): `make up-agent`, con VLLM_*_BASE_URL apuntando al proxy del host
# GPU (README, "Inferencia remota").
#
# Los targets que aceptan S=<servicio> actuan sobre todos si no se pasa.
# `make help` (o `make` a secas) lista todos los targets.

SHELL := /bin/bash
COMPOSE := docker compose

# UID/GID del build (ver Dockerfile): el contenedor corre como `appuser` con
# este UID/GID. Si no coincide con el dueño de ./storage en el host, el
# contenedor no puede escribir ahi (PermissionError al arrancar). Se exportan
# para que docker compose los use al interpolar ${UID}/${GID} en build.args.
export UID := $(shell id -u)
export GID := $(shell id -g)

AGENT_SERVICES := db migrate app agent
INFERENCE_SERVICES := vllm-llm vllm-embed stt-parakeet vllm-tts

.DEFAULT_GOAL := help

.PHONY: help setup env storage build \
        up up-agent up-app up-inference up-stt up-nginx up-pbx up-wa-qr-gw down restart stop start recreate ps logs calls-active \
        sh psql health gpu up-llm-lb llm-lb-status \
        pbx-cli pbx-status livekit-sip livekit-sip-si-local \
        wa-calling-status wa-calling-enable wa-calling-disable wa-sip-password sip-cert \
        migrate migrate-down migrate-test agents-reference dev-agents-reference create-admin welcome-reset api-key dev-backend web-dev web-build web-check voces-retratos openapi legal-sync up-tools tools-runner-token tools-runner-test tools-runner-test-down test-tools-code e2e-tools eval-tools mcp-docs mcp-eval mcp-registry-key mcp-registry-publish landing-dev \
        test e2e-sip e2e-sip-down e2e-sip-telefono e2e-sip-telefono-llamar e2e-sip-certs eval-llm eval-llm-juez eval-llm-report loadtest-audio loadtest loadtest-report capacity capacity-monitor capacity-monitor-stop capacity-analyze gpubench stt-eval stt-corpus \
        video-setup video-studio video-voces video-musica video-imagen video video-revisar video-cerrar doc doc-cerrar slides slides-abrir \
        imagenes-build imagenes-up imagenes-down imagenes-bench \
        backup backup-key backup-r2-setup backup-fetch backup-list cron-install \
        monitoring-config monitoring-host-install up-monitoring monitoring-down monitoring-status monitoring-test-alert alert-ntfy-setup \
        server2-ssh server2-setup server2-discos replica-host-disable solo-principal crm-tunnel \
        registros-db registros-migrate registros-up registros-down registros-restore registros-logs registros-psql registros-cli registros-test registros-dev registros-dev-down registros-ops-test \
        rama-nueva rama-cerrar promover sobras dev-solo-principal dev-wt-up dev-wt-down \
        dev-env dev-wa-qr-env dev-up dev-down dev-restart dev-ps dev-logs dev-migrate dev-psql dev-web dev-health dev-login dev-reset deploy-status \
        dev-wa-qr-up dev-wa-qr-down dev-wa-qr-logs wa-qr-db wa-qr-test wa-qr-gw-test wa-qr-media-test wa-qr-wg-keys up-wa-qr-media wa-qr-calls-active dev-wa-qr-calls-active \
        wa-qr-vps-deploy wa-qr-vps-status wa-qr-vps-down wa-qr-tunnel-status \
        dev-wa-qr-vps-deploy dev-wa-qr-vps-status dev-wa-qr-vps-down dev-wa-qr-tunnel-status \
        db-reset clean

help: ## Muestra esta ayuda
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --- Setup ---------------------------------------------------------------

setup: env storage ## Primera vez: crea .env (desde .env.example) y storage/
	@echo "Completa las claves en .env (LIVEKIT_*, ANURA_*, PUBLIC_HOST) y corre: make up"

env: ## Crea .env desde .env.example si no existe (no pisa uno ya existente)
	@test -f .env && echo ".env ya existe, no se toca" || (cp .env.example .env && echo ".env creado desde .env.example")

storage: ## Crea storage/recordings con el owner correcto (evita error de permisos en el contenedor)
	@mkdir -p storage/recordings

build: storage ## Build de las imagenes propias (app/agent, stt-parakeet, asterisk)
	$(COMPOSE) build

# --- Levantar / bajar ----------------------------------------------------

# URL del proxy por la LAN (primera IP del host y PROXY_PORT del .env); desde afuera da 403 (proxy/nginx.conf).
PROXY_URL_SH = host=$$(hostname -I | cut -d' ' -f1); \
	port=$$(sed -n 's/^PROXY_PORT=//p' .env | tail -1); url="http://$$host:$${port:-8100}"

# Una replica de inferencia (STACK_ROLE=replica en .env, docker-compose.replica.yml) corre solo los
# modelos: levantar ahi app, agent, Asterisk o el tunel duplicaria el servicio del server principal.
# Lo que se despliega en el server principal sale siempre de main, sin cambios locales (docs/DESARROLLO.md).
solo-principal:
	@if grep -qE '^STACK_ROLE=replica' .env; then echo "Este host es de desarrollo y replica de inferencia: en local, make dev-up; para desplegar, el agente deploy (docs/DESARROLLO.md)"; exit 1; fi
	@[ "$$(git rev-parse --abbrev-ref HEAD)" = main ] || { echo "Produccion se despliega solo desde main (rama actual: $$(git rev-parse --abbrev-ref HEAD))"; exit 1; }
	@[ -z "$$(git status --porcelain)" ] || { echo "Produccion se despliega solo desde main sin cambios locales:"; git status --short; exit 1; }

up: solo-principal storage ## Levanta todo: agente + inferencia + proxy + asterisk (+ make livekit-sip si el LiveKit es propio)
	$(COMPOSE) up -d --build
	@$(MAKE) --no-print-directory livekit-sip-si-local

up-agent: solo-principal storage ## Solo db + app + agent, sin la inferencia (--no-deps; usa VLLM_*_BASE_URL del .env)
	$(COMPOSE) up -d --build --wait --no-deps db
	@$(MAKE) --no-print-directory migrate
	$(COMPOSE) up -d --build --no-deps app agent

up-app: solo-principal ## Solo app (API + UI): build, migraciones y recreate, sin tocar agent (no corta llamadas en curso)
	$(COMPOSE) build app
	@$(MAKE) --no-print-directory migrate
	$(COMPOSE) up -d --no-deps app

up-embed: solo-principal ## Solo vllm-embed (embeddings de la base de conocimiento): recrea y espera healthy, sin tocar vllm-llm ni cortar llamadas
	$(COMPOSE) up -d --no-deps --wait vllm-embed

up-inference: ## Solo la inferencia: vllm-llm + stt-parakeet + vllm-tts (espera a que esten healthy)
	$(COMPOSE) up -d --build --wait $(INFERENCE_SERVICES)

up-llm-lb: solo-principal ## Levanta el balanceador de la inferencia (llm-lb, HAProxy; docker-compose.llm-lb.yml en COMPOSE_FILE). app y agent lo toman con VLLM_{LLM,STT,TTS}_BASE_URL=http://llm-lb:{8000,8001,8002}/v1 y make up-agent. Se niega con llamadas en curso (FORCE=1 lo saltea)
	@[ "$(FORCE)" = 1 ] || $(MAKE) --no-print-directory calls-active
	$(COMPOSE) up -d --force-recreate --wait --no-deps llm-lb
	@$(MAKE) --no-print-directory llm-lb-status

llm-lb-status: ## Estado de las replicas de LLM, STT y TTS en HAProxy (UP/DOWN, pedidos en curso y totales)
	@curl -sf -m 3 'http://127.0.0.1:8404/;csv' | awk -F, '$$1 ~ /^(llm|stt|tts)$$/ && $$2 !~ /^(BACKEND|FRONTEND)$$/ {printf "  %-4s %-8s %-6s en curso=%-3s total=%s\n", $$1, $$2, $$18, $$5, $$8}' \
		|| echo "llm-lb no responde en :8404 (make up-llm-lb)"

up-stt: ## Solo el STT (stt-parakeet): build y recreate, ~20 s sin transcripcion. Se niega con llamadas en curso (FORCE=1 lo saltea)
	@[ "$(FORCE)" = 1 ] || $(MAKE) --no-print-directory calls-active
	$(COMPOSE) build stt-parakeet
	$(COMPOSE) up -d --no-deps --wait stt-parakeet
	@$(COMPOSE) logs stt-parakeet 2>&1 | grep -E "prefijo de idioma|listo:" | tail -2

up-nginx: ## Solo el proxy de la inferencia (nginx en :PROXY_PORT, solo LAN y rutas de la API): lo recrea para releer proxy/nginx.conf; no corta llamadas (app y agent no pasan por el)
	$(COMPOSE) up -d --force-recreate --no-deps proxy
	@$(PROXY_URL_SH); \
		echo "URLs por la LAN (Authorization: Bearer \$$VLLM_API_KEY):"; \
		echo "  VLLM_LLM_BASE_URL=$$url/llm/v1"; \
		echo "  VLLM_STT_BASE_URL=$$url/stt/v1"; \
		echo "  VLLM_TTS_BASE_URL=$$url/tts/v1"

up-tunnel: solo-principal ## Solo el tunel de Cloudflare de la demo de la landing (docs/features/LANDING.md; requiere CLOUDFLARE_TUNNEL_TOKEN)
	$(COMPOSE) -f docker-compose.tunnel.yml up -d tunnel

up-pbx: solo-principal ## Solo Asterisk; lo recrea para releer .env y asterisk/conf/ (corta llamadas en curso)
	@for v in ANURA_DOMAIN ANURA_USER ANURA_PASSWORD ANURA_DID LIVEKIT_SIP_HOST LIVEKIT_SIP_PASSWORD; do \
		grep -qE "^$$v=.+" .env || { echo "Falta $$v en .env (ver docs/TELEFONIA_ANURA.md)"; exit 1; }; \
	done
	$(COMPOSE) up -d --build --force-recreate asterisk
	@echo "Asterisk arriba. Estado de la troncal: make pbx-status (el registro con Anura tarda unos segundos)"

# Con los perfiles de Registros y wa-qr-gw, para que no quede corriendo lo levantado con --profile y trabe
# la red. En la réplica ningún perfil es válido (dependen de db, que ahí está fuera): se baja sin ellos.
down: ## Para y elimina los contenedores (conserva volumenes: PostgreSQL, pesos, voces)
	@if $(COMPOSE) --profile registros --profile wa-qr-gw config -q >/dev/null 2>&1; then $(COMPOSE) --profile registros --profile wa-qr-gw down; else $(COMPOSE) down; fi

restart: ## Reinicia servicios (no relee .env: para eso, make up). Ej: make restart S=agent
	$(COMPOSE) restart $(S)

stop: ## Para un servicio sin borrarlo ni recrearlo (lo vuelve a levantar make start). Ej: make stop S=vllm-tts
	@[ -n "$(S)" ] || { echo "Falta S=<servicio>. Ej: make stop S=vllm-tts"; exit 1; }
	$(COMPOSE) stop $(S)

start: ## Arranca un servicio parado con make stop, sin recrearlo ni releer .env. Ej: make start S=vllm-tts
	@[ -n "$(S)" ] || { echo "Falta S=<servicio>. Ej: make start S=vllm-tts"; exit 1; }
	$(COMPOSE) start $(S)

recreate: ## Recrea un servicio con la imagen actual, sin build ni dependencias (relee .env; corta llamadas si es agent). Ej: make recreate S=agent
	@[ -n "$(S)" ] || { echo "Falta S=<servicio>. Ej: make recreate S=agent"; exit 1; }
	$(COMPOSE) up -d --no-build --no-deps $(S)

ps: ## Estado de los contenedores
	$(COMPOSE) ps

logs: ## Sigue los logs. Ej: make logs S=agent (o S="vllm-tts stt-parakeet")
	$(COMPOSE) logs -f --tail=200 $(S)

# --- Debug ---------------------------------------------------------------

sh: ## Shell en un contenedor (default: agent). Ej: make sh S=app
	$(COMPOSE) exec $(or $(S),agent) bash

calls-active: ## Llamadas en curso (de la ultima hora). Falla si hay alguna: make calls-active && make up-agent
	@n=$$($(COMPOSE) exec -T db sh -c 'psql -U "$$POSTGRES_USER" "$$POSTGRES_DB" -tAc "select count(*) from call_logs where status in ('"'"'pendiente'"'"','"'"'sonando'"'"','"'"'en_curso'"'"') and created_at > now() - interval '"'"'1 hour'"'"'"'); \
		echo "Llamadas en curso: $$n"; [ "$$n" = 0 ] || { echo "Hay llamadas en curso: esperar (o FORCE=1 donde se acepte)"; exit 1; }

welcome-reset: ## Vuelve a mostrar el pop-up de bienvenida a un usuario de cliente. Ej: make welcome-reset EMAIL=ana@acme.com
	@[ -n "$(EMAIL)" ] || { echo "Falta EMAIL=..."; exit 1; }
	@$(COMPOSE) exec -T db sh -c 'psql -U "$$POSTGRES_USER" "$$POSTGRES_DB" -v email="$(EMAIL)" -qtA' <<< "update users set welcomed_at = null where email = lower(:'email') and role = 'client' returning email;" | grep -q . \
		&& echo "Listo: $(EMAIL) va a ver la bienvenida al recargar el panel." || { echo "No hay un usuario de cliente con $(EMAIL)"; exit 1; }

psql: ## Cliente psql dentro de db, con las credenciales de .env
	$(COMPOSE) exec db sh -c 'psql -U "$$POSTGRES_USER" "$$POSTGRES_DB"'

# --- Entorno de desarrollo (docs/DESARROLLO.md): stack aparte, proyecto atentina-dev, con .env.dev ----------

DEV_COMPOSE := docker compose --env-file .env.dev -f docker-compose.dev.yml
DEV_URL_SH = host=$$(sed -n 's/^DEV_HOST=//p' .env.dev); port=$$(sed -n 's/^DEV_PORT=//p' .env.dev); url="http://$$host:$$port"
# Stack del VPS local del bucle de desarrollo (proyecto waqr-dev; docs/features/WHATSAPP_QR.md, Túnel).
WA_QR_VPS_DIR := deploy/wa-qr-vps
WA_QR_VPS_DEV_ENV := $(WA_QR_VPS_DIR)/.env.dev-local
VPS_DEV_COMPOSE := docker compose -p waqr-dev --env-file $(WA_QR_VPS_DEV_ENV) -f $(WA_QR_VPS_DIR)/docker-compose.yml

# El stack atentina-dev monta ./app y ./migrations del directorio donde se corre: desde un worktree quedaria
# atado a el (y muerto al cerrarlo). Los worktrees usan make dev-wt-up.
dev-solo-principal:
	@[ "$(CURDIR)" = "$$(dirname $$(git rev-parse --path-format=absolute --git-common-dir))" ] || { echo "Este target es solo del checkout principal ($$(dirname $$(git rev-parse --path-format=absolute --git-common-dir))): el stack atentina-dev monta el codigo de la carpeta donde se corre. Desde un worktree, make dev-wt-up"; exit 1; }

dev-env: ## Crea .env.dev con credenciales propias, sin las de produccion (no pisa uno existente)
	@scripts/dev_env.sh

dev-wa-qr-env: ## Agrega a .env.dev las variables WA_QR_* que falten y crea/actualiza deploy/wa-qr-vps/.env.dev-local sin tocar las demas
	@scripts/dev_env.sh --wa-qr

dev-up: dev-solo-principal dev-env ## Levanta o actualiza el entorno de desarrollo con el codigo del repo (build, migraciones y seed). No toca los modelos
	$(DEV_COMPOSE) up -d --build --wait db app agent tools-runner tools-egress livekit
	@$(MAKE) --no-print-directory dev-login

dev-down: ## Para el entorno de desarrollo (conserva base y audios)
	$(DEV_COMPOSE) --profile wa-qr-gw down
	@[ ! -f $(WA_QR_VPS_DEV_ENV) ] || $(VPS_DEV_COMPOSE) down

dev-restart: ## Reinicia servicios del entorno de desarrollo. Ej: make dev-restart S=agent
	$(DEV_COMPOSE) restart $(S)

dev-ps: ## Estado del entorno de desarrollo
	$(DEV_COMPOSE) ps

dev-logs: ## Logs del entorno de desarrollo. Ej: make dev-logs S=app
	$(DEV_COMPOSE) logs -f --tail=200 $(S)

dev-migrate: dev-solo-principal ## Migraciones y seed en la base de desarrollo
	$(DEV_COMPOSE) run --rm --build --no-deps migrate

dev-psql: ## Cliente psql contra la base de desarrollo
	$(DEV_COMPOSE) exec db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

dev-web: ## UI con recarga al instante (Vite, :5173, en la red) contra la API de desarrollo. Requiere Node 22+
	@port=$$(sed -n 's/^DEV_PORT=//p' .env.dev); cd web && npm install && VITE_API_PROXY=http://127.0.0.1:$$port npm run dev -- --host

dev-health: ## Chequea el entorno de desarrollo (y desde que carpeta monta el codigo) y que la app llegue a los modelos
	@cid=$$($(DEV_COMPOSE) ps -q app); [ -z "$$cid" ] || echo "app monta: $$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' $$cid)"
	@$(DEV_URL_SH); curl -sf -o /dev/null -m 5 $$url/health && echo "app ($$url): OK" || { echo "app ($$url): no responde (make dev-logs S=app)"; exit 1; }
	@$(DEV_COMPOSE) exec -T app python -c "import os, urllib.request as u; [print(n, u.urlopen(os.environ[v].removesuffix('/v1') + '/health', timeout=5).status) for n, v in (('llm', 'VLLM_LLM_BASE_URL'), ('stt', 'VLLM_STT_BASE_URL'), ('tts', 'VLLM_TTS_BASE_URL'))]"
	@$(DEV_COMPOSE) logs --tail=200 agent | grep -q 'registered worker' && echo "agent: registrado en el LiveKit de desarrollo" || { echo "agent: sin registrar (make dev-logs S=agent)"; exit 1; }

dev-login: ## URL y credenciales del entorno de desarrollo
	@$(DEV_URL_SH); echo "$$url  (admin: $$(sed -n 's/^ADMIN_EMAIL=//p' .env.dev) / $$(sed -n 's/^ADMIN_PASSWORD=//p' .env.dev))"

dev-reset: dev-solo-principal ## Borra la base y los audios de desarrollo (pide confirmar) y recrea todo
	@read -p "Borra la base y los audios de desarrollo. Escribi 'borrar': " r; [ "$$r" = borrar ]
	$(DEV_COMPOSE) down -v
	@$(MAKE) --no-print-directory dev-up

dev-wa-qr-up: dev-solo-principal dev-env ## Levanta el bucle local de WhatsApp por QR: gw de dev y stack del VPS como proyecto waqr-dev (docs/DESARROLLO.md); usa .env.dev y deploy/wa-qr-vps/.env.dev-local
	@for k in WA_QR_TOKEN WA_QR_DB_PASSWORD WA_QR_WG_PRIVATE_KEY WA_QR_VPS_WG_PUBLIC_KEY WA_QR_VPS_ENDPOINT; do grep -q "^$$k=." .env.dev || { echo "Falta $$k en .env.dev: corre make dev-wa-qr-env para agregarlo"; exit 1; }; done
	@[ -f $(WA_QR_VPS_DEV_ENV) ] || { echo "Falta $(WA_QR_VPS_DEV_ENV): corre make dev-wa-qr-env para generarlo"; exit 1; }
	@OPS_ENV_FILE=.env.dev DB_EXEC="$(DEV_COMPOSE) exec -T db" scripts/ops/wa_qr_db.sh
	$(DEV_COMPOSE) up -d --build wa-qr-gw
	$(VPS_DEV_COMPOSE) up -d --build --wait

dev-wa-qr-down: ## Baja el bucle local de WhatsApp por QR (gw de dev y proyecto waqr-dev); no toca la base ni la app
	@$(DEV_COMPOSE) rm -sf wa-qr-gw >/dev/null 2>&1 || true
	@[ ! -f $(WA_QR_VPS_DEV_ENV) ] || $(VPS_DEV_COMPOSE) down

dev-wa-qr-logs: ## Logs del bucle local de WhatsApp por QR: stack del VPS (gw y wa-qr) y gw de dev. Ej: S=wa-qr o S=gw
	@$(DEV_COMPOSE) logs --tail=100 wa-qr-gw
	@[ ! -f $(WA_QR_VPS_DEV_ENV) ] || $(VPS_DEV_COMPOSE) logs -f --tail=200 $(S)

# Ventana de "activa": CALL_MAX_DURATION_SECONDS + 600 s, la misma de busy_channels (quota.STALE_MARGIN_SECONDS).
QR_CALLS_WINDOW = $(shell v=$$(grep -E '^CALL_MAX_DURATION_SECONDS=[0-9]+' $(1) 2>/dev/null | tail -1 | cut -d= -f2); echo $$(( $${v:-900} + 600 )))

wa-qr-calls-active: ## Llamadas de WhatsApp por QR en curso (ventana de CALL_MAX_DURATION_SECONDS + 600 s, como busy_channels). Falla si hay alguna; FORCE=1 la saltea en los targets que la usan
	@n=$$($(COMPOSE) exec -T db sh -c 'psql -U "$$POSTGRES_USER" "$$POSTGRES_DB" -tAc "select count(*) from call_logs where wa_account_id is not null and status in ('"'"'pendiente'"'"','"'"'sonando'"'"','"'"'en_curso'"'"') and created_at > now() - make_interval(secs => $(call QR_CALLS_WINDOW,.env))"'); \
		echo "Llamadas QR en curso: $$n"; [ "$$n" = 0 ] || { echo "Hay llamadas de WhatsApp por QR en curso: esperar (o FORCE=1)"; exit 1; }

dev-wa-qr-calls-active: ## [dev] Como wa-qr-calls-active, contra la base del stack de desarrollo
	@n=$$($(DEV_COMPOSE) exec -T db sh -c 'psql -U "$$POSTGRES_USER" "$$POSTGRES_DB" -tAc "select count(*) from call_logs where wa_account_id is not null and status in ('"'"'pendiente'"'"','"'"'sonando'"'"','"'"'en_curso'"'"') and created_at > now() - make_interval(secs => $(call QR_CALLS_WINDOW,.env.dev))"'); \
		echo "Llamadas QR en curso (dev): $$n"; [ "$$n" = 0 ] || { echo "Hay llamadas de WhatsApp por QR en curso: esperar (o FORCE=1)"; exit 1; }

wa-qr-vps-deploy: solo-principal ## Construye waqr-gw y waqr-sidecar, los lleva al VPS y levanta ~/waqr (docs/features/WHATSAPP_QR.md). Recrea el sidecar: se niega con llamadas QR en curso (FORCE=1)
	@[ "$(FORCE)" = 1 ] || $(MAKE) --no-print-directory wa-qr-calls-active
	scripts/ops/wa_qr_vps.sh deploy .env

wa-qr-vps-status: solo-principal ## Estado de los contenedores del stack de WhatsApp por QR en el VPS
	scripts/ops/wa_qr_vps.sh status .env

wa-qr-vps-down: solo-principal ## Baja los contenedores del stack de WhatsApp por QR en el VPS (las imágenes quedan)
	scripts/ops/wa_qr_vps.sh down .env

wa-qr-tunnel-status: solo-principal ## Chequea el túnel de WhatsApp por QR (handshake, /health del sidecar y TCP a db); sale distinto de 0 si algo falla
	scripts/ops/wa_qr_vps.sh tunnel .env

dev-wa-qr-vps-deploy: ## [dev] Como wa-qr-vps-deploy contra el VPS real, leyendo .env.dev (gw de dev en .99)
	@[ "$(FORCE)" = 1 ] || $(MAKE) --no-print-directory dev-wa-qr-calls-active
	scripts/ops/wa_qr_vps.sh deploy .env.dev

dev-wa-qr-vps-status: ## [dev] Estado del stack de WhatsApp por QR en el VPS real (lee .env.dev)
	scripts/ops/wa_qr_vps.sh status .env.dev

dev-wa-qr-vps-down: ## [dev] Baja el stack de WhatsApp por QR en el VPS real (lee .env.dev; conserva las imágenes)
	scripts/ops/wa_qr_vps.sh down .env.dev

dev-wa-qr-tunnel-status: ## [dev] Chequea el túnel de WhatsApp por QR contra el VPS real (gw de dev, .env.dev)
	scripts/ops/wa_qr_vps.sh tunnel .env.dev

wa-qr-db: ## Crea el rol wa_qr (solo wa_qr_auth) en la base principal (docs/features/WHATSAPP_QR.md). Idempotente
	@scripts/ops/wa_qr_db.sh

up-wa-qr-gw: solo-principal ## Levanta el gateway WireGuard/nginx del sidecar de WhatsApp por QR (perfil wa-qr-gw, docs/features/WHATSAPP_QR.md); crea el rol wa_qr. Se niega con llamadas QR en curso (FORCE=1)
	@[ "$(FORCE)" = 1 ] || $(MAKE) --no-print-directory wa-qr-calls-active
	@for v in WA_QR_TOKEN WA_QR_WG_PRIVATE_KEY WA_QR_VPS_WG_PUBLIC_KEY WA_QR_VPS_ENDPOINT; do grep -qE "^$$v=.+" .env || { echo "Falta $$v en .env (docs/features/WHATSAPP_QR.md)"; exit 1; }; done
	@$(MAKE) --no-print-directory wa-qr-db
	$(COMPOSE) --profile wa-qr-gw up -d --build --no-deps wa-qr-gw

up-wa-qr-media: solo-principal ## Levanta el puente de audio de las llamadas de WhatsApp por QR (perfil wa-qr-calls; solo con WA_QR_CALLS_ENABLED=true; docs/features/WHATSAPP_QR.md). Se niega con llamadas QR en curso (FORCE=1)
	@grep -qE "^WA_QR_CALLS_ENABLED=true" .env || { echo "WA_QR_CALLS_ENABLED no es true en .env: el puente no se levanta"; exit 1; }
	@grep -qE "^WA_QR_MEDIA_TOKEN=.+" .env || { echo "Falta WA_QR_MEDIA_TOKEN en .env (docs/features/WHATSAPP_QR.md)"; exit 1; }
	@[ "$(FORCE)" = 1 ] || $(MAKE) --no-print-directory wa-qr-calls-active
	$(COMPOSE) --profile wa-qr-calls up -d --build --no-deps wa-qr-media

wa-qr-test: ## Tests del sidecar de WhatsApp por QR (node --test en node:22-alpine con un postgres:16-alpine temporal)
	scripts/ops/wa_qr_test.sh

wa-qr-gw-test: ## Prueba aislada del gateway WireGuard+nginx de wa-qr (red Docker temporal, limpia todo)
	scripts/ops/wa_qr_gw_test.sh

wa-qr-media-test: ## Tests del puente wa-qr-media contra el LiveKit de desarrollo (URL y claves de .env.dev; rooms qa-wa-media-* que borra). ARGS pasa a pytest
	@for v in DEMO_LIVEKIT_URL LIVEKIT_API_KEY LIVEKIT_API_SECRET; do grep -qE "^$$v=.+" .env.dev || { echo "Falta $$v en .env.dev"; exit 1; }; done
	@env_dev() { grep -E "^$$1=" .env.dev | tail -1 | cut -d= -f2-; }; \
	$(COMPOSE) run --rm --no-deps -e WA_QR_MEDIA_TEST_LIVEKIT_URL="$$(env_dev DEMO_LIVEKIT_URL)" -e WA_QR_MEDIA_TEST_LIVEKIT_KEY="$$(env_dev LIVEKIT_API_KEY)" -e WA_QR_MEDIA_TEST_LIVEKIT_SECRET="$$(env_dev LIVEKIT_API_SECRET)" \
		-v $(CURDIR)/tests:/app/tests -v $(CURDIR)/pytest.ini:/app/pytest.ini -v $(CURDIR)/app:/app/app -v $(CURDIR)/deploy:/app/deploy:ro -v $(CURDIR)/docker-compose.yml:/app/docker-compose.yml:ro -v $(CURDIR)/docker-compose.dev.yml:/app/docker-compose.dev.yml:ro -v $(CURDIR)/.env.example:/app/.env.example:ro -v $(CURDIR)/.env.dev.example:/app/.env.dev.example:ro app pytest -q -p no:cacheprovider tests/test_wa_qr_media.py $(ARGS)

wa-qr-wg-keys: ## Imprime un par de claves WireGuard (privada y pública) generado en la imagen del gw de wa-qr
	@docker build -q -t waqr-gw deploy/wa-qr-gw >/dev/null
	@docker run --rm --entrypoint sh waqr-gw -c 'k=$$(wg genkey); printf "%s\n" "$$k"; printf "%s" "$$k" | wg pubkey'

deploy-status: ## Rama, commit y cambios de server2 frente a origin/main (solo lectura; desplegar: agente deploy)
	@ssh server2 'cd voice-as-a-service && git fetch -q origin && git status -sb && echo "desplegado: $$(git log -1 --format="%h %s" | cut -c1-90)" && echo "pendiente:" && git log --format="  %h %s" HEAD..origin/main | cut -c1-90'

server2-ssh: ## Ejecuta un comando en server2 (192.168.1.98, usuario atentina-ops, clave ~/.ssh/id_ed25519_server2). Ej: make server2-ssh CMD='sudo -n apt update'
	@[ -n "$(CMD)" ] || { echo "Falta CMD='...'"; exit 1; }
	@ssh server2 "$$CMD"

replica-host-disable: ## Una vez, en la replica de inferencia: apaga el colector de metricas del host (las metricas viven en el server principal). Pide sudo
	@grep -qE '^STACK_ROLE=replica' .env || { echo "Solo en la replica (STACK_ROLE=replica)"; exit 1; }
	sudo systemctl disable --now atentina-hostmon.service
	@echo "Arranque automatico: $$(systemctl is-enabled atentina-stack) (modelos), hostmon $$(systemctl is-enabled atentina-hostmon)"

server2-discos: ## Abre en el explorador de archivos los discos SATA de server2 (/mnt/sata, por SFTP, solo lectura)
	@nohup nautilus sftp://server2/mnt/sata/ >/dev/null 2>&1 &

server2-setup: ## Imprime los comandos a pegar una vez en server2 (como usuario con sudo) para crear atentina-ops con la clave de este server y apagar el login por password
	@pub=$$(cat ~/.ssh/id_ed25519_server2.pub); printf '%s\n' \
		'sudo adduser --disabled-password --gecos "" atentina-ops' \
		'sudo install -d -m 700 -o atentina-ops -g atentina-ops /home/atentina-ops/.ssh' \
		"echo 'from=\"192.168.1.99\" $$pub' | sudo install -m 600 -o atentina-ops -g atentina-ops /dev/stdin /home/atentina-ops/.ssh/authorized_keys" \
		"echo 'atentina-ops ALL=(ALL) NOPASSWD: ALL' | sudo install -m 440 /dev/stdin /etc/sudoers.d/atentina-ops" \
		'sudo visudo -cf /etc/sudoers.d/atentina-ops' \
		'' \
		'# Despues de probar desde este server: make server2-ssh CMD="sudo -n hostname"' \
		"echo 'PasswordAuthentication no' | sudo install -m 644 /dev/stdin /etc/ssh/sshd_config.d/00-atentina.conf" \
		'sudo sshd -t && sudo systemctl reload ssh'

health: ## Chequea /health de la app (:8011), la inferencia (:8101-8103) y el proxy (:PROXY_PORT)
	@for p in 8011:app 8101:vllm-llm 8102:stt-parakeet 8103:vllm-tts 8104:llm-lb-llm 8105:llm-lb-stt 8106:llm-lb-tts; do \
		curl -sf -o /dev/null -m 3 http://127.0.0.1:$${p%%:*}/health \
			&& echo "$${p##*:} (:$${p%%:*}): OK" \
			|| echo "$${p##*:} (:$${p%%:*}): no responde (make logs S=$${p##*:})"; \
	done; \
	port=$$(sed -n 's/^PROXY_PORT=//p' .env | tail -1); port=$${port:-8100}; \
	code=$$(curl -s -o /dev/null -m 3 -w '%{http_code}' http://127.0.0.1:$$port/llm/v1/models); \
	case $$code in 200|401) echo "proxy (:$$port): OK";; *) echo "proxy (:$$port): no responde (make logs S=proxy)";; esac

gpu: ## Uso actual de VRAM por GPU
	@nvidia-smi --query-gpu=index,name,memory.used,memory.total,utilization.gpu --format=csv

# --- Telefonia (docs/TELEFONIA_ANURA.md) ---------------------------------

pbx-cli: ## Consola de Asterisk (ej. `pjsip set logger on` para ver el SIP crudo)
	$(COMPOSE) exec asterisk asterisk -rvvv

pbx-status: ## Registro con Anura, endpoints y llamadas activas en Asterisk
	@$(COMPOSE) exec asterisk asterisk -rx "pjsip show registrations"
	@$(COMPOSE) exec asterisk asterisk -rx "pjsip show contacts"
	@$(COMPOSE) exec asterisk asterisk -rx "core show channels"

livekit-sip: ## Crea/actualiza en LiveKit los trunks SIP + dispatch rule para Anura via Asterisk (idempotente; actualiza por ID, no corta llamadas)
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts app python -m scripts.livekit_sip_setup $(SIP_ARGS)

# Paso fijo de `make up` con LiveKit propio (docker-compose.livekit.yml en COMPOSE_FILE):
# su Redis no persiste, asi que cada reinicio del host borra los trunks y la dispatch
# rule y las entrantes vuelven con 486 "flood" (26-sep-2026). Con Cloud (y en la replica) no hace falta.
# SIP_ARGS=--if-missing: solo escribe si falta alguno, sin imprimir nada (cron, scripts/ops/livekit-sip-reconcile.sh).
livekit-sip-si-local:
	@if $(COMPOSE) config --services 2>/dev/null | grep -qx livekit; then \
		[ -n "$(SIP_ARGS)" ] || echo "LiveKit propio: trunks SIP y dispatch rule (make livekit-sip)"; \
		$(MAKE) --no-print-directory -s livekit-sip SIP_ARGS="$(SIP_ARGS)"; \
	fi

# --- Base, usuarios y UI -------------------------------------------------

migrate: ## Migraciones de la base (alembic upgrade head) + seed idempotente (cliente atentina, agentes, admin)
	$(COMPOSE) run --rm --build --no-deps migrate

migrate-down: ## Vuelve la base a una revision (alembic downgrade, con la imagen del codigo actual: la que tiene la migracion a deshacer). Ej: make migrate-down REV=0038
	@[ -n "$(REV)" ] || { echo "Falta REV=<revision> (la de destino; ver migrations/versions/). Ej: make migrate-down REV=0038"; exit 1; }
	$(COMPOSE) run --rm --build --no-deps migrate alembic downgrade $(REV)

migrate-test: ## Prueba las migraciones pendientes contra una copia del último backup (PostgreSQL temporal, no toca la base)
	scripts/ops/migrate-test.sh

agents-reference: ## Pasa a los agentes de atentina (comercial, demo y landing) el prompt, primer mensaje, variables y analisis de app/agents/reference/; el resto no se toca. Sin APPLY=1 muestra el diff. Ej: make agents-reference SLUG=atentina_comercial APPLY=1
	$(COMPOSE) run --rm --no-deps app python -m app.cli agents-reference $(if $(SLUG),--slug $(SLUG)) $(if $(APPLY),--apply)

dev-agents-reference: ## agents-reference sobre la base de desarrollo. Ej: make dev-agents-reference SLUG=atentina_comercial APPLY=1
	$(DEV_COMPOSE) exec -T app python -m app.cli agents-reference $(if $(SLUG),--slug $(SLUG)) $(if $(APPLY),--apply)

knowledge-reindex: ## Fuerza el recálculo de embeddings (la app lo hace sola). Idempotente
	$(COMPOSE) run --rm --no-deps app python -m app.cli knowledge-reindex

create-admin: ## Crea un admin o le cambia la clave (la pide). Ej: make create-admin EMAIL=vos@empresa.com
	$(COMPOSE) run --rm --no-deps app python -m app.cli create-admin $(EMAIL)

api-key: ## API key de un cliente (se muestra una vez). Ej: make api-key CLIENT=atentina NAME=loadtest
	$(COMPOSE) run --rm --no-deps app python -m app.cli create-api-key $(CLIENT) $(NAME)

crm-db: ## Crea la base `crm` en db si no existe (CRM de ventas, docs/features/CRM.md)
	@$(COMPOSE) exec -T db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -tAc "select 1 from pg_database where datname = '"'"'crm'"'"'" | grep -q 1 || createdb -U "$$POSTGRES_USER" crm && echo "base crm lista"'

crm-migrate: crm-db ## Migraciones del CRM (alembic de crm/)
	mkdir -p secrets
	$(COMPOSE) run --rm --build --no-deps crm python -m alembic -c crm/alembic.ini upgrade head

crm-up: solo-principal crm-migrate ## Levanta el CRM en http://127.0.0.1:8030 (no toca app ni agent)
	$(COMPOSE) up -d --build --no-deps --wait crm

crm-tunnel: ## Desde la replica: abre http://127.0.0.1:8030 hacia el CRM del server principal, por SSH (en segundo plano)
	ssh -fN -o ExitOnForwardFailure=yes -L 127.0.0.1:8030:127.0.0.1:8030 server2
	@echo "CRM en http://127.0.0.1:8030 (se cierra con: pkill -f 'ssh -fN .*8030')"

crm-key: ## Muestra la key para entrar a la UI del CRM (copiar la linea entera)
	@grep -m1 '^CRM_API_KEY=' .env | cut -d= -f2-

crm-approve: ## Aprueba (manda a la cola) los borradores de una campaña del CRM, con tu key. Ej: make crm-approve CAMPANA=salud-mayores1
	@K=$$(grep -m1 '^CRM_API_KEY=' .env | cut -d= -f2-); U=http://127.0.0.1:8030/api; \
	CID=$$(curl -s -H "Authorization: Bearer $$K" "$$U/campaigns" | python3 -c 'import sys,json; cs=[c["id"] for c in json.load(sys.stdin) if c["slug"]=="$(CAMPANA)"]; print(cs[0] if cs else "")'); \
	test -n "$$CID" || { echo "no existe la campaña $(CAMPANA)"; exit 1; }; \
	IDS=$$(curl -s -H "Authorization: Bearer $$K" "$$U/messages?campaign_id=$$CID&status=draft&limit=500" | python3 -c 'import sys,json; d=json.load(sys.stdin); it=d["items"] if isinstance(d,dict) else d; print(json.dumps([m["id"] for m in it if m["status"]=="draft"]))'); \
	test "$$IDS" != "[]" || { echo "sin borradores en $(CAMPANA)"; exit 0; }; \
	curl -s -X POST -H "Authorization: Bearer $$K" -H "Content-Type: application/json" "$$U/messages/approve" -d "{\"ids\": $$IDS}" | python3 -c 'import sys,json; r=json.load(sys.stdin); print("aprobados:", len(r) if isinstance(r,list) else r)'; \
	curl -s -H "Authorization: Bearer $$K" "$$U/queue" | python3 -c 'import sys,json; q=json.load(sys.stdin); print("en cola:", q["queued"], "| enviados hoy:", q["sent_today"], "| tope diario:", q["daily_max"], "| horario:", q["hours"])'

crm-logs: ## Logs del CRM
	$(COMPOSE) logs -f --tail=100 crm

crm-psql: ## psql contra la base del CRM
	$(COMPOSE) exec db sh -c 'psql -U "$$POSTGRES_USER" crm'

# Por dónde se llega a db desde make y scripts/ops/registros_db.sh; registros-ops-test lo apunta a su Postgres temporal.
DB_EXEC ?= $(COMPOSE) exec -T db

registros-db: ## Crea rol y base de Registros y le quita el acceso a las demas bases (docs/features/REGISTROS.md). Idempotente
	@scripts/ops/registros_db.sh

registros-migrate: registros-db ## Migraciones de Registros, con su propio rol
	$(COMPOSE) --profile registros run --rm --build --no-deps registros alembic upgrade head

registros-up: solo-principal registros-migrate ## Levanta Registros en http://127.0.0.1:8040 (no toca app ni agent)
	$(COMPOSE) --profile registros up -d --build --no-deps --wait registros

registros-down: ## Para Registros. La base queda intacta
	$(COMPOSE) --profile registros stop registros

registros-restore: registros-db ## Restaura un volcado de Registros con su rol, que queda dueño (la base tiene que estar vacia). Ej: make registros-restore DUMP=scratch/restore/.../registros.sql.gz
	@[ -r "$(DUMP)" ] || { echo "Uso: make registros-restore DUMP=<volcado .sql.gz>"; exit 1; }
	@set -o pipefail; zcat "$(DUMP)" | $(DB_EXEC) psql -q -v ON_ERROR_STOP=1 -U registros -d registros >/dev/null
	@echo "Registros restaurado desde $(DUMP)"

registros-logs: ## Logs de Registros
	$(COMPOSE) --profile registros logs -f --tail=100 registros

registros-psql: ## psql contra la base de Registros, con su rol
	$(COMPOSE) exec db psql -U registros -d registros

registros-cli: ## CLI de Registros; FORM=<carpeta> la monta en /form. Ej: make registros-cli ARGS="create-tenant --slug empresa --name Empresa --amount 1000" o make registros-cli FORM=ruta ARGS="load-form --tenant empresa --dir /form"
	$(COMPOSE) --profile registros run --rm --no-deps $(if $(FORM),-v $(abspath $(FORM)):/form:ro) registros python -m registros.cli $(ARGS)

registros-ops-test: ## Prueba rol, permisos, restauracion y perfil de compose de Registros con un Postgres temporal (no toca la base)
	scripts/ops/registros_ops_test.sh

seguimientos-enviar: ## Manda una tanda de mails por Resend, 1 cada ~2 min (en seco sin ENVIAR=1). Ej: make seguimientos-enviar TANDA=comercial/archivo/envios/2026-10-21-seguimientos-pendientes.md N=50 ENVIAR=1
	python3 scripts/mercado/enviar_seguimientos.py $(TANDA) --cantidad $(or $(N),50) $(if $(ENVIAR),--enviar)

wa-send: ## Texto por WhatsApp con la Graph API. Ej: make wa-send TO=54351... TEXT="hola" [PHONE_NUMBER_ID=...]
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts app python -m scripts.wa $(if $(PHONE_NUMBER_ID),--phone-number-id $(PHONE_NUMBER_ID)) send-text --to "$(TO)" --text "$(TEXT)"

wa-account: ## Conecta un numero de WhatsApp a un agente (idempotente). Ej: make wa-account PNID=1376760278849754 WABA=1763082738667089 NUMBER="+1 555 145 6632" AGENT=demo_booking [CLIENT=atentina]
	$(COMPOSE) run --rm --no-deps app python -m app.cli wa-account $(PNID) --waba $(WABA) --display "$(NUMBER)" --client $(or $(CLIENT),atentina) --agent $(AGENT) $(if $(NAME),--name "$(NAME)")

# Llamadas de WhatsApp (Calling API por SIP -> Asterisk, docs/features/WHATSAPP.md fase 5).
# Numero de Atentina por defecto (+54 9 351 700-2592); otro con PNID=...
WA_CALLING_PNID ?= 1320624701139500
WA_RUN := $(COMPOSE) run --rm --no-deps -T -v $(CURDIR)/scripts:/app/scripts app python -m scripts.wa --phone-number-id $(or $(PNID),$(WA_CALLING_PNID))

wa-calling-status: ## Config de llamadas del numero en Meta. Ej: make wa-calling-status [PNID=...]
	$(WA_RUN) calling-status

wa-calling-enable: ## Activa llamadas por SIP (SDES, PCMA) hacia WA_SIP_HOST:5061 [PNID=...]
	@host=$$(grep -E '^WA_SIP_HOST=.+' .env | cut -d= -f2-); port=$$(grep -E '^WA_SIP_PORT=.+' .env | cut -d= -f2-); \
	$(WA_RUN) calling-enable --sip-host $${host:-sip.atentina.com.ar} --sip-port $${port:-5061}

wa-calling-disable: ## Apaga las llamadas del numero en Meta (y borra su config SIP) [PNID=...]
	$(WA_RUN) calling-disable

wa-sip-password: ## Trae la clave SIP de Meta a WA_SIP_PASSWORD en .env (backup en scratch/, no la muestra) [PNID=...]
	@pw=$$($(WA_RUN) sip-password) && [ -n "$$pw" ] || { echo "No se pudo leer la clave SIP (¿make wa-calling-enable?)"; exit 1; }; \
	mkdir -p scratch && bak=scratch/env.bak-$$(date +%Y%m%d-%H%M%S) && cp .env $$bak && \
	PW="$$pw" python3 -c 'import os,re,pathlib; p=pathlib.Path(".env"); s=p.read_text(); pw=os.environ["PW"]; assert "\x27" not in pw, "la clave trae comillas simples"; l="WA_SIP_PASSWORD=\x27"+pw+"\x27"; s=re.sub(r"(?m)^WA_SIP_PASSWORD=.*$$", lambda m: l, s) if re.search(r"(?m)^WA_SIP_PASSWORD=", s) else s.rstrip("\n")+"\n"+l+"\n"; p.write_text(s)' && \
	echo "Diff de .env contra $$bak (enmascarado):" && \
	diff <(sed -E 's/=(.{4}).*/=\1…/' $$bak) <(sed -E 's/=(.{4}).*/=\1…/' .env) || true; \
	echo "Aplicar con make up-pbx (corta llamadas en curso)"

sip-cert: ## Certificado de Let's Encrypt para WA_SIP_HOST por DNS de Cloudflare (CLOUDFLARE_DNS_API_TOKEN). Renueva si vence en <30 dias
	@tok=$$(grep -E '^CLOUDFLARE_DNS_API_TOKEN=.+' .env | cut -d= -f2-); [ -n "$$tok" ] || { echo "Falta CLOUDFLARE_DNS_API_TOKEN en .env"; exit 1; }; \
	host=$$(grep -E '^WA_SIP_HOST=.+' .env | cut -d= -f2-); host=$${host:-sip.atentina.com.ar}; \
	mkdir -p scratch asterisk/letsencrypt && ini=$$(mktemp -p scratch cf-XXXXXX.ini) && trap 'rm -f $$ini' EXIT && \
	chmod 600 $$ini && printf 'dns_cloudflare_api_token = %s\n' "$$tok" >$$ini && \
	docker run --rm -v $(CURDIR)/asterisk/letsencrypt:/etc/letsencrypt -v $(CURDIR)/$$ini:/cloudflare.ini:ro \
		certbot/dns-cloudflare certonly --non-interactive --agree-tos --register-unsafely-without-email \
		--dns-cloudflare --dns-cloudflare-credentials /cloudflare.ini --dns-cloudflare-propagation-seconds 30 \
		--keep-until-expiring -d $$host

rama-nueva: ## Rama + worktree en scratch/wt-SLUG desde origin/development, con .env, .env.dev y .venv enlazados y web/node_modules con hardlinks. Ej: make rama-nueva SLUG=mi-cambio
	@scripts/dev/rama.sh nueva "$(SLUG)"

rama-cerrar: ## Mergea la rama SLUG a development (--no-ff), pushea y borra worktree, rama (local y remota si esta mergeada), imagen, stack wt-SLUG y plan. Se niega con migraciones de numero repetido o contenedores montados en el worktree. Desde el checkout principal en development
	@scripts/dev/rama.sh cerrar "$(SLUG)"

promover: ## Fast-forward de main a development (push), tras make test (y make web-check si cambio web/) sobre el checkout principal. Se niega si fallan o no es fast-forward; las sobras avisan. El deploy es con el agente deploy
	@scripts/dev/rama.sh promover

sobras: ## Lo que quedo sin limpiar (worktrees, ramas, stashes, imagenes *-app y volumenes wt-*, planes de mas de 30 dias) con el comando para cada una; sale 1 si hay
	@scripts/dev/rama.sh sobras

dev-wt-up: ## Desde scratch/wt-SLUG: stack chico del worktree (Postgres propio y app con su codigo y migraciones, sin voz), proyecto wt-SLUG. Imprime URL, login y como apuntar Vite. WT_PORT=n elige el puerto
	@scripts/dev/wt_stack.sh up

dev-wt-down: ## Desde scratch/wt-SLUG: baja el stack chico del worktree y borra su base (rama-cerrar tambien lo baja)
	@scripts/dev/wt_stack.sh down

dev-backend: ## API de desarrollo sobre SQLite (scratch/dev.db) en :8111, sin tocar el stack. Requiere .venv
	scripts/dev_backend.sh

web-dev: ## UI en modo desarrollo (Vite, :5173) contra la API de :8011. Requiere Node 22+
	cd web && npm install && VITE_API_PROXY=$${VITE_API_PROXY:-http://127.0.0.1:8011} npm run dev

web-build: ## Build de la UI en web/dist (la imagen de app la compila sola en el build)
	cd web && npm ci && npm run build

web-check: ## Lint, tipos y tests de la UI
	cd web && npm ci && npm run lint && npm run typecheck && npm test

web-test: ## Tests de la UI (vitest; sin npm ci, para iterar rapido)
	cd web && npm test

voces-retratos: ## Regenera los retratos de las voces (web/public/voces y landing/public/voces, los mismos SVG)
	python3 scripts/brand/voces_retratos.py

landing-dev: ## Landing en modo desarrollo (Astro, :4321; docs/features/LANDING.md). HOST=1 la abre en la red (para verla en el celular)
	cd landing && npm install && npm run dev $(if $(HOST),-- --host)

openapi: ## Regenera web/openapi.json y los tipos de la UI (web/src/api/schema.d.ts) desde la API (el codigo del repo, no el de la imagen)
	$(COMPOSE) run --rm --no-deps -T -e AUTH_SECRET=openapi -v $(CURDIR)/app:/app/app app python -c "import json; from app.main import app; print(json.dumps(app.openapi(), ensure_ascii=False, indent=1))" > web/openapi.json
	cd web && npm run gen:api

legal-sync: ## Copia las condiciones y la política de privacidad con versión (app/legal/texts/) a la landing (landing/src/data/legal/)
	$(COMPOSE) run --rm --no-deps -T -e AUTH_SECRET=legal-sync -v $(CURDIR)/app:/app/app -v $(CURDIR)/landing/src/data:/app/landing/src/data app python -m app.legal.sync

up-tools: ## Sandbox de las herramientas de codigo (tools-runner + proxy de salida, docs/features/HERRAMIENTAS.md). No corta llamadas
	@grep -q '^TOOLS_RUNNER_TOKEN=.' .env || { echo "Falta TOOLS_RUNNER_TOKEN en .env: make tools-runner-token"; exit 1; }
	$(COMPOSE) up -d --build --wait tools-runner tools-egress

tools-runner-token: ## Agrega TOOLS_RUNNER_TOKEN (aleatorio) al .env si falta; despues: make up-tools y recrear app y agent
	@grep -q '^TOOLS_RUNNER_TOKEN=.' .env && echo "TOOLS_RUNNER_TOKEN ya esta" || { echo "TOOLS_RUNNER_TOKEN=$$(openssl rand -hex 24)" >> .env; echo "TOOLS_RUNNER_TOKEN agregado al .env"; }

tools-runner-test: ## Sandbox de codigo aislado para pruebas (no toca el compose) e imprime TOOLS_RUNNER_TEST_URL
	scripts/tools/runner_test.sh

tools-runner-test-down: ## Baja el sandbox de prueba
	scripts/tools/runner_test.sh down

test-tools-code: ## Tests de las herramientas de codigo contra el sandbox de prueba (lo levanta y lo baja)
	@eval "$$(scripts/tools/runner_test.sh | sed 's/^/export /')"; .venv/bin/pytest -q tests/test_tools_code.py; s=$$?; scripts/tools/runner_test.sh down; exit $$s

e2e-tools: ## Herramientas de punta a punta por API y MCP con LLM falso, la API falsa y el sandbox de prueba (bloquea si se rompe el codigo)
	@eval "$$(scripts/tools/runner_test.sh | sed 's/^/export /')"; .venv/bin/pytest -q tests/test_tools_e2e.py; s=$$?; scripts/tools/runner_test.sh down; exit $$s

eval-tools: ## Calidad de las llamadas a herramientas con un LLM real: solo informa (siempre termina en 0). Ej: make eval-tools LLM=openrouter REPS=3
	@eval "$$(scripts/tools/runner_test.sh | sed 's/^/export /')"; .venv/bin/python -m scripts.tools.eval --reps $(or $(REPS),1) $(if $(LLM),--llm $(LLM)) $(ARGS); scripts/tools/runner_test.sh down

mcp-docs: ## Regenera docs/MCP_HERRAMIENTAS.md y landing/src/data/mcp-tools.json (herramientas del MCP por grupo y plan) desde app/mcp/catalog.py
	$(COMPOSE) run --rm --no-deps -T -e AUTH_SECRET=mcp-docs -v $(CURDIR)/app:/app/app -v $(CURDIR)/docs:/app/docs -v $(CURDIR)/landing/src/data:/app/landing/src/data app python -m app.mcp.docs

mcp-eval: ## Mide si Claude elige bien entre las herramientas del MCP (OpenRouter, gasta tokens). Ej: make mcp-eval [MODELS=anthropic/claude-sonnet-5.5]
	$(COMPOSE) run --rm --no-deps -T -e AUTH_SECRET=mcp-eval -v $(CURDIR)/app:/app/app -v $(CURDIR)/scripts:/app/scripts -v $(CURDIR)/scratch:/app/scratch app python -m scripts.mcp.eval_tools $(if $(MODELS),--models $(MODELS))

mcp-registry-key: ## Llave del registro oficial de MCP (secrets/, una vez) e imprime el TXT para el DNS de atentina.com.ar
	scripts/ops/mcp-registry.sh key

mcp-registry-publish: ## Publica deploy/mcp/server.json en el registro oficial de MCP (requiere el TXT de mcp-registry-key)
	scripts/ops/mcp-registry.sh publish

# --- Tests ---------------------------------------------------------------

# Workers de pytest-xdist (suite completa de 3196 tests, 22-dic-2026: ~2:05 con 6 workers y el host en uso). Medido en este host (Ryzen 7 5700X, 8 nucleos/16 hilos que
# ademas corren el stack de desarrollo y otras sesiones de agente), suite completa con
# el setup rapido: 1: 310 s, 4: 92, 6: 71, 8: 60. De 6 a 8 se gana poco (15 %) ocupando
# todos los nucleos fisicos: dos sesiones con 8 saturan los 16 hilos y bajo saturacion
# aparecen fallas de tiempo. Con 6, dos sesiones a la vez usan 12 de 16.
N ?= 6

# Mapa de dependencias de los tests (tests/mapa_plugin.py): lo escribe cada suite
# completa y scripts/dev/tests_afectados.py lo lee para elegir los tests afectados.
# Solo con ARGS vacio (suite completa); el commit va por env porque el contenedor no ve .git.
SHA := $(shell git rev-parse --short HEAD)
# El mapa va al scratch/ del checkout principal (lo lee tests_afectados.py desde cualquier worktree).
COMUN_DIR := $(shell dirname $$(git rev-parse --path-format=absolute --git-common-dir))
ifeq ($(strip $(ARGS)),)
MAPA_ENV := -e TEST_MAPA=/app/scratch/test-mapa.json -e TEST_MAPA_COMMIT=$(SHA)
MAPA_MOUNT := -v $(COMUN_DIR)/scratch:/app/scratch
MAPA_PLUGIN := -p tests.mapa_plugin
endif

test: ## Tests (LLM falso, sin servicios reales; los del sandbox de codigo, con make test-tools-code). N=workers (0: serie), ARGS pasa a pytest
	@mkdir -p $(CURDIR)/scratch/.pytest_cache
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/tests:/app/tests -v $(CURDIR)/pytest.ini:/app/pytest.ini -v $(CURDIR)/scripts:/app/scripts -v $(CURDIR)/app:/app/app -v $(CURDIR)/crm:/app/crm -v $(CURDIR)/migrations:/app/migrations -v $(CURDIR)/alembic.ini:/app/alembic.ini -v $(CURDIR)/docs:/app/docs:ro -v $(CURDIR)/deploy:/app/deploy:ro -v $(CURDIR)/landing/src/data:/app/landing/src/data:ro -v $(CURDIR)/docker-compose.yml:/app/docker-compose.yml:ro -v $(CURDIR)/docker-compose.dev.yml:/app/docker-compose.dev.yml:ro -v $(CURDIR)/wa-qr:/app/wa-qr:ro -v $(CURDIR)/Dockerfile:/app/Dockerfile:ro -v $(CURDIR)/.dockerignore:/app/.dockerignore:ro -v $(CURDIR)/.env.example:/app/.env.example:ro -v $(CURDIR)/.env.dev.example:/app/.env.dev.example:ro -v $(CURDIR)/apps:/app/apps:ro -v $(CURDIR)/scratch/.pytest_cache:/app/.pytest_cache $(MAPA_MOUNT) $(MAPA_ENV) app sh -c 'if python -c "import xdist" 2>/dev/null && [ "$(N)" != "0" ]; then exec pytest -q -n $(N) --dist load --durations=10 $(MAPA_PLUGIN) $(ARGS); fi; [ "$(N)" != "0" ] && echo "imagen sin pytest-xdist: make test-image" >&2; exec pytest -q --durations=10 $(MAPA_PLUGIN) $(ARGS)'

test-image: ## Reconstruye la imagen de app (la usa make test; no levanta nada)
	$(COMPOSE) build app

test-afectados: ## Tests afectados por el diff contra origin/development (o ARCHIVOS="..."). LISTAR=1 solo lista
	@if [ "$(LISTAR)" = "1" ]; then \
	  python3 scripts/dev/tests_afectados.py --listar $(if $(ARCHIVOS),--archivos "$(ARCHIVOS)"); \
	else \
	  arch=$$(python3 scripts/dev/tests_afectados.py $(if $(ARCHIVOS),--archivos "$(ARCHIVOS)")); \
	  if [ "$$arch" = "todo" ]; then echo "Suite completa"; $(MAKE) --no-print-directory test; \
	  else \
	    n=$$(python3 scripts/dev/tests_afectados.py --contar --archivos "$$arch"); \
	    if [ "$$n" -lt 150 ]; then e="N=0"; echo "Pocos tests ($$n): en serie"; else e=""; fi; \
	    $(MAKE) --no-print-directory test $$e ARGS="$$arch"; \
	  fi; \
	fi

web-afectados: ## Tests de UI afectados por el diff contra origin/development (o ARCHIVOS="..."), con vitest related
	@files=$$(python3 scripts/dev/tests_afectados.py --web $(if $(ARCHIVOS),--archivos "$(ARCHIVOS)")); \
	[ -n "$$files" ] || { echo "sin cambios en web/src: nada que correr"; exit 0; }; \
	echo "vitest related: $$files"; cd web && npx vitest related --run $$(echo $$files | sed 's/\bweb\///g')

REGISTROS_TEST := docker compose -f apps/registros/compose.test.yaml
REGISTROS_DEV := $(REGISTROS_TEST) -p registros-dev --profile dev

registros-test: ## Tests de la app Registros con su propio Postgres, sin servicios externos. Ej: make registros-test ARGS="tests/test_auth.py -x"
	$(REGISTROS_TEST) --profile test run --rm --build tests pytest -q $(ARGS); status=$$?; $(REGISTROS_TEST) --profile test down -v; exit $$status

registros-dev: ## App Registros en :8041 con Postgres de prueba y datos de ejemplo, para QA local (dev@ejemplo.test o dev@otro.test, clave dev-registros; admin: espacio admin, dev@admin.test, clave dev-registros-admin)
	$(REGISTROS_DEV) up -d --build --wait dev
	@echo "Registros en http://$$(hostname -I | cut -d' ' -f1):$${REGISTROS_DEV_PORT:-8041}. Tenants ejemplo y otro; usuario dev@<tenant>.test, clave dev-registros; claves de API reg_dev_<tenant>_read y reg_dev_<tenant>_charge. Admin: espacio admin, dev@admin.test, clave dev-registros-admin (/admin)"

registros-dev-down: ## Baja la app Registros de QA local y borra sus datos de prueba
	$(REGISTROS_DEV) down -v

E2E_SIP := docker compose -f docker-compose.e2e-sip.yml
E2E_SIP_LAN := $(E2E_SIP) -f docker-compose.e2e-sip-lan.yml
LAN_IP ?= 192.168.1.99
E2E_SIP_CERT := tests/e2e_sip/certs/live/sip.atentina.com.ar

# Certificado autofirmado del e2e (no versionado, tests/e2e_sip/certs en .gitignore): el transporte TLS de los
# telefonos IP lo necesita; el telefono real del e2e se configura sin validarlo.
e2e-sip-certs:
	@mkdir -p $(E2E_SIP_CERT)
	@if ! openssl x509 -checkend 2592000 -noout -in $(E2E_SIP_CERT)/fullchain.pem 2>/dev/null; then \
		openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=sip.atentina.com.ar" \
			-addext "subjectAltName=DNS:sip.atentina.com.ar" \
			-keyout $(E2E_SIP_CERT)/privkey.pem -out $(E2E_SIP_CERT)/fullchain.pem 2>/dev/null; \
	fi
	@chmod 644 $(E2E_SIP_CERT)/fullchain.pem $(E2E_SIP_CERT)/privkey.pem

e2e-sip: e2e-sip-certs ## Prueba SIP de punta a punta aislada: señalización, grabación completa, la transferencia, las llamadas directas y los teléfonos IP (Anura falso, sin puertos del host ni llamadas reales)
	$(E2E_SIP) up -d --build net redis livekit livekit-sip asterisk fake-anura fake-telefono
	$(E2E_SIP) run --rm phones-seed
	$(E2E_SIP) run --rm --build runner
	@status=0; for s in runner-recording runner-transfer runner-direct runner-telefonos; do \
		$(E2E_SIP) run --rm $$s || status=1; \
	done; $(E2E_SIP) down -v; exit $$status

e2e-sip-down: ## Baja el entorno de la prueba SIP si quedó levantado
	$(E2E_SIP_LAN) down -v

e2e-sip-telefono: e2e-sip-certs ## Deja el e2e SIP con 5062/tcp y el RTP publicados en la LAN para registrar un teléfono IP real (192.168.1.15) y probarlo. Datos: servidor <LAN_IP>, puerto 5062, TLS, SRTP, usuario tel00000000000a, clave e2e-telefono-pass
	LAN_IP=$(LAN_IP) $(E2E_SIP_LAN) up -d --build net redis livekit livekit-sip asterisk fake-anura
	LAN_IP=$(LAN_IP) $(E2E_SIP_LAN) run --rm phones-seed
	@echo ""
	@echo "Telefono IP: servidor $(LAN_IP), puerto 5062, TLS, SRTP (SDES), codec PCMA (G.711 A-law)"
	@echo "  usuario tel00000000000a   clave e2e-telefono-pass   (sin validar el certificado: es autofirmado)"
	@echo "Cuando registre (make e2e-sip-telefono-llamar), atender y marcar 1."
	@echo "Bajar: make e2e-sip-down"

e2e-sip-telefono-llamar: ## Llama desde LiveKit al teléfono IP real registrado (make e2e-sip-telefono): atender, hablar y marcar 1
	LAN_IP=$(LAN_IP) $(E2E_SIP_LAN) run --rm runner-telefonos-real

eval-llm: ## Eval de calidad del LLM por tipo de agente y de cliente (scripts/eval, docs/eval/README.md). Ej: make eval-llm ARGS="--humo --cliente guion"
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts -v $(CURDIR)/app/agents:/app/app/agents -e GIT_REV=$$(git rev-parse --short HEAD) app python -m scripts.eval.run $(ARGS)

eval-llm-juez: ## Califica un run con el juez (EVAL_LLM_*). Ej: make eval-llm-juez RUN=scripts/eval/runs/<run> [ARGS="--pareado <otro run>"]
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts -v $(CURDIR)/app/agents:/app/app/agents -e GIT_REV=$$(git rev-parse --short HEAD) app python -m scripts.eval.juez $(RUN) $(ARGS)

eval-llm-report: ## Resumen y report.html de un run del eval. Ej: make eval-llm-report RUN=scripts/eval/runs/<run> [ARGS="--comparar <otro run>"]
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts -v $(CURDIR)/app/agents:/app/app/agents app python -m scripts.eval.analyze $(RUN) $(ARGS)

# --- Loadtest (anterior al test de capacidad, docs/archive/) y eval ------

loadtest-audio: ## Genera el corpus de audio del loadtest con vllm-tts (una vez; cachea en scripts/loadtest/audio/)
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts agent python -m scripts.loadtest.gen_audio

loadtest: ## Loadtest usuario->agent->usuario (sin telefonia). Ej: make loadtest ARGS="--levels 16,32 --turns 6 --workflow demo_booking"
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts agent python -m scripts.loadtest.run $(ARGS)

loadtest-report: ## Sirve scripts/loadtest/ en :8099 y abre report.html (carga results/latest.csv)
	@# El ?t= es necesario: con la URL pelada, xdg-open solo ENFOCA la pestana
	@# que ya estaba abierta en vez de recargarla, y el reporte sigue mostrando
	@# el run anterior (tryAutoload corre una sola vez, al cargar la pagina).
	@url="http://127.0.0.1:8099/report.html?t=$$(date +%s)"; \
	if ss -ltn 2>/dev/null | grep -q ':8099 '; then \
		echo "ya hay un servidor en :8099, lo reuso"; \
		xdg-open "$$url" >/dev/null 2>&1 || echo "Abri: $$url"; \
	else \
		( sleep 1 && xdg-open "$$url" >/dev/null 2>&1 || echo "Abri: $$url" ) & \
		cd scripts/loadtest && python3 -m http.server 8099; \
	fi

# --- Test de capacidad (docs/capacity/README.md, scripts/capacity/) ---
# En el server: `make capacity-monitor PERFIL=rampa` (ficha + monitor), despues
# en la PC cliente `make capacity PERFIL=rampa ARGS="--base-url http://<server>:8011"`,
# al final `make capacity-monitor-stop` y `make capacity-analyze RUN=... MON=...`.
CAP := scripts/capacity
PERFIL ?= rampa

capacity: ## Test de capacidad (cliente). Ej: make capacity PERFIL=rampa ARGS="--base-url http://192.168.1.99:8011"
	@mkdir -p $(CAP)/runs
	@python3 $(CAP)/hwinfo.py --role cliente --out $(CAP)/runs/.hw_cliente.json $(if $(PING),--ping $(PING)) >/dev/null || echo "aviso: hwinfo del cliente fallo"
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts agent python -m scripts.capacity.run --perfil $(PERFIL) $(ARGS)

capacity-monitor: ## Server: ficha de hardware/config y monitor (RAM por componente, GPU, CPU, logs del agente) hasta capacity-monitor-stop
	@d=$(CAP)/runs/monitor_$$(date +%Y%m%d_%H%M%S)_$(PERFIL); mkdir -p $$d; \
	python3 $(CAP)/hwinfo.py --role inferencia,agente,livekit --config --perfil $(CAP)/perfiles/$(PERFIL).yml --out $$d/hw_server.json; \
	IDLE_EXIT=$${IDLE_EXIT:-900} START_TIMEOUT=$${START_TIMEOUT:-3600} setsid nohup python3 $(CAP)/monitor.py $$d > $$d/monitor.log 2>&1 & \
	ln -sfn $$(basename $$d) $(CAP)/runs/monitor_actual; sleep 3; cat $$d/monitor.log; echo "monitor en $$d"

capacity-monitor-stop: ## Server: corta el monitor en curso
	@d=$(CAP)/runs/monitor_actual; test -f $$d/monitor.pid && kill $$(cat $$d/monitor.pid) && echo "monitor detenido: $$(readlink $$d)" || echo "no hay monitor corriendo"

gpubench: ## Benchmark de GPU (memoria y PCIe, % de la especificacion). Ej: make gpubench ARGS="--gpu 1 --out scratch/gpubench/3090.json"
	python3 scripts/gpubench/gpubench.py $(ARGS)

capacity-analyze: ## Analisis: make capacity-analyze RUN=<run cliente> [MON=<monitor>] [BASE=<summary.json de base>]
	python3 $(CAP)/analyze.py $(RUN) $(if $(MON),--monitor $(MON)) $(if $(BASE),--base $(BASE)) --md

stt-eval: ## WER + latencia de stt-parakeet sobre un corpus. Ej: make stt-eval ARGS="--telephone --audio-dir ..."
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts agent python -m scripts.stt_eval $(ARGS)

stt-corpus: ## Arma el corpus de eval de STT con voces argentinas (OpenSLR 61): limpio, telefonico, +ruido, +cortes
	$(COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts agent python -m scripts.stt_corpus.openslr61 $(ARGS)

# --- Marketing: videos y documentos (marketing/VIDEOS.md, marketing/DOCUMENTOS.md) --
# Un proyecto por carpeta en marketing/{videos,documentos}/proyectos/<P>/, con versiones v<V>.
# Una versión con "Estado: cerrada" en su NOTAS.md no se vuelve a generar: un cambio es una V nueva.
VIDEOS := marketing/videos
DOCS := marketing/documentos
need-p = @test -n "$(P)" || { echo "falta P=<proyecto>"; exit 1; }
need-pv = @test -n "$(P)" -a -n "$(V)" || { echo "faltan P=<proyecto> y V=<versión>"; exit 1; }

video-setup: ## Instala el estudio de video (Remotion, marketing/videos)
	cd $(VIDEOS) && npm ci

video-studio: ## Abre Remotion Studio para ver y ajustar los videos
	cd $(VIDEOS) && npx remotion studio

video-voces: ## Locución con el TTS propio (mejor de N tomas). Ej: make video-voces P=yoizen [IDS="y2 y5"] [TOMAS=4]
	$(need-p)
	cd $(VIDEOS) && python3 scripts/voces.py $(P) --tomas $(or $(TOMAS),4) $(IDS)

video-musica: ## Música de fondo (determinística). Ej: make video-musica P=yoizen [SEG=72]
	$(need-p)
	cd $(VIDEOS) && python3 scripts/musica.py $(P) $(SEG)

imagenes-build: ## Construye la imagen Docker de la API de imágenes (Qwen-Image-2.1, marketing/imagenes)
	cd marketing/imagenes && docker build -t atentina/vllm-omni-qwen21:0.32.0 .

imagenes-up: ## Levanta la API de imágenes en :8210 (Qwen-Image-2.1, marketing/imagenes)
	bash marketing/imagenes/run.sh

imagenes-down: ## Apaga la API de imágenes
	docker rm -f qwen21 2>/dev/null || true

imagenes-bench: ## Mide la API de imágenes. Ej: make imagenes-bench [SIZE=512x512] [PASOS=12] [SEMILLA=1234]
	python3 marketing/imagenes/bench/bench.py --size $(or $(SIZE),512x512) --steps $(or $(PASOS),12) \
	  $(if $(SEMILLA),--seed $(SEMILLA),)

video-imagen: ## Imagen fija para un video (máx 1024², 12 pasos). Ej: make video-imagen P=general NOMBRE=hero PROMPT="..." FORMATO=16:9 ESTILO=caricatura
	$(need-p)
	@test -n "$(NOMBRE)" -a -n "$(PROMPT)" || { echo "faltan NOMBRE=<archivo> y PROMPT=\"<qué se ve>\""; exit 1; }
	cd $(VIDEOS) && python3 scripts/imagen.py $(P) $(NOMBRE) --prompt "$(PROMPT)" \
	  $(if $(FORMATO),--formato $(FORMATO),) $(if $(ESTILO),--estilo $(ESTILO),) \
	  $(if $(PASOS),--pasos $(PASOS),) $(if $(SEMILLA),--seed $(SEMILLA),) \
	  $(if $(EXTRA),--estilo-libre "$(EXTRA)",) $(if $(TEXTO),--con-texto,)

video: ## Renderiza una versión de un video (no pisa una cerrada). Ej: make video P=yoizen V=2
	$(need-pv)
	@dir=proyectos/$(P)/versiones/v$(V); cd $(VIDEOS) && \
	  { ! grep -qi '^Estado: cerrada' $$dir/NOTAS.md 2>/dev/null || { echo "v$(V) está cerrada: hacé una versión nueva"; exit 1; }; } && \
	  { test -f public/proyectos/$(P)/musica.wav || python3 scripts/musica.py $(P); } && \
	  npx remotion render $(P) $$dir/$(P)-v$(V).mp4 --codec=h264 --crf=18

video-revisar: ## Revisa un render: volumen, locución transcrita y hojas de cuadros. Ej: make video-revisar P=yoizen V=1 [ARGS="--tramos 0,5.4"]
	$(need-pv)
	cd $(VIDEOS) && python3 scripts/revisar.py proyectos/$(P)/versiones/v$(V)/$(P)-v$(V).mp4 $(ARGS)

video-cerrar: ## Cierra una versión de un video: guarda su fuente y la congela. Ej: make video-cerrar P=yoizen V=1
	$(need-pv)
	cd $(VIDEOS) && scripts/cerrar.sh $(P) $(V)

doc-cerrar: ## Cierra una versión de un documento y la congela. Ej: make doc-cerrar P=yoizen-propuesta V=1
	$(need-pv)
	cd $(DOCS) && scripts/cerrar.sh proyectos/$(P)/versiones/v$(V)

doc: ## Imprime un documento a PDF y lo controla (no pisa uno cerrado). Ej: make doc P=yoizen-propuesta V=1 [HOJAS=2]
	$(need-pv)
	cd $(DOCS) && scripts/render.sh proyectos/$(P)/versiones/v$(V) $(HOJAS)

slides: ## Imprime una presentación 16:9 (plantilla/slides.css) a PDF, una PNG por diapositiva, y la controla. Ej: make slides P=yoizen-tu-propio-agente V=1 [DIAPOS=12]
	$(need-pv)
	cd $(DOCS) && scripts/render-slides.sh proyectos/$(P)/versiones/v$(V) $(DIAPOS)

slides-abrir: ## Abre una presentación en Chrome para presentarla (flechas, F = pantalla completa). Ej: make slides-abrir P=yoizen-tu-propio-agente V=1
	$(need-pv)
	google-chrome "file://$(CURDIR)/$(DOCS)/proyectos/$(P)/versiones/v$(V)/documento.html" >/dev/null 2>&1 &

# --- Limpieza ------------------------------------------------------------

backup: ## Backup ya (base, .env, agentes, storage/, certificado SIP, TTS y audios; a R2 si BACKUP_R2_BUCKET esta en .env)
	scripts/ops/backup.sh

backup-key: ## Una vez: par de llaves GPG de los backups (publica en deploy/backup-key.asc; la privada, a guardar fuera del server)
	scripts/ops/backup-key.sh

backup-r2-setup: ## Una vez: bucket de Cloudflare R2, lifecycle de 30 dias y BACKUP_R2_* en .env. Ej: make backup-r2-setup ACCOUNT_ID=<cuenta> BUCKET=atentina-backups ACCESS_KEY_ID=<id> SECRET_ACCESS_KEY=<secreto>
	@[ -n "$(ACCOUNT_ID)" ] && [ -n "$(BUCKET)" ] || { echo "Uso: make backup-r2-setup ACCOUNT_ID=<cuenta> BUCKET=<nombre> [ACCESS_KEY_ID=<id> SECRET_ACCESS_KEY=<secreto>]"; exit 1; }
	scripts/ops/r2-setup.sh $(ACCOUNT_ID) $(BUCKET) $(ACCESS_KEY_ID) $(SECRET_ACCESS_KEY)

backup-fetch: ## Baja y descifra un backup de R2 (requiere la llave privada en gpg). Ej: make backup-fetch [STAMP=latest] [DIR=scratch/restore/...] [TTS=1] [AUDIOS=1]
	TTS=$(TTS) AUDIOS=$(AUDIOS) scripts/ops/backup-fetch.sh $(or $(STAMP),latest) $(DIR)

backup-list: ## Backups en R2 (ultimos 10) y el ultimo completo
	@. scripts/ops/lib.sh && b=$$(r2_base) && \
		r2 $(CURDIR)/scratch s3 ls "$$b/daily/" | tail -10 && echo "latest: $$(r2 $(CURDIR)/scratch s3 cp --quiet "$$b/latest" - )"

cron-install: ## Instala (o actualiza) las lineas de Atentina en el crontab del usuario desde deploy/crontab, sin tocar las demas
	@mkdir -p $$HOME/atentina-ops $$HOME/atentina-backups && \
	{ crontab -l 2>/dev/null | sed '/^# >>> atentina/,/^# <<< atentina/d' | grep -v 'voice-as-a-service/scripts/ops/' | grep -v '^# Atentina (docs/INFRA.md)'; \
	  sed 's|@REPO@|$(CURDIR)|g' deploy/crontab; } | crontab - && crontab -l | sed -n '/^# >>> atentina/,/^# <<< atentina/p'

# --- Observabilidad del hardware (docs/OBSERVABILIDAD.md) --------------------------

MONITORING := $(COMPOSE) -f docker-compose.monitoring.yml

monitoring-config: ## Genera la config de Prometheus y Alertmanager desde .env (crea MONITORING_TOKEN si falta)
	@python3 deploy/monitoring/render.py

monitoring-host-install: ## Una vez, con sudo: smartmontools, lm-sensors y el colector atentina-hostmon (systemd). No reinicia nada
	sudo deploy/monitoring/install-host.sh

up-monitoring: solo-principal monitoring-config ## Prometheus + node-exporter + blackbox + Alertmanager (solo 127.0.0.1). No toca el stack ni corta llamadas
	@[ -s /var/lib/atentina-hostmon/atentina.prom ] || echo "Aviso: falta el colector del host (make monitoring-host-install): sin GPU ni contenedores"
	$(MONITORING) up -d --force-recreate
	@sleep 5 && $(MAKE) --no-print-directory monitoring-status

monitoring-down: ## Baja el monitoreo (conserva el historial de métricas)
	$(MONITORING) stop prometheus node-exporter blackbox alertmanager
	$(MONITORING) rm -f prometheus node-exporter blackbox alertmanager

monitoring-status: ## Qué lee Prometheus (targets caídos) y qué alertas están activas
	@curl -sf http://127.0.0.1:9090/api/v1/targets | python3 -c 'import json,sys; t=json.load(sys.stdin)["data"]["activeTargets"]; bad=[x for x in t if x["health"]=="down"]; wait=[x for x in t if x["health"]=="unknown"]; print(f"Targets: {len(t)-len(bad)-len(wait)} de {len(t)} arriba" + (f", {len(wait)} sin leer todavía" if wait else "")); [print("  caido:", x["labels"].get("job"), x["labels"].get("probe", x["scrapeUrl"]), x["lastError"]) for x in bad]' \
		|| { echo "Prometheus no responde en 127.0.0.1:9090 (make up-monitoring)"; exit 1; }
	@curl -sf http://127.0.0.1:9090/api/v1/alerts | python3 -c 'import json,sys; a=json.load(sys.stdin)["data"]["alerts"]; print(f"Alertas activas: {len(a)}"); [print("  %-8s %-8s %s" % (x["state"], x["labels"].get("severity", ""), x["annotations"].get("summary", ""))) for x in a]'

monitoring-test-alert: ## Manda una alerta de prueba por Alertmanager a ntfy. SEV=critical suena (default warning, sin sonido)
	$(MONITORING) exec alertmanager amtool alert add PruebaDeAlerta severity=$(or $(SEV),warning) \
		'--annotation=summary="Prueba de alerta de Atentina ($(or $(SEV),warning))"' --alertmanager.url=http://localhost:9093

alert-ntfy-setup: ## Crea el tema secreto de ntfy (ALERT_NTFY_TOPIC en .env, si falta), manda un aviso de prueba e imprime cómo suscribirse
	@t=$$(sed -n 's/^ALERT_NTFY_TOPIC=//p' .env | tail -1); \
	if [ -z "$$t" ]; then t="atentina-$$(python3 -c 'import secrets; print(secrets.token_hex(12))')"; \
		printf '\n# Tema secreto de ntfy para las alertas (make alert-ntfy-setup)\nALERT_NTFY_TOPIC=%s\n' "$$t" >> .env; \
		echo "ALERT_NTFY_TOPIC agregado al final de .env"; fi; \
	curl -s -o /dev/null -w "Aviso de prueba: HTTP %{http_code}\n" -H "Title: Atentina: prueba" -H "Priority: high" \
		-d "Si ves esto, las alertas del server te llegan." "https://ntfy.sh/$$t"; \
	echo "En el celular: app ntfy > + > tema: $$t (servidor ntfy.sh). Despues: make up-monitoring (regenera Alertmanager)"

db-reset: ## PELIGRO: borra la base PostgreSQL (conversaciones) y la vuelve a crear. Conserva pesos y voces
	$(COMPOSE) rm -sf $(AGENT_SERVICES)
	docker volume rm $(notdir $(CURDIR))_postgres_data
	$(MAKE) up-agent

clean: down ## down + elimina las imagenes construidas por este proyecto
	docker image rm -f $(addprefix $(notdir $(CURDIR))-,app agent stt-parakeet asterisk) 2>/dev/null || true
