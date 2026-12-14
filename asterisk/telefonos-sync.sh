#!/bin/sh
# Bucle de los teléfonos IP del equipo (docs/TELEFONIA_ANURA.md), dentro del contenedor de Asterisk.
#
# La app escribe /var/spool/atentina/phones/accounts ("<user> <md5>" por línea, solo clientes activos). Cada 5 s
# este bucle valida esas líneas, renderiza /etc/asterisk/pjsip_telefonos.conf desde la plantilla fija de
# /etc/asterisk/templates/telefonos (el contexto, el códec y el NAT no salen del archivo de la app: una app
# comprometida no puede crear un endpoint con salida) y recarga PJSIP solo si cambió. Cada 10 s escribe
# phones/status ("<user> online|offline") con lo que dice `pjsip show contacts`.
#
# Corre como root (entrypoint.sh) porque escribe /etc/asterisk y consulta la CLI de Asterisk. Los archivos del
# spool quedan como los demás (asterisk:SPOOL_GID, 0640) para que la app los lea.
set -u

SPOOL=/var/spool/atentina
PHONES="$SPOOL/phones"
TEMPLATES=/etc/asterisk/templates/telefonos
OUT=/etc/asterisk/pjsip_telefonos.conf
KEYS=/etc/asterisk/keys
SPOOL_GID="${SPOOL_GID:-1000}"

loaded=""
tick=0

log() { echo "telefonos: $*"; }

# Líneas válidas del archivo de la app, sin repetir usuario. Nada más del archivo llega a la config.
accounts() {
	[ -r "$PHONES/accounts" ] || return 0
	awk 'NF >= 2 && !seen[$1]++ { print $1, $2 }' "$PHONES/accounts"
}

valid_user() {
	printf '%s\n' "$1" | grep -Eq '^tel[0-9a-f]{12}$'
}

valid_md5() {
	printf '%s\n' "$1" | grep -Eq '^[0-9a-f]{32}$'
}

render() {
	tmp="$(mktemp /etc/asterisk/.pjsip_telefonos.XXXXXX)" || return 1
	if [ -r "$KEYS/telefonos-fullchain.pem" ] && [ -r "$KEYS/telefonos-privkey.pem" ]; then
		if ! envsubst '${PHONES_SIP_PORT} ${ASTERISK_PUBLIC_ADDRESS}' \
			<"$TEMPLATES/pjsip_telefonos.conf" >"$tmp"; then
			rm -f "$tmp"
			return 1
		fi
		# Solo el e2e LAN define PHONES_MEDIA_ADDRESS: el SDP del INVITE saliente al telefono usa la IP del
		# bridge Docker del e2e (no alcanzable desde la LAN); con esta línea anuncia la IP de la LAN. En
		# producción no está definida y el marcador se borra: el render queda igual.
		media="${PHONES_MEDIA_ADDRESS:-}"
		if [ -n "$media" ] && printf '%s\n' "$media" | grep -Eq '^[A-Za-z0-9.:-]+$'; then
			sed -i "s|^; @MEDIA_ADDRESS@$|media_address=$media|" "$tmp" || { rm -f "$tmp"; return 1; }
		else
			[ -z "$media" ] || log "PHONES_MEDIA_ADDRESS invalida; se ignora"
			sed -i '/^; @MEDIA_ADDRESS@$/d' "$tmp" || { rm -f "$tmp"; return 1; }
		fi
		accounts | while read -r user md5 _; do
			valid_user "$user" || continue
			valid_md5 "$md5" || continue
			sed -e "s/@USER@/$user/g" -e "s/@MD5@/$md5/g" "$TEMPLATES/cuenta.conf" >>"$tmp" || exit 1
		done || { rm -f "$tmp"; return 1; }
	else
		printf '; Telefonos IP apagados: falta el certificado de %s (/etc/letsencrypt).\n' \
			"${WA_SIP_HOST:-sip.atentina.com.ar}" >"$tmp"
	fi
	chown root:asterisk "$tmp" && chmod 640 "$tmp" || { rm -f "$tmp"; return 1; }

	# El directorio de la plantilla trae la cuenta: el conteo es solo para el log.
	count="$(accounts | awk 'NF >= 2 { print $1 }' | wc -l)"
	hash="$(md5sum "$tmp" | cut -d' ' -f1)"
	if [ "$hash" = "$loaded" ]; then
		rm -f "$tmp"
		return 0
	fi
	mv "$tmp" "$OUT" || { rm -f "$tmp"; return 1; }
	# `pjsip reload` no existe en Asterisk 22: el equivalente es recargar el modulo. No corta las llamadas en
	# curso ni vuelve a registrar a Anura (medido en make e2e-sip).
	if timeout 10 asterisk -rx "module reload res_pjsip.so" 2>&1 | grep -q "reloaded successfully"; then
		loaded="$hash"
		log "$count telefonos, PJSIP recargado"
	else
		log "Asterisk no responde; se reintenta en 5 s"
	fi
}

update_status() {
	contacts="$(timeout 10 asterisk -rx 'pjsip show contacts' 2>/dev/null)" || return 0
	[ -n "$contacts" ] || return 0
	tmp="$(mktemp "$PHONES/.status.XXXXXX")" || return 0
	accounts | while read -r user md5 _; do
		valid_user "$user" || continue
		state=offline
		case "$(printf '%s\n' "$contacts" | awk -v u="$user" \
			'$1 == "Contact:" && index($2, u "/") == 1 { print $4; exit }')" in
			Avail|Unknown|NonQual) state=online ;;
		esac
		printf '%s %s\n' "$user" "$state" >>"$tmp"
	done
	chown asterisk:"$SPOOL_GID" "$tmp" && chmod 640 "$tmp" && mv "$tmp" "$PHONES/status" \
		|| rm -f "$tmp"
}

trap 'exit 0' TERM INT
while :; do
	render
	tick=$((tick + 1))
	if [ $((tick % 2)) -eq 0 ]; then
		update_status
	fi
	sleep 5
done
