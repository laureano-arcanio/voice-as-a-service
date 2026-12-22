# Desarrollo y deploy

| Entorno | Host | Código | Datos |
|---|---|---|---|
| Desarrollo | `192.168.1.99` | Copia de trabajo, cualquier rama | Base propia, sin datos de producción; credenciales en `.env.dev` |
| Producción | server2 (`192.168.1.98`) | Siempre `main`, sin cambios locales | Base y `.env` reales |

**Flujo:** `make rama-nueva SLUG=<slug>` → se planifica ([ciclo de `AGENTS.md`](../AGENTS.md#ciclo-de-desarrollo)) → cada tarea
se desarrolla en el worktree, se prueba en el entorno local y se documenta → commit en la rama → `make rama-cerrar SLUG=<slug>`
(merge a `development`) → `make promover` (`main`) → se despliega con el agente [`deploy`](../.claude/agents/deploy.md). Nada se prueba por primera vez en producción. Los `make up*` de producción se niegan si
el repo no está en `main` o tiene cambios locales (`solo-principal`).

## Ramas y worktrees

Una rama y un worktree por plan o pedido, desde `development`. El checkout principal queda en `development`: ahí solo se
mergea y se hace lo de fuera del ciclo (docs, `marketing/`, `comercial/`). `main` avanza solo con `make promover`.

| Comando | Qué hace |
|---|---|
| `make rama-nueva SLUG=x` | Rama `x` desde `origin/development` en `scratch/wt-x`, con enlaces a `.env`, `.env.dev` y `.venv`, `web/node_modules` con hardlinks (`npm ci` en el worktree no toca el del principal; un enlace simbólico sí lo vaciaría), `storage/` del usuario (si la crea Docker queda de root y el worktree no se puede borrar) y la imagen `wt-x-app` como tag de la compartida (si no, compose construye ~1,2 GB por worktree) |
| `make rama-cerrar SLUG=x` | Se niega con cambios sin commitear, conflicto, migraciones de número repetido entre `development` y la rama, o contenedores montados desde el worktree (salvo su stack `wt-x`). Merge `--no-ff` a `development`, push, y borra worktree (lista antes los ignorados de su `scratch/`), rama local, rama remota (solo si está mergeada; si no, avisa), stack y recursos Docker `wt-x` y `scratch/planes/x.md` |
| `make promover` | `development` → `main` por fast-forward y push, después de `make test` (y `make web-check` si el rango cambió `web/`) sobre el checkout principal: se niega si fallan, si `development` no está pusheado o si no es fast-forward. Las sobras se muestran como aviso |
| `make sobras` | Solo lectura: lo que sobra (ramas y worktrees mergeados, stashes, checkout principal sucio, `scratch/wt-*` huérfanas, Docker `wt-*`, imágenes `*-app` de proyectos sin contenedores, planes de más de 30 días sin rama), con el comando para limpiar cada cosa, y lo que está en curso (los planes de menos de 30 días sin rama cuentan acá). Sale con 1 si sobra algo |
| `make dev-wt-up`, `make dev-wt-down` | Desde `scratch/wt-x`: stack chico del worktree (abajo). `dev-up`, `dev-migrate`, `dev-reset` y `dev-wa-qr-up` se niegan fuera del checkout principal |

El stack de :8211 monta el checkout principal, no los worktrees (`make dev-health` imprime desde qué carpeta monta `app`).
Para probar un worktree, desde `scratch/wt-x`: `make dev-wt-up` levanta un stack chico, proyecto compose `wt-x`
(`docker-compose.wt.yml`): Postgres propio y `app` con el código y las migraciones del worktree (imagen `wt-x-app`,
código montado con recarga); aplica las migraciones y el seed en cada `up`, así que una migración nueva se aplica
volviendo a correrlo. **Sin voz:** no levanta `agent`, LiveKit ni `tools-runner` (la app arranca sin ellos; las llamadas
por el navegador y las herramientas de código se prueban en el :8211 después de `rama-cerrar`). Usa las credenciales de
`.env.dev` y deja vacío lo que manda algo afuera (Resend, WhatsApp, MercadoPago, LiveKit), y la inferencia es la de
`.env.dev`. El puerto sale del slug (8300-8699; `WT_PORT=n` elige otro); al levantar imprime URL, login y el comando de
Vite (`cd web && VITE_API_PROXY=http://127.0.0.1:<puerto> npx vite --port <puerto+500>`). `make dev-wt-down` lo baja y
borra su base; `rama-cerrar` también lo baja. Alternativa rápida sin Docker: `make dev-backend` (SQLite en `scratch/dev.db`,
:8111, `PORT=n` cambia el puerto), con las mismas claves vacías: no ejercita Postgres ni las restricciones de la base.
`make test` y `make web-check` corren igual que en el checkout principal.

## Entorno local

`make dev-up` crea `.env.dev` si falta, compila, migra y levanta el stack con el código del repo; al final imprime la URL
y el admin. Volver a verlos: `make dev-login`. Es **http://192.168.1.99:8211** (cualquier equipo de la LAN; `DEV_PORT` en `.env.dev`).

| Comando | Qué hace |
|---|---|
| `make dev-up` | Levanta o actualiza todo. Hace falta tras cambiar `web/`, `requirements.txt` o el `Dockerfile` |
| `make dev-web` | UI con recarga al instante en `:5173`, contra la API local |
| `make dev-restart S=agent` | Toma cambios en el worker de voz. La API (`app/`) se recarga sola |
| `make dev-migrate` | Migraciones y seed |
| `make dev-agents-reference` | Como `make agents-reference` (agentes de `atentina` con la referencia reescrita) sobre la base local: `SLUG=`, `APPLY=1` |
| `make dev-wa-qr-up`, `dev-wa-qr-down`, `dev-wa-qr-logs` | Crea el rol `wa_qr`, levanta el bucle local de WhatsApp por QR (gw en `atentina-dev` y el stack del VPS como proyecto `waqr-dev`) y sigue sus logs; usa `.env.dev` y `deploy/wa-qr-vps/.env.dev-local` (requiere `make dev-up` antes) |
| `make dev-wa-qr-env` | Agrega a un `.env.dev` existente solo las variables `WA_QR_*` que falten sin tocar las demás y crea/actualiza `deploy/wa-qr-vps/.env.dev-local` coherente con ese `.env.dev` |
| `make dev-wa-qr-vps-deploy`, `dev-wa-qr-vps-status`, `dev-wa-qr-vps-down`, `dev-wa-qr-tunnel-status` | Operan el stack de WhatsApp por QR en el VPS real con `.env.dev` (el gw de dev en `atentina-dev` apunta a `WA_QR_VPS_ENDPOINT` del `.env.dev`); para la prueba real, `~/waqr/.env` del VPS con los mismos secretos y base de desarrollo ([`docs/features/WHATSAPP_QR.md`](features/WHATSAPP_QR.md), Probar) |
| `make wa-qr-db` | Crea o actualiza el rol `wa_qr` (solo `wa_qr_auth`) en la base de la plataforma; idempotente |
| `make wa-qr-test` | Tests del sidecar de WhatsApp por QR (`node --test` en `node:22-alpine` con un `postgres:16-alpine` temporal) |
| `make dev-health`, `dev-ps`, `dev-logs S=app`, `dev-psql` | Estado y diagnóstico |
| `make dev-down`, `make dev-reset` | Para el stack; borra base y audios |
| `make test`, `make web-check` | Tests sin modelo real, como siempre |
| `make test N=0 ARGS="tests/test_api.py"` | Serie (para depurar con `pdb`/`-s`); `N` son los workers de pytest-xdist (default 6) |
| `make test ARGS="--lf"` | Repite lo que falló en la corrida anterior (la caché vive en `scratch/.pytest_cache`; dos sesiones del mismo checkout la comparten: `--lf` puede sumar tests de la otra) |
| `make test-afectados` | Corre solo los tests afectados por el diff contra `origin/development` (o `ARCHIVOS="..."`); si el cambio es central, corre la suite completa. `LISTAR=1` solo lista, con el motivo |
| `make web-test`, `make web-afectados` | Tests de la UI (`vitest`, sin `npm ci`); los afectados por el diff (`vitest related`) |
| `make test-image` | Reconstruye la imagen de `app` si `make test` avisa que le falta `pytest-xdist` |

**Tests afectados:** `make test` en suite completa (sin `ARGS`) escribe `scratch/test-mapa.json` (el del checkout principal, también desde un worktree): qué archivos de
`app/`, `migrations/`, `crm/` y `scripts/` ejecuta cada archivo de test, con el tiempo por archivo
(`tests/mapa_plugin.py`, ~2 % de sobrecosto). `scripts/dev/tests_afectados.py` elige con ese mapa los tests del diff
(`make test-afectados`) y corre la suite completa si el cambio es central (`tests/conftest.py`, `tests/helpers.py`,
`pytest.ini`, `requirements.txt`, `app/models/**`, `app/db.py`, `app/config.py`, `migrations/env.py`), si un `.py` de
`app/`, `migrations/`, `crm/` o `scripts/` no está en el mapa (los `.py` de otras carpetas se ignoran) o si lo elegido pasa del 60 % del tiempo de la suite. Limitación: el código a nivel de módulo (clases
de `app/models/`, constantes, `Settings`) corre al importar y no queda atribuido a ningún test; archivo sin tests en
el mapa ⇒ suite completa. El cierre de cada tarea sigue siendo la suite completa.

**Qué corre** (`docker-compose.dev.yml`, proyecto `atentina-dev`): `db`, `migrate`, `app`, `agent`, `tools-runner`,
`tools-egress` y `livekit`, con base, audios, red y LiveKit propios. El gateway `wa-qr-gw` (WhatsApp por QR) hereda
con `extends` el servicio de producción (`docker-compose.yml`: perfil `wa-qr-gw`, `read_only`, sin `env_file` ni
volumen) y el sidecar corre en el stack del VPS local como proyecto `waqr-dev`
(`deploy/wa-qr-vps/docker-compose.yml`, `.env` propio en `deploy/wa-qr-vps/.env.dev-local`); los levanta juntos
`make dev-wa-qr-up`. El sidecar guarda sus sesiones cifradas en `wa_qr_auth` (Postgres de desarrollo, rol `wa_qr`)
por el túnel. `scripts/dev_env.sh` genera los dos pares WireGuard, el token, la store key y la clave del rol al
crear un `.env.dev` nuevo (y crea `.env.dev-local`). Sobre un `.env.dev` existente, `make dev-wa-qr-env` agrega
solo las variables `WA_QR_*` que falten sin tocar las demás (en especial `POSTGRES_PASSWORD`) y crea o actualiza
`deploy/wa-qr-vps/.env.dev-local` con el mismo token, clave del rol, base, par WireGuard del VPS y store key.

**Qué no se puede probar:** teléfono (no hay Asterisk ni SIP; nunca dos Asterisk), WhatsApp Cloud API (Meta), cobros y
mails (sin clave, no se envían: los mails quedan en `make dev-logs S=app`), túnel ni monitoreo. Eso se valida en
producción con cuidado. **WhatsApp por QR (no oficial) sí se prueba en local**, con el bucle `waqr-dev` (gw y sidecar) y un número de
prueba descartable; nunca con el número de Atentina ni con uno de un cliente.

**Voz en el navegador:** el micrófono exige HTTPS o `localhost`. Desde otro equipo, por la URL de la LAN, la llamada de
prueba no toma el micrófono: abrir un túnel con `ssh -L 8211:127.0.0.1:8211 -L 7880:127.0.0.1:7880 192.168.1.99` y entrar por `http://localhost:8211`.

**Trampas:**
- **La inferencia es la de producción:** `.env.dev` apunta al proxy de server2 (`http://192.168.1.98:8100/{llm,stt,tts}/v1`,
  [`INFRA.md`](INFRA.md), "Servicios"). Lo que se prueba en desarrollo compite con las llamadas: nada de cargas, y
  `make eval-llm`, `mcp-eval` y `stt-eval` fuera de horario. Recrear un modelo en server2 corta también desarrollo (502 en su path).
- **Un pedido al TTS sin `voice` o con `"default"` tumba el TTS de producción** (todo da 500 hasta reiniciar `vllm-tts` en
  server2). El código de la plataforma no lo manda; un `curl` o código a medio hacer sí puede: siempre una voz del catálogo.
  El proxy no lo filtra (riesgo aceptado).
- Un cambio de modelo se prueba con su override y el test de capacidad ([`INFRA.md`](INFRA.md)).
- `.env.dev` no se versiona y no lleva credenciales de producción, salvo `VLLM_API_KEY` (la de server2, copiada del `.env` con
  los nombres de los modelos). Si cambia el modelo del LLM, actualizar `.env.dev.example` y `.env.dev`, o el LLM da 404.
- `make dev-backend` (SQLite, `:8111`) sigue para mirar la UI rápido, pero lee las `LIVEKIT_*` y demás claves del `.env`.

## Deploy

Se le pide al agente `deploy`, diciendo qué se probó. Mira qué cambió entre server2 y `origin/main`, baja el código con
`git pull --ff-only` y corre solo los `make` que hacen falta; lo que corta llamadas pasa por `make calls-active`. La tabla de
qué comando corresponde a cada cambio está en el agente. `make deploy-status` muestra lo desplegado y lo pendiente, sin tocar nada.

Vuelta atrás: `git revert` en `main` y otro deploy, nunca mover server2 a otro commit. Una migración que transforma
datos se deshace con `make migrate-down REV=<la anterior>` **antes** del revert (0057: restaura desde `definition_legacy`);
si aborta porque se guardaron definiciones nuevas sin copia, se restaura el backup en vez de insistir.

`landing/` se publica aparte: Render compila al llegar el push a la rama que sigue ([`features/LANDING.md`](features/LANDING.md)). Un push con cambios ahí ya es público, sin pasar por el agente.
