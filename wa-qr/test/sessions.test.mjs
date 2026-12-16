import assert from 'node:assert/strict';
import http from 'node:http';
import test from 'node:test';
import { createEventSender } from '../src/events.mjs';
import { shutdownSidecar } from '../src/server.mjs';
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
