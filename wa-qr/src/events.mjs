// Envío de eventos a la app con reintentos. Nunca loguea contenido ni teléfonos.

const RETRY_DELAYS_MS = [500, 1500, 3000];

const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function createEventSender({
  appUrl,
  token,
  fetchImpl = fetch,
  sleep = defaultSleep,
  retries = 3,
  delays = RETRY_DELAYS_MS,
  log = console,
} = {}) {
  const url = `${String(appUrl || '').replace(/\/+$/, '')}/internal/wa-qr/events`;

  return async function emit(sessionId, event) {
    let body;
    try {
      body = JSON.stringify({ session_id: sessionId, ...event });
    } catch {
      return false;
    }
    let lastStatus = null;
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        const response = await fetchImpl(url, {
          method: 'POST',
          headers: {
            'content-type': 'application/json',
            authorization: `Bearer ${token}`,
          },
          body,
          signal: AbortSignal.timeout?.(5000),
        });
        lastStatus = response?.status ?? null;
        if (response?.ok) return true;
      } catch {
        lastStatus = 'error';
      }
      if (attempt < retries) {
        const wait = delays[Math.min(attempt, Math.max(delays.length - 1, 0))] ?? 0;
        await sleep(wait);
      }
    }
    log.warn(`wa-qr: evento ${event?.type ?? 'desconocido'} descartado (${lastStatus ?? 'sin respuesta'})`);
    return false;
  };
}
