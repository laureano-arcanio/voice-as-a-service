#!/usr/bin/env bash
# Protocolo de ramas: rama desde development -> merge a development -> main por fast-forward.
# Uso: rama.sh nueva|cerrar SLUG | promover | sobras
# El repo sale de git (no de una ruta fija); los worktrees viven en scratch/wt-<slug>.
set -uo pipefail

COMUN=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || { echo "no es un repo git" >&2; exit 2; }
REPO=$(dirname "$COMUN")
cd "$REPO" || exit 2
IMG_PRINCIPAL="$(basename "$REPO" | tr '[:upper:]' '[:lower:]')-app:latest"

die() { echo "ERROR: $*" >&2; exit 1; }
ok() { echo "OK: $*"; }

wt_dir() { echo "$REPO/scratch/wt-$1"; }
validar_slug() {
  [[ "${1:-}" =~ ^[a-z0-9][a-z0-9-]*$ ]] || die "SLUG obligatorio, formato ^[a-z0-9][a-z0-9-]*\$ (ej: make $2 SLUG=mi-cambio)"
}
tiene_docker() { [ -z "${RAMA_SIN_DOCKER:-}" ] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; }
# Estado de development local contra origin/development (sin fetch).
chequear_development() {
  git show-ref --verify --quiet refs/heads/development || die "no existe la rama development local"
  git show-ref --verify --quiet refs/remotes/origin/development || die "no existe origin/development"
  local l r
  l=$(git rev-parse development); r=$(git rev-parse origin/development)
  [ "$l" = "$r" ] && return 0
  if git merge-base --is-ancestor "$r" "$l"; then
    die "development local tiene commits sin pushear: git push origin development"
  elif git merge-base --is-ancestor "$l" "$r"; then
    die "development local esta detras de origin/development: en el checkout principal, git pull --ff-only origin development"
  else
    die "development local y origin/development divergieron: resolvelo a mano antes de seguir"
  fi
}

# ---------------------------------------------------------------- nueva
cmd_nueva() {
  local s=${1:-}; validar_slug "$s" rama-nueva
  local dir; dir=$(wt_dir "$s")
  git show-ref --verify --quiet "refs/heads/$s" && die "ya existe la rama $s"
  [ -e "$dir" ] && die "ya existe $dir"
  git fetch origin || die "git fetch origin fallo"
  git show-ref --verify --quiet "refs/remotes/origin/$s" && die "ya existe la rama remota origin/$s"
  chequear_development
  mkdir -p "$REPO/scratch"
  git worktree add --no-track -b "$s" "$dir" origin/development || die "git worktree add fallo"
  ln -s "$REPO/.env" "$dir/.env"
  [ -e "$REPO/.env.dev" ] && ln -s "$REPO/.env.dev" "$dir/.env.dev"
  [ -e "$REPO/.venv" ] && ln -s "$REPO/.venv" "$dir/.venv"
  [ -d "$REPO/web/node_modules" ] && ln -s "$REPO/web/node_modules" "$dir/web/node_modules"
  # Como el usuario, para que make test no la cree como root (volumen ./storage) y el worktree se pueda borrar.
  mkdir -p "$dir/storage/recordings"
  if tiene_docker && docker image inspect "$IMG_PRINCIPAL" >/dev/null 2>&1; then
    docker tag "$IMG_PRINCIPAL" "wt-$s-app:latest" && echo "imagen: wt-$s-app:latest (tag de $IMG_PRINCIPAL)"
  else
    echo "aviso: no hay imagen $IMG_PRINCIPAL; make test-image la construye"
  fi
  cat <<MSG

Rama $s lista en $dir (desde origin/development, sin upstream).
  cd scratch/wt-$s
  make test-afectados            # tests
  UI: make dev-backend (API en :8111) y, en otra terminal,
      cd web && VITE_API_PROXY=http://127.0.0.1:8111 npm run dev -- --port <puerto propio>
      (el stack :8211 sirve solo el checkout principal)
  Push (cuando haga falta): git push -u origin $s
  Al terminar, desde el checkout principal en development: make rama-cerrar SLUG=$s
MSG
}

# ---------------------------------------------------------------- cerrar
cmd_cerrar() {
  local s=${1:-}; validar_slug "$s" rama-cerrar
  local dir; dir=$(wt_dir "$s")
  [ "$(git rev-parse --abbrev-ref HEAD)" = "development" ] || die "el checkout principal tiene que estar en development"
  [ "$(git rev-parse --show-toplevel)" = "$REPO" ] || die "correlo desde el checkout principal ($REPO)"
  git show-ref --verify --quiet "refs/heads/$s" || die "no existe la rama $s"
  if [ -d "$dir" ] && [ -n "$(git -C "$dir" status --porcelain)" ]; then
    git -C "$dir" status --short >&2
    die "el worktree $dir tiene cambios sin commitear: commitealos o descartalos"
  fi
  git pull --ff-only origin development || die "git pull --ff-only origin development fallo"

  if git merge-base --is-ancestor "$s" development; then
    echo "la rama $s no tiene commits nuevos: sin merge, solo limpieza"
  else
    # El checkout principal no puede tener cambios en archivos que toca el merge.
    local tocados sucios choque
    tocados=$(git diff --name-only "$(git merge-base development "$s")" "$s" | sort -u)
    sucios=$(git status --porcelain | sed -E 's/^.. //; s/.* -> //' | sort -u)
    choque=$(comm -12 <(echo "$tocados") <(echo "$sucios"))
    [ -z "$choque" ] || { echo "$choque" >&2; die "el checkout principal tiene cambios en archivos que toca el merge"; }
    local asunto; asunto=$(git log -1 --format=%s "$s")
    if ! git merge --no-ff -m "Merge $s: $asunto" "$s"; then
      git merge --abort 2>/dev/null
      die "conflicto al mergear $s: se aborto el merge y no se cambio nada. Mergea development dentro de la rama en el worktree (cd scratch/wt-$s && git merge development), resolve, commiteá y volve a correr make rama-cerrar SLUG=$s"
    fi
  fi
  git push origin development || die "git push origin development fallo (el merge quedo local; reintenta el push)"

  # Limpieza
  if tiene_docker; then
    if [ -n "$(docker ps -a -q --filter "label=com.docker.compose.project=wt-$s")$(docker volume ls -q --filter "label=com.docker.compose.project=wt-$s")$(docker network ls -q --filter "label=com.docker.compose.project=wt-$s")" ]; then
      (cd "$REPO" && docker compose -p "wt-$s" -f "$REPO/docker-compose.yml" down -v --remove-orphans) || echo "aviso: compose down fallo"
    fi
    docker image inspect "wt-$s-app:latest" >/dev/null 2>&1 && docker rmi "wt-$s-app:latest" >/dev/null && echo "imagen wt-$s-app:latest quitada"
  fi
  local pendiente=0
  if [ -d "$dir" ]; then
    git worktree remove --force "$dir" 2>/dev/null || rm -rf "$dir" 2>/dev/null
    if [ -d "$dir" ]; then
      pendiente=1
      echo "aviso: no se pudo borrar $dir (archivos de otro dueño). Corré:"
      echo "  sudo rm -rf $dir && git worktree prune && git branch -d $s"
    fi
  fi
  git worktree prune
  git branch -d "$s" || echo "aviso: no se pudo borrar la rama local $s"
  if git ls-remote --exit-code --heads origin "$s" >/dev/null 2>&1; then
    git push origin --delete "$s" || echo "aviso: no se pudo borrar origin/$s"
  fi
  git fetch -q --prune origin 2>/dev/null
  rm -f "$REPO/scratch/planes/$s.md"
  if [ $pendiente = 0 ]; then ok "rama $s cerrada"; else echo "rama $s cerrada, falta borrar $dir con el comando de arriba"; fi
  echo
  cmd_sobras || true
}

# ---------------------------------------------------------------- sobras
SOBRAS=0
sobra() { # descripcion, comando
  SOBRAS=$((SOBRAS+1))
  echo "  - $1"
  echo "      \$ $2"
}
# Una rama esta "terminada" si esta en development y fue mergeada (o no es una rama recien creada sin commits).
SEGUNDOS_PADRES=""
terminada() { # ref tipo(local|remota|detached)
  local ref=$1 tipo=$2 sha
  git merge-base --is-ancestor "$ref" development 2>/dev/null || return 1
  sha=$(git rev-parse "$ref")
  grep -qx "$sha" <<<"$SEGUNDOS_PADRES" && return 0
  [ "$tipo" = local ] || return 0
  [ "$(git reflog show --format=%H "$ref" 2>/dev/null | wc -l)" -gt 1 ]
}
slugs_wt_registrados() {
  git worktree list --porcelain | awk '/^worktree /{print $2}' | sed -n 's|.*/scratch/wt-||p'
}
cmd_sobras() {
  SOBRAS=0
  SEGUNDOS_PADRES=$(git log development --merges --format=%P 2>/dev/null | awk 'NF>=2{print $2}')
  local en_curso=() linea
  echo "== Sobras =="

  # Worktrees (el primero es el checkout principal)
  local p="" b="" det=0 primero=1 conwt=" "
  while IFS= read -r linea || [ -n "$linea" ]; do
    case "$linea" in
      "worktree "*) p=${linea#worktree }; b=""; det=0 ;;
      "branch "*) b=${linea#branch refs/heads/} ;;
      detached) det=1 ;;
      "")
        if [ -n "$p" ]; then
          if [ $primero = 1 ]; then primero=0
          else
            local sha n antig
            [ -n "$b" ] && conwt="$conwt$b "
            if [ -n "$b" ]; then ref=$b; tipo=local; else ref=$(git -C "$p" rev-parse HEAD 2>/dev/null); tipo=detached; fi
            if [ -n "$ref" ] && terminada "$ref" "$tipo"; then
              sobra "worktree $p (${b:-detached}) ya mergeado en development" "git worktree remove --force $p${b:+ && git branch -d $b}"
            else
              n=$(git -C "$p" status --porcelain 2>/dev/null | wc -l)
              antig=$(git -C "$p" log -1 --format=%cr 2>/dev/null)
              en_curso+=("worktree $p (${b:-detached}): ultimo commit $antig, $n cambios sin commitear")
            fi
          fi
          p=""
        fi ;;
    esac
  done < <(git worktree list --porcelain; echo)

  # Ramas locales
  local r
  while IFS= read -r r; do
    [ "$r" = main ] || [ "$r" = development ] && continue
    case "$conwt" in *" $r "*) continue ;; esac
    if terminada "refs/heads/$r" local; then
      sobra "rama local $r mergeada en development" "git branch -d $r"
    else
      en_curso+=("rama $r: ultimo commit $(git log -1 --format=%cr "$r"), sin mergear")
    fi
  done < <(git for-each-ref --format='%(refname:short)' refs/heads)

  # Ramas remotas (refs que haya, sin fetch)
  while IFS= read -r r; do
    r=${r#origin/}
    case "$r" in main|development|HEAD|origin) continue ;; esac
    if terminada "refs/remotes/origin/$r" remota; then
      sobra "rama remota origin/$r mergeada en development" "git push origin --delete $r"
    else
      en_curso+=("rama remota origin/$r: ultimo commit $(git log -1 --format=%cr "origin/$r"), sin mergear")
    fi
  done < <(git for-each-ref --format='%(refname:short)' refs/remotes/origin)

  # Stashes
  local ns; ns=$(git stash list | wc -l)
  [ "$ns" -gt 0 ] && sobra "$ns stash(es)" "git stash list; git stash clear"

  # Checkout principal
  local cur nc; cur=$(git rev-parse --abbrev-ref HEAD); nc=$(git status --porcelain | wc -l)
  [ "$cur" != development ] && sobra "checkout principal en $cur (no en development)" "git switch development"
  [ "$nc" -gt 0 ] && sobra "checkout principal con $nc cambios sin commitear" "git status --short"

  # Carpetas scratch/wt-* que no son worktrees
  local reg d s; reg=$(slugs_wt_registrados)
  for d in "$REPO"/scratch/wt-*; do
    [ -d "$d" ] || continue
    s=${d##*/wt-}
    grep -qx "$s" <<<"$reg" && continue
    if [ -n "$(find "$d" -not -user "$(id -un)" -print -quit 2>/dev/null)" ]; then
      sobra "carpeta scratch/wt-$s sin worktree (con archivos de otro dueño)" "sudo rm -rf $d"
    else
      sobra "carpeta scratch/wt-$s sin worktree" "rm -rf $d"
    fi
  done

  # Recursos docker de worktrees que ya no estan
  if tiene_docker; then
    local imgs vols nets
    imgs=$(docker images --format '{{.Repository}}:{{.Tag}}' | sed -nE 's/^wt-(.+)-app:latest$/\1/p' | while read -r s; do grep -qx "$s" <<<"$reg" || echo "wt-$s-app:latest"; done)
    vols=$(docker volume ls -q | grep -E '^wt-[^_]+_' | while read -r v; do s=${v#wt-}; s=${s%%_*}; grep -qx "$s" <<<"$reg" || echo "$v"; done)
    nets=$(docker network ls --format '{{.Name}}' | grep -E '^wt-[^_]+_' | while read -r v; do s=${v#wt-}; s=${s%%_*}; grep -qx "$s" <<<"$reg" || echo "$v"; done)
    [ -n "$imgs" ] && sobra "$(wc -l <<<"$imgs") imagen(es) wt-*-app sin worktree" "docker rmi $(tr '\n' ' ' <<<"$imgs")"
    [ -n "$vols" ] && sobra "$(wc -l <<<"$vols") volumen(es) wt-* sin worktree" "docker volume rm $(tr '\n' ' ' <<<"$vols")"
    [ -n "$nets" ] && sobra "$(wc -l <<<"$nets") red(es) wt-* sin worktree" "docker network rm $(tr '\n' ' ' <<<"$nets")"
  fi

  # Planes sin rama
  local planes=0 f
  for f in "$REPO"/scratch/planes/*.md; do
    [ -f "$f" ] || continue
    s=$(basename "$f" .md)
    git show-ref --verify --quiet "refs/heads/$s" || planes=$((planes+1))
  done
  [ "$planes" -gt 0 ] && sobra "$planes plan(es) en scratch/planes sin rama local" \
    'for f in scratch/planes/*.md; do git show-ref --verify --quiet "refs/heads/$(basename $f .md)" || rm -f "$f"; done'

  [ $SOBRAS = 0 ] && echo "  (ninguna)"
  echo
  echo "== En curso =="
  if [ ${#en_curso[@]} = 0 ]; then echo "  (nada)"; else printf '  - %s\n' "${en_curso[@]}"; fi
  [ $SOBRAS = 0 ]
}

# ---------------------------------------------------------------- promover
cmd_promover() {
  [ "$(git rev-parse --abbrev-ref HEAD)" = "development" ] || die "el checkout principal tiene que estar en development"
  [ "$(git rev-parse --show-toplevel)" = "$REPO" ] || die "correlo desde el checkout principal ($REPO)"
  [ -z "$(git status --porcelain)" ] || die "el checkout principal tiene cambios sin commitear"
  git fetch origin || die "git fetch origin fallo"
  [ "$(git rev-parse development)" = "$(git rev-parse origin/development)" ] || die "development no esta pusheado: git push origin development"
  git show-ref --verify --quiet refs/remotes/origin/main || die "no existe origin/main"
  git merge-base --is-ancestor origin/main development || die "origin/main no es ancestro de development: no es fast-forward. Mergea origin/main dentro de development (git merge origin/main), proba y pushea; no se promueve nada"
  local sal
  if ! sal=$(cmd_sobras); then echo "$sal"; die "hay sobras: limpialas antes de promover (make sobras)"; fi
  local rango="origin/main..development"
  if [ -z "$(git rev-list "$rango")" ]; then echo "main ya esta al dia con development"; return 0; fi
  echo "Commits a promover:"; git log --oneline "$rango"
  git push origin development:main || die "git push origin development:main fallo"
  git fetch -q origin main:main 2>/dev/null || git update-ref refs/heads/main "$(git rev-parse origin/main)"
  ok "main promovido a $(git rev-parse --short development)"
  echo "El deploy a produccion es con el agente deploy (make deploy-status muestra lo pendiente)."
}

case "${1:-}" in
  nueva) shift; cmd_nueva "$@" ;;
  cerrar) shift; cmd_cerrar "$@" ;;
  promover) cmd_promover ;;
  sobras) cmd_sobras ;;
  *) echo "uso: rama.sh nueva|cerrar SLUG | promover | sobras" >&2; exit 2 ;;
esac
