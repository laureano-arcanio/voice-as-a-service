import assert from 'node:assert/strict';
import http from 'node:http';
import test from 'node:test';
import { createEventSender } from '../src/events.mjs';
import { shutdownSidecar } from '../src/server.mjs';
import { createSessionManager, MEDIA_SEND_DELAY_MS, SessionError } from '../src/sessions.mjs';
import { createStore, StoreUnreadableError } from '../src/store.mjs';
import {
  dbQuery,
  ensureSchema,
  newSid,
  TEST_DSN,
  TEST_STORE_KEY,
} from './db.mjs';

await ensureSchema();

function makeDriver() {
  return {
    registered: () => true,
    sendText: async () => ({ id: 'OUT', key: null }),
    markRead: async () => {},
    requestPairingCode: async () => 'ABCD1234',
    logout: async () => {},
    close: async () => {},
    resolvePn: async () => null,
  };
}

async function setup(t, {
  openSocket,
  reconnectDelay = () => 1,
  nowMs = () => 0,
  ...managerOptions
} = {}) {
  const sid = newSid();
  const store = createStore({
    dsn: TEST_DSN,
    storeKey: TEST_STORE_KEY,
    log: { warn: () => {}, error: () => {} },
  });
  await store.deleteSession(sid);
  const emitted = [];
  const warnings = [];
  const emit = (sessionId, event) => { emitted.push({ sessionId, event }); };
  const manager = createSessionManager({
    store,
    emit,
    openSocket,
    qrToDataUrl: async () => 'data:image/png;base64,QR',
    reconnectDelay,
    nowMs,
    typingMaxMs: 0,
    readDelayMinMs: 0,
    readDelayMaxMs: 0,
    resumeSpreadMs: 0,
    ...managerOptions,
    log: { warn: (line) => warnings.push(line), error: () => {} },
  });
  t.after(async () => {
    await manager.shutdown().catch(() => {});
    await store.deleteSession(sid).catch(() => {});
    await store.close();
  });
  const waitFor = async (predicate, message = 'condición no cumplida') => {
    for (let i = 0; i < 200; i++) {
      if (await predicate()) return;
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    throw new Error(message);
  };
  const seedCreds = async () => {
    const auth = await store.authState(sid);
    auth.state.creds.registered = true;
    auth.state.creds.me = { id: '5493510001111:1@s.whatsapp.net' };
    await auth.saveCreds();
    await auth.state.keys.set({ 'pre-key': { x: { public: Buffer.from('a') } } });
  };
  const rowCount = async () => {
    const { rows } = await dbQuery('SELECT count(*)::int AS n FROM wa_qr_auth WHERE session_id = $1', [sid]);
    return rows[0].n;
  };
  return { sid, store, emitted, warnings, manager, waitFor, seedCreds, rowCount };
}

test('error transitorio al reconectar: reintenta con espera creciente y no borra filas', async (t) => {
  const handlersList = [];
  let calls = 0;
  const { sid, emitted, manager, waitFor, seedCreds, rowCount } = await setup(t, {
    reconnectDelay: () => 1,
    openSocket: async (handlers) => {
      calls += 1;
      if (calls === 1 || calls >= 4) {
        handlersList.push(handlers);
        return makeDriver();
      }
      throw new Error('base temporalmente caida');
    },
  });
  await seedCreds();
  await manager.resume();
  await waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  await waitFor(() => emitted.some((e) => e.event.type === 'connection' && e.event.status === 'connected'));

  handlersList[0].onClose({ code: 'connection_lost', qrExhausted: false });
  await waitFor(() => calls >= 4);
  await waitFor(() => handlersList.length === 2);
  handlersList[1].onOpen({ phone: '5493510001111' });
  await waitFor(() => emitted.filter((e) => e.event.type === 'connection' && e.event.status === 'connected').length >= 2);

  assert.equal(manager.get(sid).status, 'connected');
  assert.ok(!emitted.some((e) => e.event.type === 'connection'
    && (e.event.reason === 'start_failed' || e.event.reason === 'connection_lost')));
  assert.equal(await rowCount(), 2);
});

test('corte largo: un solo connection_lost, sigue reintentando y vuelve a connected', async (t) => {
  const handlersList = [];
  let calls = 0;
  let allow = false;
  const { sid, emitted, manager, waitFor, seedCreds, rowCount } = await setup(t, {
    reconnectDelay: () => 1,
    openSocket: async (handlers) => {
      calls += 1;
      if (calls === 1 || allow) {
        handlersList.push(handlers);
        return makeDriver();
      }
      throw new Error('sin red');
    },
  });
  await seedCreds();
  await manager.resume();
  await waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  handlersList[0].onClose({ code: 'connection_lost', qrExhausted: false });

  await waitFor(() => emitted.some((e) => e.event.type === 'connection'
    && e.event.status === 'disconnected' && e.event.reason === 'connection_lost'));
  assert.equal(manager.get(sid).status, 'disconnected');
  assert.equal(manager.get(sid).reason, 'connection_lost');
  assert.ok(calls >= 5);
  // Sigue reintentando después de avisar, sin repetir connection_lost.
  await waitFor(() => calls >= 6);
  assert.equal(emitted.filter((e) => e.event.type === 'connection'
    && e.event.reason === 'connection_lost').length, 1);
  assert.equal(await rowCount(), 2);

  allow = true;
  await waitFor(() => handlersList.length === 2);
  handlersList[1].onOpen({ phone: '5493510001111' });
  await waitFor(() => emitted.some((e) => e.event.type === 'connection'
    && e.event.status === 'connected'
    && emitted.indexOf(e) > emitted.findIndex((x) => x.event.reason === 'connection_lost')));
  assert.equal(manager.get(sid).status, 'connected');
  assert.equal(emitted.filter((e) => e.event.type === 'connection'
    && e.event.reason === 'connection_lost').length, 1);
});

test('store_unreadable es terminal: no reintenta y no borra filas', async (t) => {
  const h = await setup(t, {
    reconnectDelay: () => 1,
    openSocket: async () => { throw new StoreUnreadableError(); },
  });
  await h.seedCreds();
  await h.manager.resume();
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'connection'
    && e.event.status === 'disconnected' && e.event.reason === 'store_unreadable'));
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(h.manager.get(h.sid).status, 'disconnected');
  assert.equal(h.manager.get(h.sid).reason, 'store_unreadable');
  assert.equal(await h.rowCount(), 2);
});

test('logged_out es terminal: no reintenta y borra las filas', async (t) => {
  const handlersList = [];
  let calls = 0;
  const h = await setup(t, {
    reconnectDelay: () => 1,
    openSocket: async (handlers) => {
      calls += 1;
      handlersList.push(handlers);
      return makeDriver();
    },
  });
  await h.seedCreds();
  await h.manager.resume();
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  handlersList[0].onClose({ code: 'logged_out', qrExhausted: false });
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'connection'
    && e.event.status === 'disconnected' && e.event.reason === 'logged_out'));
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(calls, 1);
  assert.equal(h.manager.get(h.sid).status, 'disconnected');
  assert.equal(h.manager.get(h.sid).reason, 'logged_out');
  await h.waitFor(async () => (await h.rowCount()) === 0);
});

test('start_failed queda solo para una sesión nueva sin creds que no puede ni empezar', async (t) => {
  let calls = 0;
  const h = await setup(t, {
    reconnectDelay: () => 1,
    openSocket: async () => {
      calls += 1;
      throw new Error('no arranca');
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'connection'
    && e.event.status === 'disconnected' && e.event.reason === 'start_failed'));
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(calls, 1);
  assert.equal(h.manager.get(h.sid).status, 'disconnected');
  assert.equal(h.manager.get(h.sid).reason, 'start_failed');
});

test('upsert por LID: resuelve el teléfono, guarda teléfono→LID y responde al LID', async (t) => {
  const types = [];
  let sentJid = null;
  const handlersList = [];
  const h = await setup(t, {
    reconnectDelay: () => 1,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: async (lid) => (lid === '123456789012345@lid' ? '5493511234567@s.whatsapp.net' : null),
        sendText: async (jid) => { sentJid = jid; return { id: 'OUTLID', key: null }; },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [
      {
        key: { id: 'L1', remoteJid: '123456789012345@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'hola' },
      },
      {
        key: { id: 'L2', remoteJid: '999999999999999@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'sin telefono' },
      },
    ],
  });
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'L1'));
  await new Promise((resolve) => setTimeout(resolve, 10));
  types.push(...h.emitted.filter((e) => e.event.type === 'message').map((e) => e.event));
  assert.equal(types.length, 1);
  assert.equal(types[0].from, '5493511234567');
  assert.notEqual(types[0].from, '123456789012345');
  await h.manager.sendText(h.sid, '5493511234567', 'respuesta');
  assert.equal(sentJid, '123456789012345@lid');
});

test('create() en medio de un reintento no abre otra conexión y devuelve el estado', async (t) => {
  const handlersList = [];
  let calls = 0;
  const h = await setup(t, {
    // Después de intento 5 el siguiente timer queda lejos para mirar el create().
    reconnectDelay: (attempt) => (attempt >= 5 ? 1000 : 1),
    openSocket: async (handlers) => {
      calls += 1;
      if (calls === 1) {
        handlersList.push(handlers);
        return makeDriver();
      }
      throw new Error('sin red');
    },
  });
  await h.seedCreds();
  await h.manager.resume();
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  handlersList[0].onClose({ code: 'connection_lost', qrExhausted: false });
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'connection'
    && e.event.reason === 'connection_lost'));
  assert.equal(calls, 5);
  const before = calls;
  const created = await h.manager.create(h.sid);
  assert.deepEqual(created, { status: 'disconnected' });
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(calls, before);
  assert.equal(h.manager.get(h.sid).status, 'disconnected');
  assert.equal(h.manager.get(h.sid).reason, 'connection_lost');
});

test('cierre transitorio mientras se resuelve un LID: el mensaje se emite igual', async (t) => {
  const handlersList = [];
  let resolveStarted = false;
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: async () => {
          resolveStarted = true;
          await gate;
          return '5493511234567@s.whatsapp.net';
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'L-CLOSE', remoteJid: '123456789012345@lid', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'hola' },
    }],
  });
  await h.waitFor(() => resolveStarted);
  handlersList[0].onClose({ code: 'connection_lost', qrExhausted: false });
  release();
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'L-CLOSE'));
  const event = h.emitted.find((e) => e.event.type === 'message' && e.event.id === 'L-CLOSE').event;
  assert.equal(event.from, '5493511234567');
});

test('lote con LID seguido de uno sin LID: salen en orden de llegada', async (t) => {
  const handlersList = [];
  let resolveStarted = false;
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: async () => {
          resolveStarted = true;
          await gate;
          return '5493511234567@s.whatsapp.net';
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'LID-1', remoteJid: '123456789012345@lid', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'por lid' },
    }],
  });
  await h.waitFor(() => resolveStarted);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'PHONE-2', remoteJid: '5493517654321@s.whatsapp.net', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'por telefono' },
    }],
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(h.emitted.filter((e) => e.event.type === 'message').length, 0);
  release();
  await h.waitFor(() => h.emitted.filter((e) => e.event.type === 'message').length >= 2);
  const ids = h.emitted.filter((e) => e.event.type === 'message').map((e) => e.event.id);
  assert.deepEqual(ids, ['LID-1', 'PHONE-2']);
});

test('resolución de LID que falla: el lote se aplica y el LID sale con aviso', async (t) => {
  const handlersList = [];
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: async () => { throw new Error('fallo mapeo'); },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [
      {
        key: { id: 'LID-ERR', remoteJid: '123456789012345@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'privado-lid' },
      },
      {
        key: { id: 'PHONE-OK', remoteJid: '5493517654321@s.whatsapp.net', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'hola' },
      },
    ],
  });
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'PHONE-OK'));
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.ok(!h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'LID-ERR'));
  const aviso = h.warnings.find((line) => line.includes('contacto sin telefono'));
  assert.ok(aviso);
  assert.ok(!aviso.includes('123456789012345'));
  assert.ok(!aviso.includes('privado-lid'));
});

test('sesión borrada mientras se resuelve un LID: no emite el lote', async (t) => {
  const handlersList = [];
  let resolveStarted = false;
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: async () => {
          resolveStarted = true;
          await gate;
          return '5493511234567@s.whatsapp.net';
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'L-DEL', remoteJid: '123456789012345@lid', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'hola' },
    }],
  });
  await h.waitFor(() => resolveStarted);
  const removePromise = h.manager.remove(h.sid);
  release();
  await removePromise;
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.ok(!h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'L-DEL'));
});

test('resolución de LID que no termina: el lote sale al vencer el tope y el siguiente también', async (t) => {
  const handlersList = [];
  let resolveStarted = false;
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    lidResolveTimeoutMs: 40,
    shutdownTimeoutMs: 500,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: () => {
          resolveStarted = true;
          return new Promise(() => {});
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  const started = Date.now();
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [
      {
        key: { id: 'L-HANG', remoteJid: '123456789012345@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'privado' },
      },
      {
        key: { id: 'PHONE-1', remoteJid: '5493517654321@s.whatsapp.net', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'hola' },
      },
    ],
  });
  await h.waitFor(() => resolveStarted);
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'PHONE-1'));
  const elapsed = Date.now() - started;
  assert.ok(elapsed >= 30, `debería esperar el tope: ${elapsed}`);
  assert.ok(elapsed < 500, `tardó demasiado: ${elapsed}`);
  assert.ok(!h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'L-HANG'));
  assert.ok(h.warnings.some((line) => line.includes('resolucion de LID agotada')));
  assert.ok(h.warnings.some((line) => line.includes('contacto sin telefono')));
  assert.ok(h.warnings.every((line) => !line.includes('123456789012345') && !line.includes('privado')));

  handlersList[0].onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'PHONE-2', remoteJid: '5493517654322@s.whatsapp.net', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'sigue' },
    }],
  });
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'PHONE-2'));
  const ids = h.emitted.filter((e) => e.event.type === 'message').map((e) => e.event.id);
  assert.deepEqual(ids, ['PHONE-1', 'PHONE-2']);
});

test('shutdown con un lote trabado sale dentro del tope', async (t) => {
  const handlersList = [];
  let resolveStarted = false;
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    lidResolveTimeoutMs: 200,
    shutdownTimeoutMs: 60,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: () => {
          resolveStarted = true;
          return new Promise(() => {});
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'L-BLOCK', remoteJid: '123456789012345@lid', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'hola' },
    }],
  });
  await h.waitFor(() => resolveStarted);
  const started = Date.now();
  await h.manager.shutdown();
  const elapsed = Date.now() - started;
  assert.ok(elapsed < 500, `salió después del tope: ${elapsed}`);
  assert.ok(h.warnings.some((line) => line.includes('resolucion de LID agotada')));
});

test('lote de 3 LID con el tercero trabado: al vencer conserva los 2 resueltos y no llama más', async (t) => {
  const handlersList = [];
  const calls = [];
  let resolveStarted = false;
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    lidResolveTimeoutMs: 40,
    shutdownTimeoutMs: 500,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: (lid) => {
          calls.push(lid);
          if (lid.startsWith('333')) {
            resolveStarted = true;
            return new Promise(() => {});
          }
          const phone = lid.startsWith('111') ? '5493510001001' : '5493510001002';
          return Promise.resolve(`${phone}@s.whatsapp.net`);
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [
      {
        key: { id: 'LID-1', remoteJid: '111111111111111@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'uno' },
      },
      {
        key: { id: 'LID-2', remoteJid: '222222222222222@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'dos' },
      },
      {
        key: { id: 'LID-3', remoteJid: '333333333333333@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'tres' },
      },
    ],
  });
  await h.waitFor(() => resolveStarted);
  await h.waitFor(() => h.emitted.filter((e) => e.event.type === 'message').length >= 2);
  await new Promise((resolve) => setTimeout(resolve, 30));
  const messages = h.emitted.filter((e) => e.event.type === 'message').map((e) => e.event);
  assert.deepEqual(messages.map((m) => m.id), ['LID-1', 'LID-2']);
  assert.deepEqual(messages.map((m) => m.from), ['5493510001001', '5493510001002']);
  assert.ok(!messages.some((m) => m.from === '333333333333333'));
  assert.equal(calls.length, 3);
  assert.ok(h.warnings.some((line) => line.includes('resolucion de LID agotada')));
  assert.ok(h.warnings.some((line) => line.includes('contacto sin telefono')));
});

function fakeTimers() {
  let seq = 0;
  const timers = new Map();
  return {
    setTimer(fn, ms) {
      const handle = { id: (seq += 1), fn, ms, unref() {} };
      timers.set(handle.id, handle);
      return handle;
    },
    clearTimer(handle) {
      if (handle && timers.has(handle.id)) timers.delete(handle.id);
    },
    pending() { return [...timers.values()]; },
    fire(handle) {
      if (!timers.has(handle.id)) return false;
      timers.delete(handle.id);
      handle.fn();
      return true;
    },
  };
}

function connectedDriver(events = []) {
  let seq = 0;
  return {
    registered: () => true,
    events,
    presence: async (jid, type) => { events.push(['presence', jid, type]); },
    sendText: async (jid, text) => {
      seq += 1;
      const id = `OUT${seq}`;
      events.push(['sendText', jid, text]);
      return { id, key: { id, remoteJid: jid, fromMe: true } };
    },
    sendAudio: async (jid, data, opts) => {
      seq += 1;
      const id = `AUD${seq}`;
      events.push(['sendAudio', jid, data.length, opts?.voice]);
      return { id, key: { id, remoteJid: jid, fromMe: true } };
    },
    sendMedia: async (jid, data, opts) => {
      seq += 1;
      const id = `MED${seq}`;
      events.push(['sendMedia', jid, data.length, opts?.type, opts?.mimetype, opts?.caption]);
      return { id, key: { id, remoteJid: jid, fromMe: true } };
    },
    markRead: async (keys) => { events.push(['markRead', keys]); },
    logout: async () => { events.push(['logout']); },
    close: async () => { events.push(['close']); },
    resolvePn: async () => null,
  };
}

async function openConnected(t, managerOptions = {}) {
  const handlersList = [];
  const h = await setup(t, {
    reconnectDelay: () => 60_000,
    ...managerOptions,
    openSocket: async (options) => {
      handlersList.push(options);
      if (typeof managerOptions.openSocket === 'function') return managerOptions.openSocket(options);
      return connectedDriver(managerOptions.events);
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  return { ...h, handlers: handlersList[0], handlersList };
}

test('escribiendo/grabando: presencia, espera clamp, envío y paused al terminar', async (t) => {
  const events = [];
  const sleeps = [];
  const h = await openConnected(t, {
    events,
    typingMsPerChar: 20,
    typingMinMs: 400,
    typingMaxMs: 2000,
    sleep: async (ms) => { sleeps.push(ms); events.push(['sleep', ms]); },
  });
  const jid = '5493511234567@s.whatsapp.net';
  await h.manager.sendText(h.sid, '5493511234567', 'hola');
  assert.deepEqual(sleeps, [400]);
  const kinds = events.map((item) => item[0]);
  assert.deepEqual(kinds, ['presence', 'sleep', 'sendText', 'presence']);
  assert.deepEqual(events[0], ['presence', jid, 'composing']);
  assert.deepEqual(events[3], ['presence', jid, 'paused']);

  events.length = 0;
  await h.manager.sendAudio(h.sid, '5493511234567', Buffer.alloc(12000));
  assert.deepEqual(sleeps, [400, 2000]);
  assert.deepEqual(events.map((item) => item[0]), ['presence', 'sleep', 'sendAudio', 'presence']);
  assert.deepEqual(events[0], ['presence', jid, 'recording']);
  assert.deepEqual(events[3], ['presence', jid, 'paused']);
});

test('escribiendo apagado con maxMs=0: sin presencia ni espera', async (t) => {
  const events = [];
  const sleeps = [];
  const h = await openConnected(t, {
    events,
    typingMaxMs: 0,
    sleep: async (ms) => { sleeps.push(ms); },
  });
  await h.manager.sendText(h.sid, '5493511234567', 'hola');
  assert.deepEqual(sleeps, []);
  assert.deepEqual(events.map((item) => item[0]), ['sendText']);
});

test('imagen y video: presencia composing, demora fija y envío', async (t) => {
  const events = [];
  const sleeps = [];
  const h = await openConnected(t, {
    events,
    typingMsPerChar: 20,
    typingMinMs: 400,
    typingMaxMs: 2000,
    sleep: async (ms) => { sleeps.push(ms); events.push(['sleep', ms]); },
  });
  const jid = '5493511234567@s.whatsapp.net';
  const data = Buffer.from('img-123');
  const sent = await h.manager.sendMedia(h.sid, '5493511234567', data, {
    type: 'image', mimetype: 'image/jpeg', caption: 'hola',
  });
  assert.equal(sent.id, 'MED1');
  assert.deepEqual(sleeps, [MEDIA_SEND_DELAY_MS]);
  assert.deepEqual(events.map((item) => item[0]), ['presence', 'sleep', 'sendMedia', 'presence']);
  assert.deepEqual(events[0], ['presence', jid, 'composing']);
  assert.deepEqual(events[2], ['sendMedia', jid, data.length, 'image', 'image/jpeg', 'hola']);
  assert.deepEqual(events[3], ['presence', jid, 'paused']);
});

test('sendMedia gasta cupo del tope, lo libera si falla 502 y valida entrada', async (t) => {
  const clock = 5_000_000;
  const events = [];
  let fail = true;
  const h = await openConnected(t, {
    events,
    nowMs: () => clock,
    sendsPerHour: 1,
    sendsPerDay: 1,
    typingMaxMs: 0,
    openSocket: async () => {
      const driver = connectedDriver(events);
      driver.sendMedia = async (jid, data, opts) => {
        events.push(['sendMedia', jid, data.length, opts?.type]);
        if (fail) {
          fail = false;
          throw new Error('fallo de envio');
        }
        return { id: 'MED-OK', key: { id: 'MED-OK', remoteJid: jid, fromMe: true } };
      };
      return driver;
    },
  });
  const to = '5493511234567';
  const opts = { type: 'video', mimetype: 'video/mp4', caption: 'clip' };
  const skipped = await h.manager.sendMedia(h.sid, to, Buffer.from('x'), { type: 'audio', mimetype: 'audio/ogg' })
    .catch((error) => error);
  assert.ok(skipped instanceof SessionError && skipped.status === 400 && skipped.code === 'invalid_request');
  const longCaption = await h.manager.sendMedia(h.sid, to, Buffer.from('x'), { ...opts, caption: 'a'.repeat(1025) })
    .catch((error) => error);
  assert.ok(longCaption instanceof SessionError && longCaption.status === 400 && longCaption.code === 'invalid_request');

  const failed = await h.manager.sendMedia(h.sid, to, Buffer.from('v'), opts).catch((error) => error);
  assert.ok(failed instanceof SessionError && failed.status === 502 && failed.code === 'send_failed');
  // El fallo devolvió el cupo: el siguiente envía y después el tope da 429.
  assert.equal((await h.manager.sendMedia(h.sid, to, Buffer.from('v'), opts)).id, 'MED-OK');
  const limited = await h.manager.sendMedia(h.sid, to, Buffer.from('v'), opts).catch((error) => error);
  assert.ok(limited instanceof SessionError && limited.status === 429 && limited.code === 'send_limit');
});

test('varios envíos al mismo chat: paused recién cuando terminan todos', async (t) => {
  const events = [];
  const gates = [];
  let sent = 0;
  const h = await openConnected(t, {
    events,
    typingMsPerChar: 20,
    typingMinMs: 1,
    typingMaxMs: 1,
    sleep: async () => {},
    openSocket: async () => {
      const driver = connectedDriver(events);
      driver.sendText = async (jid, text) => {
        sent += 1;
        events.push(['sendText', jid, text]);
        return new Promise((resolve) => {
          gates.push(() => resolve({ id: `OUT${sent}`, key: { id: `OUT${sent}`, remoteJid: jid } }));
        });
      };
      return driver;
    },
  });
  const first = h.manager.sendText(h.sid, '5493511234567', 'uno');
  const second = h.manager.sendText(h.sid, '5493511234567', 'dos');
  await h.waitFor(() => gates.length === 2);
  gates[0]();
  await first;
  assert.equal(events.some((item) => item[0] === 'presence' && item[2] === 'paused'), false);
  gates[1]();
  await second;
  await h.waitFor(() => events.filter((item) => item[0] === 'presence' && item[2] === 'paused').length === 1);
});

test('presencia que falla no frena el envío; sesión caída durante la espera da 409', async (t) => {
  const events = [];
  const hReject = await openConnected(t, {
    events,
    typingMsPerChar: 20,
    typingMinMs: 10,
    typingMaxMs: 100,
    sleep: async () => {},
    openSocket: async () => {
      const driver = connectedDriver(events);
      driver.presence = async () => { throw new Error('presence caida'); };
      return driver;
    },
  });
  const sent = await hReject.manager.sendText(hReject.sid, '5493511234567', 'hola');
  assert.equal(sent.id, 'OUT1');
  assert.ok(events.some((item) => item[0] === 'sendText'));

  let releaseSleep;
  let sleepStarted = false;
  const timer = fakeTimers();
  const events2 = [];
  const hDrop = await openConnected(t, {
    events: events2,
    typingMsPerChar: 20,
    typingMinMs: 400,
    typingMaxMs: 2000,
    setTimer: timer.setTimer,
    clearTimer: timer.clearTimer,
    sleep: () => {
      sleepStarted = true;
      return new Promise((resolve) => { releaseSleep = resolve; });
    },
  });
  const pending = hDrop.manager.sendText(hDrop.sid, '5493511234567', 'hola');
  await hDrop.waitFor(() => sleepStarted);
  hDrop.handlers.onClose({ code: 'connection_lost', qrExhausted: false });
  releaseSleep();
  await assert.rejects(pending, (error) => error instanceof SessionError
    && error.status === 409 && error.code === 'not_connected');
  assert.equal(events2.some((item) => item[0] === 'sendText'), false);
});

test('lectura diferida: sale dentro de la ventana, un envío la adelanta y un borrado la cancela', async (t) => {
  const timer = fakeTimers();
  const events = [];
  const h = await openConnected(t, {
    events,
    random: () => 0.5,
    readDelayMinMs: 300,
    readDelayMaxMs: 1500,
    setTimer: timer.setTimer,
    clearTimer: timer.clearTimer,
  });
  const jid = '5493511234567@s.whatsapp.net';
  const out = await h.manager.sendText(h.sid, '5493511234567', 'hola');
  assert.equal(out.id, 'OUT1');

  // Primera lectura: queda pendiente con el azar dentro de la ventana (900 ms con random 0.5).
  await h.manager.markRead(h.sid, 'OUT1');
  assert.equal(events.filter((item) => item[0] === 'markRead').length, 0);
  let pending = timer.pending();
  assert.equal(pending.length, 1);
  assert.ok(pending[0].ms >= 300 && pending[0].ms <= 1500);
  assert.equal(pending[0].ms, 900);
  timer.fire(pending[0]);
  await h.waitFor(() => events.filter((item) => item[0] === 'markRead').length === 1);
  assert.equal(events.find((item) => item[0] === 'markRead')[1][0].id, 'OUT1');

  // Un envío al mismo chat dispara antes la lectura pendiente y cancela su timer.
  await h.manager.markRead(h.sid, 'OUT1');
  assert.equal(timer.pending().length, 1);
  events.length = 0;
  await h.manager.sendText(h.sid, '5493511234567', 'otra vez');
  assert.equal(timer.pending().length, 0);
  const markIndex = events.findIndex((item) => item[0] === 'markRead');
  const sendIndex = events.findIndex((item) => item[0] === 'sendText');
  assert.ok(markIndex >= 0 && sendIndex > markIndex, JSON.stringify(events));

  // Borrar la sesión cancela la lectura pendiente.
  const before = events.filter((item) => item[0] === 'markRead').length;
  await h.manager.markRead(h.sid, 'OUT1');
  assert.equal(timer.pending().length, 1);
  await h.manager.remove(h.sid);
  assert.equal(timer.pending().length, 0);
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(events.filter((item) => item[0] === 'markRead').length, before);
});

test('jitter de reconexión en [0,5; 1,5] y connection_lost único', async (t) => {
  const timer = fakeTimers();
  const randomValues = [0, 0.5, 1, 0.25, 0.75, 1];
  let randomIndex = 0;
  const handlersList = [];
  let calls = 0;
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    random: () => randomValues[Math.min(randomIndex++, randomValues.length - 1)],
    setTimer: timer.setTimer,
    clearTimer: timer.clearTimer,
    openSocket: async (handlers) => {
      calls += 1;
      if (calls === 1) {
        handlersList.push(handlers);
        return makeDriver();
      }
      throw new Error('sin red');
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  handlersList[0].onClose({ code: 'connection_lost', qrExhausted: false });

  for (let attempt = 1; attempt <= 5; attempt += 1) {
    await h.waitFor(() => timer.pending().length === 1);
    const [pending] = timer.pending();
    assert.ok(pending.ms >= 500 && pending.ms <= 1500, `delays fuera de rango: ${pending.ms}`);
    timer.fire(pending);
    if (attempt < 5) {
      const nextCalls = attempt + 1;
      await h.waitFor(() => calls >= nextCalls && timer.pending().length === 1);
    } else {
      await h.waitFor(() => calls >= 6 && timer.pending().length === 1);
    }
  }
  assert.equal(h.emitted.filter((e) => e.event.type === 'connection'
    && e.event.reason === 'connection_lost').length, 1);
  // Sigue reintentando con jitter sin repetir el aviso.
  const [next] = timer.pending();
  assert.ok(next.ms >= 500 && next.ms <= 1500);
  timer.fire(next);
  await h.waitFor(() => calls >= 7 && timer.pending().length === 1);
  assert.equal(h.emitted.filter((e) => e.event.type === 'connection'
    && e.event.reason === 'connection_lost').length, 1);
});

test('arranque escalonado: remove y shutdown cancelan el timer; create lo adelanta', async (t) => {
  const timer = fakeTimers();
  const seen = [];
  const opened = [];
  const h = await setup(t, {
    resumeSpreadMs: 15000,
    random: () => 0.5,
    setTimer: timer.setTimer,
    clearTimer: timer.clearTimer,
    openSocket: async (options) => {
      opened.push(options.sessionId);
      seen.push(options);
      return makeDriver();
    },
  });
  const extra = newSid();
  t.after(async () => { await dbQuery('DELETE FROM wa_qr_auth WHERE session_id = $1', [extra]).catch(() => {}); });
  const auth = await h.store.authState(extra);
  auth.state.creds.registered = true;
  auth.state.creds.me = { id: '5493510002222:1@s.whatsapp.net' };
  await auth.saveCreds();
  await h.seedCreds();
  await h.manager.resume();
  assert.equal(opened.length, 0);
  let pending = timer.pending();
  assert.equal(pending.length, 2);
  assert.ok(pending.every((item) => item.ms === 7500));

  // remove cancela el arranque pendiente de esa sesión; la otra sigue al disparar su timer.
  await h.manager.remove(h.sid);
  pending = timer.pending();
  assert.equal(pending.length, 1);
  timer.fire(pending[0]);
  await h.waitFor(() => opened.length === 1);
  assert.deepEqual(opened, [extra]);

  // shutdown cancela el timer de una sesión nueva aún sin arrancar.
  const third = newSid();
  t.after(async () => { await dbQuery('DELETE FROM wa_qr_auth WHERE session_id = $1', [third]).catch(() => {}); });
  const auth3 = await h.store.authState(third);
  auth3.state.creds.registered = true;
  await auth3.saveCreds();
  await h.manager.resume();
  assert.equal(timer.pending().length, 1);
  assert.equal(timer.pending()[0].ms, 7500);
  await h.manager.shutdown();
  assert.equal(timer.pending().length, 0);
  assert.deepEqual(opened, [extra]);
});

test('create() sobre una sesión que espera el arranque escalonado lo arranca ya y cancela el timer', async (t) => {
  const timer = fakeTimers();
  const opened = [];
  const h = await setup(t, {
    resumeSpreadMs: 15000,
    random: () => 0.5,
    setTimer: timer.setTimer,
    clearTimer: timer.clearTimer,
    openSocket: async (options) => {
      opened.push(options.sessionId);
      return makeDriver();
    },
  });
  await h.seedCreds();
  await h.manager.resume();
  assert.equal(timer.pending().length, 1);
  assert.equal(opened.length, 0);
  const created = await h.manager.create(h.sid);
  assert.deepEqual(created, { status: 'starting' });
  assert.equal(timer.pending().length, 0);
  await h.waitFor(() => opened.length === 1);
  assert.deepEqual(opened, [h.sid]);
});

test('tope por sesión: 429 send_limit por hora y por día, y la ventana libera', async (t) => {
  let clock = 1_000_000;
  const events = [];
  const h = await openConnected(t, {
    events,
    nowMs: () => clock,
    sendsPerHour: 2,
    sendsPerDay: 3,
    typingMaxMs: 0,
  });
  const to = '5493511234567';
  assert.equal((await h.manager.sendText(h.sid, to, 'uno')).id, 'OUT1');
  assert.equal((await h.manager.sendText(h.sid, to, 'dos')).id, 'OUT2');
  const limited = await h.manager.sendText(h.sid, to, 'tres').catch((error) => error);
  assert.ok(limited instanceof SessionError);
  assert.equal(limited.status, 429);
  assert.equal(limited.code, 'send_limit');
  // El audio también respeta el tope de la sesión.
  const audioLimited = await h.manager.sendAudio(h.sid, to, Buffer.alloc(8)).catch((error) => error);
  assert.ok(audioLimited instanceof SessionError && audioLimited.status === 429
    && audioLimited.code === 'send_limit');

  // Pasa 1 h: la ventana por hora libera y entra el tercero (tope por día 3).
  clock += 60 * 60 * 1000;
  assert.equal((await h.manager.sendText(h.sid, to, 'cuatro')).id, 'OUT3');
  const dayLimited = await h.manager.sendText(h.sid, to, 'cinco').catch((error) => error);
  assert.ok(dayLimited instanceof SessionError && dayLimited.status === 429
    && dayLimited.code === 'send_limit');
  // Pasa 1 día desde el inicio: la ventana de 24 h libera.
  clock = 1_000_000 + 24 * 60 * 60 * 1000;
  assert.equal((await h.manager.sendText(h.sid, to, 'seis')).id, 'OUT4');
});

test('un envío fallido con 502 no consume cupo del tope', async (t) => {
  const clock = 3_000_000;
  const events = [];
  let fail = true;
  const h = await openConnected(t, {
    events,
    nowMs: () => clock,
    sendsPerHour: 1,
    sendsPerDay: 1,
    typingMaxMs: 0,
    openSocket: async () => {
      const driver = connectedDriver(events);
      driver.sendText = async (jid, text) => {
        events.push(['sendText', jid, text]);
        if (fail) {
          fail = false;
          throw new Error('fallo de envio');
        }
        return { id: 'OUT-OK', key: { id: 'OUT-OK', remoteJid: jid, fromMe: true } };
      };
      return driver;
    },
  });
  const to = '5493511234567';
  const failed = await h.manager.sendText(h.sid, to, 'uno').catch((error) => error);
  assert.ok(failed instanceof SessionError && failed.status === 502 && failed.code === 'send_failed');
  assert.equal((await h.manager.sendText(h.sid, to, 'dos')).id, 'OUT-OK');
  const limited = await h.manager.sendText(h.sid, to, 'tres').catch((error) => error);
  assert.ok(limited instanceof SessionError && limited.status === 429 && limited.code === 'send_limit');
});

test('un envío fallido con 409 no consume cupo del tope', async (t) => {
  const clock = 3_100_000;
  const events = [];
  let holdSleep = true;
  let sleepStarted = false;
  let releaseSleep;
  const h = await openConnected(t, {
    events,
    nowMs: () => clock,
    sendsPerHour: 1,
    sendsPerDay: 1,
    typingMsPerChar: 20,
    typingMinMs: 10,
    typingMaxMs: 100,
    reconnectDelay: () => 1,
    sleep: () => {
      if (!holdSleep) return Promise.resolve();
      sleepStarted = true;
      return new Promise((resolve) => { releaseSleep = resolve; });
    },
    openSocket: async () => connectedDriver(events),
  });
  const to = '5493511234567';
  const pending = h.manager.sendText(h.sid, to, 'uno');
  await h.waitFor(() => sleepStarted);
  h.handlers.onClose({ code: 'connection_lost', qrExhausted: false });
  releaseSleep();
  const failed = await pending.catch((error) => error);
  assert.ok(failed instanceof SessionError && failed.status === 409 && failed.code === 'not_connected');
  await h.waitFor(() => h.handlersList.length === 2);
  await h.waitFor(() => !!h.manager._sessions.get(h.sid).driver);
  h.handlersList[1].onOpen({ phone: '5493510001111' });
  holdSleep = false;
  assert.ok((await h.manager.sendText(h.sid, to, 'dos')).id);
  const limited = await h.manager.sendText(h.sid, to, 'tres').catch((error) => error);
  assert.ok(limited instanceof SessionError && limited.status === 429 && limited.code === 'send_limit');
});

test('lectura diferida: un envío al número adelanta la lectura de un chat con LID', async (t) => {
  const timer = fakeTimers();
  const events = [];
  const h = await openConnected(t, {
    events,
    random: () => 0.5,
    readDelayMinMs: 300,
    readDelayMaxMs: 1500,
    setTimer: timer.setTimer,
    clearTimer: timer.clearTimer,
    typingMaxMs: 0,
    openSocket: async () => {
      const driver = connectedDriver(events);
      driver.resolvePn = async (lid) => (lid === '123456789012345@lid' ? '5493511234567@s.whatsapp.net' : null);
      return driver;
    },
  });
  const now = Math.floor(Date.now() / 1000);
  h.handlers.onUpsert({
    type: 'notify',
    messages: [{
      key: { id: 'LID-IN', remoteJid: '123456789012345@lid', fromMe: false },
      messageTimestamp: now,
      message: { conversation: 'hola' },
    }],
  });
  await h.waitFor(() => h.emitted.some((e) => e.event.type === 'message' && e.event.id === 'LID-IN'));
  assert.equal(h.manager._sessions.get(h.sid).jids.get('5493511234567'), '123456789012345@lid');
  const first = await h.manager.sendText(h.sid, '5493511234567', 'hola');
  assert.equal(first.id, 'OUT1');
  await h.manager.markRead(h.sid, 'OUT1');
  assert.equal(timer.pending().length, 1);
  events.length = 0;
  await h.manager.sendText(h.sid, '5493511234567@s.whatsapp.net', 'otra vez');
  assert.equal(timer.pending().length, 0);
  const markIndex = events.findIndex((item) => item[0] === 'markRead');
  const sendIndex = events.findIndex((item) => item[0] === 'sendText');
  assert.ok(markIndex >= 0 && sendIndex > markIndex, JSON.stringify(events));
  assert.equal(events[markIndex][1][0].remoteJid, '123456789012345@lid');
});

test('dispositivo y versión: openSocket recibe browser (default Chrome) y la versión actual', async (t) => {
  const seen = [];
  const hDefault = await openConnected(t, {
    openSocket: async (options) => {
      seen.push(options);
      return makeDriver();
    },
  });
  await hDefault.waitFor(() => seen.length === 1);
  assert.equal(seen[0].browser, 'Chrome');
  assert.equal(seen[0].version, null);

  const seen2 = [];
  const hCustom = await openConnected(t, {
    browser: 'Firefox',
    getVersion: () => [2, 3000, 1058448692],
    openSocket: async (options) => {
      seen2.push(options);
      return makeDriver();
    },
  });
  await hCustom.waitFor(() => seen2.length === 1);
  assert.equal(seen2[0].browser, 'Firefox');
  assert.deepEqual(seen2[0].version, [2, 3000, 1058448692]);
});

test('apagado con un lote resolviendo y un evento en cola: el POST llega antes de salir', async (t) => {
  const requests = [];
  const appServer = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => {
      let body = null;
      try { body = JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { /* vacío */ }
      requests.push(body);
      res.writeHead(200, { 'content-type': 'application/json' });
      res.end('{}');
    });
  });
  await new Promise((resolve) => appServer.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => {
    appServer.closeAllConnections?.();
    appServer.close(resolve);
  }));
  const eventSender = createEventSender({
    appUrl: `http://127.0.0.1:${appServer.address().port}`,
    token: 'tok-test',
    log: { warn: () => {} },
  });
  const handlersList = [];
  let resolveStarted = false;
  const h = await setup(t, {
    reconnectDelay: () => 1000,
    lidResolveTimeoutMs: 5000,
    shutdownTimeoutMs: 700,
    emit: eventSender,
    openSocket: async (handlers) => {
      handlersList.push(handlers);
      return {
        ...makeDriver(),
        resolvePn: () => {
          resolveStarted = true;
          return new Promise(() => {});
        },
      };
    },
  });
  await h.manager.create(h.sid);
  await h.waitFor(() => handlersList.length === 1);
  handlersList[0].onOpen({ phone: '5493510001111' });
  const now = Math.floor(Date.now() / 1000);
  handlersList[0].onUpsert({
    type: 'notify',
    messages: [
      {
        key: { id: 'L-SHUT', remoteJid: '123456789012345@lid', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'x' },
      },
      {
        key: { id: 'P-SHUT', remoteJid: '5493517654321@s.whatsapp.net', fromMe: false },
        messageTimestamp: now,
        message: { conversation: 'hola' },
      },
    ],
  });
  await h.waitFor(() => resolveStarted);
  const exitCalls = [];
  const started = Date.now();
  await shutdownSidecar({
    server: { close() {} },
    manager: h.manager,
    emit: eventSender,
    store: { close: async () => {} },
    exit: (code) => {
      exitCalls.push({ code, posted: requests.some((r) => r?.id === 'P-SHUT') });
    },
    timeoutMs: 700,
  });
  const elapsed = Date.now() - started;
  assert.ok(elapsed < 1200, `tardó demasiado: ${elapsed}`);
  assert.ok(requests.some((r) => r?.id === 'P-SHUT'));
  assert.equal(exitCalls.length, 1);
  assert.equal(exitCalls[0].code, 0);
  assert.equal(exitCalls[0].posted, true);
});
