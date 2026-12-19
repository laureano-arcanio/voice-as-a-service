// Versión de WhatsApp Web para los sockets nuevos: se pide a web.whatsapp.com con timeout y
// validación; si falla o no sirve queda la versión fija de Baileys. No se usa
// fetchLatestBaileysVersion, que pide a GitHub.
import { DEFAULT_CONNECTION_CONFIG, fetchLatestWaWebVersion } from 'baileys';

export const FIXED_VERSION = Object.freeze([...DEFAULT_CONNECTION_CONFIG.version]);
export const VERSION_TIMEOUT_MS = 5000;
export const VERSION_REFRESH_MS = 12 * 60 * 60 * 1000;

// Solo se acepta [2, 3000, n] con n >= el fijo de Baileys.
export function isValidWaWebVersion(version) {
  if (!Array.isArray(version) || version.length !== 3) return false;
  const [major, minor, patch] = version;
  if (!Number.isInteger(major) || !Number.isInteger(minor) || !Number.isInteger(patch)) return false;
  return major === FIXED_VERSION[0] && minor === FIXED_VERSION[1] && patch >= FIXED_VERSION[2];
}

export function createVersionTracker({
  enabled = true,
  fetchVersion = (options) => fetchLatestWaWebVersion(options),
  timeoutMs = VERSION_TIMEOUT_MS,
  refreshMs = VERSION_REFRESH_MS,
  setIntervalFn = setInterval,
  clearIntervalFn = clearInterval,
  log = console,
} = {}) {
  let version = FIXED_VERSION;
  let timer = null;

  function warn(text) {
    try {
      log.warn?.(`wa-qr: ${text}`);
    } catch {
      // el log no puede tumbar el refresco
    }
  }

  async function refresh() {
    if (!enabled) return version;
    try {
      const result = await fetchVersion({ signal: AbortSignal.timeout(timeoutMs) });
      const candidate = result?.version;
      if (isValidWaWebVersion(candidate)) {
        version = Object.freeze([...candidate]);
      } else {
        warn('version de WhatsApp Web invalida; se usa la fija');
      }
    } catch (error) {
      warn(`no se pudo obtener la version de WhatsApp Web (${error?.name || 'error'})`);
    }
    return version;
  }

  function start() {
    if (!enabled || timer) return Promise.resolve(version);
    const first = refresh();
    timer = setIntervalFn(() => {
      void refresh();
    }, refreshMs);
    timer?.unref?.();
    return first;
  }

  function stop() {
    if (timer) {
      clearIntervalFn(timer);
      timer = null;
    }
  }

  return {
    get version() { return version; },
    refresh,
    start,
    stop,
  };
}
