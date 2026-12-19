// Cálculos puros de comportamiento del sidecar: escribiendo/grabando, lectura diferida,
// reconexión con jitter, arranque escalonado y tope de envíos por ventanas móviles.
// El reloj, el azar y las esperas se inyectan; no hay estado global.

export const TYPING_DEFAULTS = Object.freeze({ msPerChar: 20, minMs: 400, maxMs: 2000 });
export const TYPING_HARD_MAX_MS = 5000;
export const READ_DELAY_DEFAULTS = Object.freeze({ minMs: 300, maxMs: 1500 });
export const RESUME_SPREAD_MS = 15000;
export const SENDS_PER_HOUR = 100;
export const SENDS_PER_DAY = 600;
export const HOUR_MS = 60 * 60 * 1000;
export const DAY_MS = 24 * HOUR_MS;
const JITTER_MIN = 0.5;
const JITTER_MAX = 1.5;

function unitRandom(random = Math.random) {
  const value = typeof random === 'function' ? Number(random()) : 0;
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

function typingLimits({ minMs = TYPING_DEFAULTS.minMs, maxMs = TYPING_DEFAULTS.maxMs } = {}) {
  const min = Number.isFinite(minMs) ? Math.max(0, minMs) : TYPING_DEFAULTS.minMs;
  const configuredMax = Number.isFinite(maxMs) ? maxMs : TYPING_DEFAULTS.maxMs;
  if (configuredMax <= 0) return null;   // WA_QR_TYPING_MAX_MS=0 apaga la espera y la presencia
  const max = Math.min(configuredMax, TYPING_HARD_MAX_MS);
  return { min: Math.min(min, max), max };
}

// Espera de escribiendo para un texto: clamp(largo × ms por carácter, min, max), con techo duro.
export function typingDelay(length, { msPerChar = TYPING_DEFAULTS.msPerChar, ...options } = {}) {
  const limits = typingLimits(options);
  if (!limits) return 0;
  const perChar = Number.isFinite(msPerChar) ? Math.max(0, msPerChar) : TYPING_DEFAULTS.msPerChar;
  const n = Number(length);
  const chars = Number.isFinite(n) && n > 0 ? n : 0;
  return Math.round(clamp(chars * perChar, limits.min, limits.max));
}

// Duración estimada de un audio: (bytes / 3) ms × 0,5, con el mismo clamp y el mismo apagado.
export function audioTypingDelay(bytes, options = {}) {
  const limits = typingLimits(options);
  if (!limits) return 0;
  const n = Number(bytes);
  const size = Number.isFinite(n) && n > 0 ? n : 0;
  return Math.round(clamp((size / 3) * 0.5, limits.min, limits.max));
}

// Multiplica la espera de reconexión por un azar en [0,5; 1,5].
export function jitterDelay(delayMs, random = Math.random) {
  const base = Number.isFinite(delayMs) && delayMs > 0 ? delayMs : 0;
  return base * (JITTER_MIN + (JITTER_MAX - JITTER_MIN) * unitRandom(random));
}

// Azar de la lectura diferida dentro de [minMs, maxMs].
export function readDelay(random = Math.random, {
  minMs = READ_DELAY_DEFAULTS.minMs,
  maxMs = READ_DELAY_DEFAULTS.maxMs,
} = {}) {
  const low = Number.isFinite(minMs) ? Math.max(0, minMs) : READ_DELAY_DEFAULTS.minMs;
  const rawHigh = Number.isFinite(maxMs) ? Math.max(0, maxMs) : READ_DELAY_DEFAULTS.maxMs;
  const high = Math.max(low, rawHigh);
  return Math.round(low + (high - low) * unitRandom(random));
}

// Azar del arranque escalonado en [0, maxMs].
export function resumeDelay(maxMs, random = Math.random) {
  const cap = Number.isFinite(maxMs) && maxMs > 0 ? maxMs : 0;
  if (cap === 0) return 0;
  return Math.round(cap * unitRandom(random));
}

// Tope por sesión con ventanas móviles de 1 h y 24 h. Si hay cupo anota el envío en `timestamps`.
// 0 en un tope lo apaga.
export function takeSendSlot(timestamps, nowMs, {
  perHour = SENDS_PER_HOUR,
  perDay = SENDS_PER_DAY,
} = {}) {
  if (!Array.isArray(timestamps)) throw new TypeError('takeSendSlot requiere timestamps');
  const now = Number.isFinite(nowMs) ? nowMs : 0;
  const hourCap = Number.isFinite(perHour) ? Math.max(0, Math.floor(perHour)) : SENDS_PER_HOUR;
  const dayCap = Number.isFinite(perDay) ? Math.max(0, Math.floor(perDay)) : SENDS_PER_DAY;
  if (hourCap === 0 && dayCap === 0) return true;
  const windowMs = dayCap > 0 ? DAY_MS : HOUR_MS;
  const cutoff = now - windowMs;
  while (timestamps.length > 0 && timestamps[0] <= cutoff) timestamps.shift();
  if (hourCap > 0) {
    const hourCutoff = now - HOUR_MS;
    let inHour = 0;
    for (let i = timestamps.length - 1; i >= 0; i -= 1) {
      if (timestamps[i] <= hourCutoff) break;
      inHour += 1;
    }
    if (inHour >= hourCap) return false;
  }
  if (dayCap > 0 && timestamps.length >= dayCap) return false;
  timestamps.push(now);
  return true;
}

// Devuelve el cupo reservado en `at` (el nowMs con el que takeSendSlot lo tomó) si el envío falla.
export function releaseSendSlot(timestamps, at) {
  if (!Array.isArray(timestamps)) throw new TypeError('releaseSendSlot requiere timestamps');
  const target = Number.isFinite(at) ? at : 0;
  for (let i = timestamps.length - 1; i >= 0; i -= 1) {
    if (timestamps[i] === target) {
      timestamps.splice(i, 1);
      return true;
    }
  }
  return false;
}
