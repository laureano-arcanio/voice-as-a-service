#!/bin/sh
# Arma wg0 como root, renderiza la configuración de nginx según el rol y deja nginx como usuario nginx
# (docs/features/WHATSAPP_QR.md, sección Túnel). Si no puede armar wg0 (clave, endpoint, módulo del kernel,
# forwarding), sirve 503 en 127.0.0.1:8099/health y reintenta cada 30 s sin salir. Nunca imprime claves.
set -u

ROLE="${WA_QR_GW_ROLE:-}"
PRIV="${WA_QR_GW_PRIVATE_KEY:-}"
PEER_PUB="${WA_QR_GW_PEER_PUBLIC_KEY:-}"
ENDPOINT="${WA_QR_GW_PEER_ENDPOINT:-}"
LISTEN_PORT="${WA_QR_GW_LISTEN_PORT:-51820}"
ADDR_SERVER2="${WA_QR_GW_ADDR_SERVER2:-10.77.0.1}"
ADDR_VPS="${WA_QR_GW_ADDR_VPS:-10.77.0.2}"
AUDIO_MAX="${WA_AUDIO_MAX_BYTES:-4194304}"
MEDIA_MAX="${WA_QR_MEDIA_MAX_BYTES:-16777216}"

CONF=/run/nginx.conf
KEY_FILE=/run/wg.key
STATE_FILE=/run/gw.state
REASON_FILE=/run/gw.reason
TEMPLATES=/etc/waqr-gw

REASON=""
OWN_ADDR=""
PEER_ADDR=""
BODY_MAX=0

log() { echo "[waqr-gw] $*" >&2; }

is_ipv4() {
    local ip="$1" o oldifs
    case "$ip" in ""|*[!0-9.]*|.*|*.|*..*) return 1 ;; esac
    oldifs=$IFS; IFS=.; set -- $ip; IFS=$oldifs
    [ "$#" -eq 4 ] || return 1
    for o in "$@"; do
        case "$o" in ""|0?*) return 1 ;; esac
        case "$o" in *[!0-9]*) return 1 ;; esac
        [ "${#o}" -le 3 ] || return 1
        [ "$o" -le 255 ] || return 1
    done
    return 0
}

is_port() {
    case "$1" in ""|*[!0-9]*) return 1 ;; esac
    [ "${#1}" -le 5 ] || return 1
    [ "$1" -ge 1 ] && [ "$1" -le 65535 ]
}

is_key() {
    case "$1" in ""|*[!A-Za-z0-9+/=]*) return 1 ;; esac
    [ "${#1}" -eq 44 ] || return 1
    printf '%s' "$1" | wg pubkey >/dev/null 2>&1
}

validate_config() {
    case "$ROLE" in server2|vps) ;; *) REASON="rol_invalido"; return 1 ;; esac
    is_key "$PRIV" || { REASON="clave_privada_invalida"; return 1; }
    is_key "$PEER_PUB" || { REASON="clave_publica_invalida"; return 1; }
    if [ -n "$ENDPOINT" ]; then
        case "$ENDPOINT" in *:*) ;; *) REASON="endpoint_invalido"; return 1 ;; esac
        is_ipv4 "${ENDPOINT%:*}" && is_port "${ENDPOINT##*:}" || { REASON="endpoint_invalido"; return 1; }
    fi
    is_ipv4 "$ADDR_SERVER2" || { REASON="direccion_invalida"; return 1; }
    is_ipv4 "$ADDR_VPS" || { REASON="direccion_invalida"; return 1; }
    is_port "$LISTEN_PORT" || { REASON="puerto_invalido"; return 1; }
    case "$AUDIO_MAX" in ""|*[!0-9]*) REASON="audio_max_invalido"; return 1 ;; esac
    [ "${#AUDIO_MAX}" -le 9 ] && [ "$AUDIO_MAX" -ge 1 ] || { REASON="audio_max_invalido"; return 1; }
    case "$MEDIA_MAX" in ""|*[!0-9]*) REASON="media_max_invalido"; return 1 ;; esac
    [ "${#MEDIA_MAX}" -le 9 ] && [ "$MEDIA_MAX" -ge 1 ] || { REASON="media_max_invalido"; return 1; }
    if [ "$ROLE" = server2 ]; then
        OWN_ADDR="$ADDR_SERVER2"; PEER_ADDR="$ADDR_VPS"
    else
        OWN_ADDR="$ADDR_VPS"; PEER_ADDR="$ADDR_SERVER2"
    fi
    [ "$OWN_ADDR" != "$PEER_ADDR" ] || { REASON="direccion_invalida"; return 1; }
    if [ "$AUDIO_MAX" -ge "$MEDIA_MAX" ]; then
        BODY_MAX=$((AUDIO_MAX + 1048576))
    else
        BODY_MAX=$((MEDIA_MAX + 1048576))
    fi
    REASON=""
    return 0
}

wg_ready() {
    ip link show dev wg0 2>/dev/null | grep -qE '[,<]UP[,>]'
}

# El netns hereda ip_forward del host: se intenta forzar a 0; si sigue en 1 no se arma wg0.
ensure_forwarding() {
    (echo 0 > /proc/sys/net/ipv4/ip_forward) 2>/dev/null || true
    (echo 0 > /proc/sys/net/ipv4/conf/all/forwarding) 2>/dev/null || true
    [ "$(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null)" = 0 ] &&
        [ "$(cat /proc/sys/net/ipv4/conf/all/forwarding 2>/dev/null)" = 0 ]
}

build_wg() {
    validate_config || return 1
    wg_ready && return 0
    ip link show dev wg0 >/dev/null 2>&1 && ip link del dev wg0 >/dev/null 2>&1
    if ! ensure_forwarding; then
        REASON="forwarding_activo"
        return 1
    fi
    (umask 077; printf '%s' "$PRIV" > "$KEY_FILE") || { REASON="clave_no_escrita"; return 1; }
    chmod 600 "$KEY_FILE" 2>/dev/null || true
    err=""
    if ! err="$(ip link add dev wg0 type wireguard 2>&1)"; then
        rm -f "$KEY_FILE"
        case "$err" in
            *"not supported"*|*"No such file"*) REASON="modulo_wireguard" ;;
            *) REASON="wg_interfaz" ;;
        esac
        return 1
    fi
    if ! ip address add "${OWN_ADDR}/32" dev wg0 >/dev/null 2>&1; then
        rm -f "$KEY_FILE"; ip link del dev wg0 >/dev/null 2>&1; REASON="wg_direccion"; return 1
    fi
    if [ -n "$ENDPOINT" ]; then
        wg set wg0 private-key "$KEY_FILE" listen-port "$LISTEN_PORT" \
            peer "$PEER_PUB" allowed-ips "${PEER_ADDR}/32" \
            endpoint "$ENDPOINT" persistent-keepalive 25 >/dev/null 2>&1 || {
            rm -f "$KEY_FILE"; ip link del dev wg0 >/dev/null 2>&1; REASON="wg_config"; return 1;
        }
    else
        wg set wg0 private-key "$KEY_FILE" listen-port "$LISTEN_PORT" \
            peer "$PEER_PUB" allowed-ips "${PEER_ADDR}/32" >/dev/null 2>&1 || {
            rm -f "$KEY_FILE"; ip link del dev wg0 >/dev/null 2>&1; REASON="wg_config"; return 1;
        }
    fi
    rm -f "$KEY_FILE"
    if ! ip link set up dev wg0 >/dev/null 2>&1; then
        ip link del dev wg0 >/dev/null 2>&1; REASON="wg_up"; return 1
    fi
    if ! ip route add "${PEER_ADDR}/32" dev wg0 >/dev/null 2>&1; then
        ip link del dev wg0 >/dev/null 2>&1; REASON="wg_ruta"; return 1
    fi
    if ! ensure_forwarding; then
        ip link del dev wg0 >/dev/null 2>&1; REASON="forwarding_activo"; return 1
    fi
    return 0
}

render_full() {
    sed -e "s/__ADDR_SERVER2__/$ADDR_SERVER2/g" \
        -e "s/__ADDR_VPS__/$ADDR_VPS/g" \
        -e "s/__BODY_MAX__/$BODY_MAX/g" \
        "$TEMPLATES/nginx-$ROLE.conf.tmpl" > "$CONF.new" || return 1
    chmod 644 "$CONF.new"
    mv "$CONF.new" "$CONF"
}

render_minimal() {
    cat > "$CONF.new" <<NGINX
pid /run/nginx/nginx.pid;
error_log stderr warn;
worker_processes 1;
events { worker_connections 64; }
http {
    default_type application/json;
    server_tokens off;
    access_log off;
    server {
        listen 127.0.0.1:8099;
        location = /health {
            return 503 '{"status":"unavailable","reason":"$1"}';
        }
        location / { return 404; }
    }
}
NGINX
    chmod 644 "$CONF.new"
    mv "$CONF.new" "$CONF"
}

write_state() {
    echo "$1" > "$STATE_FILE"
    echo "${2:-}" > "$REASON_FILE"
}

reload_nginx() {
    su-exec nginx:nginx nginx -c "$CONF" -s reload >/dev/null 2>&1 || log "no se pudo recargar nginx"
}

prepare_dirs() {
    # Sin CAP_CHOWN (cap_drop ALL): se crean y abren por modo los dirs que nginx (uid 101) escribe en tmpfs.
    mkdir -p /run/nginx /var/lib/nginx/logs \
        /var/lib/nginx/tmp/client_body /var/lib/nginx/tmp/proxy \
        /var/lib/nginx/tmp/fastcgi /var/lib/nginx/tmp/uwsgi /var/lib/nginx/tmp/scgi \
        /var/lib/nginx/client_body_temp /var/lib/nginx/proxy_temp 2>/dev/null || true
    chmod 777 /run/nginx /var/lib/nginx /var/lib/nginx/logs /var/lib/nginx/tmp 2>/dev/null || true
    chmod 777 /var/lib/nginx/tmp/* /var/lib/nginx/client_body_temp /var/lib/nginx/proxy_temp 2>/dev/null || true
    chmod 1777 /tmp 2>/dev/null || true
}

# Reintento cada 30 s mientras nginx (como PID 1) sirve el 503 o la configuración completa.
watch_loop() {
    while :; do
        sleep 30
        state="$(cat "$STATE_FILE" 2>/dev/null || true)"
        reason="$(cat "$REASON_FILE" 2>/dev/null || true)"
        if [ "$state" = full ] && wg_ready; then
            continue
        fi
        if build_wg; then
            if [ "$state" = full ]; then
                log "wg0 recuperada; health 200"
                continue
            fi
            if render_full; then
                write_state full ""
                log "wg0 lista; health 200"
                reload_nginx
            else
                REASON="plantilla"
                render_minimal "$REASON"
                write_state minimal "$REASON"
                log "sin wg0 motivo=plantilla; health 503 y reintento cada 30 s"
                reload_nginx
            fi
        else
            if [ "$state" != minimal ] || [ "$reason" != "$REASON" ]; then
                render_minimal "$REASON"
                write_state minimal "$REASON"
                log "sin wg0 motivo=$REASON; health 503 y reintento cada 30 s"
                reload_nginx
            fi
        fi
    done
}

if [ "${1:-}" = "--watch" ]; then
    watch_loop
    exit 0
fi

prepare_dirs
if build_wg && render_full; then
    write_state full ""
    log "listo rol=$ROLE wg0=$OWN_ADDR"
else
    [ -n "$REASON" ] || REASON="plantilla"
    render_minimal "$REASON"
    write_state minimal "$REASON"
    log "sin wg0 motivo=$REASON; health 503 y reintento cada 30 s"
fi
"$0" --watch &
# El watcher ya tiene su copia; nginx (PID 1) no debe heredar la clave privada en su entorno.
unset WA_QR_GW_PRIVATE_KEY PRIV
exec su-exec nginx:nginx nginx -c "$CONF" -g 'daemon off;'
