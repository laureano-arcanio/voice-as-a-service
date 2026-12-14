#!/usr/bin/env bash
# Instala fail2ban con el jail de los telefonos IP (docs/TELEFONIA_ANURA.md §7): el unico endpoint SIP con
# usuarios y claves expuesto a internet. Lo corre el agente server2 con sudo; no toca el stack.
# Uso: sudo deploy/fail2ban/install-host.sh
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"

env_get() { grep -E "^$1=" "$REPO/.env" | tail -1 | cut -d= -f2- || true; }
recordings="${RECORDINGS_DIR:-$(env_get RECORDINGS_DIR)}"
[[ -n "$recordings" ]] || { echo "Falta RECORDINGS_DIR en $REPO/.env" >&2; exit 1; }
log="$recordings/line-spool/security.log"
# Asterisk lo crea al arrancar (logger.conf): el deploy corre esto después de up-pbx, y fail2ban -t exige el archivo.
[[ -e "$log" ]] || { echo "Falta $log: arrancá Asterisk antes (make up-pbx)" >&2; exit 1; }

DEBIAN_FRONTEND=noninteractive apt-get install -y fail2ban
sed -e "s|@LOG@|$log|g" "$REPO/deploy/fail2ban/jail.d/asterisk-telefonos.local" \
    > /etc/fail2ban/jail.d/asterisk-telefonos.local
install -m 644 "$REPO/deploy/fail2ban/filter.d/asterisk-telefonos.conf" \
    /etc/fail2ban/filter.d/asterisk-telefonos.conf
fail2ban-client -t
systemctl enable fail2ban
systemctl restart fail2ban
sleep 2
fail2ban-client status asterisk-telefonos
