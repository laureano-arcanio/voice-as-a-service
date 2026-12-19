# Gateway WireGuard + nginx del sidecar wa-qr (docs/features/WHATSAPP_QR.md, sección Túnel).
# La misma imagen sirve a las dos puntas; el rol llega por WA_QR_GW_ROLE (server2|vps).
# Alpine fijada por digest: nginx con el módulo stream, wireguard-tools, iproute2 y su-exec.
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f

RUN apk add --no-cache \
        nginx \
        nginx-mod-stream \
        wireguard-tools \
        iproute2 \
        su-exec

COPY entrypoint.sh /entrypoint.sh
COPY nginx-server2.conf.tmpl nginx-vps.conf.tmpl /etc/waqr-gw/
RUN chmod 755 /entrypoint.sh

# El contenedor arranca como root (solo para armar wg0 y escribir la clave en tmpfs) y el entrypoint hace
# exec su-exec nginx. Necesita tmpfs escribibles en /run (config, pid, wg.key), /tmp y /var/lib/nginx;
# read_only: true es compatible. Caps: NET_ADMIN, SETUID y SETGID. Health: 127.0.0.1:8099/health.
ENTRYPOINT ["/entrypoint.sh"]
