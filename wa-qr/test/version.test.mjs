import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createVersionTracker,
  FIXED_VERSION,
  isValidWaWebVersion,
  VERSION_REFRESH_MS,
  VERSION_TIMEOUT_MS,
} from '../src/version.mjs';

test('versión fija de Baileys y validación [2, 3000, n] con n >= fijo', () => {
  assert.equal(FIXED_VERSION.length, 3);
  assert.equal(FIXED_VERSION[0], 2);
  assert.equal(FIXED_VERSION[1], 3000);
  assert.ok(Number.isInteger(FIXED_VERSION[2]) && FIXED_VERSION[2] > 0);
  assert.equal(isValidWaWebVersion([2, 3000, FIXED_VERSION[2]]), true);
  assert.equal(isValidWaWebVersion([2, 3000, FIXED_VERSION[2] + 5]), true);
  assert.equal(isValidWaWebVersion([2, 3000, FIXED_VERSION[2] - 1]), false);
  assert.equal(isValidWaWebVersion([2, 3001, FIXED_VERSION[2] + 5]), false);
  assert.equal(isValidWaWebVersion([3, 3000, FIXED_VERSION[2] + 5]), false);
  assert.equal(isValidWaWebVersion([2, 3000, String(FIXED_VERSION[2] + 1)]), false);
  assert.equal(isValidWaWebVersion([2, 3000]), false);
  assert.equal(isValidWaWebVersion(null), false);
});

test('versión: pedido con timeout de 5 s y actualización si es válida', async () => {
  assert.equal(VERSION_TIMEOUT_MS, 5000);
  assert.equal(VERSION_REFRESH_MS, 12 * 60 * 60 * 1000);
  const seen = [];
  const next = [2, 3000, FIXED_VERSION[2] + 7];
  const tracker = createVersionTracker({
    timeoutMs: 5000,
    fetchVersion: async (options) => {
      seen.push(options);
      return { version: next, isLatest: true };
    },
  });
  await tracker.refresh();
  assert.equal(seen.length, 1);
  assert.ok(seen[0].signal instanceof AbortSignal);
  assert.equal(seen[0].signal.aborted, false);
  assert.deepEqual(tracker.version, next);
});

test('versión inválida o error: queda la fija', async () => {
  const warnings = [];
  const log = { warn: (line) => warnings.push(line) };
  const invalid = createVersionTracker({
    log,
    fetchVersion: async () => ({ version: [2, 3000, FIXED_VERSION[2] - 1] }),
  });
  await invalid.refresh();
  assert.deepEqual(invalid.version, FIXED_VERSION);
  assert.equal(warnings.length, 1);

  const failing = createVersionTracker({
    log: { warn: () => {} },
    fetchVersion: async () => { throw new Error('sin red'); },
  });
  await failing.refresh();
  assert.deepEqual(failing.version, FIXED_VERSION);
});

test('versión: timeout corta el pedido y conserva la fija', async () => {
  const tracker = createVersionTracker({
    timeoutMs: 15,
    log: { warn: () => {} },
    fetchVersion: ({ signal }) => new Promise((resolve, reject) => {
      // El timer del AbortSignal no mantiene vivo el loop: el hold lo mantiene hasta el aborto.
      const hold = setTimeout(() => reject(new Error('sin aborto')), 1000);
      signal.addEventListener('abort', () => {
        clearTimeout(hold);
        const error = new Error('timeout');
        error.name = 'TimeoutError';
        reject(error);
      });
    }),
  });
  const started = Date.now();
  await tracker.refresh();
  assert.ok(Date.now() - started >= 10);
  assert.deepEqual(tracker.version, FIXED_VERSION);
});

test('versión apagada: no pide nada ni arma refresco', async () => {
  let calls = 0;
  let intervals = 0;
  const tracker = createVersionTracker({
    enabled: false,
    setIntervalFn: () => { intervals += 1; return { unref() {} }; },
    fetchVersion: async () => { calls += 1; return { version: [2, 3000, FIXED_VERSION[2] + 1] }; },
  });
  await tracker.start();
  await tracker.refresh();
  tracker.stop();
  assert.equal(calls, 0);
  assert.equal(intervals, 0);
  assert.deepEqual(tracker.version, FIXED_VERSION);
});

test('versión: arranca el pedido y programa el refresco cada 12 h', async () => {
  let calls = 0;
  const scheduled = [];
  let stopped = 0;
  const tracker = createVersionTracker({
    fetchVersion: async () => {
      calls += 1;
      return { version: [2, 3000, FIXED_VERSION[2] + calls] };
    },
    setIntervalFn: (fn, ms) => {
      scheduled.push({ fn, ms });
      return { unref() {} };
    },
    clearIntervalFn: () => { stopped += 1; },
  });
  await tracker.start();
  assert.equal(calls, 1);
  assert.equal(scheduled.length, 1);
  assert.equal(scheduled[0].ms, VERSION_REFRESH_MS);
  await scheduled[0].fn();
  assert.equal(calls, 2);
  tracker.stop();
  assert.equal(stopped, 1);
});
