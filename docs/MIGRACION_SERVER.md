# Migración a un server nuevo

Runbook para montar este entorno en un server nuevo (mismo tipo de hardware, disco vacío) y pasarle
el tráfico. Está escrito para que lo siga un agente paso a paso; lo que solo puede hacer el usuario
(paneles externos, router) está marcado **(usuario)**. Infraestructura vigente en [`INFRA.md`](INFRA.md).
Los valores de ejemplo (`192.168.1.99`, usuario `laureano`) son del host anterior: el principal hoy es server2 (`192.168.1.98`).

Reglas del corte, que valen en todo el runbook:
- **Nunca dos Asterisk registrados con la misma terminal de Anura** (las entrantes se reparten o se
  pierden) **ni dos `cloudflared` con el mismo token** (Cloudflare reparte dashboard, demo y webhook
  de WhatsApp entre los dos hosts, con bases distintas).
- **Nunca dos sidecars `wa-qr` con el mismo store** (`wa_qr_auth` o la misma tabla restaurada): con las mismas
  credenciales se pisan las sesiones (`connection_replaced` y ambas quedan `disconnected`,
  [`features/WHATSAPP_QR.md`](features/WHATSAPP_QR.md)). El sidecar corre en su VPS y **no se migra con server2**:
  sigue en `~/waqr/` con su `.env`; el gw de server2 se conecta al mismo VPS con las claves WireGuard del `.env`, y
  el gw del viejo se para en el corte. No levantar un segundo sidecar (ni el de desarrollo) contra la misma base.
- **Nunca dos `agent` contra el mismo LiveKit.** El `.env` copiado del viejo trae
  `LIVEKIT_URL=ws://192.168.1.99:7880`: si el nuevo está en otra IP de la LAN y se levanta con ese
  `.env`, su agente atiende llamadas del LiveKit del viejo. Ajustar el `.env` (paso 3.2) antes del
  primer arranque.

| Fase | Qué | Servicio cortado |
|---|---|---|
| 1 | Inventario de lo que hay que llevar | no |
| 2 | Preparar el host | no |
| 3 | Clonar y configurar `.env` | no |
| 4 | Restaurar datos (checkpoint del TTS, base de prueba, certificado) | no |
| 5 | Levantar por partes y verificar, **sin Asterisk ni túnel** | no |
| 6–7 | Red, router y servicios externos | durante el corte |
| 8 | systemd y cron | no |
| 9–10 | Corte, pruebas de punta a punta y vuelta atrás | 15–30 min |
| 11 | Checklist final | — |

## 1. Inventario: qué hay que llevar

Clonar el repo no alcanza. Lo que está fuera de git:

| Dato | Dónde (server viejo) | Tamaño | En `backup.sh` | Cómo se recupera en el nuevo |
|---|---|---|---|---|
| `.env` (todos los secretos; `WA_TOKEN_KEY`) | `~/voice-as-a-service/.env` | — | sí: `~/atentina-backups/env/env-AAAAMMDD-HHMM` | copiar (paso 3.2); `WA_QR_STORE_KEY` no está: vive en `~/waqr/.env` del VPS del sidecar y en el gestor de secretos |
| `secrets/` (Google Analytics del CRM y clave privada del registro MCP; no versionado) | `~/voice-as-a-service/secrets/` | KB | sí: `~/atentina-backups/secrets/secrets-AAAAMMDD-HHMM.tar.gz` y cifrado en R2 | `tar -xzf` |
| Base PostgreSQL (clientes, tiers, agentes y sus versiones, números y su ruteo, cuentas de WhatsApp, usuarios, conversaciones) | volumen `voice-as-a-service_postgres_data` | MB | sí: `~/atentina-backups/db/db-AAAAMMDD-HHMM.sql.gz` | paso 4.2 |
| Base `registros` (fichas de personas, con datos sensibles: [`features/REGISTROS.md`](features/REGISTROS.md)) | misma instancia de Postgres, volumen `voice-as-a-service_postgres_data` | MB | sí, con `BACKUP_EXTRA_DBS=registros` en el `.env`: `~/atentina-backups/db/registros-AAAAMMDD-HHMM.sql.gz` | paso 4.2 (`make registros-restore`) |
| Checkpoint del TTS servido (41 voces; **perderlo es reentrenar**) | `tts/finetune/work/runs/multi41/lr2e-6/checkpoint-epoch-2` (`TTS_FT_CKPT`) | 4,3 GB | sí: `~/atentina-backups/tts/multi41/lr2e-6/checkpoint-epoch-2` y en R2 `tts/…` sin cifrar | paso 4.1 |
| Audios: grabaciones por conversación, Estudio, contenido de la API de inferencia y medios de la base de conocimiento (`knowledge/`) | `RECORDINGS_DIR` (`/mnt/storage-server-region-2/audios`) | 254 MB y crece (~27 MB/día) | sí: espejo incremental en R2 `audios/`, sin cifrar (sin `line-spool/` ni `media/`) | `make backup-fetch AUDIOS=1` |
| Embeddings de voces del TTS | volumen `voice-as-a-service_vllm_tts_speakers_ft` | KB | sí: `speakers/speakers-*.tar.gz` | restaurar el tar en el volumen |
| Datos y runs de fine-tuning | `tts/finetune/work/` | 41 GB | no | solo para reentrenar: `rsync` del viejo, o regenerar ([`TTS_FINETUNE.md`](TTS_FINETUNE.md)) |
| Certificado de `sip.atentina.com.ar` (llamadas de WhatsApp) | `asterisk/letsencrypt/` (de root) | KB | sí: `letsencrypt/letsencrypt-*.tar.gz` | restaurar el tar, o regenerar con `make sip-cert` (paso 4.3) |
| Trunks SIP y dispatch rule de LiveKit | Redis de LiveKit, sin persistencia | — | no | se regeneran: `make livekit-sip` (lo corre `make up`) |
| Pesos del LLM alternativo (Gemma 4 26B) | `/home/laureano/Models/gemma-4-26B-A4B-it-qat-AWQ-INT4`, **fuera del repo y del volumen de HF**: el override `docker-compose.gemma4-26b.yml` lo monta con esa ruta fija | 17 GB | no | solo para usar Gemma; **no se bajan solos:** descargarlos con la revisión fijada o copiarlos del viejo (paso 4.4) |
| Pesos de Hugging Face | volumen `voice-as-a-service_hf_cache` (80 GB, casi todo de modelos descartados) | Parakeet ~1,2 GB y el LLM Qwen3.5-9B (~12 GB) | no | se bajan solos en el primer arranque (ningún modelo es *gated*: `HF_TOKEN` no hace falta). Opcional: copiarlos (paso 4.4) |
| Imágenes de Docker | `/var/lib/docker` | ~62 GB | no | `docker pull` y `make build` (paso 5.1) |
| `storage/` (grabaciones por mensaje, aperturas pregeneradas, imágenes de los links para llamar) | `./storage` montado en `app` y `agent` | MB | sí: `storage/storage-*.tar.gz` | `tar -xzf` en la raíz del repo (las aperturas se regeneran solas al guardar el agente) |
| Crontab del usuario | `crontab -l` | — | versionado en `deploy/crontab` | `make cron-install` (paso 8.2) |
| Unidades de systemd | `/etc/systemd/system/atentina-*.service` | — | — | `sudo deploy/install.sh` (paso 8.1), desde la plantilla `deploy/systemd/` |

**Antes de migrar, todo lo que usa el host tiene que estar commiteado y pusheado.** Chequeo antes del corte:

```bash
git -C ~/voice-as-a-service status --short   # en el viejo: tiene que salir vacío (o copiar los cambios)
git -C ~/voice-as-a-service log origin/main..HEAD --oneline   # vacío: todo pusheado
```

**Copia externa a Cloudflare R2** (implementada; bucket `atentina-backups`, token y `BACKUP_R2_*` ya configurados; falta deployar la rama y correr `make cron-install`):
`backup.sh` corre a las 00:00 y 12:00 y sube a `r2://$BACKUP_R2_BUCKET/daily/<STAMP>/` la base, `crm` y las
extra, `.env`, agentes en JSON, `storage/`, `secrets/`, certificado SIP y embeddings, cifrados con la llave pública
`deploy/backup-key.asc`; espeja `audios/` (grabaciones, Estudio, `api/` y los medios de la base en `knowledge/`, sin
`line-spool/` ni `media/`) y el checkpoint
en `tts/`, sin cifrar, solo lo que cambió; `latest` apunta al último backup completo. El lifecycle del bucket
borra `daily/` a los 30 días. Alta, una vez:
1. `make backup-key` → commitear `deploy/backup-key.asc`; la privada (`scratch/backup-key/`) va al
   gestor de claves **(usuario)** y se borra del server con `shred -u`.
2. En Cloudflare: bucket privado (sin acceso público) y un token R2 con "Object Read & Write" acotado a
   ese bucket.
3. `make backup-r2-setup ACCOUNT_ID=<cuenta> BUCKET=<nombre> ACCESS_KEY_ID=<id> SECRET_ACCESS_KEY=<secreto>`
   (verifica el bucket, configura el lifecycle y agrega las `BACKUP_R2_*` a `.env`: diff enmascarado después).
4. `make backup` y `make backup-list`.

Mientras no esté activa, los backups están solo en `~/atentina-backups` (y los audios en su disco), en el
mismo equipo: si el server se pierde, no hay de dónde restaurar base, `.env`, checkpoint ni audios
(quedaría sembrar, sección 4.2 "Sin backup", y reentrenar las voces).

**Restaurar desde R2** en el server nuevo (sin acceso al viejo): poner en un `.env` mínimo las
`BACKUP_R2_*`, importar la llave privada (`gpg --import`), `make backup-fetch TTS=1 AUDIOS=1` (baja y
descifra en `scratch/restore/<STAMP>/`, el checkpoint a `TTS_FT_CKPT` y los audios a `RECORDINGS_DIR`) y
seguir con 3.2 y 4.2 con esos archivos. Hacen falta `AUDIOS=1`: sin ellos no bajan los archivos de `knowledge/`
y las filas de `knowledge_media` quedan sin archivo. Después, `gpg --delete-secret-keys` y borrar `scratch/restore/`.

## 2. Preparar el host

Versiones del server actual: anotarlas antes de migrar e instalar las mismas en el nuevo.

| Pieza | Verificar con |
|---|---|
| SO y kernel (Ubuntu 24.04 LTS, escritorio GNOME) | `lsb_release -d; uname -r` |
| Driver NVIDIA (rama 580 o posterior, `nvidia-driver-580-open`: las imágenes de vLLM traen torch cu130) | `nvidia-smi --query-gpu=driver_version --format=csv` |
| Docker, containerd y Compose (plugin) | `docker version --format '{{.Server.Version}}'; docker compose version` |
| NVIDIA Container Toolkit (`/etc/docker/daemon.json` solo con el runtime `nvidia`) | `nvidia-ctk --version` |
| vLLM (LLM y base del STT): `vllm/vllm-openai:latest`, sin fijar | `docker image inspect vllm/vllm-openai:latest --format '{{index .RepoDigests 0}}'` |
| vLLM-Omni (TTS): `vllm/vllm-omni:v0.28.0` | `docker image inspect vllm/vllm-omni:v0.28.0 --format '{{index .RepoDigests 0}}'` |
| Asterisk + asterisk-srtp (`apk` sin versión fija) | `docker compose exec asterisk asterisk -V` |
| LiveKit, SIP, Redis, cloudflared (fijados en los compose) | `grep -h 'image:' docker-compose.livekit.yml docker-compose.tunnel.yml`; CLI: `lk --version` |

Pasos (como el usuario dueño del repo, con sudo):

1. **SO:** Ubuntu 24.04 LTS. Zona horaria (las horas del cron son locales):
   `sudo timedatectl set-timezone America/Argentina/Cordoba`. Verificar: `timedatectl show -p Timezone`.
2. **Discos.** Server actual: NVMe de 465 GB en `/` (Docker en `/var/lib/docker`, 59 % usado) y NVMe
   de 1,8 TB en `/home` (ext4; repo, `tts/finetune/work`, `~/atentina-backups`). Necesidades:
   - disco de Docker: ~62 GB de imágenes de inferencia (vllm-openai 30,5 + vllm-omni 30,3 + capa del
     STT 0,3) + ~1 GB de `app` + ~13,4 GB de pesos + build cache: **dejar ≥ 150 GB libres**. Con el
     entorno de fine-tuning, +25 GB de imagen (`voice-tts-ft`) y ~9 GB de modelos;
   - `/home`: checkpoint (4,3 GB), `tts/finetune/work` si se lleva (41 GB) y backups (≥ 10 GB).
   - Mantener la base (volumen de Docker) y los backups **en discos distintos**.
3. **Driver:** `sudo apt install nvidia-driver-580-open` y reiniciar. Verificar
   `nvidia-smi --query-gpu=index,name,pci.bus_id --format=csv`: las dos RTX 3090.
4. **Docker CE** desde el repo oficial (download.docker.com, `noble stable`): `docker-ce`,
   `docker-ce-cli`, `containerd.io`, `docker-compose-plugin`. Después
   `sudo usermod -aG docker $USER` y volver a entrar: `atentina-stack.service` y el cron corren
   como el usuario y llaman a `docker` sin sudo. Verificar: `docker compose version` y `id | grep docker`.
5. **Container Toolkit:** `sudo bash scripts/install-nvidia-toolkit.sh` (se corre después de
   clonar, paso 3.1; instala, configura el runtime, reinicia Docker y prueba `nvidia-smi` en un
   contenedor).
6. **Paquetes del host:** `sudo apt install git make curl jq rsync gnupg openssl python3-yaml dnsutils`.
   - Copia externa del backup: nada más (aws-cli corre en contenedor, `amazon/aws-cli`; la llave
     pública está en el repo, `deploy/backup-key.asc`). `gnupg` y `util-linux` (`flock`) ya están arriba.
   - Test de capacidad: python3 + `python3-yaml` (y `python3-psutil`); `make gpubench`:
     `nvidia-cuda-toolkit` (nvcc).
   - Desarrollo de `web/` y `landing/`: Node 22+ (hoy 24.15.0 por nvm). En producción no hace falta:
     la imagen de `app` compila la UI.
   - CLI de LiveKit (pruebas, paso 9): `curl -sSL https://get.livekit.io/cli | bash`.
7. **Orden de las GPUs.** `docker-compose.yml` fija `device_ids` por índice: `0` = LLM solo
   (0.90, ~21–22,7 GB), `1` = TTS + STT (~16 GB) **+ escritorio**. El índice sigue el bus PCI. Hoy:
   índice 0 = `04:00.0` (slot del chipset, gen3 x4), índice 1 = `07:00.0` (slot de la CPU, gen4 x16,
   dibuja el escritorio). En otra placa, verificar con `nvidia-smi` en qué índice aparecen Xorg o
   gnome-shell: tiene que ser el 1. Si el escritorio queda en la 0, el LLM no entra: invertir con
   un override `docker-compose.<nombre>.yml`, o mover el monitor. `GPU_LLM_ID`/`GPU_TTS_ID` del
   `.env` solo los usa el override de la 5060 Ti: no afectan al compose principal.
8. **Red de la LAN:** IP por DHCP de NetworkManager (`enp6s0`, `192.168.1.99/24`). Mantenerla con
   una **reserva DHCP por MAC en el router (usuario)**, o IP estática en NetworkManager.
   Estado del host viejo: `ufw` instalado y apagado (`ENABLED=no`), sin servidor SSH.

## 3. Clonar y configurar

### 3.1 Clonar

```bash
git clone git@github.com:laureano-arcanio/voice-as-a-service.git ~/voice-as-a-service
```

**El directorio se tiene que llamar exactamente `voice-as-a-service`.** Compose no define `name:`,
así que el nombre del proyecto sale del directorio, y de él salen los volúmenes
(`voice-as-a-service_postgres_data`, `_hf_cache`) y los contenedores
(`voice-as-a-service-<servicio>-1`) que usan `scripts/ops/backup.sh`, `healthcheck.sh`,
`sip-cert-renew.sh`, `make db-reset` y `TTS_FINETUNE.md`. Clonado con otro nombre, el backup y el
chequeo fallan. La clave SSH del host nuevo tiene que estar en GitHub (deploy key o cuenta
**(usuario)**).

### 3.2 `.env`

Con backup: `cp ~/atentina-backups/env/env-<último> ~/voice-as-a-service/.env && chmod 600 .env`
(del viejo o de la copia externa). Revisar estas variables, que dependen del host:

| Variable | Valor actual | Cambia si… |
|---|---|---|
| `COMPOSE_FILE` | `docker-compose.yml:docker-compose.livekit.yml` más los overrides de [`INFRA.md`](INFRA.md) (LiveKit propio vigente; el LLM Qwen3.5-9B viene en el compose principal) | no cambia. Con Gemma, si el usuario o la ruta de `~/Models` cambian, ajustar el volumen de su override (ruta fija `/home/laureano/Models`) |
| `COMPOSE_PROFILES` | `registros` si Registros está activo (sin `wa-qr`) | agregar `registros` si está activo. No agregar `wa-qr`: el perfil `wa-qr-gw` queda fuera de `COMPOSE_PROFILES`; `deploy/boot.sh` lo levanta al final sin `--wait` si `WA_QR_VPS_ENDPOINT` está cargado y `make up-wa-qr-gw` lo levanta aparte. Tampoco `wa-qr-calls`: el puente de las llamadas QR solo corre con `WA_QR_CALLS_ENABLED=true` (`make up-wa-qr-media`) |
| `LIVEKIT_URL` | `ws://192.168.1.99:7880` | cambia la IP de la LAN. **Si el nuevo convive con el viejo en otra IP, poner la del nuevo antes del primer arranque** |
| `LIVEKIT_LOCAL_NODE_IP` | `192.168.1.99` | cambia la IP de la LAN |
| `LIVEKIT_NODE_IP`, `PUBLIC_HOST` | `181.104.113.28` | cambia la IP pública |
| `ASTERISK_PUBLIC_ADDRESS` | vacío (se autodetecta con api.ipify.org al arrancar) | — |
| `TTS_FT_CKPT` | `./tts/finetune/work/runs/multi41/lr2e-6/checkpoint-epoch-2` | se restaura en otra ruta |
| `UID`, `GID` | default 1000 | el usuario del host no es 1000:1000 |
| `LIVEKIT_SIP_TRUNK_ID` | vacío | no cambia (con LiveKit propio va vacío) |

Además, si la LAN no es `192.168.1.0/24`: ajustar `permit=` del endpoint `livekit` en
`asterisk/conf/pjsip.conf` (con LiveKit propio alcanza con loopback).

Al editar, diff enmascarado contra el original antes de levantar nada:
`diff <(sed -E 's/=(.{4}).*/=\1…/' env-viejo) <(sed -E 's/=(.{4}).*/=\1…/' .env)`.

Sin backup (`.env` desde cero, `make setup`): completar cada secreto según esta tabla; LiveKit propio en
[`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md), 3, y los overrides en [`INFRA.md`](INFRA.md).

| Variable | De dónde sale | En una mudanza |
|---|---|---|
| `AUTH_SECRET` | `openssl rand -hex 32` | se puede regenerar: solo cierra las sesiones |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | inventadas | solo para el primer admin; con base restaurada, ya existe |
| `POSTGRES_DB/USER/PASSWORD` | inventadas, alfanuméricas | con restore por dump pueden ser nuevas; con copia del volumen, iguales |
| `VLLM_API_KEY` | `openssl rand -hex 24` | regenerable; poner siempre una real (el proxy escucha en `0.0.0.0:8100`, la LAN la ve) |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | `API` + `openssl rand -hex 6`, `openssl rand -hex 32` | regenerables |
| `LIVEKIT_SIP_PASSWORD` | `openssl rand -hex 24` | regenerable (Asterisk y trunks la toman del `.env`) |
| `ANURA_DOMAIN/USER/PASSWORD/DID` | panel de Anura → Cuentas → la cuenta → Terminales → Obtener credenciales **(usuario)** | conservar |
| `CLOUDFLARE_TUNNEL_TOKEN` | Zero Trust → Networks → Tunnels → `atentina-demo` **(usuario)** | **conservar**: las rutas api./rtc./wa./app. (y registros., si se creó) viven en el túnel |
| `CLOUDFLARE_DNS_API_TOKEN` | Cloudflare → API tokens, Zone > DNS > Edit sobre atentina.com.ar **(usuario)** | conservar o crear otro |
| `TURNSTILE_SECRET_KEY` | Cloudflare → Turnstile, sitio atentina.com.ar **(usuario)** | conservar |
| `RESEND_API_KEY`, `CONTACT_TO` | panel de Resend (dominio en sa-east-1) **(usuario)** | conservar |
| `WA_APP_ID`, `WA_APP_SECRET` | developers.facebook.com → app Atentina → Configuración → Básica **(usuario)** | conservar |
| `WA_ACCESS_TOKEN` | token del system user del portafolio **(usuario)** | conservar (lo usan las cuentas de WhatsApp con `access_token` NULL) |
| `WA_VERIFY_TOKEN` | inventado; el mismo que en el panel de Meta | si cambia, cambiarlo en Meta |
| `WA_TOKEN_KEY` | Fernet | **NO regenerar**: sin ella no se descifran `access_token` y `pin_enc` de `wa_accounts` |
| `WA_CONFIG_ID`, `WA_PHONE_NUMBER_ID`, `WA_REGISTRATION_PIN` | [`features/WHATSAPP.md`](features/WHATSAPP.md) | conservar |
| `WA_SIP_PASSWORD` | `make wa-sip-password` (la trae de Meta) | regenerable |
| `HF_TOKEN` | opcional | — |
| `EMBEDDINGS_URL`, `EMBEDDINGS_API_KEY`, `EMBEDDINGS_MODEL`, `EMBEDDINGS_QUERY_PREFIX` | OpenRouter ([`features/CONOCIMIENTO.md`](features/CONOCIMIENTO.md), [`features/LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md)): key propia con tope de gasto (recomendado), modelo `qwen/qwen3-embedding-8b` y prefijo de la consulta de Qwen3-Embedding; el seed crea con estas variables el default de embeddings del catálogo | conservar (o crear una key nueva con tope); sin `EMBEDDINGS_API_KEY` no hay default de embeddings |
| `BACKUP_R2_ACCOUNT_ID/BUCKET/ACCESS_KEY_ID/SECRET_ACCESS_KEY` | `make backup-r2-setup` (sección 1) | conservar: el nuevo sigue subiendo al mismo bucket |
| `ALERT_NTFY_TOPIC` | `make alert-ntfy-setup` (activo: alertas del chequeo y de Alertmanager) | conservar: el celular ya está suscripto al tema |
| `HEALTHCHECKS_PING_URL` | healthchecks.io, pendiente | — |
| `BACKUP_EXTRA_DBS`, `REGISTROS_DB_PASSWORD`, `REGISTROS_SESSION_SECRET`, `REGISTROS_PUBLIC_URL`, `REGISTROS_HEALTH_URL` | Registros ([`features/REGISTROS.md`](features/REGISTROS.md)); las claves con `openssl rand -hex 32` | `REGISTROS_DB_PASSWORD` se puede regenerar (`make registros-db` crea el rol con ella y el volcado no trae roles) y `REGISTROS_SESSION_SECRET`, también (cierra las sesiones). La ruta `registros.` del túnel (a `http://127.0.0.1:8040`) viene con el túnel. Sin `REGISTROS_HEALTH_URL`, `boot.sh` no levanta Registros |
| `WA_QR_ENABLED`, `WA_QR_TOKEN`, `WA_QR_DB_PASSWORD`, `WA_QR_WG_PRIVATE_KEY`, `WA_QR_VPS_WG_PUBLIC_KEY`, `WA_QR_VPS_ENDPOINT`, `WA_QR_VPS_SSH`, `WA_QR_VPS_SSH_KEY`, `WA_QR_MAX_SESSIONS`, `WA_QR_LINKS_PER_HOUR`, `WA_QR_CALLS_ENABLED`, `WA_QR_MEDIA_TOKEN`, `WA_QR_MAX_CALLS` | WhatsApp por QR ([`features/WHATSAPP_QR.md`](features/WHATSAPP_QR.md)): server2 `.env`; `WA_QR_TOKEN` `openssl rand -hex 24`, `WA_QR_DB_PASSWORD` `openssl rand -hex 24` (solo letras, números, `_` y `-`), par WireGuard con `make wa-qr-wg-keys`, `WA_QR_VPS_ENDPOINT=64.176.22.8:51820`, `WA_QR_VPS_SSH=linuxuser@64.176.22.8` | `WA_QR_TOKEN` y `WA_QR_DB_PASSWORD` van también en `~/waqr/.env` del VPS, y `WA_QR_MEDIA_TOKEN` (`openssl rand -hex 24`) y `WA_QR_CALLS_ENABLED` si se prenden las llamadas (el sidecar no se migra); `WA_QR_STORE_KEY` y `WA_QR_DB_NAME` viven solo en ese `.env` del VPS (0600) y la store key en el gestor de secretos: **no se regenera** (sin ella hay que volver a vincular). `WA_QR_DB_PASSWORD` se puede regenerar con `make wa-qr-db` y reiniciando el sidecar del VPS. `WA_QR_ENABLED=false` hasta resolver D1 y habilitar `max_wa_qr_accounts` en un plan |

Variables del `.env` actual que el código no usa: `AGENT_NAME`, `COMPANY_NAME`, `VLLM_TTS_SPEED`. Se
pueden omitir.

## 4. Restaurar datos

### 4.1 Checkpoint del TTS (obligatorio: sin él `vllm-tts` no arranca, y `app`/`agent` lo esperan)

```bash
cd ~/voice-as-a-service
mkdir -p tts/finetune/work/runs/multi41/lr2e-6
rsync -a <origen>/checkpoint-epoch-2/ tts/finetune/work/runs/multi41/lr2e-6/checkpoint-epoch-2/
sha256sum tts/finetune/work/runs/multi41/lr2e-6/checkpoint-epoch-2/model.safetensors
```

`<origen>`: `viejo:~/atentina-backups/tts/multi41/lr2e-6` o `viejo:~/voice-as-a-service/tts/finetune/work/runs/multi41/lr2e-6`
(con el `checkpoint-epoch-2` al final). Desde R2: `make backup-fetch TTS=1` lo deja en `TTS_FT_CKPT`. El sha256 de `model.safetensors` (3.833.402.520 bytes) tiene
que ser `9cf9298d1809519ab5e9b9c809ca8d7f89a14124f7278798634621e705fab247`. El directorio es
autosuficiente: `vllm-tts` sirve de `/models/ft` sin bajar el modelo base de Hugging Face. Para
reentrenar en el nuevo, llevar también el resto de `tts/finetune/work/` (41 GB).

Último recurso sin checkpoint: reentrenar ([`TTS_FINETUNE.md`](TTS_FINETUNE.md); OpenSLR 61 y
`Qwen/Qwen3-TTS-12Hz-1.7B-Base`, horas de GPU).

### 4.2 Base

El dump es SQL plano de PostgreSQL 16 (`pg_dump --no-owner`, sin GRANT): usuario y clave de
Postgres pueden ser nuevos. **Orden obligatorio: restaurar antes del primer `make up`/`make up-agent`/`make migrate`**,
porque esos corren el seed sobre la base vacía y el dump choca con las filas que ya existen. Y
`make livekit-sip` lee `phone_numbers`: sin la base restaurada crea el trunk entrante sin los números.

```bash
cd ~/voice-as-a-service
make build                                       # imágenes propias (también lo hace make up)
docker compose up -d --wait --no-deps db         # volumen vacío: crea POSTGRES_DB del .env
zcat <dump>.sql.gz | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
make migrate                                     # Alembic sigue desde la versión del dump; seed idempotente
make psql   # verificar: select version_num from alembic_version;  (la última de migrations/versions/, hoy 0041)
```

**Registros** (si hay `registros-*.sql.gz` en el backup), después de la base principal y de `make migrate`:
`make registros-restore DUMP=<volcado>` (la base de Registros tiene que estar vacía). Se conecta como el rol `registros` para que quede dueño de las tablas; restaurado
con el superusuario, la app da `permission denied`. `make registros-up` lo levanta. `backup-fetch.sh` imprime el comando.

**WhatsApp por QR:** el rol `wa_qr` y sus permisos no viajan en el dump. Después de restaurar la base (si el dump
trae `wa_qr_auth` o se va a usar WhatsApp por QR), correr `make wa-qr-db`; es idempotente y le da `CONNECT` explícito
aunque `registros_db.sh` haya quitado el de `PUBLIC`. El sidecar del VPS no se migra con server2: sigue en `~/waqr/`
con su `.env` (allí viven `WA_QR_STORE_KEY`, `WA_QR_DB_NAME` y su copia de token/clave del rol); en el server nuevo se
levantan `make up-wa-qr-gw` (mismas claves WireGuard y endpoint del `.env`), `make up-wa-qr-media` si las llamadas QR están prendidas y `make wa-qr-tunnel-status`. Nunca dos
sidecars con el mismo store: el gw del viejo se para en el corte y no se levanta un sidecar en el host nuevo ni contra
una copia restaurada.

Antes del corte, anotar en el viejo los conteos para comparar después de restaurar:
`make psql` → `select count(*) from clients; select count(*) from agents; select e164, agent_id from phone_numbers; select count(*) from wa_accounts; select count(*) from users;`.

Si el volumen ya se había inicializado (por ejemplo, se corrió `make up` antes): parar `app` y
`agent`, `docker compose rm -sf db`, `docker volume rm voice-as-a-service_postgres_data` y repetir.
Alternativa al dump: copiar el volumen entero con el viejo parado, conservando las mismas `POSTGRES_*`.

**Sin backup:** el seed (`make migrate`) solo crea el tier Interno, el cliente `atentina`, los
agentes de referencia, el admin de `ADMIN_EMAIL` y el número `ANURA_DID` ruteado al agente `WORKFLOW_ID`
del `.env` (no necesariamente el que lo atiende hoy). Lo demás (tiers comerciales, clientes, agentes
editados, los otros números, cuentas de WhatsApp, usuarios) se recrea a mano por la UI o la API, y las
ediciones de agentes posteriores a `app/agents/reference/*.json` se pierden.

### 4.3 Certificado SIP de WhatsApp

Con el registro A `sip` ya apuntando a la IP pública (sección 7): `make sip-cert` (corre certbot por
DNS-01 de Cloudflare con `CLOUDFLARE_DNS_API_TOKEN`; deja `asterisk/letsencrypt/`). Sin certificado,
Asterisk arranca con "WhatsApp apagado". Alternativa: `sudo rsync -a viejo:~/voice-as-a-service/asterisk/letsencrypt/ asterisk/letsencrypt/`.

### 4.4 Pesos de los modelos

**LLM Gemma (solo si se usa la alternativa).** No está en el volumen de HF: va a `~/Models` y el override lo monta. Descarga
con la revisión que sirve el viejo (sale de `.cache/huggingface/` del directorio de pesos):

```bash
mkdir -p ~/Models
docker run --rm -v ~/Models:/m python:3.12-slim sh -c 'pip -q install "huggingface_hub[cli]" && \
  hf download cyankiwi/gemma-4-26B-A4B-it-qat-AWQ-INT4 --revision 18a3c7285c33ee39d3e5e16ee6fb2c18f4955ef9 \
  --local-dir /m/gemma-4-26B-A4B-it-qat-AWQ-INT4'
sha256sum ~/Models/gemma-4-26B-A4B-it-qat-AWQ-INT4/model.safetensors
# c0b6bbe9bacded55f45cd600c703ca299ebfb79efb2ec25023bc6bb563deb201
```

Alternativa sin internet: `rsync -a viejo:~/Models/gemma-4-26B-A4B-it-qat-AWQ-INT4 ~/Models/` y el mismo
`sha256sum`. Que el dueño sea el usuario del repo (el contenedor lo lee como `ro`).

**Volumen de HF (opcional, ahorra la descarga).** En el viejo, Parakeet y el LLM Qwen:

```bash
docker run --rm -v voice-as-a-service_hf_cache:/v -v $PWD/scratch:/o alpine \
  tar czf /o/hf.tgz -C /v hub/models--RedHatAI--Qwen3.5-9B-quantized.w4a16 hub/models--nvidia--parakeet-tdt-0.6b-v3
```

En el nuevo, `docker volume create voice-as-a-service_hf_cache` y extraer con el mismo `docker run`
(`tar xzf /o/hf.tgz -C /v`). No copiar el volumen entero (80 GB, mayormente modelos descartados).

## 5. Levantar por partes (sin Asterisk ni túnel)

### 5.1 Imágenes

`vllm/vllm-openai:latest` no está fijada (ni en `docker-compose.yml` ni en `stt/Dockerfile`): en un
server nuevo bajaría otra versión que la medida en CAP-001. Bajar la misma:

```bash
docker pull vllm/vllm-openai@sha256:c2914767605584b6d8f45686b82de173ecc99e781897aa3d0a66dacd72c51ae1
docker tag vllm/vllm-openai@sha256:c2914767605584b6d8f45686b82de173ecc99e781897aa3d0a66dacd72c51ae1 vllm/vllm-openai:latest
make build
```

Cambiar de versión de vLLM es un cambio de config: se mide con el test de capacidad.

### 5.2 Arranque automático antes de la inferencia

`sudo deploy/install.sh` habilita las unidades (ver 8.1 por las precondiciones del arranque).
**Mientras el viejo siga en servicio, `sudo systemctl disable atentina-stack` enseguida:** si el
nuevo se reinicia, `deploy/boot.sh` levanta todo, Asterisk y túnel incluidos, y choca con el viejo.
Se vuelve a habilitar en el corte (sección 9).

### 5.3 Inferencia

`make up-inference` (espera healthy; con pesos en disco: LLM ~1 min, TTS ~1,5 min; la primera vez
suma la descarga). Verificar (`K` = `VLLM_API_KEY`, sin imprimirla):

```bash
K=$(grep ^VLLM_API_KEY= .env | cut -d= -f2-)
make health
for p in 8101 8102 8103; do
  echo "$p sin auth: $(curl -s -o /dev/null -w '%{http_code}' localhost:$p/v1/models)" \
       "con auth: $(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $K" localhost:$p/v1/models)"
done                                                         # 401 y 200
curl -s -H "Authorization: Bearer $K" localhost:8103/v1/audio/voices   # 41 voces + "default" (nunca usarla)
curl -s -o scratch/hola.wav -H "Authorization: Bearer $K" -H 'Content-Type: application/json' \
  localhost:8103/v1/audio/speech \
  -d "{\"model\":\"$(grep ^VLLM_TTS_MODEL= .env | cut -d= -f2-)\",\"voice\":\"sofia\",\"input\":\"Hola, te habla el agente.\",\"response_format\":\"wav\"}"
curl -s -H "Authorization: Bearer $K" -F file=@scratch/hola.wav -F response_format=json \
  localhost:8102/v1/audio/transcriptions                    # el texto de arriba
nvidia-smi --query-gpu=index,memory.used --format=csv       # GPU 0 ~21–22,7 GB; GPU 1 ~15,7–16 GB
```

**Nunca pedir TTS sin `voice` o con `voice="default"`:** mata el engine de `vllm-tts`. En
`make logs S=vllm-tts` tiene que aparecer `Loaded 41 supported speakers`.

### 5.4 Base, app, agente y LiveKit

```bash
docker compose up -d --wait livekit-redis livekit livekit-sip
make up-agent          # db + migrate + app + agent (con la base ya restaurada, 4.2)
make livekit-sip       # trunks y dispatch rule con los números de la base
docker compose up -d proxy
make ps                # todo healthy salvo asterisk y tunnel, que no se levantan todavía
curl -s localhost:8011/health
```

Login en `http://<IP LAN>:8011` con un admin existente. No usar `make up` en esta fase: levanta
también Asterisk.

## 6. Red y router (usuario)

Todo hacia la IP de la LAN del server (hoy `192.168.1.99`, reserva DHCP). Esta es la lista completa
y vigente; README, `.env.example` y otros docs remiten acá.

| Puerto | Para qué | ¿Reenviar? |
|---|---|---|
| UDP 10000–10199 | RTP de Asterisk: audio de Anura, WhatsApp y los teléfonos IP (`ASTERISK_RTP_START/END`) | **sí** |
| TCP 5061 | SIP/TLS de Meta, llamadas de WhatsApp (`WA_SIP_PORT`) | **sí** |
| TCP 5062 | SIP/TLS de los teléfonos IP del equipo (`PHONES_SIP_PORT`) | **sí** |
| UDP 7882 | WebRTC de LiveKit: demo de la landing | **sí** |
| TCP 7881 | WebRTC de LiveKit por TCP (respaldo) | **sí** |
| UDP 5080 | SIP LiveKit ↔ Asterisk. Solo con LiveKit Cloud; abierto, permite fraude telefónico | no |
| UDP 5081 | SIP de Anura: entra por el agujero que abre el REGISTER | no |
| UDP/TCP 5060, UDP 20000–20199 | `livekit-sip`, tramo local | no |
| TCP 7880, TCP 8011 | LiveKit y app: salen por el túnel de Cloudflare | no |
| TCP 8100 | Proxy de inferencia: entrada por la LAN (desarrollo, modo remoto); desde una IP pública da 403 | no |
| 5432, 6380, 8101–8103 | solo localhost | no |

- **SIP ALG apagado** en el router.
- Salida que tiene que estar permitida: UDP 55090 a `ANURA_DOMAIN` (registro), RTP hacia las redes
  de Anura (`asterisk/conf/pjsip.conf`, `identify`), 443 para cloudflared, Let's Encrypt y api.ipify.org.
- Si se prende `ufw` en el host, abrir lo mismo.
- PENDIENTE (usuario): modelo del router (hoy "Huawei de Telecom"), URL del panel, dónde están la
  reserva DHCP y los reenvíos, si el SIP ALG está apagado, y si la IP fija es de plan residencial o
  de empresa.

## 7. Servicios externos

| Servicio | ¿Cambia al mudar con la misma IP pública? | ¿Y si cambia la IP pública? | Quién |
|---|---|---|---|
| Túnel `atentina-demo` (ID `16331de8-fb8c-4287-9563-5abd44d6ab3d`, ingress remoto: `api.` `^/api/v1/demo/` → `localhost:8011`, `rtc.` → `localhost:7880`, `wa.` `^/wa/webhook` → `localhost:8011`, `app.` → `localhost:8011`) | no: el mismo `CLOUDFLARE_TUNNEL_TOKEN` registra el conector nuevo. **Parar el del viejo antes** | no | agente |
| DNS `atentina.com.ar`: registro A `sip` (DNS only) | no | sí: A `sip` → IP nueva. Verificar `dig +short sip.atentina.com.ar @1.1.1.1` | usuario |
| DNS: CNAME del túnel, Render, Resend, Email Routing, DMARC, Search Console | no | no | — |
| Meta: webhook (`https://wa.atentina.com.ar/wa/webhook`) y Calling (`sip.atentina.com.ar:5061`) | no: van por hostname | no, mientras el hostname no cambie | — |
| Anura: terminal con la que se registra Asterisk | no: el registro es saliente. **Parar el Asterisk viejo antes** | confirmar si Anura tiene la IP habilitada o filtrada | usuario |
| Render (landing), Turnstile, Resend, GA, Search Console | no dependen del server | no | — |
| GitHub | clave SSH del host nuevo | — | usuario |
| ntfy (`ALERT_NTFY_TOPIC`) | activo; el tema va en el `.env` | no | — |
| healthchecks.io | pendiente de alta | — | usuario |

Si cambia la IP pública, además: `LIVEKIT_NODE_IP` y `PUBLIC_HOST` en `.env` (Asterisk la detecta
solo si `ASTERISK_PUBLIC_ADDRESS` está vacío).

Detalle de cada alta: [`features/LANDING.md`](features/LANDING.md) (Cloudflare, Render, Turnstile, Resend, túnel),
[`features/WHATSAPP.md`](features/WHATSAPP.md) (Meta, SIP), [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md) 4 (Anura).

## 8. systemd y cron

### 8.1 systemd

Precondiciones de `sudo deploy/install.sh --sin-cron` (el cron va después del corte, 8.2; graba en las unidades la ruta y el dueño del repo):
repo en su ruta final, `.env` completo con `COMPOSE_FILE`, checkpoint en `TTS_FT_CKPT`, imágenes
construidas (`deploy/boot.sh` no hace build) y usuario en el grupo `docker`. Instala
`atentina-stack` (compose, túnel, trunks SIP y calentamiento del TTS en el arranque).
Verificar: `systemctl is-enabled atentina-stack`.

### 8.1.1 Monitoreo ([`OBSERVABILIDAD.md`](OBSERVABILIDAD.md), sección 5)

`make monitoring-host-install` (sudo: `smartmontools`, `lm-sensors` y el colector `atentina-hostmon`)
y `make up-monitoring`. Precondiciones: la subred `10.250.250.0/24` libre en el host nuevo (si no,
cambiarla en `docker-compose.monitoring.yml` y en `deploy/monitoring/render.py`) y `ALERT_NTFY_TOPIC`
en `.env`. Con los dos servers a la vez, `MONITORING_HOST` en `.env` distingue uno del otro en la
pantalla Sistema. La historia de métricas no se migra (volumen `prometheus_data`).

### 8.1.2 fail2ban (teléfonos IP)

`sudo deploy/fail2ban/install-host.sh`: instala fail2ban con el jail `asterisk-telefonos`, que banea por IP las
claves SIP erradas contra los teléfonos IP (5062/tcp, [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md) §7), y toma
`RECORDINGS_DIR` de `.env` para el log de seguridad de Asterisk. Precondición: Asterisk arrancado, que crea
`line-spool/security.log`. Verificar: `fail2ban-client status asterisk-telefonos` (jail activo, `Total banned`).

### 8.2 Cron del usuario

Instalarlo después del corte (antes, el chequeo marca falta de Asterisk y túnel, y el backup
respalda una base que todavía se va a reemplazar): `make cron-install`. Toma `deploy/crontab` con
la ruta del repo, crea `~/atentina-ops` y `~/atentina-backups`, y reemplaza solo el bloque de
Atentina del crontab (el resto queda igual). Backups a las 00:00 y 12:00, chequeo cada 2 min, trunks SIP
cada 5 min, certificado a las 04:15.

`sip-cert-renew.sh` necesita `CLOUDFLARE_DNS_API_TOKEN` y `WA_SIP_PASSWORD` en `.env`. Sin esa línea,
el certificado de `sip.atentina.com.ar` vence (el actual, el 4-ene-2027; renovarlo sin el cron:
`scripts/ops/sip-cert-renew.sh`) y Meta deja de entregar las
llamadas de WhatsApp. Verificar a mano una vez: `scripts/ops/backup.sh` (dice "backup ok") y
`scripts/ops/healthcheck.sh; echo $?` (0, después del corte).

## 9. Corte y pruebas de punta a punta

Ventana: avisar, elegir un horario sin campañas; 15–30 min sin servicio.

1. **En el viejo:** `docker compose stop asterisk app agent` (y `docker compose --profile wa-qr-gw --profile wa-qr-calls stop wa-qr-gw wa-qr-media` si
   corren; antes, `make wa-qr-calls-active`) y `docker compose -f docker-compose.tunnel.yml stop tunnel`. Asterisk se desregistra de Anura y
   cloudflared deja el túnel. `sudo systemctl disable atentina-stack` para que no vuelvan si se reinicia. El VPS del
   sidecar de WhatsApp por QR queda como está: lo alcanza el gw del server nuevo.
2. **Dump final en el viejo:** `scripts/ops/backup.sh`; copiar el `.sql.gz` nuevo al nuevo.
3. **En el nuevo:** volver a restaurar la base con ese dump (4.2, con el volumen recreado) y
   `make livekit-sip`.
4. **Router (usuario):** reserva DHCP y reenvíos de la sección 6 hacia el nuevo. Si el nuevo toma
   `192.168.1.99`, revisar `LIVEKIT_URL` y `LIVEKIT_LOCAL_NODE_IP` del `.env` y `make up`.
5. **DNS (usuario), solo si cambió la IP pública:** A `sip` → IP nueva; `make sip-cert`.
6. **En el nuevo:** `make up` (levanta todo, incluido Asterisk, y recrea los trunks), `make up-tunnel`
   y `sudo systemctl enable atentina-stack`.
7. **Cron** (8.2) y en el viejo sacar el bloque de Atentina del crontab (`crontab -e`, entre `# >>> atentina` y `# <<< atentina`), para que no corra el chequeo ni
   la renovación del certificado contra un stack parado.

Pruebas (todas tienen que dar lo esperado antes de dar el corte por bueno):

| # | Prueba | Esperado |
|---|---|---|
| 1 | `nvidia-smi --query-gpu=index,memory.used --format=csv` | GPU 0 ~21–22,7 GB, GPU 1 ~15,7–16 GB |
| 2 | `make ps` y `make health` | todo `healthy`/OK |
| 3 | `make pbx-status` | `anura/sip:...:55090 Registered` |
| 4 | `docker compose exec asterisk asterisk -rx 'pjsip show transports'` | `transport-anura` udp 5081, `transport-livekit` udp 5080, `transport-whatsapp` tls 5061, `transport-telefonos` tls 5062 |
| 5 | `make logs S=asterisk \| grep 'Asterisk: SIP'` | la IP pública correcta, `tls/5061 (WhatsApp, sip.atentina.com.ar)` y `tls/5062 (telefonos IP, sip.atentina.com.ar)` |
| 6 | `lk sip inbound list`, `lk sip dispatch list`, `lk sip outbound list` con `--url http://127.0.0.1:7880 --api-key … --api-secret …` (de `.env`) | `anura-asterisk-inbound` con los números de `phone_numbers`, `anura-asterisk-dispatch`, `anura-asterisk-outbound` → `127.0.0.1:5080` |
| 7 | Entrante: llamar a cada número de `phone_numbers` desde un celular | `make logs S=asterisk`: "Entrante de Anura: … -> +54…"; atiende el agente de cada número |
| 8 | Saliente desde la UI a un celular propio | "Saliente a Anura: <10 dígitos> (caller ID …)" y audio en los dos sentidos |
| 9 | Durante una llamada: `make pbx-cli` → `pjsip show channelstats` | paquetes recibidos > 0 en las dos patas |
| 10 | `curl -sI https://app.atentina.com.ar/health` | 200, con `strict-transport-security` y `content-security-policy` |
| 11 | `curl -s -o /dev/null -w '%{http_code}' 'https://wa.atentina.com.ar/wa/webhook?hub.mode=subscribe&hub.verify_token=x&hub.challenge=1'` | 403 (llega y rechaza el token) |
| 12 | Desde fuera de la LAN: `openssl s_client -connect sip.atentina.com.ar:5061 -tls1_2` | certificado válido de `sip.atentina.com.ar` |
| 13 | Desde fuera de la LAN: `openssl s_client -connect sip.atentina.com.ar:5062 -tls1_2` | certificado válido de `sip.atentina.com.ar` |
| 14 | Un teléfono IP del equipo registrado: `docker compose exec asterisk asterisk -rx 'pjsip show contacts'` y una derivación desde el panel | el contacto `tel…` en `Avail`; suena en el teléfono y atiende |
| 15 | Llamada de WhatsApp al +54 9 351 700-2592 desde un WhatsApp personal | "Entrante de WhatsApp" en el log de Asterisk; atiende `atentina_comercial` |
| 16 | Mensaje de WhatsApp al mismo número | responde el agente |
| 17 | Demo de la landing desde un celular con datos móviles | conecta y se escucha (UDP 7882 y la IP pública) |
| 18 | `scripts/ops/healthcheck.sh; echo $?` y `tail ~/atentina-ops/health.log` | 0 / ok |
| 19 | Reiniciar el host una vez y repetir 1–8 y 13–14 | `atentina-stack` deja todo arriba (`journalctl -u atentina-stack`) |
| 20 | Test de capacidad `base` ([`capacity/README.md`](capacity/README.md)) | cambio de hardware → registrar `CAP-NNN` |

### Vuelta atrás

Mientras el viejo no se borre:
1. En el nuevo: `make stop S="asterisk app agent"` y `docker compose -f docker-compose.tunnel.yml stop tunnel`.
2. Router: reserva y reenvíos de vuelta al viejo (usuario). DNS `sip`, si se había cambiado.
3. En el viejo: `make start S="asterisk app agent"`,
   `docker compose -f docker-compose.tunnel.yml start tunnel` y `sudo systemctl enable atentina-stack`.
4. Las conversaciones creadas en el nuevo se pierden, salvo que se haga un dump y se restaure en el viejo.
   Si el nuevo corre un código con migraciones que el viejo no tiene, el dump se restaura después de bajar
   la base del nuevo a la revisión del viejo (`make migrate-down REV=<revisión del viejo>`, en el nuevo).

Dejar el viejo apagado (no borrado) al menos 30 días, con `atentina-stack` deshabilitado.

## 10. Trampas conocidas

- **Checkpoint en el backup:** restaurarlo en la ruta de `TTS_FT_CKPT` (4.1); un backup viejo puede
  tenerlo como `tts/lr2e-6-checkpoint-epoch-2`, sin `multi41`.
- **`vllm/vllm-openai:latest` sin fijar** (5.1). Con vllm-omni ya pasó que `latest` no arrancaba.
- **Redis de LiveKit sin persistencia:** después de cada reinicio, `make livekit-sip` (lo hacen
  `make up`, `deploy/boot.sh` y el cron cada 5 min); si no, las entrantes dan 486 `flood`.
- **El seed no pisa el ruteo** de un número existente, pero en una base vacía rutea `ANURA_DID` a
  `WORKFLOW_ID` (4.2).
- **`make db-reset`** borra `$(notdir $(CURDIR))_postgres_data`: depende del nombre del directorio.

## 11. Checklist final

- [ ] `git status` limpio en el viejo y todo pusheado (sección 1)
- [ ] Host: Ubuntu 24.04, zona horaria, driver 580, Docker + grupo, toolkit, paquetes (2)
- [ ] Repo en `~/voice-as-a-service`; `.env` revisado con diff enmascarado (3)
- [ ] Checkpoint con sha256 correcto (y los pesos de Gemma, si se usa); base restaurada en la última migración (0041); certificado SIP (4)
- [ ] Imagen de vLLM por digest; inferencia con smoke test (5)
- [ ] Router: reserva DHCP, 4 reenvíos, SIP ALG apagado (6)
- [ ] Viejo: Asterisk y túnel parados, `atentina-stack` deshabilitado (9)
- [ ] systemd instalado, `atentina-stack` habilitado después del corte y probado con un reinicio; cron con las 3 líneas (8)
- [ ] fail2ban con el jail `asterisk-telefonos` activo (8.1.2)
- [ ] Pruebas 1–17 en verde; CAP-NNN registrado (9)
- [ ] Copia externa a R2 activa en el nuevo (mismas `BACKUP_R2_*` y `deploy/backup-key.asc`): `make backup` dice `externo: s3://…`

## 12. Pendientes

Lo que hace falta para que la migración sea posible sin el viejo, reproducible y re-desplegable.
Datos del usuario **(usuario)** y cambios al repo, sin duplicados:

1. **Copia externa del backup (usuario):** guardar en el gestor de claves la llave privada de `make backup-key`
   y las claves de R2 (bucket `atentina-backups`), que no se pueden recuperar del server. El bucket y el token ya
   están creados; falta deployar la rama y correr `make cron-install`.
2. **Router (usuario):** modelo (hoy "Huawei de Telecom"), URL del panel, dónde están la reserva DHCP y los
   reenvíos, estado del SIP ALG, y si la IP fija es de plan residencial o de empresa.
3. **Anura (usuario):** cuenta dueña de los números y terminal que usa Asterisk; DIDs con su plan de
   llamada y cómo llega el 0800 en la Request-URI; si tiene registrada o filtrada la IP pública; canales
   contratados (10); qué pasa con dos registros de la misma terminal.
4. **Meta (usuario):** nombre y rol del system user, activos asignados, permisos y vencimiento de
   `WA_ACCESS_TOKEN`; WABA de cada número.
5. **Cloudflare (usuario):** email de la cuenta, modo SSL/TLS, lista de API tokens (nombre y permisos, sin el
   valor), registrador y vencimiento de los dos dominios.
6. **Cuentas (usuario):** quién tiene acceso a cada panel (Cloudflare, Render y su rama, Meta, Resend, Anura,
   GA, LiveKit Cloud de respaldo) y dónde están las credenciales.
7. **Versiones fijas.** `vllm/vllm-openai` por digest en `docker-compose.yml` y `stt/Dockerfile` (5.1);
   `asterisk=… asterisk-srtp=…` en el `apk` de `asterisk/Dockerfile`; tag menor en `postgres`, `nginx` y
   `redis`; lock de las dependencias transitivas de Python (`openai>=1.40` está abierta). Cambiar la
   versión de vLLM es un cambio de config: CAP.
8. **Nada atado al host.** `name: voice-as-a-service` en el compose (hoy sale del nombre del directorio,
   3.1); `MODELS_DIR` en `.env` en lugar de `/home/laureano/Models` en el override de Gemma;
   `docker compose exec` en lugar de `voice-as-a-service-<svc>-1` en `healthcheck.sh`,
   `sip-cert-renew.sh` y `make db-reset`.
9. **Host en un script.** `deploy/host-setup.sh` idempotente con la sección 2 (driver, Docker y grupo,
   toolkit, zona horaria, paquetes) y el chequeo de qué índice de GPU dibuja el escritorio.
10. **Artefactos pesados.** `make fetch-models`: Qwen3.5-9B y Parakeet de Hugging Face (Gemma, con su revisión fijada, si se usa),
    checkpoint del TTS de R2 (`make backup-fetch TTS=1`) o del viejo por `rsync`, con el sha256 de 4.1 y 4.4.
11. **Restauración en un comando.** `make restore DIR=scratch/restore/<STAMP>`: `db` vacío, dump,
    `migrate`, `storage/`, certificado y `livekit-sip`, en el orden de 4.2 (el dump antes del seed).
12. **Deploy por versión.** Release = tag de git pusheado; `make deploy REF=<tag>` (árbol limpio,
    `make calls-active`, dump previo, build con el tag, `make migrate`, recrear solo lo que cambió,
    `make health`, un pedido al TTS con voz y una línea en `~/atentina-ops/deploys.log`) y `make rollback`
    (imagen del tag anterior y, si la migración no vuelve, el dump previo).
13. **CI.** GitHub Actions con `make test` (sin LLM) y `make web-check` en cada push y tag.
14. **Ensayo.** Migración completa a una máquina o disco de prueba, desde R2, sin Asterisk ni túnel
    (fases 2–5), cronometrada; anotar acá lo que falle.
