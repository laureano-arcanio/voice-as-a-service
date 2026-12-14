#!/bin/sh
# Renderiza /etc/asterisk/templates/*.conf -> /etc/asterisk/ con los valores de
# .env (pasados por docker-compose.yml) y arranca Asterisk en foreground.
#
# envsubst recibe una lista EXPLICITA de variables: sin eso reemplazaria
# tambien las variables propias del dialplan (${EXTEN}, ${CALLERID(num)}, ...)
# por strings vacios.
set -eu

require() {
	eval "val=\${$1:-}"
	if [ -z "$val" ]; then
		echo "FATAL: falta $1 en .env (ver docs/TELEFONIA_ANURA.md)" >&2
		exit 1
	fi
}

for v in ANURA_DOMAIN ANURA_USER ANURA_PASSWORD ANURA_DID LIVEKIT_SIP_HOST LIVEKIT_SIP_PASSWORD; do
	require "$v"
done

# ANURA_DID va en formato nacional de 10 digitos (ej. 1152630861): es el que
# usa Anura en el string de registro y el que muestra como caller ID.
case "$ANURA_DID" in
	[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]) ;;
	*) echo "FATAL: ANURA_DID tiene que ser el numero nacional de 10 digitos, sin 0 ni 15 ni +54 (ej. 1152630861)" >&2; exit 1 ;;
esac

# Se acepta pegado tal cual lo muestra el dashboard de LiveKit (sip:xxx...).
export LIVEKIT_SIP_HOST="${LIVEKIT_SIP_HOST#sip:}"

export ANURA_PORT="${ANURA_PORT:-55090}"
export ASTERISK_SIP_PORT="${ASTERISK_SIP_PORT:-5080}"
export ASTERISK_ANURA_SIP_PORT="${ASTERISK_ANURA_SIP_PORT:-5081}"
export ASTERISK_RTP_START="${ASTERISK_RTP_START:-10000}"
export ASTERISK_RTP_END="${ASTERISK_RTP_END:-10199}"
export PHONES_SIP_PORT="${PHONES_SIP_PORT:-5062}"
export WA_SIP_HOST="${WA_SIP_HOST:-sip.atentina.com.ar}"

# Direccion publica que Asterisk anuncia en Contact/SDP (esta detras del NAT
# del router). Vacia = autodetectar al arrancar; si la IP del ISP cambia hay
# que reiniciar el contenedor (y actualizar el trunk saliente de LiveKit, ver
# docs) -- con un hostname de DDNS en ASTERISK_PUBLIC_ADDRESS no hace falta.
if [ -z "${ASTERISK_PUBLIC_ADDRESS:-}" ]; then
	ASTERISK_PUBLIC_ADDRESS="$(wget -qO- -T 5 https://api.ipify.org 2>/dev/null || wget -qO- -T 5 https://ifconfig.me 2>/dev/null || true)"
	if [ -z "$ASTERISK_PUBLIC_ADDRESS" ]; then
		echo "FATAL: no se pudo detectar la IP publica; definir ASTERISK_PUBLIC_ADDRESS en .env" >&2
		exit 1
	fi
	echo "IP publica autodetectada: $ASTERISK_PUBLIC_ADDRESS"
fi
export ASTERISK_PUBLIC_ADDRESS

VARS='${ANURA_DOMAIN} ${ANURA_PORT} ${ANURA_USER} ${ANURA_PASSWORD} ${ANURA_DID}
${LIVEKIT_SIP_HOST} ${LIVEKIT_SIP_PASSWORD}
${ASTERISK_PUBLIC_ADDRESS} ${ASTERISK_SIP_PORT} ${ASTERISK_ANURA_SIP_PORT} ${ASTERISK_RTP_START} ${ASTERISK_RTP_END}'

for tpl in /etc/asterisk/templates/*.conf; do
	out="/etc/asterisk/$(basename "$tpl")"
	envsubst "$VARS" <"$tpl" >"$out"
	# pjsip.conf lleva las passwords de Anura y LiveKit.
	chown root:asterisk "$out"
	chmod 640 "$out"
done

# WhatsApp (Calling API por SIP, docs/features/WHATSAPP.md fase 5): solo con la clave
# SIP de Meta (make wa-sip-password) y el certificado de WA_SIP_HOST (make sip-cert,
# montado en /etc/letsencrypt). La clave privada se copia legible para asterisk,
# que es el usuario con el que carga el transporte TLS.
export WA_SIP_PORT="${WA_SIP_PORT:-5061}"
export WA_SIP_USER="${WA_SIP_USER:-5493517002592}"
live="/etc/letsencrypt/live/$WA_SIP_HOST"
wa_out=/etc/asterisk/pjsip_whatsapp.conf
if [ -n "${WA_SIP_PASSWORD:-}" ] && [ -r "$live/fullchain.pem" ] && [ -r "$live/privkey.pem" ]; then
	mkdir -p /etc/asterisk/keys
	cp -L "$live/fullchain.pem" /etc/asterisk/keys/whatsapp-fullchain.pem
	cp -L "$live/privkey.pem" /etc/asterisk/keys/whatsapp-privkey.pem
	chown root:asterisk /etc/asterisk/keys/whatsapp-*.pem
	chmod 640 /etc/asterisk/keys/whatsapp-*.pem
	envsubst '${WA_SIP_PORT} ${WA_SIP_USER} ${WA_SIP_PASSWORD} ${ASTERISK_PUBLIC_ADDRESS}' \
		</etc/asterisk/templates/whatsapp/pjsip_whatsapp.conf >"$wa_out"
	wa_msg="tls/${WA_SIP_PORT} (WhatsApp, ${WA_SIP_HOST})"
else
	: >"$wa_out"
	wa_msg="WhatsApp apagado (falta WA_SIP_PASSWORD o el certificado de ${WA_SIP_HOST})"
fi
chown root:asterisk "$wa_out"
chmod 640 "$wa_out"

# Telefonos IP del equipo (docs/TELEFONIA_ANURA.md): solo TLS, con el mismo certificado de WA_SIP_HOST pero
# independiente de WA_SIP_PASSWORD. El transporte lo renderiza telefonos-sync.sh (bucle) solo si esta la copia;
# el certificado renovado no se toma en caliente (como WhatsApp): reiniciar el contenedor.
phones_msg="telefonos IP apagados (falta el certificado de ${WA_SIP_HOST})"
if [ -r "$live/fullchain.pem" ] && [ -r "$live/privkey.pem" ]; then
	mkdir -p /etc/asterisk/keys
	cp -L "$live/fullchain.pem" /etc/asterisk/keys/telefonos-fullchain.pem
	cp -L "$live/privkey.pem" /etc/asterisk/keys/telefonos-privkey.pem
	chown root:asterisk /etc/asterisk/keys/telefonos-*.pem
	chmod 640 /etc/asterisk/keys/telefonos-*.pem
	phones_msg="tls/${PHONES_SIP_PORT} (telefonos IP, ${WA_SIP_HOST})"
fi

# Spool de la grabacion completa (extensions.conf, line-record), montado desde
# ${RECORDINGS_DIR}/line-spool. Asterisk (uid asterisk) escribe rec/ y mueve a done/; la app
# (SPOOL_GID, el GID con que se construye su imagen) escribe numbers/ y lee y borra rec/ y done/.
# phones/ es el archivo de cuentas de los telefonos IP (lo escribe la app) y su estado (lo escribe el bucle).
# setgid: lo nuevo queda con el grupo de la app.
spool=/var/spool/atentina
if [ -d "$spool" ]; then
	mkdir -p "$spool/rec" "$spool/done" "$spool/numbers" "$spool/phones"
	chown asterisk:"${SPOOL_GID:-1000}" "$spool" "$spool/rec" "$spool/done" "$spool/numbers" "$spool/phones"
	chmod 2770 "$spool" "$spool/rec" "$spool/done" "$spool/numbers" "$spool/phones"
fi

echo "Asterisk: SIP udp/${ASTERISK_SIP_PORT} (LiveKit) y udp/${ASTERISK_ANURA_SIP_PORT} (Anura), ${wa_msg}, ${phones_msg}, RTP ${ASTERISK_RTP_START}-${ASTERISK_RTP_END}, publico ${ASTERISK_PUBLIC_ADDRESS}"
# Bucle de los telefonos IP (telefonos-sync.sh): renderiza pjsip_telefonos.conf y escribe phones/status.
/usr/local/bin/telefonos-sync.sh &
exec asterisk -f -U asterisk -G asterisk
