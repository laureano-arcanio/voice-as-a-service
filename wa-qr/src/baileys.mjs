// Único módulo que conoce Baileys. El resto del sidecar sólo ve este adaptador.
import makeWASocket, {
  Browsers,
  DisconnectReason,
  makeCacheableSignalKeyStore,
  normalizeMessageContent,
} from 'baileys';
import { jidDigits } from './messages.mjs';
import { isStoreUnreadable } from './store.mjs';

export const DEFAULT_AUDIO_MIME = 'audio/ogg; codecs=opus';
export const DEFAULT_BROWSER = 'Chrome';

// Perfil de dispositivo que ve WhatsApp: Browsers.macOS(nombre), default Chrome.
export function browserProfile(name = DEFAULT_BROWSER) {
  const label = typeof name === 'string' && name.trim() ? name.trim() : DEFAULT_BROWSER;
  return Browsers.macOS(label);
}

export class MediaTooLargeError extends Error {
  constructor() {
    super('media_too_large');
    this.code = 'media_too_large';
  }
}

// Logger en warn sin objetos: los escritos de Baileys pueden traer jids o texto.
function quietLogger() {
  const write = (level) => (obj, msg) => {
    const text = typeof obj === 'string' ? obj : (typeof msg === 'string' ? msg : '');
    if (!text) return;
    const line = `[wa-qr] baileys (${level}): ${text}`;
    if (level === 'error') console.error(line);
    else console.warn(line);
  };
  const logger = {
    level: 'warn',
    child() { return logger; },
    trace() {},
    debug() {},
    info() {},
    warn: write('warn'),
    error: write('error'),
    fatal: write('error'),
  };
  return logger;
}

function closeCode(info) {
  const code = info?.lastDisconnect?.error?.output?.statusCode;
  switch (code) {
    case DisconnectReason.loggedOut: return 'logged_out';
    case DisconnectReason.restartRequired: return 'restart_required';
    case DisconnectReason.connectionReplaced: return 'connection_replaced';
    case DisconnectReason.forbidden: return 'forbidden';
    case DisconnectReason.multideviceMismatch: return 'multidevice_mismatch';
    case DisconnectReason.timedOut:
    case DisconnectReason.connectionLost: return 'connection_lost';
    default: return 'connection_closed';
  }
}

// Abre un socket con el estado de auth del store (Postgres cifrado). Devuelve las operaciones que usa
// sessions.mjs.
export async function openSocket({
  sessionId,
  store,
  browser = DEFAULT_BROWSER,
  version = null,
  onQr,
  onOpen,
  onClose,
  onUpsert,
  onUpdate,
  onStoreUnreadable,
  calls = null,
}) {
  const { state, saveCreds } = await store.authState(sessionId);
  const cachedKeys = makeCacheableSignalKeyStore(state.keys, quietLogger());
  const keys = {
    ...cachedKeys,
    async get(type, ids) {
      try {
        return await cachedKeys.get(type, ids);
      } catch (error) {
        if (isStoreUnreadable(error)) {
          try { onStoreUnreadable?.(error); } catch { /* ya notificado */ }
        }
        throw error;
      }
    },
  };
  let closed = false;
  const sock = makeWASocket({
    auth: { creds: state.creds, keys },
    logger: quietLogger(),
    browser: browserProfile(browser),
    ...(Array.isArray(version) ? { version } : {}),
    markOnlineOnConnect: false,
    syncFullHistory: false,
    shouldSyncHistoryMessage: () => false,
  });

  // Llamadas (WA_QR_CALLS_ENABLED): sin `calls` no se carga baileys-voip ni se crea el manager. Un fallo al
  // engancharlas no tumba el socket: las llamadas suenan en el celular.
  let detachCalls = null;
  const resolvePn = async (lid) => {
    try {
      const pn = await sock.signalRepository?.lidMapping?.getPNForLID?.(lid);
      return typeof pn === 'string' && pn ? pn : null;
    } catch {
      return null;
    }
  };
  if (calls) {
    try {
      detachCalls = await calls.attach(sessionId, sock, { resolvePn });
    } catch (error) {
      console.warn(`[wa-qr] llamadas no disponibles (${error?.name || 'error'})`);
    }
  }
  const closeCalls = () => {
    const detach = detachCalls;
    detachCalls = null;
    if (detach) Promise.resolve(detach()).catch(() => {});
  };

  sock.ev.on('creds.update', () => {
    if (closed) return;
    saveCreds().catch((error) => {
      console.warn(`[wa-qr] no se pudieron guardar las credenciales (${error?.name || 'error'})`);
    });
  });
  sock.ev.on('connection.update', (update) => {
    if (update.qr) onQr?.(update.qr);
    if (update.connection === 'open') {
      onOpen?.({ phone: jidDigits(state.creds.me?.id) });
    }
    if (update.connection === 'close') {
      closeCalls();
      const message = update.lastDisconnect?.error?.message || '';
      onClose?.({
        code: closeCode(update),
        qrExhausted: message.includes('QR refs attempts ended'),
      });
    }
  });
  sock.ev.on('messages.upsert', (data) => onUpsert?.(data));
  sock.ev.on('messages.update', (list) => onUpdate?.(list));

  return {
    registered() {
      return !!state.creds.registered;
    },
    async sendText(jid, text) {
      const sent = await sock.sendMessage(jid, { text });
      return { id: sent?.key?.id ?? null, key: sent?.key ?? null };
    },
    async sendAudio(jid, data, { voice = true } = {}) {
      const sent = await sock.sendMessage(jid, {
        audio: data,
        mimetype: DEFAULT_AUDIO_MIME,
        ptt: voice,
      });
      return { id: sent?.key?.id ?? null, key: sent?.key ?? null };
    },
    async sendMedia(jid, data, { type, mimetype, caption = '' } = {}) {
      const sent = await sock.sendMessage(jid, {
        [type === 'video' ? 'video' : 'image']: data,
        caption,
        mimetype,
      });
      return { id: sent?.key?.id ?? null, key: sent?.key ?? null };
    },
    async presence(jid, type) {
      await sock.sendPresenceUpdate(type, jid);
    },
    // Baja el audio del mensaje guardado, cortando en maxBytes sin acumular el resto.
    async downloadMedia(message, maxBytes) {
      const stream = await sock.downloadMediaMessage(message, 'stream', { logger: quietLogger() });
      const chunks = [];
      let size = 0;
      try {
        for await (const chunk of stream) {
          const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
          size += buf.length;
          if (size > maxBytes) throw new MediaTooLargeError();
          chunks.push(buf);
        }
      } finally {
        try {
          stream.destroy?.();
        } catch {
          // ya cerrado
        }
      }
      const content = normalizeMessageContent(message.message);
      const mime = content?.audioMessage?.mimetype;
      return {
        data: Buffer.concat(chunks),
        mimeType: typeof mime === 'string' && mime ? mime : DEFAULT_AUDIO_MIME,
      };
    },
    resolvePn,
    async markRead(keysToRead) {
      await sock.readMessages(keysToRead);
    },
    async requestPairingCode(phone) {
      return await sock.requestPairingCode(phone);
    },
    async logout() {
      await sock.logout();
    },
    async close() {
      closed = true;
      closeCalls();
      try {
        await sock.end(undefined);
      } catch {
        // ya cerrado
      }
    },
  };
}
