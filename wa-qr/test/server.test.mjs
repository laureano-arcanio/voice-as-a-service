import assert from 'node:assert/strict';
import test from 'node:test';
import { createServer } from '../src/server.mjs';
import { createSessionManager } from '../src/sessions.mjs';
import { createStore, StoreUnreadableError } from '../src/store.mjs';
import {
  dbQuery,
  ensureSchema,
  newSid,
  TEST_DSN,
  TEST_STORE_KEY,
} from './db.mjs';

await ensureSchema();

const TOKEN = 'tok-test';
const SID = newSid();
const OTHER_SID = newSid();
const captionHeader = (text) => Buffer.from(text, 'utf8').toString('base64url');

async function startServer(t, { fakeSocket, managerOptions = {}, serverOptions = {} } = {}) {
  const store = createStore({
    dsn: TEST_DSN,
    storeKey: TEST_STORE_KEY,
    log: { warn: () => {}, error: () => {} },
  });
  await store.deleteSession(SID);
  await store.deleteSession(OTHER_SID);
  const sockets = [];
  const emitted = [];
  const emit = (sessionId, event) => { emitted.push({ sessionId, event }); };
  const openSocket = fakeSocket || (async (handlers) => {
    const socket = {
      handlers,
      mediaTooLarge: false,
      downloaded: null,
      driver: {
        registered: () => false,
        calls: [],
        sendText: async (jid, text) => {
          socket.driver.calls.push(['sendText', jid, text]);
          return { id: 'OUT1', key: { id: 'OUT1', remoteJid: jid, fromMe: true } };
        },
        sendAudio: async (jid, data, opts) => {
          socket.driver.calls.push(['sendAudio', jid, Buffer.from(data).toString('utf8'), opts?.voice]);
          return { id: 'OUTA1', key: { id: 'OUTA1', remoteJid: jid, fromMe: true } };
        },
        sendMedia: async (jid, data, opts) => {
          socket.driver.calls.push([
            'sendMedia', jid, Buffer.from(data).toString('utf8'), opts?.type, opts?.mimetype, opts?.caption,
          ]);
          return { id: 'OUTM1', key: { id: 'OUTM1', remoteJid: jid, fromMe: true } };
        },
        downloadMedia: async (message, maxBytes) => {
          socket.driver.calls.push(['downloadMedia', message?.key?.id, maxBytes]);
          if (socket.mediaTooLarge) {
            const error = new Error('media_too_large');
            error.code = 'media_too_large';
            throw error;
          }
          socket.downloaded = message;
          return {
            data: Buffer.from('OggS-entrante'),
            mimeType: 'audio/ogg; codecs=opus',
          };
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
    store,
    emit,
    openSocket,
    qrToDataUrl: async () => 'data:image/png;base64,QR',
    reconnectDelay: () => 60_000,
    typingMaxMs: 0,
    readDelayMinMs: 0,
    readDelayMaxMs: 0,
    resumeSpreadMs: 0,
    ...managerOptions,
  });
  const server = createServer({ token: TOKEN, manager, ...serverOptions });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    await new Promise((resolve) => server.close(resolve));
    await manager.shutdown().catch(() => {});
    await store.deleteSession(SID).catch(() => {});
    await store.deleteSession(OTHER_SID).catch(() => {});
    await store.close();
  });
  const request = async (method, route, { body, raw, token = TOKEN, headers: extraHeaders = {} } = {}) => {
    const headers = { ...extraHeaders };
    if (token !== null) headers.authorization = `Bearer ${token}`;
    if (body !== undefined) headers['content-type'] = 'application/json';
    const payload = raw !== undefined ? raw : (body === undefined ? undefined : JSON.stringify(body));
    const response = await fetch(`${base}${route}`, { method, headers, body: payload });
    const buffer = Buffer.from(await response.arrayBuffer());
    const text = buffer.toString('utf8');
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { /* vacío o binario */ }
    return { status: response.status, json, text, buffer, headers: response.headers };
  };
  const waitFor = async (predicate) => {
    for (let i = 0; i < 50; i++) {
      if (await predicate()) return;
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    throw new Error('condición no cumplida');
  };
  return { request, sockets, emitted, manager, store, waitFor };
}

test('GET /health sin token y sin datos', async (t) => {
  const { request } = await startServer(t);
  const health = await request('GET', '/health', { token: null });
  assert.equal(health.status, 200);
  assert.deepEqual(health.json, { status: 'ok' });
});

test('401 sin token o con otro token, 400 con sid inválido', async (t) => {
  const { request } = await startServer(t);
  assert.equal((await request('POST', `/sessions/${SID}`, { token: null })).status, 401);
  assert.equal((await request('GET', `/sessions/${SID}`, { token: 'otro' })).status, 401);
  assert.equal((await request('POST', '/sessions/no-es-sid')).status, 400);
  assert.equal((await request('GET', '/otra/ruta')).status, 404);
});

test('404 si la sesión no existe, 409 not_connected sin conectar', async (t) => {
  const { request } = await startServer(t);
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
  handlers.onUpdate([{ key: { id: 'OUT1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true }, update: { status: 3 } }]);
  await waitFor(() => emitted.length >= 4);
  assert.ok(emitted.some((e) => e.sessionId === SID && e.event.type === 'message' && e.event.id === 'IN1'));
  assert.ok(!emitted.some((e) => e.event.type === 'echo' && e.event.id === 'OUT1'));
  assert.ok(emitted.some((e) => e.event.type === 'status' && e.event.id === 'OUT1' && e.event.status === 'delivered'));
  assert.ok(emitted.some((e) => e.event.type === 'connection' && e.event.status === 'connected'));

  const read = await request('POST', `/sessions/${SID}/read`, { body: { id: 'IN1' } });
  assert.equal(read.status, 204);
  await waitFor(() => sockets[0].driver.calls.some(([name]) => name === 'markRead'));
});

test('desvinculado (logged_out) borra las filas del store y pasa a disconnected', async (t) => {
  const { request, sockets, emitted, store, waitFor } = await startServer(t);
  const auth = await store.authState(SID);
  auth.state.creds.registered = true;
  await auth.saveCreds();
  await auth.state.keys.set({ 'pre-key': { x: { public: Buffer.from('a') } } });
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });
  sockets[0].handlers.onClose({ code: 'logged_out', qrExhausted: false });
  await waitFor(() => emitted.some((e) => e.event.type === 'connection' && e.event.reason === 'logged_out'));
  const get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.json.status, 'disconnected');
  assert.equal(get.json.reason, 'logged_out');
  await waitFor(async () => {
    const { rows } = await dbQuery('SELECT count(*)::int AS n FROM wa_qr_auth WHERE session_id = $1', [SID]);
    return rows[0].n === 0;
  });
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

test('resume retoma sesiones con creds y contactos del store tras un reinicio', async (t) => {
  const seen = [];
  const sent = [];
  const handlersList = [];
  const { request, manager, store, waitFor } = await startServer(t, {
    fakeSocket: async (handlers) => {
      seen.push(handlers.sessionId);
      handlersList.push(handlers);
      return {
        registered: () => true,
        sendText: async (jid) => { sent.push(jid); return { id: 'OUT2', key: null }; },
        markRead: async () => {},
        requestPairingCode: async () => 'ABCD1234',
        logout: async () => {},
        close: async () => {},
      };
    },
  });
  const auth = await store.authState(SID);
  auth.state.creds.registered = true;
  auth.state.creds.me = { id: '5493510001111:1@s.whatsapp.net' };
  await auth.saveCreds();
  await store.saveContacts(SID, {
    upserts: new Map([['123456789012345', '123456789012345@lid']]),
  });
  await manager.resume();
  await waitFor(() => seen.includes(SID));
  handlersList.find((h) => h.sessionId === SID).onOpen({ phone: '5493510001111' });
  assert.equal((await request('GET', `/sessions/${SID}`)).json.status, 'connected');
  const res = await request('POST', `/sessions/${SID}/messages`, { body: { to: '123456789012345', text: 'hola' } });
  assert.equal(res.status, 200);
  assert.deepEqual(sent, ['123456789012345@lid']);
});

test('store ilegible al retomar: disconnected/store_unreadable sin borrar filas', async (t) => {
  const { request, emitted, manager, store, waitFor } = await startServer(t, {
    fakeSocket: async () => { throw new StoreUnreadableError(); },
  });
  const auth = await store.authState(SID);
  await auth.saveCreds();
  await manager.resume();
  await waitFor(() => emitted.some((e) => e.sessionId === SID && e.event.type === 'connection'
    && e.event.status === 'disconnected' && e.event.reason === 'store_unreadable'));
  const get = await request('GET', `/sessions/${SID}`);
  assert.equal(get.status, 200);
  assert.equal(get.json.status, 'disconnected');
  assert.equal(get.json.reason, 'store_unreadable');
  const { rows } = await dbQuery('SELECT count(*)::int AS n FROM wa_qr_auth WHERE session_id = $1', [SID]);
  assert.equal(rows[0].n, 1);
});

test('shutdown cierra sockets y vacía contactos pendientes', async (t) => {
  const { request, sockets, manager, store, waitFor } = await startServer(t);
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  const now = Math.floor(Date.now() / 1000);
  sockets[0].handlers.onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'IN2', remoteJid: '5493511234567@s.whatsapp.net', fromMe: false },
      messageTimestamp: now,
      pushName: 'Ana',
      message: { conversation: 'hola' },
    }],
  });
  await manager.shutdown();
  assert.ok(sockets[0].driver.calls.some(([name]) => name === 'close'));
  assert.equal((await store.loadContacts(SID)).get('5493511234567'), '5493511234567@s.whatsapp.net');
});

test('audio entrante: se guarda en memoria acotada, se sirve por GET /media/{id} y vence', async (t) => {
  let clock = 100_000;
  const { request, sockets, emitted, waitFor } = await startServer(t, {
    managerOptions: { maxMedia: 2, mediaTtlMs: 1000, nowMs: () => clock },
    serverOptions: { maxAudioBytes: 1024 },
  });
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });

  const now = Math.floor(Date.now() / 1000);
  const audio = (id, extra = {}) => ({
    key: { id, remoteJid: '5493511234567@s.whatsapp.net', fromMe: false },
    messageTimestamp: now,
    pushName: 'Ana',
    message: { audioMessage: { mimetype: 'audio/ogg; codecs=opus' } },
    ...extra,
  });
  sockets[0].handlers.onUpsert({
    type: 'notify',
    messages: [
      audio('A1'),
      audio('A2'),
      { key: { id: 'T1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: false }, messageTimestamp: now, message: { conversation: 'hola' } },
      audio('E1', { key: { id: 'E1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true } }),
      audio('A3'),
    ],
  });
  await waitFor(() => emitted.length >= 4);
  assert.ok(emitted.some((e) => e.event.type === 'message' && e.event.message_type === 'audio' && e.event.id === 'A3'));

  // Tope de cantidad: A1 se descartó, ni los textos ni el eco propio se guardan.
  assert.equal((await request('GET', `/sessions/${SID}/media/A1`)).status, 404);
  assert.equal((await request('GET', `/sessions/${SID}/media/T1`)).json.error, 'media_not_found');
  assert.equal((await request('GET', `/sessions/${SID}/media/E1`)).status, 404);

  const got = await request('GET', `/sessions/${SID}/media/A3`);
  assert.equal(got.status, 200);
  assert.equal(got.text, 'OggS-entrante');
  assert.equal(got.headers.get('content-type'), 'audio/ogg; codecs=opus');
  assert.deepEqual(sockets[0].driver.calls.filter(([name]) => name === 'downloadMedia'), [
    ['downloadMedia', 'A3', 1024],
  ]);
  assert.equal(sockets[0].downloaded?.key?.id, 'A3');

  // Sin token no se sirve; sesión inexistente da 404.
  assert.equal((await request('GET', `/sessions/${SID}/media/A3`, { token: null })).status, 401);
  assert.equal((await request('GET', `/sessions/${OTHER_SID}/media/A3`)).status, 404);

  // Vencimiento: pasados mediaTtlMs ya no está.
  clock += 1001;
  assert.equal((await request('GET', `/sessions/${SID}/media/A2`)).status, 404);
  assert.equal((await request('GET', `/sessions/${SID}/media/A3`)).status, 404);
});

test('GET /media: 409 sin conectar y 413 si pasa el tope', async (t) => {
  const { request, sockets, waitFor } = await startServer(t, { serverOptions: { maxAudioBytes: 8 } });
  assert.equal((await request('GET', `/sessions/${SID}/media/A1`)).status, 404);
  assert.equal((await request('GET', `/sessions/${SID}/media/A1`)).json.error, 'session_not_found');

  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  const now = Math.floor(Date.now() / 1000);
  sockets[0].handlers.onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'A1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: false },
      messageTimestamp: now,
      message: { audioMessage: {} },
    }],
  });
  // Todavía no conectó: no se puede bajar.
  const notConnected = await request('GET', `/sessions/${SID}/media/A1`);
  assert.equal(notConnected.status, 409);
  assert.equal(notConnected.json.error, 'not_connected');

  sockets[0].handlers.onOpen({ phone: '5493510001111' });
  sockets[0].mediaTooLarge = true;
  const tooLarge = await request('GET', `/sessions/${SID}/media/A1`);
  assert.equal(tooLarge.status, 413);
  assert.equal(tooLarge.json.error, 'media_too_large');
});

test('POST /read responde 204 enseguida y la lectura sale después del azar', async (t) => {
  const timers = [];
  const fakeSetTimer = (fn, ms) => {
    const handle = { fn, ms, unref() {} };
    timers.push(handle);
    return handle;
  };
  const fakeClearTimer = (handle) => { if (handle) handle.cleared = true; };
  const { request, sockets, waitFor } = await startServer(t, {
    managerOptions: {
      readDelayMinMs: 300,
      readDelayMaxMs: 1500,
      setTimer: fakeSetTimer,
      clearTimer: fakeClearTimer,
      random: () => 0.5,
    },
  });
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });
  const sent = await request('POST', `/sessions/${SID}/messages`, {
    body: { to: '5493511234567', text: 'hola' },
  });
  assert.equal(sent.status, 200);
  const read = await request('POST', `/sessions/${SID}/read`, { body: { id: 'OUT1' } });
  assert.equal(read.status, 204);
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, 900);
  assert.equal(sockets[0].driver.calls.some(([name]) => name === 'markRead'), false);
  timers[0].fn();
  await waitFor(() => sockets[0].driver.calls.some(([name]) => name === 'markRead'));
});

test('tope de envíos: 429 send_limit en /messages y /audio', async (t) => {
  const { request, sockets, waitFor } = await startServer(t, {
    managerOptions: { sendsPerHour: 1, sendsPerDay: 0, typingMaxMs: 0 },
  });
  assert.equal((await request('POST', `/sessions/${SID}`)).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });
  const ok = await request('POST', `/sessions/${SID}/messages`, {
    body: { to: '5493511234567', text: 'uno' },
  });
  assert.equal(ok.status, 200);
  const limited = await request('POST', `/sessions/${SID}/messages`, {
    body: { to: '5493511234567', text: 'dos' },
  });
  assert.equal(limited.status, 429);
  assert.deepEqual(limited.json, { error: 'send_limit' });
  const audioLimited = await request('POST', `/sessions/${SID}/audio?to=5493511234567`, {
    raw: Buffer.from('OggS-res'),
  });
  assert.equal(audioLimited.status, 429);
  assert.deepEqual(audioLimited.json, { error: 'send_limit' });
});

test('POST /audio manda nota de voz con tope propio y valida la sesión', async (t) => {
  const { request, sockets, waitFor } = await startServer(t, { serverOptions: { maxAudioBytes: 8 } });
  const body = Buffer.from('OggS-res');
  // Sin conectar: 409.
  assert.equal((await request('POST', `/sessions/${SID}`, { body: {} })).status, 202);
  await waitFor(() => sockets.length === 1);
  const early = await request('POST', `/sessions/${SID}/audio?to=5493511234567`, { raw: body });
  assert.equal(early.status, 409);
  assert.equal(early.json.error, 'not_connected');

  sockets[0].handlers.onOpen({ phone: '5493510001111' });
  // Falta `to`, cuerpo vacío o de más: 400 / 413.
  assert.equal((await request('POST', `/sessions/${SID}/audio`, { raw: body })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/audio?to=5493511234567`, { raw: Buffer.alloc(0) })).status, 400);
  const tooLong = await request('POST', `/sessions/${SID}/audio?to=5493511234567`, { raw: Buffer.from('123456789') });
  assert.equal(tooLong.status, 413);
  assert.equal(tooLong.json.error, 'audio_too_large');

  const sent = await request('POST', `/sessions/${SID}/audio?to=5493511234567`, { raw: body });
  assert.equal(sent.status, 200);
  assert.deepEqual(sent.json, { id: 'OUTA1' });
  assert.deepEqual(sockets[0].driver.calls.at(-1), [
    'sendAudio', '5493511234567@s.whatsapp.net', 'OggS-res', true,
  ]);

  const silent = await request('POST', `/sessions/${SID}/audio?to=5493511234567&voice=0`, { raw: body });
  assert.equal(silent.status, 200);
  assert.equal(sockets[0].driver.calls.at(-1)[3], false);
  assert.equal((await request('POST', `/sessions/${SID}/audio?to=5493511234567`, { raw: body, token: null })).status, 401);
});

test('POST /media recibe el caption en X-Wa-Caption (base64url, UTF-16 y emojis)', async (t) => {
  const { request, sockets, waitFor } = await startServer(t, {
    serverOptions: { maxMediaBytes: 16 },
  });
  const image = Buffer.from('jpeg');
  const imageHeaders = { 'content-type': 'image/jpeg' };
  assert.equal((await request('POST', `/sessions/${SID}`, { body: {} })).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });

  const send = (header) => request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, {
    raw: image,
    headers: { ...imageHeaders, ...(header === undefined ? {} : { 'x-wa-caption': header }) },
  });

  // 512 emojis = 1024 unidades UTF-16: entra justo.
  const top = '😀'.repeat(512);
  const ok = await send(captionHeader(top));
  assert.equal(ok.status, 200);
  assert.deepEqual(ok.json, { id: 'OUTM1' });
  assert.deepEqual(sockets[0].driver.calls.at(-1), [
    'sendMedia', '5493511234567@s.whatsapp.net', image.toString('utf8'), 'image', 'image/jpeg', top,
  ]);

  // 1023 'a' + emoji (1025 unidades), 513 emojis (1026) y 1025 'a' se rechazan.
  for (const over of ['a'.repeat(1023) + '😀', '😀'.repeat(513), 'a'.repeat(1025)]) {
    const res = await send(captionHeader(over));
    assert.equal(res.status, 400);
    assert.deepEqual(res.json, { error: 'invalid_request' });
  }

  // Base64url inválido, largo modular imposible o bytes que no son UTF-8: 400.
  for (const bad of ['no-es-base64!', 'a', 'YQ=', 'YQ===', Buffer.from([0xff, 0xfe]).toString('base64url')]) {
    const res = await send(bad);
    assert.equal(res.status, 400);
    assert.deepEqual(res.json, { error: 'invalid_request' });
  }

  // Sin header, el caption vacío del header ausente; la query vieja sigue funcionando como compatibilidad.
  const legacy = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image&caption=viejo`, {
    raw: image, headers: imageHeaders,
  });
  assert.equal(legacy.status, 200);
  assert.equal(sockets[0].driver.calls.at(-1)[5], 'viejo');
});

test('POST /media con header y query: acepta ambos y prioriza el header', async (t) => {
  const { request, sockets, waitFor } = await startServer(t);
  const image = Buffer.from('jpeg');
  const headers = { 'content-type': 'image/jpeg' };
  assert.equal((await request('POST', `/sessions/${SID}`, { body: {} })).status, 202);
  await waitFor(() => sockets.length === 1);
  sockets[0].handlers.onOpen({ phone: '5493510001111' });

  // Header y query distintos: gana el header.
  const both = await request(
    'POST',
    `/sessions/${SID}/media?to=5493511234567&type=image&caption=${encodeURIComponent('viejo 😀')}`,
    { raw: image, headers: { ...headers, 'x-wa-caption': captionHeader('nuevo 😀') } },
  );
  assert.equal(both.status, 200);
  assert.equal(sockets[0].driver.calls.at(-1)[5], 'nuevo 😀');

  // Header inválido con query válida: 400, no cae a la query.
  const badHeader = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image&caption=viejo`, {
    raw: image, headers: { ...headers, 'x-wa-caption': 'no-es-base64!' },
  });
  assert.equal(badHeader.status, 400);
  assert.deepEqual(badHeader.json, { error: 'invalid_request' });

  // Header en el límite (1024 unidades UTF-16) con query vieja: gana el header y entra justo.
  const top = '😀'.repeat(512);
  const atLimit = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image&caption=viejo`, {
    raw: image, headers: { ...headers, 'x-wa-caption': captionHeader(top) },
  });
  assert.equal(atLimit.status, 200);
  assert.equal(sockets[0].driver.calls.at(-1)[5], top);
});

test('POST /media manda imagen y video, valida tipo, caption y tiene tope propio', async (t) => {
  const { request, sockets, emitted, waitFor } = await startServer(t, {
    serverOptions: { maxAudioBytes: 4, maxMediaBytes: 16 },
  });
  const image = Buffer.from('jpeg-body-12345'); // 15 bytes
  const video = Buffer.from('video-body-12345');
  const imageHeaders = { 'content-type': 'image/jpeg' };
  assert.equal((await request('POST', `/sessions/${SID}`, { body: {} })).status, 202);
  await waitFor(() => sockets.length === 1);

  // Sin conectar: 409, igual que /audio.
  const early = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, {
    raw: image, headers: imageHeaders,
  });
  assert.equal(early.status, 409);
  assert.equal(early.json.error, 'not_connected');

  sockets[0].handlers.onOpen({ phone: '5493510001111' });

  // Método, parámetros y content-type: 405 / 400.
  assert.equal((await request('GET', `/sessions/${SID}/media?to=5493511234567&type=image`)).status, 405);
  assert.equal((await request('POST', `/sessions/${SID}/media?type=image`, { raw: image, headers: imageHeaders })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567&type=audio`, { raw: image, headers: imageHeaders })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567`, { raw: image, headers: imageHeaders })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, { raw: video, headers: { 'content-type': 'video/mp4' } })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567&type=video`, { raw: video, headers: imageHeaders })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, { raw: image, headers: { 'content-type': 'application/octet-stream' } })).status, 400);
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, { raw: Buffer.alloc(0), headers: imageHeaders })).status, 400);
  const longCaption = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image&caption=${'a'.repeat(1025)}`, {
    raw: image, headers: imageHeaders,
  });
  assert.equal(longCaption.status, 400);
  assert.deepEqual(longCaption.json, { error: 'invalid_request' });

  // Imagen con el tope justo de caption (1024) y content-type con parámetros/mayúsculas.
  const maxCaption = 'b'.repeat(1024);
  const img = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image&caption=${maxCaption}`, {
    raw: image, headers: { 'content-type': 'IMAGE/JPEG; charset=binary' },
  });
  assert.equal(img.status, 200);
  assert.deepEqual(img.json, { id: 'OUTM1' });
  assert.deepEqual(sockets[0].driver.calls.at(-1), [
    'sendMedia', '5493511234567@s.whatsapp.net', image.toString('utf8'), 'image', 'image/jpeg', maxCaption,
  ]);

  // Video mp4.
  const vid = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=video&caption=clip`, {
    raw: video, headers: { 'content-type': 'video/mp4' },
  });
  assert.equal(vid.status, 200);
  assert.deepEqual(vid.json, { id: 'OUTM1' });
  assert.deepEqual(sockets[0].driver.calls.at(-1), [
    'sendMedia', '5493511234567@s.whatsapp.net', video.toString('utf8'), 'video', 'video/mp4', 'clip',
  ]);

  // Tope de media (16): 413 media_too_large; el de audio sigue dando audio_too_large.
  const tooLarge = await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, {
    raw: Buffer.alloc(17, 0x61), headers: imageHeaders,
  });
  assert.equal(tooLarge.status, 413);
  assert.deepEqual(tooLarge.json, { error: 'media_too_large' });
  const audioTooLarge = await request('POST', `/sessions/${SID}/audio?to=5493511234567`, { raw: Buffer.alloc(5, 0x61) });
  assert.equal(audioTooLarge.status, 413);
  assert.deepEqual(audioTooLarge.json, { error: 'audio_too_large' });

  // Sesión inexistente y sin token.
  const missing = await request('POST', `/sessions/${OTHER_SID}/media?to=5493511234567&type=image`, {
    raw: image, headers: imageHeaders,
  });
  assert.equal(missing.status, 404);
  assert.equal(missing.json.error, 'session_not_found');
  assert.equal((await request('POST', `/sessions/${SID}/media?to=5493511234567&type=image`, {
    raw: image, headers: imageHeaders, token: null,
  })).status, 401);
  assert.equal(emitted.some((e) => e.event.type === 'message'), false);
});
