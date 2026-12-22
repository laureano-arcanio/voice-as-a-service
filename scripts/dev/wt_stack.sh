#!/usr/bin/env bash
# Stack chico de un worktree (docker-compose.wt.yml): up | down | login. Corre desde scratch/wt-<slug>.
# Proyecto compose wt-<slug>, imagen wt-<slug>-app, puerto derivado del slug (WT_PORT=... para elegir otro).
set -uo pipefail

COMUN=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || { echo "no es un repo git" >&2; exit 2; }
REPO=$(dirname "$COMUN")
TOP=$(git rev-parse --show-toplevel)
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$TOP" != "$REPO" ] || die "desde el checkout principal el stack es make dev-up; este es de un worktree (make rama-nueva SLUG=x, cd scratch/wt-x)"
case "$TOP" in "$REPO"/scratch/wt-*) ;; *) die "correlo desde scratch/wt-<slug> (estas en $TOP)" ;; esac
SLUG=${TOP##*/wt-}
PROYECTO="wt-$SLUG"
IMG="$PROYECTO-app:latest"
cd "$TOP" || exit 2
[ -f .env.dev ] || die "falta .env.dev (make dev-env en el checkout principal y volve a crear el worktree)"

# Puerto: 8300-8699 derivado del slug; Vite, 500 mas.
PUERTO=${WT_PORT:-$((8300 + $(printf %s "$SLUG" | cksum | cut -d' ' -f1) % 400))}
VITE=$((PUERTO + 500))
export WT_PORT=$PUERTO WT_IMAGE=$IMG
dc() { docker compose -p "$PROYECTO" --env-file .env.dev -f docker-compose.wt.yml "$@"; }
val() { sed -n "s/^$1=//p" .env.dev | head -1; }

login() {
  local host; host=$(val DEV_HOST)
  echo "Stack $PROYECTO: http://$host:$PUERTO  (admin: $(val ADMIN_EMAIL) / $(val ADMIN_PASSWORD))"
  echo "UI con el codigo del worktree: cd web && VITE_API_PROXY=http://127.0.0.1:$PUERTO npx vite --port $VITE   (http://$host:$VITE)"
  echo "Sin voz (sin agent, LiveKit ni tools-runner). Bajar: make dev-wt-down"
}

case "${1:-}" in
  up)
    [ -f docker-compose.wt.yml ] || die "este worktree no tiene docker-compose.wt.yml (su rama es anterior): mergea development dentro de la rama"
    if [ -z "$(dc ps -q 2>/dev/null)" ] && (ss -ltn 2>/dev/null | grep -q ":$PUERTO "); then
      die "el puerto $PUERTO esta ocupado: WT_PORT=<otro> make dev-wt-up"
    fi
    if ! docker image inspect "$IMG" >/dev/null 2>&1; then
      principal="$(basename "$REPO" | tr '[:upper:]' '[:lower:]')-app:latest"
      docker image inspect "$principal" >/dev/null 2>&1 || die "no hay imagen $IMG ni $principal: make test-image en el checkout principal"
      docker tag "$principal" "$IMG"
    fi
    # Migraciones y seed del worktree en cada up (una migracion nueva se aplica volviendo a correr make dev-wt-up).
    { dc up -d --wait db && dc run --rm migrate && dc up -d --wait app; } || { dc logs --tail=40 app; die "no levanto (docker compose -p $PROYECTO logs)"; }
    login ;;
  down)
    dc down -v --remove-orphans ;;
  login) login ;;
  *) echo "uso: wt_stack.sh up|down|login" >&2; exit 2 ;;
esac
