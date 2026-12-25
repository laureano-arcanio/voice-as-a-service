// Estado de las sesiones de WhatsApp por QR, máquina de estados y persistencia en el store.
import QRCode from 'qrcode';
import {
  DEFAULT_AUDIO_MIME,
  DEFAULT_BROWSER,
  MediaTooLargeError,
  openSocket as defaultOpenSocket,
} from './baileys.mjs';
import {
  audioTypingDelay,
  jitterDelay,
  readDelay,
  releaseSendSlot,
  resumeDelay,
  takeSendSlot,
  typingDelay,
  TYPING_DEFAULTS,
  READ_DELAY_DEFAULTS,
  RESUME_SPREAD_MS,
  SENDS_PER_HOUR,
  SENDS_PER_DAY,
} from './behavior.mjs';
import {
  eventsFromUpdates,
  eventsFromUpsert,
  isValidSid,
  jidDigits,
  resolveContact,
  unresolvedLid,
} from './messages.mjs';
import { isStoreUnreadable } from './store.mjs';

const MAX_SENT_IDS = 500;
const MAX_READ_KEYS = 1000;
const MAX_JIDS = 5000;
const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30000;
const RECONNECT_LOST_MS = 60000;
const RECONNECT_LOST_ATTEMPTS = 5;
// Tope de la resolución de LID de un lote (una base/mapeo trabado no frena la cadena de entrantes).
export const LID_RESOLVE_TIMEOUT_MS = 5000;
// Tope total del apagado, por debajo de los 10 s de `docker stop`.
export const SHUTDOWN_TIMEOUT_MS = 8000;
// Demora fija para enviar una imagen o video (presencia `composing` cuando el escribiendo está activo).
export const MEDIA_SEND_DELAY_MS = 400;
// Fracción del tope de apagado reservada para entregar los eventos encolados.
const SHUTDOWN_EVENT_RESERVE_RATIO = 0.6;
export const MAX_MEDIA = 100;
export const MEDIA_TTL_MS = 10 * 60 * 1000;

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

function defaultSleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, Math.max(0, ms)));
}

export function createSessionManager({
  store,
  emit,
  openSocket = defaultOpenSocket,
  calls = null,
  qrToDataUrl = defaultQrToDataUrl,
  log = console,
  now = () => Math.floor(Date.now() / 1000),
  nowMs = () => Date.now(),
  random = Math.random,
  sleep = defaultSleep,
  setTimer = (fn, ms) => setTimeout(fn, Math.max(0, ms)),
  clearTimer = (handle) => clearTimeout(handle),
  browser = DEFAULT_BROWSER,
  getVersion = () => null,
  typingMsPerChar = TYPING_DEFAULTS.msPerChar,
  typingMinMs = TYPING_DEFAULTS.minMs,
  typingMaxMs = TYPING_DEFAULTS.maxMs,
  readDelayMinMs = READ_DELAY_DEFAULTS.minMs,
  readDelayMaxMs = READ_DELAY_DEFAULTS.maxMs,
  resumeSpreadMs = RESUME_SPREAD_MS,
  sendsPerHour = SENDS_PER_HOUR,
  sendsPerDay = SENDS_PER_DAY,
  mediaTtlMs = MEDIA_TTL_MS,
  maxMedia = MAX_MEDIA,
  lidResolveTimeoutMs = LID_RESOLVE_TIMEOUT_MS,
  shutdownTimeoutMs = SHUTDOWN_TIMEOUT_MS,
  reconnectDelay = (attempt) => Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** Math.min(Math.max(attempt - 1, 0), 5)),
} = {}) {
  if (!store) throw new Error('createSessionManager requiere store');
  const sessions = new Map();
  const activeLidResolvers = new Set();
  const typingConfig = { msPerChar: typingMsPerChar, minMs: typingMinMs, maxMs: typingMaxMs };
  const typingEnabled = Number(typingMaxMs) > 0;
  const readConfig = { minMs: readDelayMinMs, maxMs: readDelayMaxMs };
  const sendLimits = { perHour: sendsPerHour, perDay: sendsPerDay };
  let shutdownDeadline = null;
  let shutdownMarginMs = 0;

  function logWarn(text) {
    log.warn(`wa-qr: ${text}`);
  }

  function queueEmit(session, event) {
    if (!emit) return;
    try {
      const result = emit(session.sid, event);
      if (result?.catch) result.catch(() => {});
    } catch {
      // el emisor de eventos no puede tumbar la sesión
    }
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

  // Audios entrantes en memoria por sesión: sólo el mensaje de Baileys (no los bytes), con tope de
  // cantidad y vencimiento para poder bajarlos cuando la app procesa el evento (cola de hasta 10 min).
  function pruneMedia(session) {
    const cutoff = nowMs() - mediaTtlMs;
    for (const [id, entry] of session.media) {
      if (entry.storedAt <= cutoff) session.media.delete(id);
    }
  }

  function rememberMedia(session, id, message) {
    pruneMedia(session);
    if (session.media.has(id)) session.media.delete(id);
    session.media.set(id, { message, storedAt: nowMs() });
    while (session.media.size > maxMedia) session.media.delete(session.media.keys().next().value);
  }

  function rememberSent(session, result) {
    if (!result?.id) throw new Error('sin id');
    boundedSet(session.sentIds, result.id, Date.now(), MAX_SENT_IDS);
    if (result.key) boundedSet(session.readKeys, result.id, { ...result.key }, MAX_READ_KEYS);
    return { id: result.id };
  }

  function persistContacts(session) {
    session.contactsTimer = null;
    if (session.deleted) return Promise.resolve();
    if (session.contactsDirty.size === 0 && session.contactsRemoved.size === 0) return Promise.resolve();
    const upserts = new Map();
    for (const waId of session.contactsDirty) {
      const jid = session.jids.get(waId);
      if (typeof jid === 'string') upserts.set(waId, jid);
    }
    const deletes = [...session.contactsRemoved];
    session.contactsDirty.clear();
    session.contactsRemoved.clear();
    const run = () => store.saveContacts(session.sid, { upserts, deletes }).catch((error) => {
      logWarn(`no se pudieron guardar contactos de ${session.sid} (${error?.name || 'error'})`);
    });
    session.contactsWrite = (session.contactsWrite || Promise.resolve()).then(run, run);
    return session.contactsWrite;
  }

  function scheduleContacts(session) {
    if (session.deleted || session.closing || session.contactsTimer) return;
    session.contactsTimer = setTimeout(() => {
      session.contactsTimer = null;
      persistContacts(session);
    }, 100);
    session.contactsTimer.unref?.();
  }

  async function flushContacts(session) {
    if (session.contactsTimer) {
      clearTimeout(session.contactsTimer);
      session.contactsTimer = null;
    }
    await persistContacts(session);
    await (session.contactsWrite || Promise.resolve()).catch(() => {});
  }

  function rememberContact(session, waId, jid) {
    if (!waId || !jid) return;
    if (session.jids.get(waId) === jid) return;
    session.jids.set(waId, jid);
    session.contactsDirty.add(waId);
    session.contactsRemoved.delete(waId);
    while (session.jids.size > MAX_JIDS) {
      const oldest = session.jids.keys().next().value;
      session.jids.delete(oldest);
      session.contactsDirty.delete(oldest);
      session.contactsRemoved.add(oldest);
    }
    scheduleContacts(session);
  }

  async function resetSessionData(session) {
    if (session.contactsTimer) {
      clearTimeout(session.contactsTimer);
      session.contactsTimer = null;
    }
    cancelPendingReads(session);
    session.jids.clear();
    session.media.clear();
    session.contactsDirty.clear();
    session.contactsRemoved.clear();
    await (session.contactsWrite || Promise.resolve()).catch(() => {});
    try {
      await store.deleteSession(session.sid);
    } catch (error) {
      logWarn(`no se pudieron borrar los datos de ${session.sid} (${error?.name || 'error'})`);
    }
  }

  function clearReconnect(session) {
    if (session.reconnectTimer) {
      clearTimer(session.reconnectTimer);
      session.reconnectTimer = null;
    }
  }

  function cancelPendingReads(session) {
    for (const entry of session.pendingReads.values()) {
      if (entry.timer) clearTimer(entry.timer);
    }
    session.pendingReads.clear();
  }

  async function performMarkRead(session, key) {
    if (session.deleted || session.closing) return;
    if (session.status !== 'connected' || !session.driver) return;
    try {
      await session.driver.markRead([key]);
    } catch {
      logWarn(`no se pudo marcar leído en ${session.sid}`);
    }
  }

  // Un envío al chat adelanta la lectura pendiente de ese chat, aunque el jid sea LID o número.
  function pendingReadMatches(session, entryJid, jid) {
    if (entryJid === jid) return true;
    const jidDigitsOwn = jidDigits(jid);
    if (jidDigitsOwn && session.jids.get(jidDigitsOwn) === entryJid) return true;
    const entryDigits = jidDigits(entryJid);
    if (entryDigits && session.jids.get(entryDigits) === jid) return true;
    return false;
  }

  function triggerPendingReads(session, jid) {
    for (const [id, entry] of [...session.pendingReads]) {
      if (!pendingReadMatches(session, entry.jid, jid)) continue;
      session.pendingReads.delete(id);
      if (entry.timer) {
        clearTimer(entry.timer);
        entry.timer = null;
      }
      void performMarkRead(session, entry.key);
    }
  }

  function sendPresenceSafe(driver, jid, type, sid) {
    if (typeof driver?.presence !== 'function') return Promise.resolve();
    try {
      return Promise.resolve(driver.presence(jid, type)).catch(() => {
        logWarn(`no se pudo avisar presencia en ${sid}`);
      });
    } catch {
      logWarn(`no se pudo avisar presencia en ${sid}`);
      return Promise.resolve();
    }
  }

  // Escribiendo/grabando: presencia, espera y envío; paused cuando no quedan envíos en curso del chat.
  async function performSend(session, driver, jid, { presenceType, delayMs, run }) {
    let counted = false;
    const finish = () => {
      if (!counted) return;
      const left = (session.sending.get(jid) || 1) - 1;
      if (left > 0) {
        session.sending.set(jid, left);
        return;
      }
      session.sending.delete(jid);
      if (!session.deleted && !session.closing && session.status === 'connected' && session.driver) {
        void sendPresenceSafe(session.driver, jid, 'paused', session.sid);
      }
    };
    if (typingEnabled) {
      counted = true;
      session.sending.set(jid, (session.sending.get(jid) || 0) + 1);
    }
    try {
      if (typingEnabled) {
        await sendPresenceSafe(driver, jid, presenceType, session.sid);
        if (delayMs > 0) await sleep(delayMs);
        if (session.deleted || session.closing || session.status !== 'connected' || session.driver !== driver) {
          throw new SessionError(409, 'not_connected');
        }
      }
      return await run();
    } finally {
      finish();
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
    session.outageSinceMs = null;
    session.lostEmitted = false;
    session.terminal = false;
    session.hasCreds = true;
    session.qrPng = null;
    session.pairingCode = null;
    session.registered = true;
    const digits = phone || null;
    transition(session, 'connected', { phone: digits });
  }

  function handleStoreUnreadable(session, generation) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    session.connectionGen += 1;
    const driver = session.driver;
    session.driver = null;
    clearReconnect(session);
    cancelPendingReads(session);
    session.registered = false;
    session.qrPng = null;
    session.pairingCode = null;
    session.phone = null;
    session.terminal = true;
    // Sin borrar filas: con la clave correcta la sesión se puede recuperar.
    transition(session, 'disconnected', { reason: 'store_unreadable' });
    if (driver?.close) Promise.resolve(driver.close()).catch(() => {});
  }

  // Espera creciente para cierres transitorios y errores al abrir el socket. Si una sesión
  // conectada o con creds pasa 60 s o 5 intentos sin socket, avisa una sola vez connection_lost
  // y sigue reintentando en silencio.
  function scheduleReconnect(session) {
    if (session.deleted || session.closing || session.terminal) return;
    if (session.outageSinceMs == null) session.outageSinceMs = nowMs();
    session.reconnectAttempt += 1;
    if (!session.lostEmitted && session.hasCreds
      && (session.reconnectAttempt >= RECONNECT_LOST_ATTEMPTS
        || nowMs() - session.outageSinceMs >= RECONNECT_LOST_MS)) {
      session.lostEmitted = true;
      transition(session, 'disconnected', { reason: 'connection_lost' });
    }
    const delay = Math.max(0, jitterDelay(reconnectDelay(session.reconnectAttempt), random));
    clearReconnect(session);
    session.reconnectTimer = setTimer(() => {
      session.reconnectTimer = null;
      if (session.deleted || session.closing || session.terminal) return;
      void startConnection(session);
    }, delay);
    session.reconnectTimer?.unref?.();
  }

  function handleClose(session, generation, { code, qrExhausted } = {}) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    session.driver = null;
    session.connectionGen += 1;

    const reason = closeReason(code);
    if (reason === 'logged_out' || reason === 'connection_replaced'
      || reason === 'forbidden' || reason === 'multidevice_mismatch') {
      clearReconnect(session);
      cancelPendingReads(session);
      session.terminal = true;
      session.registered = false;
      session.qrPng = null;
      session.pairingCode = null;
      session.phone = null;
      if (reason === 'logged_out') {
        // Desvinculado desde el celular: no quedan credenciales usables.
        session.hasCreds = false;
        session.resetPromise = resetSessionData(session).catch(() => {});
      }
      transition(session, 'disconnected', { reason });
      return;
    }

    if (qrExhausted) {
      clearReconnect(session);
      cancelPendingReads(session);
      session.terminal = true;
      session.qrPng = null;
      session.pairingCode = null;
      session.phone = null;
      transition(session, 'disconnected', { reason: 'qr_timeout' });
      return;
    }

    // Cierres transitorios (515, red): reconectan solos, sin evento ni cambio de estado.
    scheduleReconnect(session);
  }

  function unresolvedLidsFor(keys) {
    const lids = new Set();
    for (const key of keys) {
      const lid = unresolvedLid(key?.remoteJid, key?.remoteJidAlt);
      if (lid) lids.add(lid);
    }
    return [...lids];
  }

  async function resolveLidPhones(driver, lids, timeoutMs) {
    const phones = new Map();
    if (timeoutMs <= 0) return { phones, expired: true };
    let expired = false;
    let timer = null;
    let releaseTimeout;
    const timeout = new Promise((resolve) => { releaseTimeout = resolve; });
    const arm = (ms) => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        expired = true;
        releaseTimeout();
      }, Math.max(0, ms));
    };
    arm(timeoutMs);
    const resolver = { arm };
    activeLidResolvers.add(resolver);
    try {
      await Promise.race([
        (async () => {
          for (const lid of lids) {
            if (expired) break;
            const pn = typeof driver?.resolvePn === 'function' ? await driver.resolvePn(lid) : null;
            if (expired) break;
            phones.set(lid, typeof pn === 'string' && pn ? pn : null);
          }
        })(),
        timeout,
      ]);
    } finally {
      activeLidResolvers.delete(resolver);
      if (timer) clearTimeout(timer);
    }
    return { phones, expired };
  }

  async function resolveLidPhonesForBatch(session, driver, lids) {
    if (lids.length === 0) return new Map();
    let timeoutMs = lidResolveTimeoutMs;
    if (session.closing && shutdownDeadline != null) {
      timeoutMs = Math.max(0, shutdownDeadline - Date.now() - shutdownMarginMs);
    }
    try {
      const { phones, expired } = await resolveLidPhones(driver, lids, timeoutMs);
      if (expired) logWarn('resolucion de LID agotada; lote se aplica con lo resuelto');
      return phones;
    } catch {
      return new Map();
    }
  }

  // Cola de lotes entrantes por sesión: resuelve LIDs y aplica en orden de llegada, también los que
  // no traen LID. No se corta si un lote falla; el error se loguea sin datos.
  function enqueueInbound(session, work) {
    session.inbound = session.inbound
      .then(work)
      .catch((error) => {
        logWarn(`no se pudo procesar un lote entrante (${error?.name || 'error'})`);
      });
  }

  function applyUpsert(session, upsert, lidPhones) {
    if (session.deleted) return;
    const events = eventsFromUpsert(upsert, {
      nowSeconds: now(),
      sentIds: session.sentIds,
      lidPhones,
      onContact: (waId, jid) => rememberContact(session, waId, jid),
      onKey: (id, key) => boundedSet(session.readKeys, id, { ...key }, MAX_READ_KEYS),
      onUnresolved: () => logWarn('contacto sin telefono; evento descartado'),
    });
    const audioIds = new Set();
    for (const event of events) {
      if (event.type === 'message' && event.message_type === 'audio') audioIds.add(event.id);
    }
    if (audioIds.size > 0 && Array.isArray(upsert?.messages)) {
      for (const msg of upsert.messages) {
        const id = msg?.key?.id;
        if (typeof id === 'string' && audioIds.has(id)) rememberMedia(session, id, msg);
      }
    }
    for (const event of events) queueEmit(session, event);
  }

  function handleUpsert(session, generation, upsert) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    const keys = Array.isArray(upsert?.messages) ? upsert.messages.map((msg) => msg?.key) : [];
    const lids = unresolvedLidsFor(keys);
    const driver = session.driver;
    enqueueInbound(session, async () => {
      if (session.deleted) return;
      const lidPhones = await resolveLidPhonesForBatch(session, driver, lids);
      if (session.deleted) return;
      applyUpsert(session, upsert, lidPhones);
    });
  }

  function applyUpdate(session, updates, lidPhones) {
    if (session.deleted) return;
    const events = eventsFromUpdates(updates, {
      lidPhones,
      ownPhone: session.phone,
      onContact: (waId, jid) => rememberContact(session, waId, jid),
      onUnresolved: () => logWarn('contacto sin telefono; evento descartado'),
    });
    for (const event of events) queueEmit(session, event);
  }

  function handleUpdate(session, generation, updates) {
    if (session.deleted || session.closing || generation !== session.connectionGen) return;
    const keys = Array.isArray(updates) ? updates.map((item) => item?.key) : [];
    const lids = unresolvedLidsFor(keys);
    const driver = session.driver;
    enqueueInbound(session, async () => {
      if (session.deleted) return;
      const lidPhones = await resolveLidPhonesForBatch(session, driver, lids);
      if (session.deleted) return;
      applyUpdate(session, updates, lidPhones);
    });
  }

  async function startConnection(session) {
    if (session.deleted || session.closing) return;
    const generation = ++session.connectionGen;
    const version = typeof getVersion === 'function' ? getVersion() : getVersion;
    try {
      const driver = await openSocket({
        sessionId: session.sid,
        store,
        browser,
        version: version ?? null,
        onQr: (qr) => handleQr(session, generation, qr),
        onOpen: (info) => handleOpen(session, generation, info),
        onClose: (info) => handleClose(session, generation, info),
        onUpsert: (data) => handleUpsert(session, generation, data),
        onUpdate: (list) => handleUpdate(session, generation, list),
        onStoreUnreadable: () => handleStoreUnreadable(session, generation),
        calls,
      });
      if (session.deleted || session.closing || generation !== session.connectionGen) {
        await driver.close?.().catch(() => {});
        return;
      }
      session.driver = driver;
      session.registered = !!driver.registered?.();
      session.everStarted = true;
    } catch (error) {
      if (session.deleted || session.closing || generation !== session.connectionGen) return;
      logWarn(`no se pudo iniciar la sesión ${session.sid} (${error?.name || 'error'})`);
      if (isStoreUnreadable(error)) {
        clearReconnect(session);
        session.terminal = true;
        session.qrPng = null;
        session.pairingCode = null;
        session.phone = null;
        transition(session, 'disconnected', { reason: 'store_unreadable' });
        return;
      }
      if (!session.hasCreds && !session.everStarted) {
        // Sesión nueva sin creds que no puede ni empezar.
        clearReconnect(session);
        session.terminal = true;
        session.qrPng = null;
        session.pairingCode = null;
        session.phone = null;
        transition(session, 'disconnected', { reason: 'start_failed' });
        return;
      }
      // Error transitorio (red, base caída al reconectar): espera creciente.
      scheduleReconnect(session);
    }
  }

  function newSession(sid) {
    return {
      sid,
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
      terminal: false,
      hasCreds: false,
      everStarted: false,
      outageSinceMs: null,
      lostEmitted: false,
      resetPromise: Promise.resolve(),
      reconnectAttempt: 0,
      reconnectTimer: null,
      resumePending: false,
      sending: new Map(),
      pendingReads: new Map(),
      sends: [],
      jids: new Map(),
      contactsTimer: null,
      contactsDirty: new Set(),
      contactsRemoved: new Set(),
      contactsWrite: Promise.resolve(),
      sentIds: new Map(),
      readKeys: new Map(),
      media: new Map(),
      inbound: Promise.resolve(),
    };
  }

  async function begin(session) {
    clearReconnect(session);
    session.resumePending = false;
    session.closing = false;
    session.terminal = false;
    session.reconnectAttempt = 0;
    session.outageSinceMs = null;
    session.lostEmitted = false;
    session.reason = null;
    session.qrPng = null;
    session.pairingCode = null;
    session.pairingRequestedFor = null;
    session.phone = null;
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
      const sids = await store.listSessions();
      for (const sid of sids) {
        if (!isValidSid(sid) || sessions.has(sid)) continue;
        const session = newSession(sid);
        session.hasCreds = true;
        sessions.set(sid, session);
        try {
          const contacts = await store.loadContacts(sid);
          for (const [waId, jid] of contacts) {
            if (typeof waId === 'string' && typeof jid === 'string') session.jids.set(waId, jid);
          }
        } catch (error) {
          if (isStoreUnreadable(error)) {
            logWarn(`store ilegible en ${sid}`);
            session.terminal = true;
            transition(session, 'disconnected', { reason: 'store_unreadable' });
            continue;
          }
          throw error;
        }
        // Arranque escalonado: cada sesión espera un azar en [0, resumeSpreadMs].
        const delay = resumeDelay(resumeSpreadMs, random);
        if (delay <= 0) {
          void begin(session);
        } else {
          session.resumePending = true;
          session.reconnectTimer = setTimer(() => {
            session.reconnectTimer = null;
            if (session.deleted || session.closing || session.terminal) return;
            session.resumePending = false;
            void begin(session);
          }, delay);
          session.reconnectTimer?.unref?.();
        }
      }
    },

    async create(sid) {
      if (!isValidSid(sid)) throw new SessionError(400, 'invalid_session_id');
      let session = sessions.get(sid);
      if (session) {
        // Si esperaba su turno del arranque escalonado, lo arranca ya y cancela el timer.
        if (session.resumePending) {
          clearReconnect(session);
          session.resumePending = false;
          await begin(session);
          return { status: session.status };
        }
        // Mientras reintenta (connection_lost) no abre otra conexión: devuelve su estado.
        if (session.status === 'starting' || session.status === 'qr' || session.status === 'connected'
          || !session.terminal) {
          return { status: session.status };
        }
        // disconnected terminal: se reanuda con una conexión nueva (renew), con credenciales limpias.
        await session.resetPromise.catch(() => {});
        await resetSessionData(session);
        session.deleted = false;
        session.reconnectAttempt = 0;
        session.resumePending = false;
        session.terminal = false;
        session.hasCreds = false;
        session.everStarted = false;
        session.outageSinceMs = null;
        session.lostEmitted = false;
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
      const slotAt = nowMs();
      if (!takeSendSlot(session.sends, slotAt, sendLimits)) throw new SessionError(429, 'send_limit');
      const driver = session.driver;
      triggerPendingReads(session, jid);
      try {
        const result = await performSend(session, driver, jid, {
          presenceType: 'composing',
          delayMs: typingDelay(text.length, typingConfig),
          run: () => driver.sendText(jid, text),
        });
        return rememberSent(session, result);
      } catch (error) {
        releaseSendSlot(session.sends, slotAt);
        if (error instanceof SessionError) throw error;
        logWarn(`no se pudo enviar un mensaje en ${sid}`);
        throw new SessionError(502, 'send_failed');
      }
    },

    async sendAudio(sid, to, data, { voice = true } = {}) {
      const session = requireSession(sid);
      if (session.status !== 'connected' || !session.driver) {
        throw new SessionError(409, 'not_connected');
      }
      const jid = jidForSend(session, to);
      if (!jid) throw new SessionError(400, 'invalid_request');
      const slotAt = nowMs();
      if (!takeSendSlot(session.sends, slotAt, sendLimits)) throw new SessionError(429, 'send_limit');
      const driver = session.driver;
      triggerPendingReads(session, jid);
      try {
        const result = await performSend(session, driver, jid, {
          presenceType: 'recording',
          delayMs: audioTypingDelay(data?.length || 0, typingConfig),
          run: () => driver.sendAudio(jid, data, { voice }),
        });
        return rememberSent(session, result);
      } catch (error) {
        releaseSendSlot(session.sends, slotAt);
        if (error instanceof SessionError) throw error;
        logWarn(`no se pudo enviar un audio en ${sid}`);
        throw new SessionError(502, 'send_failed');
      }
    },

    async sendMedia(sid, to, data, { type, mimetype, caption = '' } = {}) {
      const session = requireSession(sid);
      if (session.status !== 'connected' || !session.driver) {
        throw new SessionError(409, 'not_connected');
      }
      if (type !== 'image' && type !== 'video') throw new SessionError(400, 'invalid_request');
      if (typeof mimetype !== 'string' || !mimetype.trim()) throw new SessionError(400, 'invalid_request');
      if (typeof caption !== 'string' || caption.length > 1024) throw new SessionError(400, 'invalid_request');
      if (!data || !data.length) throw new SessionError(400, 'invalid_request');
      const jid = jidForSend(session, to);
      if (!jid) throw new SessionError(400, 'invalid_request');
      const slotAt = nowMs();
      if (!takeSendSlot(session.sends, slotAt, sendLimits)) throw new SessionError(429, 'send_limit');
      const driver = session.driver;
      triggerPendingReads(session, jid);
      try {
        const result = await performSend(session, driver, jid, {
          presenceType: 'composing',
          delayMs: MEDIA_SEND_DELAY_MS,
          run: () => driver.sendMedia(jid, data, { type, mimetype, caption }),
        });
        return rememberSent(session, result);
      } catch (error) {
        releaseSendSlot(session.sends, slotAt);
        if (error instanceof SessionError) throw error;
        logWarn(`no se pudo enviar un medio en ${sid}`);
        throw new SessionError(502, 'send_failed');
      }
    },

    async downloadMedia(sid, id, maxBytes) {
      const session = requireSession(sid);
      if (session.status !== 'connected' || !session.driver) {
        throw new SessionError(409, 'not_connected');
      }
      if (!Number.isFinite(maxBytes) || maxBytes <= 0) throw new SessionError(400, 'invalid_request');
      pruneMedia(session);
      const entry = session.media.get(id);
      if (!entry) throw new SessionError(404, 'media_not_found');
      try {
        const result = await session.driver.downloadMedia(entry.message, maxBytes);
        if (!result || !(result.data instanceof Uint8Array)) throw new Error('respuesta invalida');
        return {
          data: Buffer.from(result.data),
          mimeType: typeof result.mimeType === 'string' && result.mimeType ? result.mimeType : DEFAULT_AUDIO_MIME,
        };
      } catch (error) {
        if (error instanceof MediaTooLargeError || error?.code === 'media_too_large') {
          throw new SessionError(413, 'media_too_large');
        }
        logWarn(`no se pudo descargar el audio en ${sid}`);
        throw new SessionError(502, 'media_download_failed');
      }
    },

    // Programa la lectura y vuelve enseguida (POST /read responde 204 ya); sale tras el azar.
    async markRead(sid, id) {
      const session = requireSession(sid);
      if (session.deleted || session.closing) return;
      const key = session.readKeys.get(id);
      if (!key) return;
      if (session.pendingReads.has(id)) return;
      if (session.status !== 'connected' || !session.driver) return;
      const entry = { key, jid: key.remoteJid || null, timer: null };
      entry.timer = setTimer(() => {
        if (session.pendingReads.get(id) !== entry) return;
        session.pendingReads.delete(id);
        entry.timer = null;
        void performMarkRead(session, key);
      }, readDelay(random, readConfig));
      entry.timer?.unref?.();
      session.pendingReads.set(id, entry);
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
      if (!session) {
        await store.deleteSession(sid);
        return;
      }
      session.closing = true;
      session.deleted = true;
      clearReconnect(session);
      cancelPendingReads(session);
      session.sending.clear();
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
      session.resetPromise = resetSessionData(session);
      await session.resetPromise;
    },

    // En SIGTERM: cierra sockets, deja aplicar los lotes ya recibidos, persiste contactos y
    // espera las escrituras del store dentro de la primera parte del tope; la mayor parte de
    // `shutdownTimeoutMs` (8 s, por debajo de los 10 s de `docker stop`) queda reservada para
    // vaciar la cola de eventos después de que las cadenas terminaron o se abandonaron. La
    // resolución de LID de un lote en curso se corta al tiempo restante de esa primera parte.
    // Lo que no llegue a completarse dentro del tope se pierde.
    async shutdown({ timeoutMs = shutdownTimeoutMs } = {}) {
      const startedAt = Date.now();
      const total = Math.max(0, timeoutMs);
      const deadline = startedAt + total;
      const eventReserve = Math.floor(total * SHUTDOWN_EVENT_RESERVE_RATIO);
      const preDeadline = deadline - eventReserve;
      const margin = Math.min(200, Math.floor(total * 0.05));
      const totalRemaining = () => Math.max(0, deadline - Date.now());
      const preRemaining = () => Math.max(0, preDeadline - Date.now());
      shutdownDeadline = preDeadline;
      shutdownMarginMs = margin;
      const waitBounded = async (work, label, limit) => {
        const left = limit();
        if (left <= 0) {
          logWarn(`apagado: sin tiempo para ${label}`);
          return;
        }
        let timer;
        const timeout = new Promise((resolve) => {
          timer = setTimeout(() => {
            logWarn(`apagado: se agota el tiempo esperando ${label}`);
            resolve();
          }, left);
        });
        try {
          await Promise.race([Promise.resolve(work).catch(() => {}), timeout]);
        } finally {
          clearTimeout(timer);
        }
      };

      const chains = [];
      for (const session of sessions.values()) {
        session.closing = true;
        clearReconnect(session);
        cancelPendingReads(session);
        chains.push(session.inbound || Promise.resolve());
      }
      // Un lote ya resolviendo LID no espera los 5 s fijos: se re-arma al tope de esta parte.
      for (const resolver of activeLidResolvers) {
        resolver.arm(Math.max(0, preDeadline - Date.now() - margin));
      }
      // Los lotes ya recibidos terminan de aplicarse (no los descarta closing).
      if (chains.length > 0) await waitBounded(Promise.allSettled(chains), 'lotes entrantes', preRemaining);

      const pending = [];
      for (const session of sessions.values()) {
        pending.push((async () => {
          await flushContacts(session);
          const driver = session.driver;
          session.driver = null;
          if (driver?.close) await Promise.resolve(driver.close()).catch(() => {});
          await (session.resetPromise || Promise.resolve()).catch(() => {});
        })());
      }
      if (pending.length > 0) await waitBounded(Promise.allSettled(pending), 'contactos y sockets', preRemaining);
      if (store.flushAll) await waitBounded(store.flushAll(), 'store', preRemaining);
      if (typeof emit?.flush === 'function') {
        const left = totalRemaining();
        if (left > 0) {
          await waitBounded(emit.flush({ timeoutMs: left }), 'eventos', totalRemaining);
        } else {
          logWarn('apagado: sin tiempo para vaciar eventos');
        }
      }
      shutdownDeadline = null;
      shutdownMarginMs = 0;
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
