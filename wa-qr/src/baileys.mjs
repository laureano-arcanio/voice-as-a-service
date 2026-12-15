// Único módulo que conoce Baileys. El resto del sidecar sólo ve este adaptador.
import makeWASocket, { Browsers, DisconnectReason, useMultiFileAuthState } from 'baileys';
import { jidDigits } from './messages.mjs';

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

// Abre un socket para la carpeta de auth. Devuelve las operaciones que usa sessions.mjs.
export async function openSocket({ dir, onQr, onOpen, onClose, onUpsert, onUpdate }) {
  const { state, saveCreds } = await useMultiFileAuthState(dir);
  const sock = makeWASocket({
    auth: state,
    logger: quietLogger(),
    browser: Browsers.macOS('Atentina'),
    markOnlineOnConnect: false,
    syncFullHistory: false,
    shouldSyncHistoryMessage: () => false,
  });

  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', (update) => {
    if (update.qr) onQr?.(update.qr);
    if (update.connection === 'open') {
      onOpen?.({ phone: jidDigits(state.creds.me?.id) });
    }
    if (update.connection === 'close') {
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
    async markRead(keys) {
      await sock.readMessages(keys);
    },
    async requestPairingCode(phone) {
      return await sock.requestPairingCode(phone);
    },
    async logout() {
      await sock.logout();
    },
    async close() {
      try {
        await sock.end(undefined);
      } catch {
        // ya cerrado
      }
    },
  };
}
