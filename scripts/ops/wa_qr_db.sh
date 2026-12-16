#!/usr/bin/env bash
# Rol wa_qr en el db de la plataforma (make wa-qr-db): solo puede leer y escribir wa_qr_auth.
# Idempotente. Compatible con registros_db.sh, que quita el CONNECT de PUBLIC en la base principal:
# wa_qr recibe GRANT CONNECT explícito. La clave va por stdin, no en los argumentos de ningún proceso.
# DB_EXEC: cómo se ejecuta un comando en db, con entrada estándar (dev y pruebas lo cambian).
set -euo pipefail
cd "$(dirname "$0")/../.."
source scripts/ops/lib.sh

DB_EXEC="${DB_EXEC:-docker compose exec -T db}"

# Va dentro de la URL de conexión del DSN del sidecar y por stdin a psql, sin escapar.
password="${WA_QR_DB_PASSWORD:-$(env_get WA_QR_DB_PASSWORD)}"
[[ "$password" =~ ^[A-Za-z0-9_-]+$ ]] \
    || { echo "WA_QR_DB_PASSWORD falta en .env o tiene otros caracteres que letras, números, _ y - (openssl rand -hex 32)" >&2; exit 1; }

admin() { $DB_EXEC sh -c 'exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"' sh "$@"; }

# La clave por stdin: no queda en los argumentos de ningún proceso.
admin <<SQL
\set password '$password'
SELECT format('CREATE ROLE wa_qr LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', :'password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wa_qr') \gexec
SELECT format('ALTER ROLE wa_qr PASSWORD %L', :'password') \gexec
SQL

admin <<'SQL'
ALTER ROLE wa_qr LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM wa_qr;
REVOKE ALL ON SCHEMA public FROM wa_qr;
SELECT format('GRANT CONNECT ON DATABASE %I TO wa_qr', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO wa_qr;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.wa_qr_auth TO wa_qr;
SQL

echo "rol wa_qr listo"
