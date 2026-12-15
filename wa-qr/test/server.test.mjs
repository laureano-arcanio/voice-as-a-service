import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { createServer } from '../src/server.mjs';
import { createSessionManager } from '../src/sessions.mjs';

const TOKEN = 'tok-test';
const SID = `qr${'b'.repeat(30)}`;
const OTHER_SID = `qr${'c'.repeat(30)}`;

async function startServer(t, { fakeSocket } = {}) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'wa-qr-test-'));
  const sockets = [];
  const emitted = [];
  const emit = (sessionId, event) => { emitted.push({ sessionId, event }); };
  const openSocket = fakeSocket || (async (handlers) => {
    const socket = {
      handlers,
      driver: {
        registered: () => false,
        calls: [],
        sendText: async (jid, text) => {
          socket.driver.calls.push(['sendText', jid, text]);
          return { id: 'OUT1', key: { id: 'OUT1', remoteJid: jid, fromMe: true } };
        },
        markRead: async (keys) => { socket.driver.calls.push(['markRead', keys]); },
        requestPairingCode: async (phone) => {
          socket.driver.calls.push(['pairing', phone]);
          return 'ABCD1234';
        },
        logout: async () => { socket.driver.calls.push(['logout']); },
        close: async () => { socket.driver.calls.push(['close']); },
      },
    };
    sockets.push(socket);
    return socket.driver;
  });
  const manager = createSessionManager({
    dir,
    emit,
    openSocket,
    qrToDataUrl: async () => 'data:image/png;base64,QR',
    reconnectDelay: () => 60_000,
  });
  const server = createServer({ token: TOKEN, manager });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    await new Promise((resolve) => server.close(resolve));
    await fs.rm(dir, { recursive: true, force: true });
  });
  const request = async (method, route, { body, token = TOKEN } = {}) => {
    const headers = {};
    if (token !== null) headers.authorization = `Bearer ${token}`;
    if (body !== undefined) headers['content-type'] = 'application/json';
    const response = await fetch(`${base}${route}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await response.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { /* vacío */ }
    return { status: response.status, json };
  };
  const waitFor = async (predicate) => {
    for (let i = 0; i < 50; i++) {
      if (await predicate()) return;
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    throw new Error('condición no cumplida');
  };
  return { request, sockets, emitted, manager, waitFor };
}

test('401 sin token o con otro token, 400 con sid inválido', async (t) => {
  const { request } = await startServer(t);
  assert.equal((await request('POST', `/sessions/${SID}`, { token: null })).status, 401);
  assert.equal((await request('GET', `/sessions/${SID}`, { token: 'otro' })).status, 401);
  assert.equal((await request('POST', '/sessions/no-es-sid')).status, 400);
  assert.equal((await request('GET', '/otra/ruta')).status, 404);
});

test('404 si la sesión no existe, 409 not_connected sin conectar', async (t) => {
  const { request, waitFor } = await startServer(t);
  const missing = await request('GET', `/sessions/${OTHER_SID}`);
  assert.equal(missing.status, 404);
  assert.equal(missing.json.error, 'session_not_found');
  assert.equal((await request('DELETE', `/sessions/${OTHER_SID}`)).status, 204);

  const created = await request('POST', `/sessions/${SID}`);
  assert.equal(created.status, 202);
  assert.equal(created.json.status, 'starting');

  const get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.status, 200);
  assert.deepEqual(get.json, {
    status: 'starting', qr_png: null, pairing_code: null, phone: null, reason: null,
  });

  const send = await request('POST', `/sessions/${SID}/messages`, { body: { to: '5493511234567', text: 'hola' } });
  assert.equal(send.status, 409);
  assert.equal(send.json.error, 'not_connected');

  const pairing = await request('POST', `/sessions/${SID}/pairing-code`, { body: { phone: '5493511234567' } });
  assert.equal(pairing.status, 409);
  assert.equal(pairing.json.error, 'not_qr');

  const read = await request('POST', `/sessions/${SID}/read`, { body: { id: 'NOPE' } });
  assert.equal(read.status, 204);

  assert.equal((await request('DELETE', `/sessions/${SID}`)).status, 204);
  assert.equal((await request('GET', `/sessions/${SID}`)).status, 404);
});

test('flujo QR, pairing-code, envío, eco propio descartado y conexión', async (t) => {
  const { request, sockets, emitted, waitFor } = await startServer(t);
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);

  await waitFor(() => sockets.length === 1);
  const handlers = sockets[0].handlers;
  handlers.onQr('2@qr-data');
  let get = await request('GET', `/sessions/${SID}`);
  await waitFor(async () => {
    get = await request('GET', `/sessions/${SID}`);
    return get.json.qr_png === 'data:image/png;base64,QR';
  });
  assert.equal(get.json.status, 'qr');
  assert.equal(get.json.qr_png, 'data:image/png;base64,QR');

  const code = await request('POST', `/sessions/${SID}/pairing-code`, { body: { phone: '+54 9 351 123 4567' } });
  assert.equal(code.status, 200);
  assert.equal(code.json.code, 'ABCD1234');
  assert.deepEqual(sockets[0].driver.calls.at(-1), ['pairing', '5493511234567']);
  const second = await request('POST', `/sessions/${SID}/pairing-code`, { body: { phone: '5493511234567' } });
  assert.equal(second.status, 409);
  assert.equal(second.json.error, 'pairing_code_requested');
  get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.json.pairing_code, 'ABCD1234');

  handlers.onOpen({ phone: '5493510001111' });
  get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.json.status, 'connected');
  assert.equal(get.json.phone, '5493510001111');
  assert.equal(get.json.qr_png, null);

  const sent = await request('POST', `/sessions/${SID}/messages`, {
    body: { to: '5493511234567', text: 'respuesta' },
  });
  assert.equal(sent.status, 200);
  assert.deepEqual(sent.json, { id: 'OUT1' });
  assert.deepEqual(sockets[0].driver.calls.at(-1), ['sendText', '5493511234567@s.whatsapp.net', 'respuesta']);

  const now = Math.floor(Date.now() / 1000);
  handlers.onUpsert({
    type: 'notify',
    messages: [
      // eco del mensaje que envió el sidecar: no se emite
      { key: { id: 'OUT1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true }, messageTimestamp: now, message: { conversation: 'respuesta' } },
      // entrante nuevo
      { key: { id: 'IN1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: false }, messageTimestamp: now, pushName: 'Ana', message: { conversation: 'hola' } },
    ],
  });
  handlers.onUpdate([{ key: { id: 'OUT1', remoteJid: '5493511234567@s.whatsapp.net' }, update: { status: 3 } }]);
  await waitFor(() => emitted.length >= 4);
  assert.ok(emitted.some((e) => e.sessionId === SID && e.event.type === 'message' && e.event.id === 'IN1'));
  assert.ok(!emitted.some((e) => e.event.type === 'echo' && e.event.id === 'OUT1'));
  assert.ok(emitted.some((e) => e.event.type === 'status' && e.event.id === 'OUT1' && e.event.status === 'delivered'));
  assert.ok(emitted.some((e) => e.event.type === 'connection' && e.event.status === 'connected'));

  const read = await request('POST', `/sessions/${SID}/read`, { body: { id: 'IN1' } });
  assert.equal(read.status, 204);
  assert.equal(sockets[0].driver.calls.at(-1)[0], 'markRead');
});

test('desvinculado (logged_out) borra la carpeta y pasa a disconnected', async (t) => {
  const { request, sockets, emitted, waitFor } = await startServer(t);
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });
  sockets[0].handlers.onClose({ code: 'logged_out', qrExhausted: false });
  await waitFor(() => emitted.some((e) => e.event.type === 'connection' && e.event.reason === 'logged_out'));
  const get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.json.status, 'disconnected');
  assert.equal(get.json.reason, 'logged_out');
});

test('QR vencido pasa a disconnected/qr_timeout y POST lo renueva', async (t) => {
  const { request, sockets, waitFor } = await startServer(t);
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onQr('qr-viejo');
  sockets[0].handlers.onClose({ code: 'connection_lost', qrExhausted: true });
  let get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.json.status, 'disconnected');
  assert.equal(get.json.reason, 'qr_timeout');
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 2);
  get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.json.status, 'starting');
});
