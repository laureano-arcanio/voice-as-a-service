#!/usr/bin/env bash
# Chequeo del servicio (cron cada 2 min, docs/INFRA.md). Avisa solo cuando cambia el
# estado (cae o vuelve), por ntfy (ALERT_NTFY_TOPIC en .env: tema secreto de https://ntfy.sh, se
# sigue con la app ntfy en el celular). Si HEALTHCHECKS_PING_URL está en .env, le avisa a un
# vigilante externo (ej. healthchecks.io) que este host está vivo: si el host o internet se caen,
# el aviso lo da él, porque este script ya no corre.
set -uo pipefail
cd "$(dirname "$0")/../.."

env_get() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }
STATE_DIR="${OPS_STATE_DIR:-$HOME/atentina-ops}"
mkdir -p "$STATE_DIR"
problems=()

# Contenedores del stack que no están corriendo (incluye el túnel, que va en otro compose).
expected="$(docker compose config --services 2>/dev/null) tunnel"
for svc in $expected; do
    [[ "$svc" == "migrate" ]] && continue          # corre una vez y termina
    state="$(docker inspect -f '{{.State.Status}}' "voice-as-a-service-$svc-1" 2>/dev/null || echo ausente)"
    [[ "$state" == "running" ]] || problems+=("$svc: $state")
done

# App local y, por el túnel, el dashboard y el webhook de WhatsApp (403 = llega y rechaza el token).
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1"; }
[[ "$(code http://127.0.0.1:8011/health)" == 200 ]] || problems+=("app local sin /health")
[[ "$(code https://app.atentina.com.ar/health)" == 200 ]] || problems+=("dashboard público sin /health")
[[ "$(code 'https://wa.atentina.com.ar/wa/webhook?hub.mode=subscribe&hub.verify_token=x&hub.challenge=1')" == 403 ]] \
    || problems+=("webhook de WhatsApp no responde")

# App de fichas Registros (perfil de compose, fuera de la lista de arriba). Sin la clave no se chequea.
registros_url="$(env_get REGISTROS_HEALTH_URL)"
if [[ -n "$registros_url" && "$(code "$registros_url")" != 200 ]]; then problems+=("Registros sin /health"); fi

# Gateway y túnel del sidecar de WhatsApp por QR (perfil wa-qr-gw, fuera de la lista de arriba). La clave
# activa el gw en este host. Sin imprimir claves ni DSN.
if [[ -n "$(env_get WA_QR_VPS_ENDPOINT)" ]]; then
    gw="voice-as-a-service-wa-qr-gw-1"
    gw_state="$(docker inspect -f '{{.State.Status}}' "$gw" 2>/dev/null || echo ausente)"
    if [[ "$gw_state" != running ]]; then
        problems+=("wa-qr-gw: $gw_state")
    else
        hs="$(docker exec "$gw" wg show wg0 latest-handshakes 2>/dev/null | awk '{print $2}' | sort -n | tail -1 || true)"
        if [[ ! "$hs" =~ ^[0-9]+$ ]] || (( hs == 0 )) || (( $(date +%s) - hs > 300 )); then
            problems+=("túnel de WhatsApp por QR sin handshake reciente")
        fi
        waqr_health="$(docker exec "$gw" wget -T 5 -qO- http://127.0.0.1:8090/health 2>/dev/null || true)"
        [[ "$waqr_health" == *'"status":"ok"'* ]] || problems+=("sidecar de WhatsApp por QR sin /health por el túnel")
    fi
fi

# Puente de las llamadas de WhatsApp por QR: solo se chequea con el interruptor prendido.
if [[ "$(env_get WA_QR_CALLS_ENABLED)" == true ]]; then
    media_state="$(docker inspect -f '{{.State.Status}}' voice-as-a-service-wa-qr-media-1 2>/dev/null || echo ausente)"
    [[ "$media_state" == running ]] || problems+=("wa-qr-media: $media_state")
fi

# Disco de datos (DATA_DISK en .env: audios y backups): si no está montado, los audios caen en el disco del sistema.
disk="$(env_get DATA_DISK)"
if [[ -n "$disk" ]]; then
    if ! mountpoint -q "$disk"; then problems+=("disco de datos $disk sin montar")
    elif (( $(df --output=pcent "$disk" | tail -1 | tr -dc 0-9) >= 90 )); then problems+=("disco de datos $disk al 90 %"); fi
fi

# Certificado que sirve Asterisk a Meta (llamadas de WhatsApp): renovarlo es sip-cert-renew.sh.
if [[ -n "$(env_get WA_SIP_PASSWORD)" ]]; then
    echo | timeout 5 openssl s_client -tls1_2 -connect 127.0.0.1:"$(env_get WA_SIP_PORT | grep . || echo 5061)" 2>/dev/null \
        | openssl x509 -noout -checkend $((14 * 86400)) >/dev/null 2>&1 \
        || problems+=("certificado SIP de WhatsApp vencido, por vencer (<14 días) o sin TLS en el 5061")
fi

# Backup completo (local y, si está configurado, el espejo a R2) en las últimas 14 h (backup.sh corre 00:00 y 12:00).
[[ -n "$(find "$STATE_DIR/backup.ok" -mmin -840 2>/dev/null)" ]] \
    || problems+=("sin backup completo en 14 h (~/atentina-ops/backup.log)")

status="ok"; detail="todo bien"
if ((${#problems[@]})); then status="falla"; detail="$(IFS='; '; echo "${problems[*]}")"; fi

last="$(cat "$STATE_DIR/health.state" 2>/dev/null || echo ok)"
echo "$status" > "$STATE_DIR/health.state"
echo "$(date '+%F %T') $status $detail" >> "$STATE_DIR/health.log"

topic="$(env_get ALERT_NTFY_TOPIC)"
if [[ -n "$topic" && ( "$status" != "$last" || ( "$status" == falla && -n "$(find "$STATE_DIR/health.state" -mmin +60 2>/dev/null)" ) ) ]]; then
    title="Atentina: $([[ $status == ok ]] && echo 'servicio normal' || echo 'FALLA')"
    curl -s -o /dev/null --max-time 10 -H "Title: $title" -H "Priority: $([[ $status == ok ]] && echo default || echo high)" \
        -d "$detail" "https://ntfy.sh/$topic"
fi

ping_url="$(env_get HEALTHCHECKS_PING_URL)"
if [[ -n "$ping_url" ]]; then
    curl -s -o /dev/null --max-time 10 "$ping_url$([[ $status == ok ]] || echo /fail)" --data-raw "$detail"
fi
[[ "$status" == ok ]]
