#!/usr/bin/env bash
# Crea .env.dev desde .env.dev.example: del .env solo toma la clave y los nombres de los modelos, el resto se genera.
# También crea deploy/wa-qr-vps/.env.dev-local (el .env del stack del VPS local, proyecto waqr-dev) con el token,
# la store key, la clave del rol y el par WireGuard del VPS que corresponden a las claves de .env.dev.
# Con --wa-qr (make dev-wa-qr-env) trabaja sobre un .env.dev existente: agrega solo las variables WA_QR_* que
# faltan sin tocar las demás y crea o actualiza deploy/wa-qr-vps/.env.dev-local coherente con ese .env.dev.
set -euo pipefail
cd "$(dirname "$0")/.."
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

if [ "${1:-}" = "--wa-qr" ]; then
    [ -f .env.dev ] || { echo "No existe .env.dev: corre make dev-env para crearlo" >&2; exit 1; }
    host="$(hostname -I | cut -d' ' -f1)"
    DEV_HOST="$host" python3 - <<'PY'
import base64
import os
import re
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

dev_path = Path(".env.dev")
example_path = Path(".env.dev.example")
local_path = Path("deploy/wa-qr-vps/.env.dev-local")
host = os.environ.get("DEV_HOST", "")


def parse_env(text):
    values = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        values[key] = value
    return values


def is_placeholder(value):
    return not value or (value.startswith("__") and value.endswith("__"))


def usable(values, key):
    value = values.get(key, "")
    return "" if is_placeholder(value) else value


def wg_pair():
    key = X25519PrivateKey.generate()
    priv = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def wg_public(priv):
    if not priv:
        return None
    try:
        raw = base64.b64decode(priv, validate=True)
        if len(raw) != 32:
            return None
        key = X25519PrivateKey.from_private_bytes(raw)
        pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return base64.b64encode(pub).decode()
    except Exception:
        return None


def is_public_key(value):
    if not value:
        return False
    try:
        return len(base64.b64decode(value, validate=True)) == 32
    except Exception:
        return False


dev_text = dev_path.read_text()
dev_lines = dev_text.splitlines()
dev = parse_env(dev_text)
example = parse_env(example_path.read_text())
local = parse_env(local_path.read_text()) if local_path.exists() else {}

# Par del VPS: se conserva si hay privada local cuya pública coincide con la de .env.dev.
local_vps_priv = usable(local, "WA_QR_VPS_WG_PRIVATE_KEY")
dev_vps_pub = usable(dev, "WA_QR_VPS_WG_PUBLIC_KEY")
if is_public_key(dev_vps_pub) and wg_public(local_vps_priv) == dev_vps_pub:
    vps_priv, vps_pub = local_vps_priv, dev_vps_pub
elif is_public_key(dev_vps_pub):
    # No se puede recuperar la privada del VPS: se cambia el par y se actualiza la pública en .env.dev.
    vps_priv, vps_pub = wg_pair()
else:
    if wg_public(local_vps_priv) is not None:
        vps_priv = local_vps_priv
        vps_pub = wg_public(vps_priv)
    else:
        vps_priv, vps_pub = wg_pair()

s2_priv = usable(dev, "WA_QR_WG_PRIVATE_KEY")
if wg_public(s2_priv) is None:
    s2_priv, _ = wg_pair()
s2_pub = wg_public(s2_priv)


def generated(key, values):
    if key == "WA_QR_TOKEN":
        return usable(values, key) or secrets.token_hex(24)
    if key in ("WA_QR_DB_PASSWORD", "WA_QR_MEDIA_TOKEN"):
        return usable(values, key) or secrets.token_hex(24)
    if key == "WA_QR_WG_PRIVATE_KEY":
        return s2_priv
    if key == "WA_QR_VPS_WG_PUBLIC_KEY":
        return vps_pub
    value = values.get(key)
    if is_placeholder(value):
        value = example.get(key, "")
    value = value.replace("__DEV_HOST__", host)
    return value


desired = {}
wa_qr_keys = [key for key in example if key.startswith("WA_QR_")]
for key in wa_qr_keys:
    value = generated(key, dev)
    if value != "":
        desired[key] = value

missing = [key for key in wa_qr_keys if key in desired and key not in dev]
update_keys = {key for key in wa_qr_keys if key in desired and key in dev and dev[key] != desired[key]}

out_lines = []
for line in dev_lines:
    stripped = line.strip()
    if stripped and not stripped.startswith("#") and "=" in line:
        key = line.split("=", 1)[0].strip()
        if key in update_keys:
            out_lines.append(f"{key}={desired[key]}")
            continue
    out_lines.append(line)
if missing:
    if out_lines and out_lines[-1] != "":
        out_lines.append("")
    out_lines.extend(f"{key}={desired[key]}" for key in missing)
new_dev_text = "\n".join(out_lines) + "\n"
if new_dev_text != dev_text:
    dev_path.write_text(new_dev_text)

final_dev = parse_env(new_dev_text)
token = usable(final_dev, "WA_QR_TOKEN") or desired["WA_QR_TOKEN"]
db_password = usable(final_dev, "WA_QR_DB_PASSWORD") or desired["WA_QR_DB_PASSWORD"]
media_token = usable(final_dev, "WA_QR_MEDIA_TOKEN") or desired["WA_QR_MEDIA_TOKEN"]
db_name = usable(final_dev, "POSTGRES_DB") or "atentina_dev"
store_key = usable(local, "WA_QR_STORE_KEY") or base64.b64encode(secrets.token_bytes(32)).decode()
wg_port = usable(local, "WA_QR_WG_PORT") or "51821"
audio_max = usable(local, "WA_AUDIO_MAX_BYTES") or "4194304"
local_path.parent.mkdir(parents=True, exist_ok=True)
local_path.write_text(
    "# Stack del VPS local del bucle de desarrollo (docs/DESARROLLO.md); lo crea scripts/dev_env.sh y no se versiona.\n"
    "# En el VPS real el .env se crea a mano desde deploy/wa-qr-vps/.env.example.\n"
    f"WA_QR_TOKEN={token}\n"
    f"WA_QR_DB_PASSWORD={db_password}\n"
    f"WA_QR_MEDIA_TOKEN={media_token}\n"
    f"WA_QR_DB_NAME={db_name}\n"
    f"WA_QR_STORE_KEY={store_key}\n"
    f"WA_QR_VPS_WG_PRIVATE_KEY={vps_priv}\n"
    f"WA_QR_WG_PUBLIC_KEY={s2_pub}\n"
    f"WA_QR_WG_PORT={wg_port}\n"
    f"WA_AUDIO_MAX_BYTES={audio_max}\n"
)
os.chmod(local_path, 0o600)

if missing:
    print(f".env.dev: agregadas {len(missing)} variables WA_QR_* ({', '.join(missing)})")
if update_keys:
    print(f".env.dev: actualizadas {', '.join(sorted(update_keys))}")
if not missing and not update_keys:
    print(".env.dev ya tiene todas las variables WA_QR_*")
print("deploy/wa-qr-vps/.env.dev-local actualizado (par WireGuard, token y store key de desarrollo)")
PY
    exit 0
fi

if [ -e .env.dev ]; then echo ".env.dev ya existe"; exit 0; fi
de_env() { sed -n "s/^$1=//p" .env | tail -1; }
host=$(hostname -I | cut -d' ' -f1)
read -r s2_priv s2_pub <<<"$(wg_pair)"
read -r vps_priv vps_pub <<<"$(wg_pair)"
waqr="$(openssl rand -hex 24)"
waqrkey="$(openssl rand -base64 32)"
waqrdb="$(openssl rand -hex 24)"
waqrmedia="$(openssl rand -hex 24)"
awk -v host="$host" -v key="$(de_env VLLM_API_KEY)" -v stt="$(de_env VLLM_STT_MODEL)" -v tts="$(de_env VLLM_TTS_MODEL)" \
    -v voz="$(de_env VLLM_TTS_VOICE)" -v fernet="$(openssl rand -base64 32 | tr '+/' '-_')" \
    -v waqr="$waqr" -v waqrdb="$waqrdb" -v waqrmedia="$waqrmedia" -v s2priv="$s2_priv" -v vpspub="$vps_pub" '
  /__RANDOM__/ { cmd = "openssl rand -hex 24"; cmd | getline r; close(cmd); gsub(/__RANDOM__/, r) }
  { gsub(/__DEV_HOST__/, host); gsub(/__VLLM_API_KEY__/, key); gsub(/__VLLM_STT_MODEL__/, stt);
    gsub(/__VLLM_TTS_MODEL__/, tts); gsub(/__VLLM_TTS_VOICE__/, voz); gsub(/__WA_TOKEN_KEY__/, fernet);
    gsub(/__WA_QR_TOKEN__/, waqr); gsub(/__WA_QR_DB_PASSWORD__/, waqrdb); gsub(/__WA_QR_MEDIA_TOKEN__/, waqrmedia);
    gsub(/__WA_QR_WG_PRIVATE_KEY__/, s2priv); gsub(/__WA_QR_VPS_WG_PUBLIC_KEY__/, vpspub); print }
' .env.dev.example > .env.dev
dbname="$(sed -n 's/^POSTGRES_DB=//p' .env.dev | tail -1)"
mkdir -p deploy/wa-qr-vps
cat > deploy/wa-qr-vps/.env.dev-local <<EOF
# Stack del VPS local del bucle de desarrollo (docs/DESARROLLO.md); lo crea scripts/dev_env.sh y no se versiona.
# En el VPS real el .env se crea a mano desde deploy/wa-qr-vps/.env.example.
WA_QR_TOKEN=$waqr
WA_QR_DB_PASSWORD=$waqrdb
WA_QR_MEDIA_TOKEN=$waqrmedia
WA_QR_DB_NAME=$dbname
WA_QR_STORE_KEY=$waqrkey
WA_QR_VPS_WG_PRIVATE_KEY=$vps_priv
WA_QR_WG_PUBLIC_KEY=$s2_pub
WA_QR_WG_PORT=51821
WA_AUDIO_MAX_BYTES=4194304
EOF
echo ".env.dev creado (host $host)"
echo "deploy/wa-qr-vps/.env.dev-local creado (par WireGuard, token y store key de desarrollo)"
