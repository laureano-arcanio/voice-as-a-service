#!/usr/bin/env bash
# Crea .env.dev desde .env.dev.example: del .env solo toma la clave y los nombres de los modelos, el resto se genera.
# También crea deploy/wa-qr-vps/.env.dev-local (el .env del stack del VPS local, proyecto waqr-dev) con el token,
# la store key, la clave del rol y el par WireGuard del VPS que corresponden a las claves de .env.dev.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -e .env.dev ]; then echo ".env.dev ya existe"; exit 0; fi
de_env() { sed -n "s/^$1=//p" .env | tail -1; }
host=$(hostname -I | cut -d' ' -f1)
umask 077
# Clave privada y pública WireGuard (X25519, 32 bytes en base64: mismo formato que wg genkey/wg pubkey).
wg_pair() {
    python3 - <<'PY'
import base64
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
key = X25519PrivateKey.generate()
priv = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
print(base64.b64encode(priv).decode(), base64.b64encode(pub).decode())
PY
}
read -r s2_priv s2_pub <<<"$(wg_pair)"
read -r vps_priv vps_pub <<<"$(wg_pair)"
waqr="$(openssl rand -hex 24)"
waqrkey="$(openssl rand -base64 32)"
waqrdb="$(openssl rand -hex 24)"
awk -v host="$host" -v key="$(de_env VLLM_API_KEY)" -v stt="$(de_env VLLM_STT_MODEL)" -v tts="$(de_env VLLM_TTS_MODEL)" \
    -v voz="$(de_env VLLM_TTS_VOICE)" -v fernet="$(openssl rand -base64 32 | tr '+/' '-_')" \
    -v waqr="$waqr" -v waqrdb="$waqrdb" -v s2priv="$s2_priv" -v vpspub="$vps_pub" '
  /__RANDOM__/ { cmd = "openssl rand -hex 24"; cmd | getline r; close(cmd); gsub(/__RANDOM__/, r) }
  { gsub(/__DEV_HOST__/, host); gsub(/__VLLM_API_KEY__/, key); gsub(/__VLLM_STT_MODEL__/, stt);
    gsub(/__VLLM_TTS_MODEL__/, tts); gsub(/__VLLM_TTS_VOICE__/, voz); gsub(/__WA_TOKEN_KEY__/, fernet);
    gsub(/__WA_QR_TOKEN__/, waqr); gsub(/__WA_QR_DB_PASSWORD__/, waqrdb);
    gsub(/__WA_QR_WG_PRIVATE_KEY__/, s2priv); gsub(/__WA_QR_VPS_WG_PUBLIC_KEY__/, vpspub); print }
' .env.dev.example > .env.dev
dbname="$(sed -n 's/^POSTGRES_DB=//p' .env.dev | tail -1)"
mkdir -p deploy/wa-qr-vps
cat > deploy/wa-qr-vps/.env.dev-local <<EOF
# Stack del VPS local del bucle de desarrollo (docs/DESARROLLO.md); lo crea scripts/dev_env.sh y no se versiona.
# En el VPS real el .env se crea a mano desde deploy/wa-qr-vps/.env.example.
WA_QR_TOKEN=$waqr
WA_QR_DB_PASSWORD=$waqrdb
WA_QR_DB_NAME=$dbname
WA_QR_STORE_KEY=$waqrkey
WA_QR_VPS_WG_PRIVATE_KEY=$vps_priv
WA_QR_WG_PUBLIC_KEY=$s2_pub
WA_QR_WG_PORT=51821
WA_AUDIO_MAX_BYTES=4194304
EOF
echo ".env.dev creado (host $host)"
echo "deploy/wa-qr-vps/.env.dev-local creado (par WireGuard, token y store key de desarrollo)"
