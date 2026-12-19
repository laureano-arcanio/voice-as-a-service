# Stack del VPS de WhatsApp por QR (proyecto waqr; docs/features/WHATSAPP_QR.md, sección Túnel).
# Vive en ~/waqr/ del VPS; se corre desde ese directorio con .env 0600. Sin backup: la base está en server2.
COMPOSE := docker compose

.PHONY: up ps logs down

up: ## Levanta gw y wa-qr y espera a que estén healthy
	$(COMPOSE) up -d --wait

ps: ## Estado de los contenedores
	$(COMPOSE) ps

logs: ## Sigue los logs. Ej: make logs S=wa-qr
	$(COMPOSE) logs -f --tail=200 $(S)

down: ## Para y elimina los contenedores
	$(COMPOSE) down
