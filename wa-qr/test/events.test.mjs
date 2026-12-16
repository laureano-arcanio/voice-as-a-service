import assert from 'node:assert/strict';
import http from 'node:http';
import test from 'node:test';
import {
  createEventSender,
  MAX_EVENTS,
  RETRY_WINDOW_MS,
} from '../src/events.mjs';

const SID = `qr${'a'.repeat(30)}`;

function fakeClock() {
  let current = 0;
  const sleeps = [];
  return {
    sleeps,
    now: () => current,
    sleep: async (ms) => {
      sleeps.push(ms);
      current += ms;
    },
    advance: (ms) => { current += ms; },
  };
}

// App HTTP real en 127.0.0.1 para no depender de un fetch falso.
async function startApp(t, handler) {
  const requests = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8');
      let body = null;
      try { body = JSON.parse(raw); } catch { /* cuerpo inválido */ }
      const entry = { method: req.method, url: req.url, headers: req.headers, body, raw };
      requests.push(entry);
      handler(entry, res, requests);
    });
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => {
    server.closeAllConnections?.();
    server.close(resolve);
  }));
  return { url: `http://127.0.0.1:${server.address().port}`, requests };
}

function respond(res, status) {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end('{}');
}

test('reintenta con espera creciente y manda el Bearer', async (t) => {
  const { url, requests } = await startApp(t, (_entry, res, all) => {
    respond(res, all.length >= 3 ? 200 : 503);
  });
  const clock = fakeClock();
  const emit = createEventSender({
    appUrl: `${url}/`,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
  });
  const ok = await emit(SID, { type: 'message', id: '1' });
  assert.equal(ok, true);
  assert.equal(requests.length, 3);
  assert.deepEqual(clock.sleeps, [500, 1000]);
  assert.equal(requests[0].url, '/internal/wa-qr/events');
  assert.equal(requests[0].headers.authorization, 'Bearer secret');
  assert.equal(requests[0].body.session_id, SID);
  assert.equal(requests[0].body.type, 'message');
});

test('reintenta hasta ~10 min y descarta sin loguear contenido', async (t) => {
  assert.equal(MAX_EVENTS, 1000);
  assert.equal(RETRY_WINDOW_MS, 10 * 60 * 1000);
  const { url, requests } = await startApp(t, (_entry, res) => respond(res, 503));
  const clock = fakeClock();
  const warnings = [];
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
    log: { warn: (line) => warnings.push(line) },
  });
  const ok = await emit(SID, { type: 'echo', text: 'texto privado', to: '5493511234567' });
  assert.equal(ok, false);
  assert.ok(requests.length > 5, `reintentos cortos: ${requests.length}`);
  assert.ok(clock.now() >= RETRY_WINDOW_MS);
  assert.ok(clock.now() <= RETRY_WINDOW_MS + 60000, `ventana: ${clock.now()}`);
  assert.equal(warnings.length, 1);
  assert.ok(!warnings[0].includes('texto privado'));
  assert.ok(!warnings[0].includes('5493511234567'));
});

test('4xx distinto de 429 descarta en un intento y el siguiente evento sale', async (t) => {
  const { url, requests } = await startApp(t, (entry, res) => {
    const id = entry.body?.id;
    if (id === '404') respond(res, 404);
    else if (id === '400') respond(res, 400);
    else respond(res, 200);
  });
  const clock = fakeClock();
  const warnings = [];
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
    log: { warn: (line) => warnings.push(line) },
  });
  const results = await Promise.all([
    emit(SID, { type: 'message', id: '404', text: 'privado-404', to: '5493510000001' }),
    emit(SID, { type: 'message', id: '400', text: 'privado-400', to: '5493510000002' }),
    emit(SID, { type: 'status', id: 'ok', status: 'read', to: '5493510000003' }),
  ]);
  assert.deepEqual(results, [false, false, true]);
  assert.equal(requests.length, 3);
  assert.deepEqual(requests.map((r) => r.body.id), ['404', '400', 'ok']);
  assert.deepEqual(clock.sleeps, []);
  assert.equal(warnings.length, 2);
  assert.ok(warnings[0].includes('message'));
  assert.ok(warnings[0].includes('404'));
  assert.ok(warnings[1].includes('400'));
  for (const line of warnings) {
    assert.ok(!line.includes('privado-'));
    assert.ok(!line.includes('549351'));
  }
});

test('500 y 429 reintentan', async (t) => {
  const counts = new Map();
  const { url } = await startApp(t, (entry, res) => {
    const id = entry.body?.id;
    const n = (counts.get(id) || 0) + 1;
    counts.set(id, n);
    if (id === '500' && n === 1) respond(res, 500);
    else if (id === '429' && n === 1) respond(res, 429);
    else respond(res, 200);
  });
  const clock = fakeClock();
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
  });
  const results = await Promise.all([
    emit(SID, { type: 'message', id: '500' }),
    emit(SID, { type: 'status', id: '429' }),
  ]);
  assert.deepEqual(results, [true, true]);
  assert.equal(counts.get('500'), 2);
  assert.equal(counts.get('429'), 2);
  assert.deepEqual(clock.sleeps, [500, 500]);
});

test('servidor caído reintenta', async () => {
  const closed = http.createServer();
  await new Promise((resolve) => closed.listen(0, '127.0.0.1', resolve));
  const port = closed.address().port;
  await new Promise((resolve) => closed.close(resolve));
  const clock = fakeClock();
  const warnings = [];
  const emit = createEventSender({
    appUrl: `http://127.0.0.1:${port}`,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
    retryWindowMs: 2000,
    initialRetryMs: 100,
    maxRetryMs: 500,
    log: { warn: (line) => warnings.push(line) },
  });
  const ok = await emit(SID, { type: 'message', id: 'caido', text: 'privado', to: '5493511234567' });
  assert.equal(ok, false);
  assert.ok(clock.now() >= 2000);
  assert.ok(clock.sleeps.length > 1);
  assert.equal(warnings.length, 1);
  assert.ok(!warnings[0].includes('privado'));
  assert.ok(!warnings[0].includes('549351'));
});

test('cola por sesión en orden y recupera cuando vuelve la app', async (t) => {
  const order = [];
  const { url, requests } = await startApp(t, (entry, res) => {
    if (requests.length <= 2) respond(res, 503);
    else {
      order.push(entry.body.id);
      respond(res, 200);
    }
  });
  const clock = fakeClock();
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
  });
  const results = await Promise.all([
    emit(SID, { type: 'message', id: '1' }),
    emit(SID, { type: 'message', id: '2' }),
    emit(SID, { type: 'status', id: '1', status: 'read' }),
  ]);
  assert.deepEqual(results, [true, true, true]);
  assert.deepEqual(order, ['1', '2', '1']);
  assert.equal(requests.length, 5);
});

test('al llenarse descarta el más viejo con un aviso sin datos', async (t) => {
  const delivered = [];
  const { url } = await startApp(t, (entry, res) => {
    const id = entry.body?.id;
    if (id === '3' || id === '4' || id === '5') {
      delivered.push(id);
      respond(res, 200);
    } else {
      respond(res, 503);
    }
  });
  const clock = fakeClock();
  const warnings = [];
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    maxEvents: 3,
    retryWindowMs: 60_000,
    now: clock.now,
    sleep: clock.sleep,
    log: { warn: (line) => warnings.push(line) },
  });
  const promises = [1, 2, 3, 4, 5].map((n) => emit(SID, {
    type: 'message',
    id: String(n),
    text: `privado-${n}`,
  }));
  const results = await Promise.all(promises);
  assert.deepEqual(results, [false, false, true, true, true]);
  assert.deepEqual(delivered, ['3', '4', '5']);
  assert.equal(warnings.length, 2);
  for (const line of warnings) {
    assert.ok(!line.includes('privado-'));
    assert.ok(!line.includes('549351'));
  }
});

test('tres eventos juntos vencen juntos al pasar la ventana desde que entraron', async (t) => {
  const { url, requests } = await startApp(t, (_entry, res) => respond(res, 503));
  const clock = fakeClock();
  const warnings = [];
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
    log: { warn: (line) => warnings.push(line) },
  });
  const results = await Promise.all([1, 2, 3].map((n) => emit(SID, {
    type: 'message',
    id: String(n),
    text: `privado-${n}`,
  })));
  assert.deepEqual(results, [false, false, false]);
  assert.equal(warnings.length, 3);
  assert.ok(clock.now() >= RETRY_WINDOW_MS);
  assert.ok(clock.now() < RETRY_WINDOW_MS + 60000, `vencieron tarde: ${clock.now()}`);
  // Los de atrás ya habían pasado la ventana antes de su primer intento: no se enviaron.
  assert.ok(requests.length > 0);
  assert.ok(requests.every((r) => r.body.id === '1'));
  for (const line of warnings) {
    assert.ok(!line.includes('privado-'));
  }
});

test('con la app de vuelta a los 5 min salen todos en orden', async (t) => {
  const clock = fakeClock();
  const delivered = [];
  const { url } = await startApp(t, (entry, res) => {
    if (clock.now() >= 5 * 60 * 1000) {
      delivered.push(entry.body.id);
      respond(res, 200);
    } else {
      respond(res, 503);
    }
  });
  const warnings = [];
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    sleep: clock.sleep,
    now: clock.now,
    log: { warn: (line) => warnings.push(line) },
  });
  const results = await Promise.all([1, 2, 3].map((n) => emit(SID, {
    type: 'message',
    id: String(n),
  })));
  assert.deepEqual(results, [true, true, true]);
  assert.deepEqual(delivered, ['1', '2', '3']);
  assert.equal(warnings.length, 0);
  assert.ok(clock.now() >= 5 * 60 * 1000);
  assert.ok(clock.now() < RETRY_WINDOW_MS);
});

test('flush espera el POST en curso antes de devolver', async (t) => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const { url, requests } = await startApp(t, (entry, res) => {
    if (entry.body.id === 'flush') gate.then(() => respond(res, 200));
    else respond(res, 200);
  });
  const emit = createEventSender({ appUrl: url, token: 'secret' });
  const resultPromise = emit(SID, { type: 'message', id: 'flush' });
  for (let i = 0; i < 100 && requests.length === 0; i++) {
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.equal(requests.length, 1);
  let flushed = false;
  const flushPromise = emit.flush({ timeoutMs: 1000 }).then((value) => {
    flushed = value;
    return value;
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(flushed, false);
  release();
  assert.equal(await flushPromise, true);
  assert.equal(await resultPromise, true);
  assert.equal(requests[0].body.id, 'flush');
});

test('flush con la app caída sale dentro del tope', async () => {
  const closed = http.createServer();
  await new Promise((resolve) => closed.listen(0, '127.0.0.1', resolve));
  const port = closed.address().port;
  await new Promise((resolve) => closed.close(resolve));
  const emit = createEventSender({
    appUrl: `http://127.0.0.1:${port}`,
    token: 'secret',
    sleep: () => new Promise(() => {}),
    retryWindowMs: 60_000,
    initialRetryMs: 10,
  });
  const pending = emit(SID, { type: 'message', id: 'caido' });
  await new Promise((resolve) => setTimeout(resolve, 20));
  const started = Date.now();
  const ok = await emit.flush({ timeoutMs: 80 });
  const elapsed = Date.now() - started;
  assert.equal(ok, false);
  assert.ok(elapsed >= 50, `salió antes del tope: ${elapsed}`);
  assert.ok(elapsed < 500, `salió después del tope: ${elapsed}`);
  // El evento queda pendiente (sin handles que impidan terminar el test).
  void pending;
});

test('backlog con la app sana y eventos viejos: se intentan y se envían', async (t) => {
  const delivered = [];
  let releaseFirst;
  const firstGate = new Promise((resolve) => { releaseFirst = resolve; });
  const { url, requests } = await startApp(t, (entry, res) => {
    if (entry.body.id === '1') {
      firstGate.then(() => {
        delivered.push('1');
        respond(res, 200);
      });
    } else {
      delivered.push(entry.body.id);
      respond(res, 200);
    }
  });
  const clock = fakeClock();
  const warnings = [];
  const emit = createEventSender({
    appUrl: url,
    token: 'secret',
    now: clock.now,
    sleep: clock.sleep,
    log: { warn: (line) => warnings.push(line) },
  });
  const promises = [1, 2, 3].map((n) => emit(SID, { type: 'message', id: String(n) }));
  for (let i = 0; i < 100 && requests.length === 0; i++) {
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.equal(requests.length, 1);
  clock.advance(RETRY_WINDOW_MS + 1);
  releaseFirst();
  const results = await Promise.all(promises);
  assert.deepEqual(results, [true, true, true]);
  assert.deepEqual(delivered, ['1', '2', '3']);
  assert.equal(warnings.length, 0);
});
