import assert from 'node:assert/strict';
import test from 'node:test';
import { createEventSender } from '../src/events.mjs';

test('reintenta con espera creciente y manda el Bearer', async () => {
  const calls = [];
  const sleeps = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    return { ok: calls.length >= 3, status: calls.length >= 3 ? 200 : 503 };
  };
  const emit = createEventSender({
    appUrl: 'http://app:8011/',
    token: 'secret',
    fetchImpl,
    sleep: async (ms) => { sleeps.push(ms); },
  });
  const ok = await emit('qrabc', { type: 'message', id: '1' });
  assert.equal(ok, true);
  assert.equal(calls.length, 3);
  assert.deepEqual(sleeps, [500, 1500]);
  assert.equal(calls[0].url, 'http://app:8011/internal/wa-qr/events');
  assert.equal(calls[0].options.headers.authorization, 'Bearer secret');
  assert.equal(JSON.parse(calls[0].options.body).session_id, 'qrabc');
  assert.equal(JSON.parse(calls[0].options.body).type, 'message');
});

test('tras 3 reintentos descarta y loguea sin contenido', async () => {
  const sleeps = [];
  const warnings = [];
  const emit = createEventSender({
    appUrl: 'http://app:8011',
    token: 'secret',
    retries: 3,
    fetchImpl: async () => { throw new Error('sin red'); },
    sleep: async (ms) => { sleeps.push(ms); },
    log: { warn: (line) => warnings.push(line) },
  });
  const ok = await emit('qrabc', { type: 'echo', text: 'texto privado', to: '5493511234567' });
  assert.equal(ok, false);
  assert.deepEqual(sleeps, [500, 1500, 3000]);
  assert.equal(warnings.length, 1);
  assert.ok(!warnings[0].includes('texto privado'));
  assert.ok(!warnings[0].includes('5493511234567'));
});
