// Estado de las sesiones de WhatsApp por QR, máquina de estados y persistencia.
import fs from 'node:fs/promises';
import path from 'node:path';
import QRCode from 'qrcode';
import { openSocket as defaultOpenSocket } from './baileys.mjs';
import {
  eventsFromUpdates,
  eventsFromUpsert,
  isValidSid,
  jidDigits,
  resolveContact,
} from './messages.mjs';

const MAX_SENT_IDS = 500;
const MAX_READ_KEYS = 1000;
const MAX_JIDS = 5000;
const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30000;

export class SessionError extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

async function defaultQrToDataUrl(qr) {
  return QRCode.toDataURL(qr, { errorCorrectionLevel: 'M', margin: 1, width: 320 });
}

function boundedSet(map, key, value, cap) {
  if (map.has(key)) map.delete(key);
  map.set(key, value);
  while (map.size > cap) map.delete(map.keys().next().value);
}

function closeReason(code) {
  switch (code) {
    case 'logged_out': return 'logged_out';
    case 'connection_replaced': return 'connection_replaced';
    case 'forbidden': return 'forbidden';
    case 'multidevice_mismatch': return 'multidevice_mismatch';
    default: return null;
  }
}

export function createSessionManager({
  dir,
  emit,
  openSocket = defaultOpenSocket,
  qrToDataUrl = defaultQrToDataUrl,
  log = console,
  now = () => Math.floor(Date.now() / 1000),
  reconnectDelay = (attempt) => Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** Math.min(Math.max(attempt - 1, 0), 5)),
} = {}) {
  const sessions = new Map();

  const folderOf = (sid) => path.join(dir, sid);

  function logWarn(text) {
    log.warn(`wa-qr: ${text}`);
  }

  function queueEmit(session, event) {
    session.outbox = session.outbox
      .then(() => (emit ? emit(session.sid, event) : undefined))
      .catch(() => {});
  }

  function snapshot(session) {
    return {
      status: session.status,
      qr_png: session.qrPng,
      pairing_code: session.pairingCode,
      phone: session.phone,
      reason: session.reason,
    };
  }

  async function loadJids(session) {
    try {
      const raw = await fs.readFile(path.join(session.folder, 'jids.json'), 'utf8');
      const data = JSON.parse(raw);
      if (data && typeof data === 'object') {
        for (const [waId, jid] of Object.entries(data)) {
          if (typeof waId === 'string' && typeof jid === 'string') session.jids.set(waId, jid);
        }
      }
    } catch {
      // sin mapa todavía
    }
  }

  function persistJids(session) {
    session.jidsTimer = null;
    const generation = session.folderGen;
    const run = async () => {
      if (generation !== session.folderGen || session.deleted) return;
      try {
        const folder = session.folder;
        await fs.mkdir(folder, { recursive: true, mode: 0o700 });
        if (generation !== session.folderGen || session.deleted) return;
        const tmp = path.join(folder, `jids.json.${process.pid}.${Date.now()}.tmp`);
        await fs.writeFile(tmp, JSON.stringify(Object.fromEntries(session.jids)), { mode: 0o600 });
        if (generation !== session.folderGen || session.deleted) {
          await fs.rm(tmp, { force: true });
          return;
        }
        await fs.rename(tmp, path.join(folder, 'jids.json'));
      } catch {
        // si falla la persistencia del mapa se sigue con el de memoria
      }
    };
    session.jidsWrite = (session.jidsWrite || Promise.resolve()).then(run, run);
    return session.jidsWrite;
  }

  function rememberContact(session, waId, jid) {
    if (!waId || !jid) return;
    if (session.jids.get(waId) === jid) return;
    session.jids.set(waId, jid);
    while (session.jids.size > MAX_JIDS) session.jids.delete(session.jids.keys().next().value);
    if (!session.jidsTimer) {
      session.jidsTimer = setTimeout(() => {
        session.jidsTimer = null;
        persistJids(session);
      }, 100);
      session.jidsTimer.unref?.();
    }
  }

  async function resetAuthFolder(session) {
    if (session.jidsTimer) {
      clearTimeout(session.jidsTimer);
      session.jidsTimer = null;
    }
    session.folderGen += 1;
    session.jids.clear();
    await (session.jidsWrite || Promise.resolve()).catch(() => {});
    await fs.rm(session.folder, { recursive: true, force: true }).catch(() => {});
  }

  function clearReconnect(session) {
    if (session.reconnectTimer) {
      clearTimeout(session.reconnectTimer);
      session.reconnectTimer = null;
    }
  }

  function transition(session, status, { reason = null, phone = null } = {}) {
    session.status = status;
    session.reason = reason;
    session.phone = phone;
    if (status !== 'qr') {
      session.qrPng = null;
      session.pairingCode = null;
    }
    const event = { status };
    if (phone) event.phone = phone;
    if (reason) event.reason = reason;
    queueEmit(session, { type: 'connection', ...event });
  }

  function handleQr(session, generation, qr) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    const previousStatus = session.status;
    session.qrGeneration += 1;
    const qrGeneration = session.qrGeneration;
    session.status = 'qr';
    session.reason = null;
    session.phone = null;
    session.qrPng = null;
    session.pairingCode = null;
    session.pairingRequestedFor = null;
    if (previousStatus !== 'qr') {
      queueEmit(session, { type: 'connection', status: 'qr' });
    }
    Promise.resolve()
      .then(() => qrToDataUrl(qr))
      .then((dataUrl) => {
        if (session.deleted || generation !== session.connectionGen || session.qrGeneration !== qrGeneration) return;
        session.qrPng = dataUrl;
      })
      .catch(() => {
        logWarn(`no se pudo generar el QR de ${session.sid}`);
      });
  }

  function handleOpen(session, generation, { phone } = {}) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    clearReconnect(session);
    session.reconnectAttempt = 0;
    session.qrPng = null;
    session.pairingCode = null;
    session.registered = true;
    const digits = phone || null;
    const previous = session.status;
    if (previous === 'connected' && session.phone === digits) {
      session.reason = null;
      return;
    }
    transition(session, 'connected', { phone: digits });
  }

  function handleClose(session, generation, { code, qrExhausted } = {}) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    session.driver = null;
    session.connectionGen += 1;

    const terminal = closeReason(code);
    if (terminal === 'logged_out' || terminal === 'connection_replaced'
      || terminal === 'forbidden' || terminal === 'multidevice_mismatch') {
      clearReconnect(session);
      session.registered = false;
      session.qrPng = null;
      session.pairingCode = null;
      session.phone = null;
      if (terminal === 'logged_out') {
        // Desvinculado desde el celular: no quedan credenciales usables.
        session.resetPromise = resetAuthFolder(session).catch(() => {});
      }
      transition(session, 'disconnected', { reason: terminal });
      return;
    }

    if (qrExhausted) {
      clearReconnect(session);
      session.qrPng = null;
      session.pairingCode = null;
      session.phone = null;
      transition(session, 'disconnected', { reason: 'qr_timeout' });
      return;
    }

    // Cierres transitorios (515, red): reconectan solos, sin evento ni cambio de estado.
    session.reconnectAttempt += 1;
    const delay = reconnectDelay(session.reconnectAttempt);
    clearReconnect(session);
    session.reconnectTimer = setTimeout(() => {
      session.reconnectTimer = null;
      if (session.deleted || session.closing || session.status === 'disconnected') return;
      void startConnection(session);
    }, delay);
    session.reconnectTimer.unref?.();
  }

  function handleUpsert(session, generation, upsert) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    const events = eventsFromUpsert(upsert, {
      nowSeconds: now(),
      sentIds: session.sentIds,
      onContact: (waId, jid) => rememberContact(session, waId, jid),
      onKey: (id, key) => boundedSet(session.readKeys, id, { ...key }, MAX_READ_KEYS),
    });
    for (const event of events) queueEmit(session, event);
  }

  function handleUpdate(session, generation, updates) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    const events = eventsFromUpdates(updates, {
      onContact: (waId, jid) => rememberContact(session, waId, jid),
    });
    for (const event of events) queueEmit(session, event);
  }

  async function startConnection(session) {
    if (session.deleted || session.closing) return;
    const generation = ++session.connectionGen;
    try {
      const driver = await openSocket({
        dir: session.folder,
        onQr: (qr) => handleQr(session, generation, qr),
        onOpen: (info) => handleOpen(session, generation, info),
        onClose: (info) => handleClose(session, generation, info),
        onUpsert: (data) => handleUpsert(session, generation, data),
        onUpdate: (list) => handleUpdate(session, generation, list),
      });
      if (session.deleted || session.closing || generation !== session.connectionGen) {
        await driver.close?.().catch(() => {});
        return;
      }
      session.driver = driver;
      session.registered = !!driver.registered?.();
    } catch (error) {
      if (session.deleted || session.closing || generation !== session.connectionGen) return;
      logWarn(`no se pudo iniciar la sesión ${session.sid} (${error?.name || 'error'})`);
      clearReconnect(session);
      session.qrPng = null;
      session.pairingCode = null;
      session.phone = null;
      transition(session, 'disconnected', { reason: 'start_failed' });
    }
  }

  function newSession(sid) {
    return {
      sid,
      folder: folderOf(sid),
      folderGen: 0,
      status: 'starting',
      qrPng: null,
      pairingCode: null,
      pairingRequestedFor: null,
      qrGeneration: 0,
      phone: null,
      reason: null,
      driver: null,
      connectionGen: 0,
      registered: false,
      closing: false,
      deleted: false,
      resetPromise: Promise.resolve(),
      reconnectAttempt: 0,
      reconnectTimer: null,
      jids: new Map(),
      jidsTimer: null,
      jidsWrite: Promise.resolve(),
      sentIds: new Map(),
      readKeys: new Map(),
      outbox: Promise.resolve(),
    };
  }

  async function begin(session) {
    clearReconnect(session);
    session.closing = false;
    session.reason = null;
    session.qrPng = null;
    session.pairingCode = null;
    session.pairingRequestedFor = null;
    session.phone = null;
    await fs.mkdir(session.folder, { recursive: true, mode: 0o700 }).catch(() => {});
    void startConnection(session);
  }

  function requireSession(sid) {
    if (!isValidSid(sid)) throw new SessionError(400, 'invalid_session_id');
    const session = sessions.get(sid);
    if (!session) throw new SessionError(404, 'session_not_found');
    return session;
  }

  function jidForSend(session, to) {
    const raw = String(to || '').trim();
    if (!raw) return null;
    if (raw.includes('@')) return raw;
    return session.jids.get(raw) || `${raw}@s.whatsapp.net`;
  }

  return {
    async resume() {
      await fs.mkdir(dir, { recursive: true, mode: 0o700 }).catch(() => {});
      let entries = [];
      try {
        entries = await fs.readdir(dir, { withFileTypes: true });
      } catch {
        entries = [];
      }
      for (const entry of entries) {
        if (!entry.isDirectory() || !isValidSid(entry.name) || sessions.has(entry.name)) continue;
        const session = newSession(entry.name);
        sessions.set(session.sid, session);
        await loadJids(session);
        void begin(session);
      }
    },

    async create(sid) {
      if (!isValidSid(sid)) throw new SessionError(400, 'invalid_session_id');
      let session = sessions.get(sid);
      if (session) {
        if (session.status === 'starting' || session.status === 'qr' || session.status === 'connected') {
          return { status: session.status };
        }
        // disconnected: se reanuda con una conexión nueva (renew).
        await session.resetPromise.catch(() => {});
        session.deleted = false;
        session.reconnectAttempt = 0;
        session.status = 'starting';
        await begin(session);
        return { status: session.status };
      }
      session = newSession(sid);
      sessions.set(sid, session);
      await begin(session);
      return { status: session.status };
    },

    get(sid) {
      const session = sessions.get(sid);
      return session ? snapshot(session) : null;
    },

    async sendText(sid, to, text) {
      const session = requireSession(sid);
      if (session.status !== 'connected' || !session.driver) {
        throw new SessionError(409, 'not_connected');
      }
      const jid = jidForSend(session, to);
      if (!jid) throw new SessionError(400, 'invalid_request');
      const driver = session.driver;
      try {
        const result = await driver.sendText(jid, text);
        if (!result?.id) throw new Error('sin id');
        boundedSet(session.sentIds, result.id, Date.now(), MAX_SENT_IDS);
        if (result.key) boundedSet(session.readKeys, result.id, { ...result.key }, MAX_READ_KEYS);
        return { id: result.id };
      } catch {
        logWarn(`no se pudo enviar un mensaje en ${sid}`);
        throw new SessionError(502, 'send_failed');
      }
    },

    async markRead(sid, id) {
      const session = requireSession(sid);
      if (session.status !== 'connected' || !session.driver) return;
      const key = session.readKeys.get(id);
      if (!key) return;
      try {
        await session.driver.markRead([key]);
      } catch {
        logWarn(`no se pudo marcar leído en ${sid}`);
      }
    },

    async requestPairingCode(sid, phone) {
      const session = requireSession(sid);
      if (session.status !== 'qr' || !session.driver || session.registered) {
        throw new SessionError(409, 'not_qr');
      }
      if (session.pairingRequestedFor === session.qrGeneration) {
        throw new SessionError(409, 'pairing_code_requested');
      }
      const generation = session.qrGeneration;
      session.pairingRequestedFor = generation;
      try {
        const code = await session.driver.requestPairingCode(phone);
        if (session.deleted || session.closing) throw new SessionError(404, 'session_not_found');
        if (session.qrGeneration !== generation) {
          session.pairingCode = null;
        } else {
          session.pairingCode = code;
        }
        return { code };
      } catch (error) {
        if (session.pairingRequestedFor === generation) session.pairingRequestedFor = null;
        if (error instanceof SessionError) throw error;
        logWarn(`no se pudo pedir el código de vinculación en ${sid}`);
        throw new SessionError(502, 'pairing_failed');
      }
    },

    async remove(sid) {
      if (!isValidSid(sid)) throw new SessionError(400, 'invalid_session_id');
      const session = sessions.get(sid) || null;
      if (!session) return;
      session.closing = true;
      session.deleted = true;
      clearReconnect(session);
      sessions.delete(sid);
      const driver = session.driver;
      session.driver = null;
      if (driver) {
        if (session.status === 'connected' && session.registered) {
          await Promise.race([
            Promise.resolve(driver.logout?.()).catch(() => {}),
            new Promise((resolve) => setTimeout(resolve, 3000).unref?.()),
          ]);
        }
        await Promise.resolve(driver.close?.()).catch(() => {});
      }
      session.resetPromise = resetAuthFolder(session).catch(() => {});
      await session.resetPromise;
    },

    // Sólo para tests/inspección.
    _sessions: sessions,
    _rememberSent(sid, id) {
      const session = sessions.get(sid);
      if (session) boundedSet(session.sentIds, id, Date.now(), MAX_SENT_IDS);
    },
    _resolveContact: resolveContact,
    _jidDigits: jidDigits,
  };
}
