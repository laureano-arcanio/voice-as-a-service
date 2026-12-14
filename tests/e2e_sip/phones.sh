#!/bin/sh
# Cuentas de los teléfonos IP del e2e (contrato con app/services/ip_phones.py: "<user> <md5>" por línea).
# En el e2e la app no corre: las escribe este servicio una vez que el spool está creado.
#
# tel000000000001 es el teléfono falso (tests/e2e_sip/fake-telefono); tel000000000002 no registra nunca (480);
# tel00000000000a es el teléfono real de la LAN (docker-compose.e2e-sip-lan.yml, no registra en el e2e normal).
set -eu

spool="${SPOOL:-/spool}"
real_user="${REAL_PHONE_USER:-tel00000000000a}"
real_pass="${REAL_PHONE_PASSWORD:-e2e-telefono-pass}"

md5() {
	printf '%s' "$1:atentina:$2" | md5sum | cut -d' ' -f1
}

mkdir -p "$spool/phones"
{
	printf 'tel000000000001 %s\n' "$(md5 tel000000000001 e2e-phone-pass)"
	printf 'tel000000000002 %s\n' "$(md5 tel000000000002 e2e-phone-pass)"
	printf '%s %s\n' "$real_user" "$(md5 "$real_user" "$real_pass")"
} >"$spool/phones/accounts"
chmod 644 "$spool/phones/accounts"
rm -f "$spool/phones/status"
