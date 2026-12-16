#!/usr/bin/env bash
# Tests del sidecar de WhatsApp por QR (make wa-qr-test): node --test en node:22-alpine con un
# postgres:16-alpine temporal para los tests del store (sin fakes de la base) y del rol wa_qr.
# No toca el stack ni la base viva.
set -euo pipefail
cd "$(dirname "$0")/../.."

NAME="atentina-waqr-test-$$"
DB="$NAME-db"

cleanup() {
    docker rm -f "$DB" >/dev/null 2>&1 || true
    docker network rm "$NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker network create "$NAME" >/dev/null
docker run -d --name "$DB" --network "$NAME" \
    -e POSTGRES_USER=wa_qr_test -e POSTGRES_PASSWORD=wa_qr_test -e POSTGRES_DB=wa_qr_test \
    postgres:16-alpine >/dev/null

ready=0
for _ in $(seq 1 60); do
    if docker exec "$DB" pg_isready -h 127.0.0.1 -U wa_qr_test -d wa_qr_test -q 2>/dev/null; then
        ready=1
        break
    fi
    sleep 1
done
[ "$ready" = 1 ] || { echo "el postgres temporal no arrancó" >&2; exit 1; }

# Tablas mínimas para probar el rol wa_qr antes de los tests de Node.
docker exec -i "$DB" sh -c 'exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
CREATE TABLE IF NOT EXISTS wa_qr_auth (
    session_id varchar(32) NOT NULL,
    kind varchar(32) NOT NULL,
    key_id varchar(255) NOT NULL,
    value bytea NOT NULL,
    updated_at timestamp NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, kind, key_id)
);
CREATE TABLE IF NOT EXISTS wa_accounts (id integer PRIMARY KEY);
SQL

# C3: el rol wa_qr toma la clave de cada corrida del script (por stdin); la vieja deja de entrar y
# el rol sigue sin poder leer otra tabla.
run_wa_qr_db() {
    WA_QR_DB_PASSWORD="$1" DB_EXEC="docker exec -i $DB" scripts/ops/wa_qr_db.sh >/dev/null
}
wa_qr_psql() {
    local pw="$1"; shift
    # Desde otro contenedor de la red: por 127.0.0.1 dentro del Postgres el pg_hba es trust.
    docker run --rm --network "$NAME" -e PGPASSWORD="$pw" postgres:16-alpine \
        psql -X -q -v ON_ERROR_STOP=1 -h "$DB" -U wa_qr -d wa_qr_test "$@"
}
password_uno=clave_wa_qr_uno
password_dos=clave_wa_qr_dos
run_wa_qr_db "$password_uno"
[ "$(wa_qr_psql "$password_uno" -tAc 'select 1')" = 1 ] || { echo "el rol wa_qr no conecta con la primera clave" >&2; exit 1; }
run_wa_qr_db "$password_dos"
[ "$(wa_qr_psql "$password_dos" -tAc 'select 1')" = 1 ] || { echo "el rol wa_qr no conecta con la clave nueva" >&2; exit 1; }
if old_err="$(wa_qr_psql "$password_uno" -tAc 'select 1' 2>&1)"; then
    echo "la clave vieja de wa_qr sigue entrando" >&2
    exit 1
fi
[[ "$old_err" == *authentication* ]] || { echo "la clave vieja no fallo por autenticacion: $old_err" >&2; exit 1; }
wa_qr_psql "$password_dos" -tAqc 'select count(*) from wa_qr_auth' >/dev/null
if other_err="$(wa_qr_psql "$password_dos" -tAqc 'select count(*) from wa_accounts' 2>&1)"; then
    echo "el rol wa_qr puede leer wa_accounts" >&2
    exit 1
fi
[[ "$other_err" == *"permission denied"* ]] || { echo "wa_accounts fallo por otra cosa: $other_err" >&2; exit 1; }
echo "ok: rol wa_qr rota la clave y solo accede a wa_qr_auth"

docker run --rm --network "$NAME" \
    -e WA_QR_TEST_DB_DSN="postgresql://wa_qr_test:wa_qr_test@$DB:5432/wa_qr_test" \
    -v "$PWD/wa-qr/package.json:/app/package.json:ro" \
    -v "$PWD/wa-qr/package-lock.json:/app/package-lock.json:ro" \
    -v "$PWD/wa-qr/src:/app/src:ro" \
    -v "$PWD/wa-qr/test:/app/test:ro" \
    -w /app node:22-alpine sh -c 'npm ci --no-audit --no-fund && node --test --test-concurrency=1'
