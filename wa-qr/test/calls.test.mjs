import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import http from 'node:http';
import { PassThrough } from 'node:stream';
import test from 'node:test';
import { WebSocketServer } from 'ws';
import { bridgeBaseUrl, callsEnabled, createCalls, FRAME_BYTES } from '../src/calls.mjs';
import { createEventSender } from '../src/events.mjs';
import { shutdownSidecar } from '../src/server.mjs';

const SID = `qr${'b'.repeat(30)}`;
const PHONE = '5491122334455';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms = 3000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await fn()) return;
    await sleep(10);
  }
  assert.fail('condición no cumplida a tiempo');
}

// App real en un puerto local: oferta (contrato A) y eventos (contrato B).
async function startApp(t, offerHandler) {
  const offers = [];
  const events = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      const body = JSON.parse(Buffer.concat(chunks).toString() || '{}');
      if (req.url === '/internal/wa-qr/calls/offer') {
        offers.push({ body, auth: req.headers.authorization });
        offerHandler(res, body);
      } else if (req.url === '/internal/wa-qr/events') {
        events.push(body);
        res.writeHead(204).end();
      } else res.writeHead(404).end();
    });
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  t.after(() => { server.closeAllConnections?.(); server.close(); });
  return { url: `http://127.0.0.1:${server.address().port}`, offers, events };
}

const ACCEPT = {
  action: 'accept', conversation_id: 'conv-1', room: 'call-conv-1', token: 'lk-token',
  livekit_url: 'ws://lk', max_seconds: 600,
};
const accept = (res) => { res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(ACCEPT)); };
const ignore = (res) => { res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ action: 'ignore', reason: 'answer_calls_off' })); };

// Puente real (ws): contrato C. `onConn` decide cómo contesta.
async function startBridge(t, { ready = true, onConn } = {}) {
  const conns = [];
  const wss = new WebSocketServer({ host: '127.0.0.1', port: 0 });
  await new Promise((r) => wss.on('listening', r));
  wss.on('connection', (ws, req) => {
    const conn = { ws, url: req.url, auth: req.headers.authorization, first: null, binary: [], closeCode: null };
    conns.push(conn);
    ws.on('message', (data, isBinary) => {
      if (isBinary) { conn.binary.push(data); return; }
      conn.first = JSON.parse(data.toString());
      if (ready) ws.send(JSON.stringify({ type: 'ready' }));
    });
    ws.on('close', (code) => { conn.closeCode = code; });
    onConn?.(conn);
  });
  t.after(() => { for (const c of wss.clients) c.terminate(); wss.close(); });
  return { url: `ws://127.0.0.1:${wss.address().port}`, conns };
}

// Borde de baileys-voip, guionado: la oferta de WhatsApp no se puede generar en un test.
const CallStatus = { Active: 'active', Ended: 'ended' };
function makeVoip({ activeOk = true, acceptError = null } = {}) {
  const state = { managers: [], calls: [], players: [], created: 0 };
  const voip = {
    CallStatus,
    StreamType: { Raw: 'raw' },
    createNodeDatachannelDialer: () => ({ datachannel: true }),
    createAudioResource(stream) {
      const resource = { frames: [], get readable() { return this.frames.length > 0; } };
      stream.on('data', (c) => resource.frames.push(c));
      return resource;
    },
    createAudioPlayer() {
      const player = new EventEmitter();
      player.stopped = false;
      player.play = (r) => { player.resource = r; };
      player.stop = () => { player.stopped = true; };
      state.players.push(player);
      return player;
    },
    async entersState(call, status) {
      if (!activeOk) throw new Error('timeout');
      call.state.status = status;
      return call;
    },
    createCallManager(sock, options) {
      state.created += 1;
      const manager = new EventEmitter();
      manager.sock = sock;
      manager.options = options;
      manager.destroyed = false;
      manager.destroy = async () => { manager.destroyed = true; };
      state.managers.push(manager);
      return manager;
    },
  };
  state.offer = (extra = {}) => {
    const call = new EventEmitter();
    call.state = { status: 'connecting' };
    call.hangups = 0;
    call.hangup = async () => { call.hangups += 1; };
    call.rx = new PassThrough();
    call.receiver = { subscribe: () => call.rx };
    call.subscribe = () => ({ unsubscribe() {} });
    state.calls.push(call);
    return {
      id: `CALL${state.calls.length}`, caller: `${PHONE}@s.whatsapp.net`, callerPn: undefined,
      isVideo: false, isGroup: false,
      accept: async () => { if (acceptError) throw acceptError; return call; },
      reject: async () => { throw new Error('reject() nunca'); },
      ...extra,
    };
  };
  return { voip, state };
}

async function setup(t, { offerHandler = accept, bridge = {}, voipOpts = {}, callsOpts = {} } = {}) {
  const app = await startApp(t, offerHandler);
  const br = await startBridge(t, bridge);
  const { voip, state } = makeVoip(voipOpts);
  const warnings = [];
  const emit = createEventSender({ appUrl: app.url, token: 'tok', log: { warn: (l) => warnings.push(l) } });
  const calls = createCalls({
    appUrl: app.url, token: 'tok', mediaUrl: br.url, mediaToken: 'media-tok', emit,
    loadVoip: async () => voip, log: { warn: (l) => warnings.push(l) }, pumpMs: 5, ...callsOpts,
  });
  const detach = await calls.attach(SID, { fakeSock: true }, { resolvePn: async () => `${PHONE}@s.whatsapp.net` });
  const manager = state.managers[0];
  t.after(async () => { await detach(); });
  return { app, br, state, manager, calls, emit, warnings, detach };
}

test('sin WA_QR_CALLS_ENABLED no se importa baileys-voip ni se crea el manager', () => {
  assert.equal(callsEnabled({}), false);
  assert.equal(callsEnabled({ WA_QR_CALLS_ENABLED: 'false' }), false);
  assert.equal(callsEnabled({ WA_QR_CALLS_ENABLED: 'true' }), true);
  let loaded = 0;
  // Sin el flag el servidor no construye `calls`; sin `calls`, openSocket no engancha nada. Y createCalls no carga
  // la librería hasta el primer attach.
  createCalls({ appUrl: 'http://x', loadVoip: () => { loaded += 1; } });
  assert.equal(loaded, 0);
});

test('bridgeBaseUrl: mismo host que APP_URL, puerto 8092', () => {
  assert.equal(bridgeBaseUrl({ APP_URL: 'http://gw:8091' }), 'ws://gw:8092');
  assert.equal(bridgeBaseUrl({}), 'ws://gw:8092');
});

test('el contrato de baileys-voip que usamos existe en la versión instalada', async () => {
  const voip = await import('baileys-voip');
  for (const k of ['createCallManager', 'createNodeDatachannelDialer', 'createAudioPlayer', 'createAudioResource', 'entersState']) {
    assert.equal(typeof voip[k], 'function', k);
  }
  assert.equal(voip.StreamType.Raw, 'raw');
  assert.equal(voip.CallStatus.Active, 'active');
  assert.equal(await import('node-datachannel').then(() => true, () => false), true);
});

test('el manager se crea con el dialer de data channel sobre el socket', async (t) => {
  const { manager } = await setup(t);
  assert.deepEqual(manager.sock, { fakeSock: true });
  assert.deepEqual(manager.options, { dialRelay: { datachannel: true } });
});

test('accept: oferta a la app, accept, Active, puente listo y audio en los dos sentidos', async (t) => {
  const { app, br, state, manager } = await setup(t);
  const offer = state.offer();
  manager.emit('incoming', offer);
  await until(() => br.conns.length === 1 && state.players.length === 1);
  assert.equal(app.offers[0].auth, 'Bearer tok');
  assert.deepEqual(app.offers[0].body, { session_id: SID, call_id: 'CALL1', from: PHONE, is_video: false, is_group: false });
  assert.equal(br.conns[0].url, '/calls/conv-1');
  assert.equal(br.conns[0].auth, 'Bearer media-tok');
  await until(() => br.conns[0].first);
  assert.deepEqual(br.conns[0].first, { livekit_url: 'ws://lk', room: 'call-conv-1', token: 'lk-token' });
  // Audio de quien llama -> puente
  const up = Buffer.alloc(FRAME_BYTES, 7);
  state.calls[0].rx.write(up);
  await until(() => br.conns[0].binary.length === 1);
  assert.equal(br.conns[0].binary[0].length, FRAME_BYTES);
  // Audio del agente -> player (de a un cuadro cuando el recurso está vacío)
  br.conns[0].ws.send(Buffer.alloc(FRAME_BYTES, 9));
  const resource = state.players[0].resource;
  await until(() => resource.frames.length === 1);
  assert.equal(resource.frames[0][0], 9);
  assert.equal(state.calls[0].hangups, 0);
  await sleep(50);
  assert.deepEqual(app.events, []);
});

test('búfer hacia el player: guarda 3 cuadros y descarta el más viejo', async (t) => {
  const { br, state, manager } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1 && state.players.length === 1);
  const resource = state.players[0].resource;
  resource.frames.push(Buffer.alloc(1)); // el recurso está ocupado: el reloj no empuja
  for (let i = 1; i <= 6; i++) br.conns[0].ws.send(Buffer.alloc(FRAME_BYTES, i));
  await sleep(150);
  resource.frames.length = 0;
  await until(() => resource.frames.length === 1);
  assert.equal(resource.frames[0][0], 4); // 1, 2 y 3 se descartaron; quedan 4, 5 y 6
});

test('ignore: no acepta, no rechaza, no abre el puente', async (t) => {
  const { app, br, state, manager } = await setup(t, { offerHandler: ignore });
  const offer = state.offer();
  manager.emit('incoming', offer);
  await until(() => app.offers.length === 1);
  await sleep(100);
  assert.equal(br.conns.length, 0);
  assert.equal(state.calls[0].hangups, 0);
  assert.deepEqual(app.events, []);
});

test('timeout de la oferta (la app no contesta en el tope): ignore', async (t) => {
  const { app, br, state, manager } = await setup(t, { offerHandler: () => {}, callsOpts: { offerTimeoutMs: 100 } });
  manager.emit('incoming', state.offer());
  await until(() => app.offers.length === 1);
  await sleep(250);
  assert.equal(br.conns.length, 0);
  assert.deepEqual(app.events, []);
});

test('app con error 500 o cuerpo inválido: ignore', async (t) => {
  const { app, br, state, manager } = await setup(t, { offerHandler: (res) => res.writeHead(500).end('x') });
  manager.emit('incoming', state.offer());
  await until(() => app.offers.length === 1);
  await sleep(100);
  assert.equal(br.conns.length, 0);
});

test('LID: se resuelve con resolvePn; sin teléfono no hace nada', async (t) => {
  const { app, state, manager, br } = await setup(t, { offerHandler: ignore });
  manager.emit('incoming', state.offer({ caller: '99999@lid', callerPn: undefined }));
  await until(() => app.offers.length === 1);
  assert.equal(app.offers[0].body.from, PHONE);
  assert.equal(br.conns.length, 0);

  const sin = await setup(t, { offerHandler: ignore });
  const { voip, state: st2 } = makeVoip();
  const calls2 = createCalls({ appUrl: sin.app.url, token: 'tok', mediaUrl: sin.br.url, mediaToken: 'm', emit: sin.emit, loadVoip: async () => voip, log: { warn() {} } });
  await calls2.attach(SID, {}, { resolvePn: async () => null });
  st2.managers[0].emit('incoming', st2.offer({ caller: '99999@lid' }));
  await sleep(150);
  assert.equal(sin.app.offers.length, 0);
});

test('video y grupo viajan a la app, que decide', async (t) => {
  const { app, state, manager } = await setup(t, { offerHandler: ignore });
  manager.emit('incoming', state.offer({ isVideo: true, isGroup: true }));
  await until(() => app.offers.length === 1);
  assert.equal(app.offers[0].body.is_video, true);
  assert.equal(app.offers[0].body.is_group, true);
});

test('accept que falla: call_end accept_failed', async (t) => {
  const { app, state, manager } = await setup(t, { voipOpts: { acceptError: new Error('boom') } });
  manager.emit('incoming', state.offer());
  await until(() => app.events.length === 1);
  assert.deepEqual(app.events[0], { session_id: SID, type: 'call_end', conversation_id: 'conv-1', reason: 'accept_failed' });
});

test('accept que no llega a Active: cuelga y call_end not_active', async (t) => {
  const { app, br, state, manager } = await setup(t, { voipOpts: { activeOk: false } });
  manager.emit('incoming', state.offer());
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'not_active');
  assert.equal(state.calls[0].hangups, 1);
  assert.equal(br.conns.length, 0);
});

test('error de medios tras el accept y cierre antes de Active: call_end not_active, no missed', async (t) => {
  const { app, br, state, manager, warnings } = await setup(t, { voipOpts: { activeOk: false } });
  manager.emit('incoming', state.offer());
  await until(() => state.calls[0]?.listenerCount('stateChange') > 0);
  state.calls[0].emit('error', new Error('call media failed: relayAllocateFailed'));
  state.calls[0].state.status = 'ended';
  state.calls[0].emit('stateChange', {}, state.calls[0].state);
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'not_active');
  assert.ok(warnings.some((w) => w.includes('call media failed: relayAllocateFailed')));
  assert.equal(br.conns.length, 0);
});

test('missed durante la oferta: no acepta y encola call_end missed', async (t) => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const { app, state, manager } = await setup(t, { offerHandler: (res) => { gate.then(() => accept(res)); } });
  const offer = state.offer();
  let accepted = 0;
  const orig = offer.accept;
  offer.accept = async () => { accepted += 1; return orig(); };
  manager.emit('incoming', offer);
  await until(() => app.offers.length === 1);
  manager.emit('missed', offer.id, 'remote', {});
  release();
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'missed');
  assert.equal(accepted, 0);
});

test('endedElsewhere: otro dispositivo atendió; encola ended_elsewhere', async (t) => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const { app, state, manager } = await setup(t, { offerHandler: (res) => { gate.then(() => accept(res)); } });
  const offer = state.offer();
  manager.emit('incoming', offer);
  await until(() => app.offers.length === 1);
  manager.emit('endedElsewhere', offer.id, 'accepted', {});
  release();
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'ended_elsewhere');
});

test('cuelga quien llama antes del puente: call_end; con el puente, cierra el WebSocket sin evento', async (t) => {
  const { app, br, state, manager } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1 && state.players.length === 1);
  state.calls[0].emit('stateChange', {}, { status: 'ended' });
  await until(() => br.conns[0].closeCode === 1000);
  await sleep(50);
  assert.deepEqual(app.events, []);
});

test('cierre 4003 del puente cuelga la llamada, sin call_end', async (t) => {
  const { app, br, state, manager } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1 && state.players.length === 1);
  br.conns[0].ws.close(4003);
  await until(() => state.calls[0].hangups === 1);
  assert.equal(state.players[0].stopped, true);
  await sleep(50);
  assert.deepEqual(app.events, []);
});

test('puente caído antes de conectar: cuelga y bridge_failed', async (t) => {
  const { app, state, manager, br } = await setup(t, { bridge: { ready: false, onConn: (c) => c.ws.close(4002) } });
  manager.emit('incoming', state.offer());
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'bridge_failed');
  assert.equal(state.calls[0].hangups, 1);
  assert.equal(br.conns.length, 1);
});

test('puente sin servidor (conexión rechazada): bridge_failed', async (t) => {
  const app = await startApp(t, accept);
  const { voip, state } = makeVoip();
  const emit = createEventSender({ appUrl: app.url, token: 'tok', log: { warn() {} } });
  const calls = createCalls({ appUrl: app.url, token: 'tok', mediaUrl: 'ws://127.0.0.1:1', mediaToken: 'm', emit, loadVoip: async () => voip, log: { warn() {} } });
  await calls.attach(SID, {}, {});
  state.managers[0].emit('incoming', state.offer());
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'bridge_failed');
  assert.equal(state.calls[0].hangups, 1);
});

test('puente que cae a mitad de la llamada: cuelga y bridge_failed', async (t) => {
  const { app, br, state, manager } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1 && state.players.length === 1);
  br.conns[0].ws.terminate();
  await until(() => state.calls[0].hangups === 1);
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'bridge_failed');
});

test('un error del listener no tira el proceso', async (t) => {
  const { state, manager, warnings } = await setup(t);
  const bad = state.offer();
  Object.defineProperty(bad, 'id', { get() { throw new Error('boom'); } });
  assert.doesNotThrow(() => manager.emit('incoming', bad));
  manager.emit('missed', undefined);
  manager.emit('error', new Error('x'));
  await sleep(50);
  assert.ok(warnings.some((w) => w.includes('oferta de llamada')));
});

test('logs sin teléfonos', async (t) => {
  const { br, state, manager, warnings } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1);
  state.calls[0].emit('stateChange', {}, { status: 'ended' });
  await sleep(80);
  assert.ok(warnings.length > 0);
  for (const w of warnings) assert.ok(!w.includes(PHONE), w);
});

test('SIGTERM con una llamada viva: cuelga, encola call_end shutdown y lo entrega antes de salir', async (t) => {
  const { app, br, state, manager, calls, emit } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1 && state.players.length === 1);
  let sessionsShutdown = false;
  let exitCode = null;
  await shutdownSidecar({
    server: { close() {} },
    calls,
    manager: { shutdown: async () => { assert.equal(state.calls[0].hangups, 1); sessionsShutdown = true; } },
    emit,
    store: { close: async () => {} },
    exit: (c) => { exitCode = c; },
    timeoutMs: 3000,
  });
  assert.equal(sessionsShutdown, true);
  assert.equal(exitCode, 0);
  assert.equal(state.calls[0].hangups, 1);
  await until(() => app.events.length === 1);
  assert.equal(app.events[0].reason, 'shutdown');
  await until(() => br.conns[0].closeCode === 1000);
});

test('detach (socket cerrado): cuelga las llamadas de la sesión y destruye el manager', async (t) => {
  const { br, state, manager, detach } = await setup(t);
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1 && state.players.length === 1);
  await detach();
  assert.equal(state.calls[0].hangups, 1);
  assert.equal(manager.destroyed, true);
});

test('tope de duración: cuelga si nadie cerró pasado max_seconds + margen', async (t) => {
  const { br, state, manager } = await setup(t, {
    offerHandler: (res) => res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ ...ACCEPT, max_seconds: 0.05 })),
    callsOpts: { maxMarginMs: 0 },
  });
  manager.emit('incoming', state.offer());
  await until(() => br.conns.length === 1);
  await until(() => state.calls[0].hangups === 1);
  await until(() => br.conns[0].closeCode === 1000);
});
