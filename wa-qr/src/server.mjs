// Servidor HTTP interno del sidecar de WhatsApp por QR.
import crypto from 'node:crypto';
import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { DEFAULT_BROWSER } from './baileys.mjs';
import {
  READ_DELAY_DEFAULTS,
  RESUME_SPREAD_MS,
  SENDS_PER_DAY,
  SENDS_PER_HOUR,
  TYPING_DEFAULTS,
} from './behavior.mjs';
import { bridgeBaseUrl, callsEnabled, createCalls } from './calls.mjs';
import { createEventSender } from './events.mjs';
import { isValidSid, normalizePhone } from './messages.mjs';
import { createSessionManager, SessionError, SHUTDOWN_TIMEOUT_MS } from './sessions.mjs';
import { createStore, waitForDb } from './store.mjs';
import { createVersionTracker } from './version.mjs';

const MAX_BODY_BYTES = 64 * 1024;
export const DEFAULT_MAX_AUDIO_BYTES = 4 * 1024 * 1024;
export const DEFAULT_MAX_MEDIA_BYTES = 16 * 1024 * 1024;
const MAX_MEDIA_CAPTION_CHARS = 1024; // unidades UTF-16 (largo de string JS), igual que Baileys
const MEDIA_CONTENT_TYPES = {
  image: new Set(['image/jpeg', 'image/png']),
  video: new Set(['video/mp4']),
};

export function isAuthorized(header, token) {
  if (!token || typeof header !== 'string') return false;
  const expected = crypto.createHash('sha256').update(`Bearer ${token}`).digest();
  const got = crypto.createHash('sha256').update(header).digest();
  return crypto.timingSafeEqual(expected, got);
}

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(body),
  });
  res.end(body);
}

function sendEmpty(res, status) {
  res.writeHead(status);
  res.end();
}

class HttpError extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

class BadRequestError extends HttpError {
  constructor(code = 'invalid_request') {
    super(400, code);
  }
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        reject(new BadRequestError('body_too_large'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      if (chunks.length === 0) {
        resolve({});
        return;
      }
      try {
        const data = JSON.parse(Buffer.concat(chunks).toString('utf8'));
        if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('no objeto');
        resolve(data);
      } catch {
        reject(new BadRequestError('invalid_json'));
      }
    });
    req.on('error', () => reject(new BadRequestError('invalid_request')));
  });
}

function normalizeContentType(raw) {
  if (typeof raw !== 'string') return '';
  return raw.split(';')[0].trim().toLowerCase();
}

// El caption de /media viaja en X-Wa-Caption como base64url de UTF-8 (evita la query y el buffer de
// la línea de pedido de nginx). La query `caption` se acepta solo como compatibilidad de despliegue.
function parseMediaCaption(req, url) {
  const raw = req.headers['x-wa-caption'];
  if (raw !== undefined) {
    if (typeof raw !== 'string' || !/^[A-Za-z0-9_-]*={0,2}$/.test(raw)) throw new BadRequestError();
    if (raw.length % 4 === 1 || (raw.includes('=') && raw.length % 4 !== 0)) throw new BadRequestError();
    try {
      return new TextDecoder('utf-8', { fatal: true }).decode(Buffer.from(raw, 'base64url'));
    } catch {
      throw new BadRequestError();
    }
  }
  return url.searchParams.get('caption') ?? '';
}

function readBinary(req, maxBytes, tooLargeCode = 'audio_too_large') {
  return new Promise((resolve, reject) => {
    let size = 0;
    let failed = false;
    const chunks = [];
    req.on('data', (chunk) => {
      if (failed) return;
      size += chunk.length;
      if (size > maxBytes) {
        failed = true;
        reject(new HttpError(413, tooLargeCode));
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      if (!failed) resolve(Buffer.concat(chunks));
    });
    req.on('error', () => {
      if (!failed) {
        failed = true;
        reject(new BadRequestError('invalid_request'));
      }
    });
  });
}

function parseByteLimit(raw, fallback) {
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}

function parseNonNegativeInt(raw, fallback) {
  if (raw === undefined || raw === null || String(raw).trim() === '') return fallback;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : fallback;
}

// Variables de comportamiento del sidecar (defaults en docs/features/WHATSAPP_QR.md).
export function behaviorOptions(env = process.env) {
  const browser = typeof env.WA_QR_BROWSER === 'string' && env.WA_QR_BROWSER.trim()
    ? env.WA_QR_BROWSER.trim()
    : DEFAULT_BROWSER;
  const fetchRaw = env.WA_QR_FETCH_WA_VERSION;
  const fetchWaVersion = !(typeof fetchRaw === 'string' && fetchRaw.trim().toLowerCase() === 'false');
  return {
    browser,
    typingMsPerChar: parseNonNegativeInt(env.WA_QR_TYPING_MS_PER_CHAR, TYPING_DEFAULTS.msPerChar),
    typingMinMs: parseNonNegativeInt(env.WA_QR_TYPING_MIN_MS, TYPING_DEFAULTS.minMs),
    typingMaxMs: parseNonNegativeInt(env.WA_QR_TYPING_MAX_MS, TYPING_DEFAULTS.maxMs),
    readDelayMinMs: parseNonNegativeInt(env.WA_QR_READ_DELAY_MIN_MS, READ_DELAY_DEFAULTS.minMs),
    readDelayMaxMs: parseNonNegativeInt(env.WA_QR_READ_DELAY_MAX_MS, READ_DELAY_DEFAULTS.maxMs),
    resumeSpreadMs: parseNonNegativeInt(env.WA_QR_RESUME_SPREAD_MS, RESUME_SPREAD_MS),
    sendsPerHour: parseNonNegativeInt(env.WA_QR_SENDS_PER_HOUR, SENDS_PER_HOUR),
    sendsPerDay: parseNonNegativeInt(env.WA_QR_SENDS_PER_DAY, SENDS_PER_DAY),
    fetchWaVersion,
  };
}

export function createServer({
  token,
  manager,
  maxAudioBytes = DEFAULT_MAX_AUDIO_BYTES,
  maxMediaBytes = DEFAULT_MAX_MEDIA_BYTES,
}) {
  return http.createServer(async (req, res) => {
    try {
      let url;
      let pathname;
      try {
        url = new URL(req.url, 'http://wa-qr.internal');
        pathname = url.pathname;
      } catch {
        sendJson(res, 404, { error: 'not_found' });
        return;
      }
      // Healthcheck sin token y sin datos.
      if (pathname === '/health' && (req.method || 'GET') === 'GET') {
        sendJson(res, 200, { status: 'ok' });
        return;
      }

      if (!isAuthorized(req.headers.authorization, token)) {
        sendJson(res, 401, { error: 'unauthorized' });
        return;
      }

      const parts = pathname.split('/').filter(Boolean);
      if (parts[0] !== 'sessions' || parts.length < 2 || parts.length > 4) {
        sendJson(res, 404, { error: 'not_found' });
        return;
      }
      const sid = parts[1];
      if (!isValidSid(sid)) {
        sendJson(res, 400, { error: 'invalid_session_id' });
        return;
      }
      const action = parts[2] ?? null;
      const method = req.method || 'GET';

      // Media entrante (audio): bytes del mensaje guardado en memoria.
      if (parts.length === 4) {
        if (action !== 'media') {
          sendJson(res, 404, { error: 'not_found' });
          return;
        }
        if (method !== 'GET') {
          sendJson(res, 405, { error: 'method_not_allowed' });
          return;
        }
        let mediaId;
        try {
          mediaId = decodeURIComponent(parts[3]);
        } catch {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        if (!mediaId || mediaId.length > 256) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const result = await manager.downloadMedia(sid, mediaId, maxAudioBytes);
        res.writeHead(200, {
          'content-type': result.mimeType,
          'content-length': result.data.length,
        });
        res.end(result.data);
        return;
      }

      if (!action) {
        if (method === 'POST') {
          const result = await manager.create(sid);
          sendJson(res, 202, { status: result.status });
          return;
        }
        if (method === 'GET') {
          const snapshot = manager.get(sid);
          if (!snapshot) {
            sendJson(res, 404, { error: 'session_not_found' });
            return;
          }
          sendJson(res, 200, snapshot);
          return;
        }
        if (method === 'DELETE') {
          await manager.remove(sid);
          sendEmpty(res, 204);
          return;
        }
        sendJson(res, 405, { error: 'method_not_allowed' });
        return;
      }

      if (action === 'pairing-code') {
        if (method !== 'POST') {
          sendJson(res, 405, { error: 'method_not_allowed' });
          return;
        }
        const body = await readJson(req);
        const phone = normalizePhone(body.phone);
        if (!phone) {
          sendJson(res, 400, { error: 'invalid_phone' });
          return;
        }
        const result = await manager.requestPairingCode(sid, phone);
        sendJson(res, 200, { code: result.code });
        return;
      }

      if (action === 'messages') {
        if (method !== 'POST') {
          sendJson(res, 405, { error: 'method_not_allowed' });
          return;
        }
        const body = await readJson(req);
        if (typeof body.to !== 'string' && typeof body.to !== 'number') {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        if (typeof body.text !== 'string' || body.text.length === 0) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const result = await manager.sendText(sid, String(body.to), body.text);
        sendJson(res, 200, { id: result.id });
        return;
      }

      if (action === 'read') {
        if (method !== 'POST') {
          sendJson(res, 405, { error: 'method_not_allowed' });
          return;
        }
        const body = await readJson(req);
        if (typeof body.id !== 'string' || body.id.length === 0) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        await manager.markRead(sid, body.id);
        sendEmpty(res, 204);
        return;
      }

      if (action === 'audio') {
        if (method !== 'POST') {
          sendJson(res, 405, { error: 'method_not_allowed' });
          return;
        }
        const to = url.searchParams.get('to');
        if (typeof to !== 'string' || !to.trim()) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const data = await readBinary(req, maxAudioBytes, 'audio_too_large');
        if (data.length === 0) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const voice = url.searchParams.get('voice') !== '0';
        const result = await manager.sendAudio(sid, to.trim(), data, { voice });
        sendJson(res, 200, { id: result.id });
        return;
      }

      if (action === 'media') {
        if (method !== 'POST') {
          sendJson(res, 405, { error: 'method_not_allowed' });
          return;
        }
        const to = url.searchParams.get('to');
        if (typeof to !== 'string' || !to.trim()) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const type = url.searchParams.get('type');
        const mimetype = normalizeContentType(req.headers['content-type']);
        if (!MEDIA_CONTENT_TYPES[type]?.has(mimetype)) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const caption = parseMediaCaption(req, url);
        if (caption.length > MAX_MEDIA_CAPTION_CHARS) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const data = await readBinary(req, maxMediaBytes, 'media_too_large');
        if (data.length === 0) {
          sendJson(res, 400, { error: 'invalid_request' });
          return;
        }
        const result = await manager.sendMedia(sid, to.trim(), data, { type, mimetype, caption });
        sendJson(res, 200, { id: result.id });
        return;
      }

      sendJson(res, 404, { error: 'not_found' });
    } catch (error) {
      if (error instanceof SessionError || error instanceof HttpError) {
        sendJson(res, error.status || 400, { error: error.code || 'invalid_request' });
        return;
      }
      console.error(`[wa-qr] error interno (${error?.name || 'error'})`);
      if (!res.headersSent) sendJson(res, 500, { error: 'internal_error' });
      else res.end();
    }
  });
}

// Apagado del sidecar (exportado para probarlo sin depender de SIGTERM real): cierra el HTTP,
// deja que el manager aplique lotes y vacíe la cola de eventos, cierra el store y sale, todo con
// un tope total; si el trabajo no termina antes, igual sale.
export async function shutdownSidecar({
  server,
  manager,
  emit,
  store,
  calls = null,
  exit = (code) => process.exit(code),
  timeoutMs = SHUTDOWN_TIMEOUT_MS,
}) {
  const deadline = Date.now() + Math.max(0, timeoutMs);
  const remaining = () => Math.max(0, deadline - Date.now());
  server?.close?.();
  let forceTimer;
  const forceExit = new Promise((resolve) => {
    forceTimer = setTimeout(resolve, Math.max(0, timeoutMs));
  });
  const work = (async () => {
    // Primero las llamadas (cuelga y encola call_end `shutdown`), después las sesiones.
    await calls?.shutdown?.().catch(() => {});
    await manager.shutdown({ timeoutMs: remaining() }).catch(() => {});
    if (typeof emit?.flush === 'function') {
      const left = remaining();
      if (left > 0) await emit.flush({ timeoutMs: left }).catch(() => {});
    }
    await store?.close?.();
  })();
  try {
    await Promise.race([work, forceExit]);
  } finally {
    clearTimeout(forceTimer);
  }
  exit(0);
}

// Sin WA_QR_CALLS_ENABLED=true (y WA_QR_MEDIA_TOKEN) no hay `calls`: no se importa baileys-voip ni se crea manager.
export function createCallsFromEnv(env, { appUrl, token, emit, log = console }) {
  if (!callsEnabled(env)) return null;
  const mediaToken = env.WA_QR_MEDIA_TOKEN || '';
  if (!mediaToken) {
    log.warn('wa-qr: llamadas prendidas sin WA_QR_MEDIA_TOKEN; quedan apagadas');
    return null;
  }
  return createCalls({ appUrl, token, mediaUrl: bridgeBaseUrl(env), mediaToken, emit });
}

async function main() {
  const token = process.env.WA_QR_TOKEN || '';
  const storeKey = process.env.WA_QR_STORE_KEY || '';
  const dsn = process.env.WA_QR_DB_DSN || '';
  if (!token) {
    console.error('wa-qr: falta WA_QR_TOKEN');
    process.exit(1);
  }
  if (!storeKey) {
    console.error('wa-qr: falta WA_QR_STORE_KEY');
    process.exit(1);
  }
  if (!dsn) {
    console.error('wa-qr: falta WA_QR_DB_DSN');
    process.exit(1);
  }
  const appUrl = process.env.APP_URL || 'http://app:8011';
  const port = Number(process.env.PORT || 8090);
  const maxAudioBytes = parseByteLimit(process.env.WA_AUDIO_MAX_BYTES, DEFAULT_MAX_AUDIO_BYTES);
  const maxMediaBytes = parseByteLimit(process.env.WA_QR_MEDIA_MAX_BYTES, DEFAULT_MAX_MEDIA_BYTES);

  let store;
  try {
    store = createStore({ dsn, storeKey });
  } catch (error) {
    console.error(`wa-qr: configuracion invalida (${error?.name || 'error'})`);
    process.exit(1);
  }
  const { fetchWaVersion, ...behavior } = behaviorOptions(process.env);
  const versions = createVersionTracker({ enabled: fetchWaVersion });
  // La versión de WhatsApp Web se pide al arrancar, en paralelo con la espera de la base, y cada 12 h.
  await Promise.all([waitForDb(() => store.ping()), versions.start()]);

  const emit = createEventSender({ appUrl, token });
  const calls = createCallsFromEnv(process.env, { appUrl, token, emit });
  const manager = createSessionManager({
    store,
    emit,
    calls,
    ...behavior,
    getVersion: () => versions.version,
  });
  await manager.resume();
  const server = createServer({ token, manager, maxAudioBytes, maxMediaBytes });
  server.listen(port, '0.0.0.0', () => {
    console.log(`wa-qr: escuchando en :${port}`);
  });
  let shuttingDown = false;
  const shutdown = () => {
    if (shuttingDown) return;
    shuttingDown = true;
    versions.stop();
    void shutdownSidecar({ server, manager, emit, store, calls });
  };
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(`wa-qr: error al arrancar (${error?.name || 'error'})`);
    process.exit(1);
  });
}
