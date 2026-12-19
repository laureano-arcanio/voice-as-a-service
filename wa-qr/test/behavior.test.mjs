import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_BROWSER, browserProfile } from '../src/baileys.mjs';
import {
  audioTypingDelay,
  DAY_MS,
  HOUR_MS,
  jitterDelay,
  readDelay,
  releaseSendSlot,
  RESUME_SPREAD_MS,
  resumeDelay,
  SENDS_PER_DAY,
  SENDS_PER_HOUR,
  takeSendSlot,
  typingDelay,
  TYPING_HARD_MAX_MS,
} from '../src/behavior.mjs';
import { behaviorOptions } from '../src/server.mjs';

test('clamp de escribiendo: mínimo, proporcional, máximo y techo duro de 5000', () => {
  assert.equal(typingDelay(1), 400);
  assert.equal(typingDelay(50), 1000);
  assert.equal(typingDelay(500), 2000);
  assert.equal(typingDelay(100000), 2000);
  // Aunque la variable pida más, el techo duro es 5000.
  assert.equal(TYPING_HARD_MAX_MS, 5000);
  assert.equal(typingDelay(100000, { msPerChar: 100, minMs: 400, maxMs: 99999 }), 5000);
  assert.equal(typingDelay(30, { msPerChar: 100, minMs: 400, maxMs: 99999 }), 3000);
  // min > max queda en el tope.
  assert.equal(typingDelay(50, { msPerChar: 20, minMs: 9000, maxMs: 3000 }), 3000);
});

test('escribiendo se apaga con maxMs=0 y con entradas inválidas no explota', () => {
  assert.equal(typingDelay(100, { maxMs: 0 }), 0);
  assert.equal(audioTypingDelay(100000, { maxMs: 0 }), 0);
  assert.equal(typingDelay(-5), 400);
  assert.equal(typingDelay(Number.NaN), 400);
  assert.equal(typingDelay(10, { msPerChar: 0, minMs: 0, maxMs: 2000 }), 0);
});

test('audio: duración estimada bytes/3 ms × 0,5 con el mismo clamp', () => {
  assert.equal(audioTypingDelay(600), 400);              // 600/3*0.5 = 100 -> mínimo 400
  assert.equal(audioTypingDelay(6000), 1000);            // 6000/3*0.5 = 1000
  assert.equal(audioTypingDelay(12000), 2000);           // 12000/3*0.5 = 2000
  assert.equal(audioTypingDelay(60000), 2000);           // tope configurable
  assert.equal(audioTypingDelay(100000, { maxMs: 9999 }), 5000);
});

test('jitter de reconexión dentro de [0,5; 1,5]', () => {
  assert.equal(jitterDelay(1000, () => 0), 500);
  assert.equal(jitterDelay(1000, () => 0.5), 1000);
  assert.equal(jitterDelay(1000, () => 1), 1500);
  assert.equal(jitterDelay(1000, () => -3), 500);
  assert.equal(jitterDelay(1000, () => 9), 1500);
  for (let i = 0; i < 50; i += 1) {
    const ms = jitterDelay(1000, () => i / 50);
    assert.ok(ms >= 500 && ms <= 1500, `fuera de rango: ${ms}`);
  }
});

test('ventana de lectura con azar y defaults 300..1500', () => {
  assert.equal(readDelay(() => 0), 300);
  assert.equal(readDelay(() => 0.5), 900);
  assert.equal(readDelay(() => 1), 1500);
  assert.equal(readDelay(() => 0.5, { minMs: 100, maxMs: 100 }), 100);
  assert.equal(readDelay(() => 0.25, { minMs: 200, maxMs: 400 }), 250);
});

test('arranque escalonado en [0, WA_QR_RESUME_SPREAD_MS]', () => {
  assert.equal(RESUME_SPREAD_MS, 15000);
  assert.equal(resumeDelay(RESUME_SPREAD_MS, () => 0), 0);
  assert.equal(resumeDelay(RESUME_SPREAD_MS, () => 0.5), 7500);
  assert.equal(resumeDelay(RESUME_SPREAD_MS, () => 1), 15000);
  assert.equal(resumeDelay(0, () => 0.9), 0);
});

test('tope de envíos por hora y por día con ventanas móviles que liberan', () => {
  assert.equal(SENDS_PER_HOUR, 100);
  assert.equal(SENDS_PER_DAY, 600);
  const sends = [];
  const limits = { perHour: 2, perDay: 3 };
  const t0 = 1_000_000;
  assert.equal(takeSendSlot(sends, t0, limits), true);
  assert.equal(takeSendSlot(sends, t0, limits), true);
  assert.equal(takeSendSlot(sends, t0, limits), false);              // tope por hora
  assert.equal(takeSendSlot(sends, t0 + HOUR_MS, limits), true);     // la ventana de 1 h libera
  assert.equal(takeSendSlot(sends, t0 + HOUR_MS, limits), false);    // tope por día
  assert.equal(takeSendSlot(sends, t0 + DAY_MS, limits), true);      // la ventana de 24 h libera
});

test('releaseSendSlot devuelve el cupo de un envío fallido', () => {
  const sends = [];
  const limits = { perHour: 1, perDay: 1 };
  const t0 = 1_000_000;
  assert.equal(takeSendSlot(sends, t0, limits), true);
  assert.equal(takeSendSlot(sends, t0, limits), false);
  assert.equal(releaseSendSlot(sends, t0), true);
  assert.equal(sends.length, 0);
  assert.equal(takeSendSlot(sends, t0, limits), true);
  assert.equal(releaseSendSlot(sends, t0 + 5), false);

  const empty = [];
  const unlimited = { perHour: 0, perDay: 0 };
  assert.equal(takeSendSlot(empty, t0, unlimited), true);
  assert.equal(releaseSendSlot(empty, t0), false);
});

test('tope 0 en una o las dos ventanas queda sin tope', () => {
  const sends = [];
  const unlimited = { perHour: 0, perDay: 0 };
  for (let i = 0; i < 50; i += 1) assert.equal(takeSendSlot(sends, i, unlimited), true);
  assert.equal(sends.length, 0);                                    // no guarda timestamps si no hay tope

  const onlyDay = { perHour: 0, perDay: 2 };
  const daySends = [];
  assert.equal(takeSendSlot(daySends, 0, onlyDay), true);
  assert.equal(takeSendSlot(daySends, 1, onlyDay), true);
  assert.equal(takeSendSlot(daySends, 2, onlyDay), false);
  assert.equal(takeSendSlot(daySends, DAY_MS + 1, onlyDay), true);
});

test('dispositivo: WA_QR_BROWSER con default Chrome en Browsers.macOS', () => {
  assert.equal(DEFAULT_BROWSER, 'Chrome');
  const byDefault = browserProfile();
  assert.equal(byDefault[0], 'Mac OS');
  assert.equal(byDefault[1], 'Chrome');
  assert.equal(browserProfile('Firefox')[1], 'Firefox');
  assert.equal(browserProfile('  ')[1], 'Chrome');

  const defaults = behaviorOptions({});
  assert.equal(defaults.browser, 'Chrome');
  assert.equal(defaults.typingMsPerChar, 20);
  assert.equal(defaults.typingMinMs, 400);
  assert.equal(defaults.typingMaxMs, 2000);
  assert.equal(defaults.readDelayMinMs, 300);
  assert.equal(defaults.readDelayMaxMs, 1500);
  assert.equal(defaults.resumeSpreadMs, 15000);
  assert.equal(defaults.sendsPerHour, 100);
  assert.equal(defaults.sendsPerDay, 600);
  assert.equal(defaults.fetchWaVersion, true);

  assert.equal(behaviorOptions({ WA_QR_BROWSER: 'Firefox' }).browser, 'Firefox');
  assert.equal(behaviorOptions({ WA_QR_TYPING_MAX_MS: '0' }).typingMaxMs, 0);
  assert.equal(behaviorOptions({ WA_QR_SENDS_PER_HOUR: '0' }).sendsPerHour, 0);
  assert.equal(behaviorOptions({ WA_QR_FETCH_WA_VERSION: 'false' }).fetchWaVersion, false);
  assert.equal(behaviorOptions({ WA_QR_FETCH_WA_VERSION: 'true' }).fetchWaVersion, true);
  assert.equal(behaviorOptions({ WA_QR_TYPING_MS_PER_CHAR: 'mal' }).typingMsPerChar, 20);
});
