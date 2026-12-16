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
      queue = { items: [], running: false, drainPromise: null, lastAttemptFailed: false };
      queues.set(sessionId, queue);
    }
    return queue;
  }

  function settle(item, ok) {
    if (item.settled) return;
    item.settled = true;
    item.resolve(ok);
  }

  function dropOldest(item, warning) {
    if (item.dropped) return;
    item.dropped = true;
    item.onDrop?.();
    settle(item, false);
    log.warn(warning);
  }

  function startDrain(sessionId, queue) {
    queue.running = true;
    const run = drain(sessionId, queue)
      .catch(() => {})
      .finally(() => {
        if (queue.drainPromise === run) queue.drainPromise = null;
      });
    queue.drainPromise = run;
    return run;
  }

  async function deliver(queue, item) {
    let lastStatus = null;
    const drop = () => {
      log.warn(`wa-qr: evento ${item.type} descartado (${lastStatus ?? 'sin respuesta'})`);
      return false;
    };
    // Un evento que esperó en la cola más que la ventana se descarta sin enviarlo sólo si el
    // último intento de la cola falló; si la app viene respondiendo, se intenta igual.
    if (now() - item.enqueuedAt >= retryWindowMs && queue.lastAttemptFailed) return drop();
    for (let attempt = 0;; attempt++) {
      if (item.dropped) return false;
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
      if (result.response?.ok) {
        queue.lastAttemptFailed = false;
        return true;
      }
      const transient = result.error === true
        || lastStatus === 429
        || (typeof lastStatus === 'number' && lastStatus >= 500);
      if (!transient) {
        // 4xx (salvo 429): no reintentar; la cola sigue con el siguiente evento.
        queue.lastAttemptFailed = false;
        return drop();
      }
      queue.lastAttemptFailed = true;
      const remaining = retryWindowMs - (now() - item.enqueuedAt);
      if (remaining <= 0) return drop();
      const wait = Math.min(remaining, maxRetryMs, initialRetryMs * 2 ** Math.min(attempt, 20));
      await Promise.race([
        Promise.resolve(sleep(wait)),
        item.dropPromise,
      ]);
      if (item.dropped) return false;
      if (now() - item.enqueuedAt >= retryWindowMs) return drop();
    }
  }

  async function drain(sessionId, queue) {
    try {
      while (queue.items.length > 0) {
        const item = queue.items[0];
        const ok = await deliver(queue, item);
        if (!item.dropped) {
          const index = queue.items.indexOf(item);
          if (index >= 0) queue.items.splice(index, 1);
        }
        settle(item, ok && !item.dropped);
      }
    } finally {
      queue.running = false;
      if (queue.items.length > 0) {
        startDrain(sessionId, queue);
      } else if (queues.get(sessionId) === queue) {
        queues.delete(sessionId);
      }
    }
  }

  // Espera los drain en curso (y los eventos que se encolaron mientras tanto). Con timeoutMs
  // devuelve false si se agotó el tope; sin él espera hasta vaciar.
  async function flush({ timeoutMs } = {}) {
    const waitAll = async () => {
      for (;;) {
        const pending = [];
        let withItems = false;
        for (const [sessionId, queue] of queues.entries()) {
          if (queue.items.length > 0) withItems = true;
          if (queue.items.length > 0 && !queue.running) startDrain(sessionId, queue);
          if (queue.drainPromise) pending.push(queue.drainPromise);
        }
        if (pending.length === 0) {
          if (!withItems) return true;
          continue;
        }
        await Promise.allSettled(pending);
      }
    };
    if (timeoutMs == null) {
      await waitAll();
      return true;
    }
    if (timeoutMs <= 0) return false;
    let timer;
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    try {
      return await Promise.race([waitAll().then(() => true), timeout]);
    } finally {
      clearTimeout(timer);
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
      dropOldest(oldest, 'wa-qr: cola de eventos llena; se descarta el mas viejo');
      queue.items.shift();
    }
    queue.items.push(item);
    if (!queue.running) startDrain(sessionId, queue);
    return promise;
  }

  emit.flush = flush;
  return emit;
}
