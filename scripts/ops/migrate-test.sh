#!/usr/bin/env bash
# Prueba las migraciones pendientes contra una copia del último backup de la base, antes de `make
# migrate`: PostgreSQL 16 temporal (contenedor y red propios, sin puertos del host), crea los roles
# no superusuario que el volcado menciona (los GRANT viajan aunque el backup sea --no-owner), restaura
# el volcado, corre `alembic upgrade head`, `downgrade` a la revisión del backup y `upgrade head` otra
# vez, con el código de este checkout montado en la imagen de `app`. No toca la base viva. Uso:
#   make migrate-test            # el último db-*.sql.gz de BACKUP_DIR
#   make migrate-test DUMP=...   # otro volcado
set -euo pipefail
cd "$(dirname "$0")/../.."

DEST="${BACKUP_DIR:-$(grep -m1 '^BACKUP_DIR=' .env | cut -d= -f2- || true)}"; DEST="${DEST:-$HOME/atentina-backups}"
DUMP="${DUMP:-$(ls -t "$DEST"/db/db-*.sql.gz 2>/dev/null | head -1)}"
[[ -r "$DUMP" ]] || { echo "No hay volcado de la base en $DEST/db (o DUMP=$DUMP no se puede leer)" >&2; exit 1; }
if [[ -n "$(find "$DUMP" -mtime +7 -print 2>/dev/null)" ]]; then
  echo "AVISO: el volcado $(basename "$DUMP") tiene mas de 7 dias: las migraciones nuevas se prueban contra datos viejos" >&2
fi
PG_USER="$(grep -m1 '^POSTGRES_USER=' .env | cut -d= -f2-)"
PG_DB="$(grep -m1 '^POSTGRES_DB=' .env | cut -d= -f2-)"
NAME=atentina-migtest-$$   # unico por corrida: dos sesiones a la vez no se pisan
IMAGE="${IMAGE:-voice-as-a-service-app:latest}"

cleanup() { docker rm -f "$NAME-db" >/dev/null 2>&1 || true; docker network rm "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup
docker network create --internal "$NAME" >/dev/null
docker run -d --name "$NAME-db" --network "$NAME" -e POSTGRES_USER="$PG_USER" -e POSTGRES_DB="$PG_DB" \
  -e POSTGRES_PASSWORD=migtest postgres:16-alpine >/dev/null
until docker exec "$NAME-db" pg_isready -U "$PG_USER" -d "$PG_DB" -q 2>/dev/null; do sleep 1; done
sleep 2

# Roles no superusuario que el volcado necesita: los de sus GRANT/REVOKE/OWNER TO/ALTER DEFAULT
# PRIVILEGES (el backup es pg_dump --no-owner, así que los GRANT sí viajan y p. ej. wa_qr da
# "role does not exist" al restaurar) más los roles conocidos de la plataforma. Idempotente.
dump_roles="$(
  python3 - "$DUMP" <<'PY'
import gzip, re, sys

ID = r'(?:"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)'
LIST = rf'{ID}(?:\s*,\s*{ID})*'
GRANT = re.compile(rf'\bTO\s+({LIST})(?:\s+WITH\s+GRANT\s+OPTION)?(?:\s+GRANTED\s+BY\s+{ID})?\s*;?\s*$', re.I)
REVOKE = re.compile(rf'\bFROM\s+({LIST})(?:\s+GRANTED\s+BY\s+{ID})?(?:\s+(?:CASCADE|RESTRICT))?\s*;?\s*$', re.I)
OWNER = re.compile(rf'\bOWNER\s+TO\s+({ID})\s*;?\s*$', re.I)
DEFPRIV = re.compile(rf'\bFOR\s+ROLE\s+({ID})', re.I)
SKIP = {'public', 'current_user', 'session_user', 'current_role'}

roles = set()
with gzip.open(sys.argv[1], 'rt', encoding='utf-8', errors='replace') as f:
    it = iter(f)
    for line in it:
        s = line.strip()
        if s.startswith('COPY ') and s.endswith('FROM stdin;'):
            for data in it:
                if data.rstrip('\n') == r'\.':
                    break
            continue
        if not re.match(r'^(GRANT|REVOKE|ALTER)\b', s, re.I):
            continue
        stmt = s
        while not stmt.endswith(';'):
            try:
                stmt += ' ' + next(it).strip()
            except StopIteration:
                break
        for rx in (GRANT, REVOKE, OWNER, DEFPRIV):
            for m in rx.finditer(stmt):
                for n in re.findall(ID, m.group(1)):
                    if n.startswith('"'):
                        n = n[1:-1].replace('""', '"')
                    if n.lower() not in SKIP:
                        roles.add(n)
for r in sorted(roles):
    print(r)
PY
)"
{
  printf '%s\n' wa_qr registros
  printf '%s\n' "$dump_roles"
} | sort -u | while IFS= read -r role; do
  [[ -n "$role" ]] || continue
  docker exec -i "$NAME-db" psql -q -v ON_ERROR_STOP=1 -U "$PG_USER" -d "$PG_DB" -v role="$role" >/dev/null <<'SQL'
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE', :'role')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role') \gexec
SQL
done

echo "Restaurando $(basename "$DUMP")..."
zcat "$DUMP" | docker exec -i "$NAME-db" psql -q -v ON_ERROR_STOP=1 -U "$PG_USER" -d "$PG_DB" >/dev/null
FROM="$(docker exec "$NAME-db" psql -tA -U "$PG_USER" -d "$PG_DB" -c 'select version_num from alembic_version')"
echo "Revisión del backup: $FROM"

alembic() {
  docker run --rm --network "$NAME" -e DB_DSN="postgresql+psycopg://$PG_USER:migtest@$NAME-db:5432/$PG_DB" \
    -e AUTH_SECRET=migtest -v "$PWD/app:/app/app:ro" -v "$PWD/migrations:/app/migrations:ro" \
    -v "$PWD/alembic.ini:/app/alembic.ini:ro" "$IMAGE" alembic "$@"
}
alembic upgrade head
alembic downgrade "$FROM"
alembic upgrade head
echo "OK: $FROM -> $(docker exec "$NAME-db" psql -tA -U "$PG_USER" -d "$PG_DB" -c 'select version_num from alembic_version'), ida y vuelta sobre la copia de $(basename "$DUMP")"
