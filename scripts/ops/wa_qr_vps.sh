#!/usr/bin/env bash
# Operación del stack de WhatsApp por QR en el VPS (docs/features/WHATSAPP_QR.md, sección Alta del VPS).
# Uso: wa_qr_vps.sh <deploy|status|down|tunnel> <archivo-env>
# El archivo-env es el .env de server2 (.env) o el de desarrollo (.env.dev): de ahí salen WA_QR_VPS_SSH y
# WA_QR_VPS_SSH_KEY (default ~/.ssh/id_ed25519_waqr_vps). Nunca imprime claves, token ni DSN con contraseña.
set -euo pipefail
cd "$(dirname "$0")/../.."

usage() { echo "Uso: $0 <deploy|status|down|tunnel> <archivo-env>" >&2; exit 2; }
[ "$#" -eq 2 ] || usage
mode="$1"
env_file="$2"
case "$mode" in deploy|status|down|tunnel) ;; *) usage ;; esac
[ -f "$env_file" ] || { echo "Falta el archivo de entorno $env_file" >&2; exit 1; }

env_get() { grep -E "^$1=" "$env_file" | tail -1 | cut -d= -f2- || true; }

vps_ssh="${WA_QR_VPS_SSH:-$(env_get WA_QR_VPS_SSH)}"
[ -n "$vps_ssh" ] || { echo "Falta WA_QR_VPS_SSH en $env_file (usuario@IP del VPS; docs/features/WHATSAPP_QR.md)" >&2; exit 1; }
ssh_key="${WA_QR_VPS_SSH_KEY:-$(env_get WA_QR_VPS_SSH_KEY)}"
ssh_key="${ssh_key:-~/.ssh/id_ed25519_waqr_vps}"
case "$ssh_key" in
    "~"|"~/"*) ssh_key="$HOME/${ssh_key#\~/}" ;;
esac
[ -r "$ssh_key" ] || { echo "No se puede leer la clave SSH $ssh_key (WA_QR_VPS_SSH_KEY)" >&2; exit 1; }

SSH=(ssh -i "$ssh_key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 "$vps_ssh")
remote() { "${SSH[@]}" "$@"; }

# Compose local para leer el gw de este host (solo lo usa tunnel). En .env.dev es el stack de desarrollo.
if [ -n "${WA_QR_LOCAL_COMPOSE:-}" ]; then
    read -r -a LOCAL_COMPOSE <<<"$WA_QR_LOCAL_COMPOSE"
elif [[ "$env_file" == *.env.dev ]]; then
    LOCAL_COMPOSE=(docker compose --env-file "$env_file" -f docker-compose.dev.yml)
else
    LOCAL_COMPOSE=(docker compose)
fi

check_ssh() {
    remote true 2>/dev/null || { echo "No se pudo entrar al VPS ($vps_ssh) por SSH con $ssh_key" >&2; exit 1; }
}

check_remote_env() {
    local state
    state="$(remote 'if ! command -v docker >/dev/null 2>&1; then echo sin-docker;
        elif ! docker info >/dev/null 2>&1; then echo sin-docker-permiso;
        elif ! docker compose version >/dev/null 2>&1; then echo sin-compose;
        else echo ok; fi')" || { echo "No se pudo consultar Docker en el VPS ($vps_ssh)" >&2; exit 1; }
    case "$state" in
        ok) ;;
        sin-docker)
            echo "El VPS no tiene Docker: instalar docker.io y docker-compose-v2 (docs/features/WHATSAPP_QR.md, Alta del VPS)" >&2
            exit 1 ;;
        sin-docker-permiso)
            echo "El VPS tiene Docker pero $vps_ssh no puede usarlo: sumar el usuario al grupo docker y entrar por una sesión SSH nueva (docs/features/WHATSAPP_QR.md, Alta del VPS)" >&2
            exit 1 ;;
        sin-compose)
            echo "El VPS no tiene docker compose (paquete docker-compose-v2; docs/features/WHATSAPP_QR.md, Alta del VPS)" >&2
            exit 1 ;;
        *)
            echo "No se pudo verificar Docker en el VPS: $state" >&2; exit 1 ;;
    esac
    if ! remote 'test -f ~/waqr/.env'; then
        echo "Falta ~/waqr/.env en el VPS: crearlo a mano desde .env.example (permisos 0600) y completarlo (docs/features/WHATSAPP_QR.md, Alta del VPS)" >&2
        exit 1
    fi
    local perms
    perms="$(remote 'stat -c %a ~/waqr/.env 2>/dev/null || true')"
    if [ "$perms" != 600 ]; then
        echo "~/waqr/.env en el VPS tiene permisos ${perms:-desconocidos}: tiene que ser 0600 (chmod 600 ~/waqr/.env)" >&2
        exit 1
    fi
}

do_deploy() {
    check_ssh
    check_remote_env

    echo "Construyendo waqr-gw y waqr-sidecar"
    docker build -t waqr-gw deploy/wa-qr-gw >/dev/null
    docker build -t waqr-sidecar wa-qr >/dev/null

    echo "Enviando imágenes waqr-gw y waqr-sidecar al VPS"
    docker save waqr-gw waqr-sidecar | remote 'docker load'

    echo "Copiando deploy/wa-qr-vps/{docker-compose.yml,Makefile,.env.example} a ~/waqr/"
    tar -C deploy/wa-qr-vps -cf - docker-compose.yml Makefile .env.example \
        | remote 'mkdir -p ~/waqr && tar -C ~/waqr -xf -'

    echo "Levantando el stack en el VPS (~/waqr: make up)"
    remote 'cd ~/waqr && make up'
    echo "Listo: stack de WhatsApp por QR desplegado en el VPS. Chequear el túnel con make wa-qr-tunnel-status"
}

do_status() {
    check_ssh
    remote 'test -d ~/waqr' || { echo "No existe ~/waqr en el VPS: falta desplegar (make wa-qr-vps-deploy)" >&2; exit 1; }
    remote 'cd ~/waqr && make ps'
}

do_down() {
    check_ssh
    remote 'test -d ~/waqr' || { echo "No existe ~/waqr en el VPS: no hay nada que bajar" >&2; exit 1; }
    remote 'cd ~/waqr && make down'
}

do_tunnel() {
    local rc=0 local_gw ts now age body err

    local_gw="$("${LOCAL_COMPOSE[@]}" --profile wa-qr-gw ps -q wa-qr-gw 2>/dev/null | head -1 || true)"
    if [ -z "$local_gw" ]; then
        echo "FALLA: el gw local wa-qr-gw no está corriendo (make up-wa-qr-gw o el gw de desarrollo)" >&2
        rc=1
    else
        ts="$(docker exec "$local_gw" wg show wg0 latest-handshakes 2>/dev/null | awk '{print $2}' | sort -n | tail -1 || true)"
        now="$(date +%s)"
        if [[ "$ts" =~ ^[0-9]+$ ]] && (( ts > 0 )); then
            age=$(( now - ts ))
            if (( age <= 300 )); then
                echo "túnel: último handshake hace ${age} s"
            else
                echo "FALLA: último handshake hace ${age} s (más de 300 s)" >&2
                rc=1
            fi
        else
            echo "FALLA: el gw local no tiene handshake con el VPS" >&2
            rc=1
        fi

        body="$(docker exec "$local_gw" wget -T 5 -qO- http://127.0.0.1:8090/health 2>/dev/null || true)"
        if [[ "$body" == *'"status":"ok"'* ]]; then
            echo "health del sidecar por el túnel: ok"
        else
            echo "FALLA: el sidecar no responde /health por el túnel" >&2
            rc=1
        fi
    fi

    check_ssh
    if err="$(remote 'cid=$(docker ps -q --filter label=com.docker.compose.project=waqr --filter label=com.docker.compose.service=gw | head -1); [ -n "$cid" ] || { echo "el gw del VPS (proyecto waqr) no está corriendo"; exit 1; }; docker exec "$cid" nc -z -w 5 gw 5432' 2>&1)"; then
        echo "TCP al db por el túnel desde el VPS: ok"
    else
        echo "FALLA: sin TCP a la base desde el VPS (${err:-sin detalle})" >&2
        rc=1
    fi
    exit "$rc"
}

case "$mode" in
    deploy) do_deploy ;;
    status) do_status ;;
    down) do_down ;;
    tunnel) do_tunnel ;;
esac
