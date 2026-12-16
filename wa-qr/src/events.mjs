// Cola de eventos por sesión hacia la app: en orden, acotada y con reintentos hasta ~10 min.
// Nunca loguea contenido, teléfonos ni ids.

export const MAX_EVENTS = 1000;
export const RETRY_WINDOW_MS = 10 * 60 * 1000;
const INITIAL_RETRY_MS = 500;
const MAX_RETRY_MS = 30000;

const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function createEventSender({
  appUrl,
  token,
  fetchImpl = fetch,
  sleep = defaultSleep,
  log = console,
  maxEvents = MAX_EVENTS,
  retryWindowMs = RETRY_WINDOW_MS,
  initialRetryMs = INITIAL_RETRY_MS,
  maxRetryMs = MAX_RETRY_MS,
  now = Date.now,
} = {}) {
  const url = `${String(appUrl || '').replace(/\/+$/, '')}/internal/wa-qr/events`;
  const queues = new Map();

  function queueFor(sessionId) {
    let queue = queues.get(sessionId);
    if (!queue) {
      queue = { items: [], running: false };
      queues.set(sessionId, queue);
    }
    return queue;
  }

  function settle(item, ok) {
    if (item.settled) return;
    item.settled = true;
    item.resolve(ok);
  }

  function dropOldest(queue, item, warning) {
    if (item.dropped) return;
    item.dropped = true;
    item.onDrop?.();
    settle(item, false);
    log.warn(warning);
  }

  async function deliver(item) {
    let lastStatus = null;
    const drop = () => {
      log.warn(`wa-qr: evento ${item.type} descartado (${lastStatus ?? 'sin respuesta'})`);
      return false;
    };
    if (now() - item.enqueuedAt >= retryWindowMs) return drop();
    for (let attempt = 0;; attempt++) {
      if (item.dropped) return false;
      if (now() - item.enqueuedAt >= retryWindowMs) return drop();
      const request = (async () => {
        try {
          const response = await fetchImpl(url, {
            method: 'POST',
            headers: {
              'content-type': 'application/json',
              authorization: `Bearer ${token}`,
            },
            body: item.body,
            signal: AbortSignal.timeout?.(5000),
          });
          return { response, status: response?.status ?? null };
        } catch {
          return { error: true, status: 'error' };
        }
      })();
      const result = await Promise.race([
        request,
        item.dropPromise.then(() => ({ dropped: true })),
      ]);
      if (result.dropped || item.dropped) return false;
      lastStatus = result.status;
      if (result.response?.ok) return true;
      const transient = result.error === true
        || lastStatus === 429
        || (typeof lastStatus === 'number' && lastStatus >= 500);
      if (!transient) {
        // 4xx (salvo 429): no reintentar; la cola sigue con el siguiente evento.
        return drop();
      }
      if (now() - item.enqueuedAt >= retryWindowMs) return drop();
      const wait = Math.min(maxRetryMs, initialRetryMs * 2 ** Math.min(attempt, 20));
      await Promise.race([
        Promise.resolve(sleep(wait)),
        item.dropPromise,
      ]);
    }
  }

  async function drain(sessionId, queue) {
    try {
      while (queue.items.length > 0) {
        const item = queue.items[0];
        const ok = await deliver(item);
        if (!item.dropped) {
          const index = queue.items.indexOf(item);
          if (index >= 0) queue.items.splice(index, 1);
        }
        settle(item, ok && !item.dropped);
      }
    } finally {
      queue.running = false;
      if (queue.items.length > 0) {
        queue.running = true;
        void drain(sessionId, queue);
      } else if (queues.get(sessionId) === queue) {
        queues.delete(sessionId);
      }
    }
  }

  function emit(sessionId, event) {
    let body;
    try {
      body = JSON.stringify({ session_id: sessionId, ...event });
    } catch {
      return Promise.resolve(false);
    }
    const queue = queueFor(sessionId);
    let resolve;
    let onDrop;
    const dropPromise = new Promise((done) => { onDrop = done; });
    const item = {
      body,
      type: event?.type ?? 'desconocido',
      enqueuedAt: now(),
      dropped: false,
      settled: false,
      dropPromise,
      onDrop,
      resolve: (value) => resolve(value),
    };
    const promise = new Promise((done) => { resolve = done; });
    if (queue.items.length >= maxEvents) {
      const oldest = queue.items[0];
      dropOldest(queue, oldest, 'wa-qr: cola de eventos llena; se descarta el mas viejo');
      queue.items.shift();
    }
    queue.items.push(item);
    if (!queue.running) {
      queue.running = true;
      void drain(sessionId, queue);
    }
    return promise;
  }

  return emit;
}
