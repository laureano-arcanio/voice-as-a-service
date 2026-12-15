// Servidor HTTP interno del sidecar de WhatsApp por QR.
import crypto from 'node:crypto';
import http from 'node:http';
import { pathToFileURL } from 'node:url';
import { createEventSender } from './events.mjs';
import { isValidSid, normalizePhone } from './messages.mjs';
import { createSessionManager, SessionError } from './sessions.mjs';

const MAX_BODY_BYTES = 64 * 1024;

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

class BadRequestError extends Error {
  constructor(code = 'invalid_request') {
    super(code);
    this.status = 400;
    this.code = code;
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

export function createServer({ token, manager }) {
  return http.createServer(async (req, res) => {
    try {
      if (!isAuthorized(req.headers.authorization, token)) {
        sendJson(res, 401, { error: 'unauthorized' });
        return;
      }

      let pathname;
      try {
        pathname = new URL(req.url, 'http://wa-qr.internal').pathname;
      } catch {
        sendJson(res, 404, { error: 'not_found' });
        return;
      }
      const parts = pathname.split('/').filter(Boolean);
      if (parts[0] !== 'sessions' || parts.length < 2 || parts.length > 3) {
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

      sendJson(res, 404, { error: 'not_found' });
    } catch (error) {
      if (error instanceof SessionError || error instanceof BadRequestError) {
        sendJson(res, error.status || 400, { error: error.code || 'invalid_request' });
        return;
      }
      console.error(`[wa-qr] error interno (${error?.name || 'error'})`);
      if (!res.headersSent) sendJson(res, 500, { error: 'internal_error' });
      else res.end();
    }
  });
}

async function main() {
  const token = process.env.WA_QR_TOKEN || '';
  if (!token) {
    console.error('wa-qr: falta WA_QR_TOKEN');
    process.exit(1);
  }
  const appUrl = process.env.APP_URL || 'http://app:8011';
  const sessionsDir = process.env.SESSIONS_DIR || '/data';
  const port = Number(process.env.PORT || 8090);
  const emit = createEventSender({ appUrl, token });
  const manager = createSessionManager({ dir: sessionsDir, emit });
  await manager.resume();
  const server = createServer({ token, manager });
  server.listen(port, '0.0.0.0', () => {
    console.log(`wa-qr: escuchando en :${port}`);
  });
  const shutdown = async () => {
    server.close();
    process.exit(0);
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
