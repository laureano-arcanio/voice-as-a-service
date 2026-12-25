#!/usr/bin/env bash
# Prueba aislada del gateway de wa-qr (make wa-qr-gw-test, docs/features/WHATSAPP_QR.md): arma la imagen
# real, una red Docker temporal con dos gw (server2 y vps), servidores HTTP/TCP de prueba como app, wa-qr
# y db, y verifica puertos, topes, health, claves y aislamiento. No usa el stack ni server2; limpia todo.
set -euo pipefail
cd "$(dirname "$0")/../.."

NAME="waqr-gw-test-$$"
NET_WAN="$NAME-wan"
NET_S2="$NAME-s2"
NET_LINK="$NAME-link"
S2GW="$NAME-gw-s2"
VPSGW="$NAME-gw-vps"
APP="$NAME-app"
DB="$NAME-db"
WAQR="$NAME-waqr"
MEDIA="$NAME-media"
BAD="$NAME-bad"
GW_IMAGE="$NAME:img"

mkdir -p scratch
TMP="$(mktemp -d "$PWD/scratch/waqr-gw-test-XXXXXX")"
HAD_TAG_IMAGE=0
docker image inspect waqr-gw >/dev/null 2>&1 && HAD_TAG_IMAGE=1

cleanup() {
    docker rm -f "$S2GW" "$VPSGW" "$APP" "$DB" "$WAQR" "$MEDIA" "$BAD" >/dev/null 2>&1 || true
    docker network rm "$NET_WAN" "$NET_S2" "$NET_LINK" >/dev/null 2>&1 || true
    docker rmi -f "$GW_IMAGE" >/dev/null 2>&1 || true
    [ "$HAD_TAG_IMAGE" = 1 ] || docker rmi -f waqr-gw >/dev/null 2>&1 || true
    rm -rf "$TMP"
}
trap cleanup EXIT

failed() { echo "FALLA: $*" >&2; exit 1; }
ok() { echo "ok: $*"; }

# --- Servidores y clientes de prueba (Node, sin dependencias externas) ---------------------------
cat > "$TMP/test.js" <<'JS'
'use strict';
const http = require('http');
const net = require('net');
const crypto = require('crypto');
const sha = (b) => crypto.createHash('sha256').update(b).digest('hex');
const mode = process.argv[2];

if (mode === 'app') {
    http.createServer((req, res) => {
        if (req.method === 'POST' && req.url === '/internal/wa-qr/events') {
            const chunks = [];
            req.on('data', (c) => chunks.push(c));
            req.on('end', () => {
                if ('cf-connecting-ip' in req.headers) { res.writeHead(404); res.end(); return; }
                const body = Buffer.concat(chunks);
                const out = JSON.stringify({
                    ok: true, method: req.method, url: req.url, headers: req.headers,
                    body: body.toString('utf8'), len: body.length,
                });
                res.writeHead(200, { 'content-type': 'application/json', 'content-length': Buffer.byteLength(out) });
                res.end(out);
            });
            return;
        }
        if (req.method === 'POST' && req.url === '/internal/wa-qr/calls/offer') {
            const chunks = [];
            req.on('data', (c) => chunks.push(c));
            req.on('end', () => {
                if ('cf-connecting-ip' in req.headers) { res.writeHead(404); res.end(); return; }
                const body = Buffer.concat(chunks).toString('utf8');
                res.writeHead(200, { 'content-type': 'application/json' });
                res.end(JSON.stringify({ action: 'ignore', echo: body, auth: req.headers['authorization'] || '' }));
            });
            return;
        }
        if (req.method === 'GET' && req.url === '/probe') {
            res.writeHead(200, { 'content-type': 'text/plain' });
            res.end('probe-ok');
            return;
        }
        res.writeHead(404);
        res.end();
    }).listen(8011, '0.0.0.0');
} else if (mode === 'waqr') {
    http.createServer((req, res) => {
        if (req.method === 'POST' && req.url === '/echo') {
            const chunks = [];
            req.on('data', (c) => chunks.push(c));
            req.on('end', () => {
                const body = Buffer.concat(chunks);
                const total = 4 * 1024 * 1024;
                res.writeHead(200, {
                    'Content-Type': 'application/octet-stream',
                    'Content-Length': String(total),
                    'X-Received-Len': String(body.length),
                    'X-Received-Sha': sha(body),
                });
                // Primer KB inmediato y el resto tras una pausa: el cliente detecta si hay buffering.
                res.write(Buffer.alloc(1024, 0x61));
                setTimeout(() => res.end(Buffer.alloc(total - 1024, 0x62)), 1500);
            });
            return;
        }
        if (req.method === 'GET' && req.url === '/health') {
            res.writeHead(200, { 'content-type': 'application/json' });
            res.end('{"status":"ok"}');
            return;
        }
        res.writeHead(404);
        res.end();
    }).listen(8090, '0.0.0.0');
} else if (mode === 'db') {
    net.createServer((sock) => {
        let buf = '';
        sock.on('data', (d) => {
            buf += d.toString('utf8');
            let i;
            while ((i = buf.indexOf('\n')) >= 0) {
                const line = buf.slice(0, i);
                buf = buf.slice(i + 1);
                sock.write(`db:${line}\n`);
            }
        });
        sock.on('error', () => {});
    }).listen(5432, '0.0.0.0');
} else if (mode === 'events') {
    const [host, port] = process.argv.slice(3);
    const body = JSON.stringify({ session_id: 'qr' + 'a'.repeat(30), type: 'connection', status: 'connected' });
    const headers = {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer token-de-prueba',
        'X-Prueba': 'valor-intacto',
        'Host': 'gw-prueba:8091',
    };
    const request = (method, path, bodyBuf, hdrs) => new Promise((resolve) => {
        const h = Object.assign({}, hdrs || {});
        if (bodyBuf) h['Content-Length'] = String(Buffer.byteLength(bodyBuf));
        const req = http.request({ host, port: Number(port), path, method, headers: h }, (res) => {
            const chunks = [];
            res.on('data', (c) => chunks.push(c));
            res.on('end', () => resolve({ status: res.statusCode, body: Buffer.concat(chunks).toString('utf8') }));
        });
        req.on('error', (e) => resolve({ error: e.message }));
        req.end(bodyBuf || undefined);
    });
    (async () => {
        const out = {
            post: await request('POST', '/internal/wa-qr/events', body, headers),
            getEvents: await request('GET', '/internal/wa-qr/events', null, headers),
            getRoot: await request('GET', '/', null, headers),
            postOther: await request('POST', '/otra', '{"x":1}', Object.assign({ 'Content-Type': 'application/json' }, headers)),
            tooBig: await request('POST', '/internal/wa-qr/events', Buffer.alloc(1048577, 0x61), Object.assign({}, headers)),
        };
        let echo = null;
        try { echo = JSON.parse(out.post.body); } catch (e) { /* queda null */ }
        const ok = out.post.status === 200 && echo && echo.body === body &&
            echo.headers['x-prueba'] === 'valor-intacto' &&
            echo.headers['authorization'] === 'Bearer token-de-prueba' &&
            echo.headers['content-type'] === 'application/json' &&
            echo.headers['host'] === 'gw-prueba:8091' &&
            !('cf-connecting-ip' in echo.headers) &&
            out.getEvents.status === 404 && out.getRoot.status === 404 &&
            out.postOther.status === 404 && out.tooBig.status === 413;
        if (!ok) console.error('events:', JSON.stringify(out));
        process.exit(ok ? 0 : 1);
    })();
} else if (mode === 'media') {
    net.createServer((sock) => {
        sock.on('data', (d) => sock.write('m:' + d.toString('utf8')));
        sock.on('error', () => {});
    }).listen(8092, '0.0.0.0');
} else if (mode === 'offer') {
    const [host, port] = process.argv.slice(3);
    const body = JSON.stringify({ session_id: 'qr' + 'a'.repeat(30), call_id: 'c1', from: '+5491100000000', is_video: false, is_group: false });
    const hdrs = { 'Content-Type': 'application/json', 'Authorization': 'Bearer token-de-prueba' };
    const request = (method, path, bodyBuf) => new Promise((resolve) => {
        const h = Object.assign({}, hdrs);
        if (bodyBuf) h['Content-Length'] = String(Buffer.byteLength(bodyBuf));
        const req = http.request({ host, port: Number(port), path, method, headers: h }, (res) => {
            const chunks = [];
            res.on('data', (c) => chunks.push(c));
            res.on('end', () => resolve({ status: res.statusCode, body: Buffer.concat(chunks).toString('utf8') }));
        });
        req.on('error', (e) => resolve({ error: e.message }));
        req.end(bodyBuf || undefined);
    });
    (async () => {
        const out = {
            post: await request('POST', '/internal/wa-qr/calls/offer', body),
            get: await request('GET', '/internal/wa-qr/calls/offer'),
            other: await request('POST', '/internal/wa-qr/calls/otra', body),
            sub: await request('POST', '/internal/wa-qr/calls/offer/x', body),
            big: await request('POST', '/internal/wa-qr/calls/offer', Buffer.alloc(4097, 0x61)),
        };
        let echo = null;
        try { echo = JSON.parse(out.post.body); } catch (e) { /* queda null */ }
        const ok = out.post.status === 200 && echo && echo.echo === body && echo.auth === 'Bearer token-de-prueba' &&
            out.get.status === 404 && out.other.status === 404 && out.sub.status === 404 && out.big.status === 413;
        if (!ok) console.error('offer:', JSON.stringify(out));
        process.exit(ok ? 0 : 1);
    })();
} else if (mode === 'tcp-echo') {
    // expect = echo (vuelve "m:hola") o closed (la conexión se cierra o se rechaza sin datos).
    const [host, port, expect] = process.argv.slice(3);
    const sock = net.createConnection({ host, port: Number(port) });
    let got = '';
    const end = (ok, why) => { console.log(JSON.stringify({ ok, why, got })); process.exit(ok ? 0 : 1); };
    setTimeout(() => end(expect === 'closed' && got === '', 'timeout'), 6000);
    sock.on('connect', () => sock.write('hola\n'));
    sock.on('data', (d) => { got += d.toString('utf8'); if (expect === 'echo' && got === 'm:hola\n') end(true, 'echo'); });
    sock.on('error', () => end(expect === 'closed' && got === '', 'error'));
    sock.on('close', () => end(expect === 'closed' && got === '', 'close'));
} else if (mode === 'http-status') {
    const [host, port, method, path] = process.argv.slice(3);
    const req = http.request({ host, port: Number(port), path, method }, (res) => {
        res.resume();
        res.on('end', () => { console.log(res.statusCode); process.exit(0); });
    });
    req.on('error', (e) => { console.error(e.message); process.exit(1); });
    req.end();
} else if (mode === 'http-audio') {
    const [host, port] = process.argv.slice(3);
    const total = 4 * 1024 * 1024;
    const payload = Buffer.alloc(total);
    for (let i = 0; i < total; i++) payload[i] = i % 251;
    const wantSha = sha(payload);
    const start = Date.now();
    const req = http.request({
        host, port: Number(port), path: '/echo', method: 'POST',
        headers: { 'Content-Length': String(total), 'Content-Type': 'application/octet-stream' },
    }, (res) => {
        let firstAt = null;
        const chunks = [];
        res.on('data', (c) => {
            if (firstAt === null) firstAt = Date.now();
            chunks.push(c);
        });
        res.on('end', () => {
            const body = Buffer.concat(chunks);
            const ok = res.statusCode === 200 &&
                res.headers['x-received-len'] === String(total) &&
                res.headers['x-received-sha'] === wantSha &&
                body.length === total &&
                body[0] === 0x61 && body[1023] === 0x61 && body[1024] === 0x62 && body[total - 1] === 0x62 &&
                firstAt - start < 1200;
            console.log(JSON.stringify({
                status: res.statusCode, receivedLen: res.headers['x-received-len'],
                respLen: body.length, firstDelayMs: firstAt - start, totalMs: Date.now() - start, ok,
            }));
            process.exit(ok ? 0 : 1);
        });
    });
    req.on('error', (e) => { console.error('audio:', e.message); process.exit(1); });
    req.end(payload);
} else if (mode === 'http-media') {
    const [host, port, totalRaw, expectRaw] = process.argv.slice(3);
    const total = Number(totalRaw);
    const expect = Number(expectRaw || 200);
    const payload = Buffer.alloc(total, 0x63);
    const wantSha = sha(payload);
    const req = http.request({
        host, port: Number(port), path: '/echo', method: 'POST',
        headers: { 'Content-Length': String(total), 'Content-Type': 'video/mp4' },
    }, (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
            const body = Buffer.concat(chunks);
            if (expect === 413) {
                console.log(JSON.stringify({ status: res.statusCode, ok: res.statusCode === 413 }));
                process.exit(res.statusCode === 413 ? 0 : 1);
                return;
            }
            const ok = res.statusCode === 200 &&
                res.headers['x-received-len'] === String(total) &&
                res.headers['x-received-sha'] === wantSha &&
                body.length === 4 * 1024 * 1024;
            console.log(JSON.stringify({ status: res.statusCode, receivedLen: res.headers['x-received-len'], ok }));
            process.exit(ok ? 0 : 1);
        });
    });
    req.on('error', (e) => { console.error('media:', e.message); process.exit(1); });
    req.end(payload);
} else if (mode === 'tcp-idle') {
    const [host, port, idleMs] = process.argv.slice(3);
    const sock = net.createConnection({ host, port: Number(port) });
    const overall = setTimeout(() => { console.error('tcp: timeout'); process.exit(1); }, Number(idleMs) + 30000);
    let buf = '';
    let step = 0;
    const fail = (m) => { console.error('tcp:', m); process.exit(1); };
    sock.on('connect', () => sock.write('uno\n'));
    sock.on('data', (d) => {
        buf += d.toString('utf8');
        if (step === 0 && buf.includes('db:uno\n')) {
            step = 1;
            setTimeout(() => sock.write('dos\n'), Number(idleMs));
        } else if (step === 1 && buf.includes('db:dos\n')) {
            clearTimeout(overall);
            sock.end();
            console.log(JSON.stringify({ ok: true, idleMs: Number(idleMs) }));
            process.exit(0);
        }
    });
    sock.on('error', (e) => fail(e.message));
    sock.on('close', () => { if (step !== 1 || !buf.includes('db:dos\n')) fail('cerro antes de tiempo'); });
}
JS
chmod 644 "$TMP/test.js"

# --- Imagen del gw y claves ---------------------------------------------------------------------
docker build -q -t "$GW_IMAGE" deploy/wa-qr-gw >/dev/null || failed "no se pudo construir la imagen del gw"
genkey() { docker run --rm --entrypoint wg "$GW_IMAGE" genkey; }
pubkey() { printf '%s' "$1" | docker run --rm -i --entrypoint wg "$GW_IMAGE" pubkey; }
S2_PRIV="$(genkey)"; S2_PUB="$(pubkey "$S2_PRIV")"
VPS_PRIV="$(genkey)"; VPS_PUB="$(pubkey "$VPS_PRIV")"

# --- Redes aisladas: wan (UDP del túnel), s2 (compose de server2), link (red del VPS) ------------
docker network create --subnet 10.231.0.0/24 "$NET_WAN" >/dev/null
docker network create --internal --subnet 10.231.1.0/24 "$NET_S2" >/dev/null
docker network create --internal --subnet 10.231.2.0/24 "$NET_LINK" >/dev/null

gw_run() {
    local name="$1" role="$2" priv="$3" peer="$4" extra="$5"
    # shellcheck disable=SC2086
    docker run -d --name "$name" \
        --cap-drop ALL --cap-add NET_ADMIN --cap-add SETUID --cap-add SETGID \
        --security-opt no-new-privileges:true \
        --sysctl net.ipv4.ip_forward=0 --sysctl net.ipv4.conf.all.forwarding=0 \
        --read-only --tmpfs /run:size=16m --tmpfs /tmp:size=8m --tmpfs /var/lib/nginx:size=8m \
        --memory 64m --pids-limit 64 \
        -e WA_QR_GW_ROLE="$role" \
        -e WA_QR_GW_PRIVATE_KEY="$priv" \
        -e WA_QR_GW_PEER_PUBLIC_KEY="$peer" \
        -e WA_AUDIO_MAX_BYTES=4194304 \
        -e WA_QR_MEDIA_MAX_BYTES=8388608 \
        $extra "$GW_IMAGE" >/dev/null
}

health_status() {
    docker exec "$1" sh -c 'printf "GET /health HTTP/1.0\r\n\r\n" | nc 127.0.0.1 8099' 2>/dev/null \
        | head -1 | awk '{print $2}' || true
}
wait_health() {
    local c="$1" want="$2" i
    for i in $(seq 1 50); do
        [ "$(health_status "$c")" = "$want" ] && return 0
        sleep 0.2
    done
    return 1
}

# --- 5: server2 arranca sin app ni db resolviendo y con el peer apagado (health 200) -----------
gw_run "$S2GW" server2 "$S2_PRIV" "$VPS_PUB" "-e WA_QR_GW_PEER_ENDPOINT=10.231.0.3:51820 --network $NET_WAN --ip 10.231.0.2"
docker network connect --ip 10.231.1.2 "$NET_S2" "$S2GW"
wait_health "$S2GW" 200 || { docker logs "$S2GW" >&2 || true; failed "server2 gw sin app/db no dio health 200"; }
[ "$(docker inspect -f '{{.State.Running}}' "$S2GW")" = true ] || failed "server2 gw no queda vivo"
ok "server2 gw arranca sin app/db resolviendo; health 200 con peer apagado"

gw_run "$VPSGW" vps "$VPS_PRIV" "$S2_PUB" "--network $NET_WAN --ip 10.231.0.3"
docker network connect --ip 10.231.2.2 "$NET_LINK" "$VPSGW"
wait_health "$VPSGW" 200 || { docker logs "$VPSGW" >&2 || true; failed "vps gw no dio health 200"; }

# --- 8: nginx (PID 1) no hereda la clave privada de WireGuard en su entorno -----------------------
for gw in "$S2GW" "$VPSGW"; do
    env1="$(docker exec -u nginx "$gw" sh -c 'tr "\0" "\n" < /proc/1/environ')" \
        || failed "no se pudo leer /proc/1/environ como nginx en $gw"
    [ -n "$env1" ] || failed "/proc/1/environ vacio en $gw"
    printf '%s\n' "$env1" | grep -q '^WA_QR_GW_PRIVATE_KEY=' && failed "el environ de nginx en $gw contiene WA_QR_GW_PRIVATE_KEY"
    printf '%s\n' "$env1" | grep -qF "$S2_PRIV" && failed "el environ de nginx en $gw contiene la clave de server2"
    printf '%s\n' "$env1" | grep -qF "$VPS_PRIV" && failed "el environ de nginx en $gw contiene la clave del vps"
done
ok "/proc/1/environ de los gw no contiene WA_QR_GW_PRIVATE_KEY ni la clave privada"

# Handshake por el túnel (server2 inicia; se dispara tráfico por si el keepalive tarda).
handshake_ok() { docker exec "$S2GW" wg show wg0 latest-handshakes 2>/dev/null | awk '{print $2}' | grep -qE '^[1-9][0-9]*$'; }
for _ in $(seq 1 30); do
    handshake_ok && break
    docker exec "$S2GW" sh -c 'wget -T 1 -qO- http://10.77.0.2:8090/health >/dev/null 2>&1 || true' >/dev/null 2>&1 || true
    sleep 1
done
handshake_ok || failed "no hubo handshake WireGuard entre los dos gw"
ok "handshake WireGuard"
for gw in "$S2GW" "$VPSGW"; do
    docker logs "$gw" 2>&1 | grep -qF "$S2_PRIV" && failed "un log del gw imprimio la clave privada de server2"
    docker logs "$gw" 2>&1 | grep -qF "$VPS_PRIV" && failed "un log del gw imprimio la clave privada del vps"
done

# --- Servidores de prueba: app y db en la red de server2, wa-qr en la red link -----------------
docker run -d --name "$APP" --network "$NET_S2" --ip 10.231.1.3 --network-alias app \
    -v "$TMP/test.js:/test.js:ro" --entrypoint node node:22-alpine /test.js app >/dev/null
docker run -d --name "$DB" --network "$NET_S2" --ip 10.231.1.4 --network-alias db \
    -v "$TMP/test.js:/test.js:ro" --entrypoint node node:22-alpine /test.js db >/dev/null
docker run -d --name "$WAQR" --network "$NET_LINK" --ip 10.231.2.3 --network-alias wa-qr \
    -v "$TMP/test.js:/test.js:ro" --entrypoint node node:22-alpine /test.js waqr >/dev/null
sleep 0.5

# --- 1: eventos desde el lado vps (gw:8091) -----------------------------------------------------
docker exec "$WAQR" node /test.js events 10.231.2.2 8091 \
    || failed "POST events por gw:8091 no llego intacto o las rutas/métodos no dieron 404"
ok "POST /internal/wa-qr/events intacto por :8091; GET/otra, GET / y POST /otra 404; 1 MB+1 = 413"

# El server2 :8091 directo (desde el netns del gw vps, por el túnel) también cierra métodos y rutas.
s2_rule="$(docker exec "$VPSGW" sh -c 'printf "GET /internal/wa-qr/events HTTP/1.0\r\nHost: x\r\n\r\n" | nc 10.77.0.1 8091' 2>/dev/null | head -1 || true)"
[[ "$s2_rule" == *" 404 "* ]] || failed "server2 :8091 no dio 404 a GET events: $s2_rule"
s2_audio_rule="$(docker exec "$VPSGW" sh -c 'printf "GET / HTTP/1.0\r\nHost: x\r\n\r\n" | nc 10.77.0.1 8090' 2>/dev/null | head -1 || true)"
[[ "$s2_audio_rule" == *" 403 "* ]] || failed "server2 :8090 no rechaza al túnel: $s2_audio_rule"
# :8090 del vps escucha solo en wg0 (10.77.0.2), no en la red link.
link_out="$(docker exec "$WAQR" node /test.js http-status 10.231.2.2 8090 GET /health 2>&1 || true)"
[ "$link_out" != "200" ] || failed ":8090 del vps responde a la red link"

# --- 1 ter: oferta de llamada por :8091 (solo POST, 4 KB) y audio por :8092 -----------------------
docker exec "$WAQR" node /test.js offer 10.231.2.2 8091 \
    || failed "la oferta por gw:8091 no llegó intacta o las rutas/métodos/tope no dieron 404/413"
ok "POST /internal/wa-qr/calls/offer intacto por :8091; GET, otra ruta y subruta 404; 4 KB+1 = 413"
# Sin wa-qr-media (perfil apagado): el gw arranca y :8092 cierra la conexión.
closed_out="$(docker exec "$WAQR" node /test.js tcp-echo 10.231.2.2 8092 closed 2>&1)" \
    || failed ":8092 sin puente no cerró la conexión: $closed_out"
ok ":8092 sin wa-qr-media: el gw sigue vivo y cierra la conexión"
[ "$(health_status "$S2GW")" = 200 ] || failed "el gw de server2 dejó de dar health 200 sin wa-qr-media"
docker run -d --name "$MEDIA" --network "$NET_S2" --ip 10.231.1.5 --network-alias wa-qr-media \
    -v "$TMP/test.js:/test.js:ro" --entrypoint node node:22-alpine /test.js media >/dev/null
sleep 0.5
echo_out="$(docker exec "$WAQR" node /test.js tcp-echo 10.231.2.2 8092 echo 2>&1)" \
    || failed ":8092 no llegó al puente por el túnel: $echo_out"
ok ":8092 del VPS llega a wa-qr-media por el túnel (TCP pasante)"
# server2 escucha :8092 solo en wg0 (10.77.0.1) y con allow del VPS: la red de compose no llega.
s2_net_out="$(docker exec "$APP" node /test.js tcp-echo 10.231.1.2 8092 closed 2>&1)" \
    || failed ":8092 de server2 respondió a la red de compose: $s2_net_out"
docker exec "$S2GW" sh -c 'grep -q "allow 10.77.0.2;" /run/nginx.conf' || failed "falta allow del VPS en :8092 de server2"
ok ":8092 de server2 no es alcanzable desde la red de compose y solo permite 10.77.0.2"

# --- 2: :8090 del server2 al wa-qr con 4 MB de cuerpo y 4 MB de respuesta en stream -------------
audio_out="$(docker exec "$APP" node /test.js http-audio 10.231.1.2 8090 2>&1)" \
    || failed "audio :8090 fallo: $audio_out"
echo "$audio_out" | grep -q '"ok":true' || failed "audio :8090 respuesta inesperada: $audio_out"
ok ":8090 cuerpo de 4 MB y respuesta de 4 MB en stream"

# --- 2 bis: :8090 acepta hasta max(audio, medio) + 1 MB (4 MB audio, 8 MB media -> 9 MB) --------
media_out="$(docker exec "$APP" node /test.js http-media 10.231.1.2 8090 6291456 200 2>&1)" \
    || failed "media 6 MB por :8090 fallo: $media_out"
echo "$media_out" | grep -q '"ok":true' || failed "media 6 MB respuesta inesperada: $media_out"
media_big="$(docker exec "$APP" node /test.js http-media 10.231.1.2 8090 9437185 413 2>&1)" \
    || failed "media 9 MB+1 por :8090 no dio 413: $media_big"
echo "$media_big" | grep -q '"status":413' || failed "media 9 MB+1 respuesta inesperada: $media_big"
ok ":8090 pasa 6 MB (tope de media) y corta 9 MB+1 con 413"

# --- 3: TCP :5432 del vps al TCP de prueba; idle de 70 s y después escribe -----------------------
docker exec "$WAQR" node /test.js tcp-idle 10.231.2.2 5432 70000 \
    || failed "TCP :5432 idle 70 s fallo"
ok "TCP :5432 llega a db; conexión idle de 70 s sigue viva y escribe"

# --- 4: ip_forward = 0 en los dos gw y un paquete del gw vps a la IP del app no llega -----------
for gw in "$S2GW" "$VPSGW"; do
    [ "$(docker exec "$gw" cat /proc/sys/net/ipv4/ip_forward)" = 0 ] || failed "ip_forward no es 0 en $gw"
    [ "$(docker exec "$gw" cat /proc/sys/net/ipv4/conf/all/forwarding)" = 0 ] || failed "all.forwarding no es 0 en $gw"
done
# Se habilita temporalmente el destino del app en AllowedIPs del gw vps para que el paquete llegue a
# server2 gw y se compruebe que no lo reenvía (ip_forward=0); después se restaura.
fwd_out="$(docker exec -e PEER_PUB="$S2_PUB" "$VPSGW" sh -c '
    ip route add 10.231.1.3/32 dev wg0 || { echo ROUTE_FAIL; exit 0; }
    wg set wg0 peer "$PEER_PUB" allowed-ips 10.77.0.1/32,10.231.1.3/32 || { echo WG_FAIL; ip route del 10.231.1.3/32; exit 0; }
    ip route get 10.231.1.3 | grep -q "dev wg0" || echo ROUTE_FAIL
    wget -T 2 -qO- http://10.231.1.3:8011/probe; echo "rc=$?"
    wg set wg0 peer "$PEER_PUB" allowed-ips 10.77.0.1/32
    ip route del 10.231.1.3/32
' 2>&1 || true)"
case "$fwd_out" in
    *ROUTE_FAIL*) failed "no se pudo armar la ruta de prueba por wg0: $fwd_out" ;;
    *WG_FAIL*) failed "no se pudo ampliar AllowedIPs en la prueba: $fwd_out" ;;
    *probe-ok*) failed "un paquete del gw vps llego al app de prueba: $fwd_out" ;;
    *rc=0*) failed "el paquete del gw vps al app no fallo: $fwd_out" ;;
esac
ok "ip_forward=0 en los dos gw; paquete del gw vps a la IP del app no llega"

# --- 4 bis: el watcher reconstruye wg0 si se borra (watch_loop corre cada 30 s) --------------------
wg0_start=$(date +%s)
docker exec "$VPSGW" ip link del dev wg0 >/dev/null 2>&1 || failed "no se pudo borrar wg0 en el gw vps"
rebuilt=0
for _ in $(seq 1 80); do
    if docker exec "$VPSGW" ip link show dev wg0 2>/dev/null | grep -qE '[,<]UP[,>]' \
        && [ "$(health_status "$VPSGW")" = 200 ]; then
        rebuilt=1
        break
    fi
    sleep 0.5
done
elapsed=$(( $(date +%s) - wg0_start ))
[ "$rebuilt" = 1 ] || failed "el watcher no reconstruyo wg0 en 35 s"
[ "$elapsed" -le 35 ] || failed "wg0 tardo ${elapsed}s en volver (tope 35 s)"
ok "el watcher reconstruye wg0 borrada (${elapsed}s) y health sigue 200"

# --- 6: clave inválida: contenedor vivo, health 503 con motivo, motivo en el log sin la clave ---
BADKEY="NO-DEBE-FILTRARSE-EN-LOGS-$$"
docker run -d --name "$BAD" --network none \
    --cap-drop ALL --cap-add NET_ADMIN --cap-add SETUID --cap-add SETGID \
    --security-opt no-new-privileges:true \
    --read-only --tmpfs /run:size=16m --tmpfs /tmp:size=8m --tmpfs /var/lib/nginx:size=8m \
    --memory 64m --pids-limit 64 \
    -e WA_QR_GW_ROLE=vps -e WA_QR_GW_PRIVATE_KEY="$BADKEY" -e WA_QR_GW_PEER_PUBLIC_KEY="$S2_PUB" \
    "$GW_IMAGE" >/dev/null
wait_health "$BAD" 503 || failed "gw con clave invalida no dio health 503"
bad_body="$(docker exec "$BAD" sh -c 'printf "GET /health HTTP/1.0\r\n\r\n" | nc 127.0.0.1 8099' 2>/dev/null)"
echo "$bad_body" | grep -q '"reason":"clave_privada_invalida"' || failed "health 503 sin motivo de clave invalida"
bad_logs="$(docker logs "$BAD" 2>&1)"
echo "$bad_logs" | grep -q 'clave_privada_invalida' || failed "el log no dice el motivo de la clave invalida"
if echo "$bad_logs" | grep -qF "$BADKEY"; then failed "el log imprimio la clave"; fi
sleep 1
[ "$(docker inspect -f '{{.State.Running}}' "$BAD")" = true ] || failed "el gw con clave invalida no queda vivo"
docker exec "$BAD" ps 2>/dev/null | grep -q -- '--watch' || failed "no sigue el reintento en segundo plano"
ok "clave invalida: contenedor vivo, health 503 con motivo y log sin la clave"

# --- 7: make wa-qr-wg-keys imprime un par válido y la pública coincide con wg pubkey -------------
keys="$(make --no-print-directory wa-qr-wg-keys)"
mapfile -t key_lines <<<"$keys"
[ "${#key_lines[@]}" -eq 2 ] || failed "wa-qr-wg-keys no imprimio exactamente dos lineas"
[ "${#key_lines[0]}" -eq 44 ] && [ "${#key_lines[1]}" -eq 44 ] || failed "wa-qr-wg-keys no imprimio claves de 32 bytes"
calc_pub="$(printf '%s' "${key_lines[0]}" | docker run --rm -i --entrypoint wg "$GW_IMAGE" pubkey)" \
    || failed "wa-qr-wg-keys no imprimio una clave privada valida"
[ "$calc_pub" = "${key_lines[1]}" ] || failed "la clave pública de wa-qr-wg-keys no coincide con wg pubkey"
ok "wa-qr-wg-keys imprime privada/pública validas"

echo "ok: wa-qr-gw-test completo"
