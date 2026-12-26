// Llamadas de voz de WhatsApp: oferta -> app (contrato A) -> accept -> puente de audio (contrato C) -> fin
// (contrato B). Docs: docs/features/WHATSAPP_QR.md, "Llamadas".
// Todo corre dentro de try/catch: una llamada que falla se corta y se informa, nunca tira el proceso.
// Nunca loguea teléfonos, ids de WhatsApp ni audio.
import { Readable } from 'node:stream';
import WebSocket from 'ws';
import { jidDigits } from './messages.mjs';

export const FRAME_BYTES = 1920; // 60 ms s16le mono 16 kHz
export const MAX_FRAMES = 3; // cuadros hacia el player; se descarta el más viejo
export const OFFER_TIMEOUT_MS = 4000;
export const ACTIVE_TIMEOUT_MS = 30000;
export const READY_TIMEOUT_MS = 15000;
export const LID_TIMEOUT_MS = 2000;
export const HANGUP_TIMEOUT_MS = 2000;
export const PUMP_MS = 30;
export const MAX_WS_BACKLOG_BYTES = 8 * FRAME_BYTES; // hacia el puente: si el túnel frena, se descarta
export const DEFAULT_BRIDGE_PORT = 8092;
// Margen sobre max_seconds antes del corte propio (el worker corta primero y el puente cierra con 4003).
const MAX_MARGIN_MS = 30000;

export function callsEnabled(env = process.env) {
  return String(env.WA_QR_CALLS_ENABLED || '').trim().toLowerCase() === 'true';
}

// ws://host:8092 del gw: el mismo host de APP_URL (el gw del VPS).
export function bridgeBaseUrl(env = process.env) {
  try {
    const url = new URL(env.APP_URL || 'http://gw:8091');
    return `ws://${url.hostname}:${DEFAULT_BRIDGE_PORT}`;
  } catch {
    return `ws://gw:${DEFAULT_BRIDGE_PORT}`;
  }
}

const loadVoipDefault = () => import('baileys-voip');

function withTimeout(promise, ms) {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('timeout')), ms);
    timer.unref?.();
  });
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
}

export function createCalls({
  appUrl,
  token,
  mediaUrl,
  mediaToken,
  emit,
  loadVoip = loadVoipDefault,
  fetchImpl = fetch,
  WebSocketImpl = WebSocket,
  log = console,
  offerTimeoutMs = OFFER_TIMEOUT_MS,
  activeTimeoutMs = ACTIVE_TIMEOUT_MS,
  readyTimeoutMs = READY_TIMEOUT_MS,
  pumpMs = PUMP_MS,
  maxMarginMs = MAX_MARGIN_MS,
} = {}) {
  const offerUrl = `${String(appUrl || '').replace(/\/+$/, '')}/internal/wa-qr/calls/offer`;
  const recs = new Map(); // callId -> llamada en curso (oferta, conexión o viva)
  let voipPromise = null;

  const warn = (text) => {
    try { log.warn(`wa-qr: ${text}`); } catch { /* el log no tumba nada */ }
  };

  function getVoip() {
    voipPromise ||= Promise.resolve().then(() => loadVoip());
    return voipPromise;
  }

  function sendEnd(rec, reason) {
    if (!rec.conversationId || rec.endSent) return;
    rec.endSent = true;
    try {
      const result = emit?.(rec.sid, { type: 'call_end', conversation_id: rec.conversationId, reason });
      result?.catch?.(() => {});
    } catch {
      // el emisor no tumba la llamada
    }
  }

  // Cierra todo lo de una llamada, una sola vez. `reason` encola call_end (sin conexión o apagado);
  // `hangup` corta la llamada de WhatsApp.
  async function finish(rec, { reason = null, hangup = false } = {}) {
    if (rec.done) return;
    rec.done = true;
    recs.delete(rec.callId);
    clearTimeout(rec.maxTimer);
    clearInterval(rec.pump);
    if (reason) sendEnd(rec, reason);
    try { rec.player?.stop(); } catch { /* ya parado */ }
    try { rec.sub?.unsubscribe(); } catch { /* ya cerrada */ }
    try { rec.rx?.destroy(); } catch { /* ya cerrado */ }
    try { rec.feed?.destroy(); } catch { /* ya cerrado */ }
    const ws = rec.ws;
    if (ws && ws.readyState !== WebSocket.CLOSED) {
      try { ws.close(1000); } catch { /* ya cerrado */ }
      // Si el puente no contesta el cierre, se corta a la fuerza.
      const killer = setTimeout(() => { try { ws.terminate(); } catch { /* ya cerrado */ } }, 1000);
      killer.unref?.();
    }
    if (hangup && rec.call) {
      try {
        await withTimeout(Promise.resolve(rec.call.hangup()), HANGUP_TIMEOUT_MS);
      } catch {
        try { await withTimeout(Promise.resolve(rec.call.destroy?.()), HANGUP_TIMEOUT_MS); } catch { /* sin más */ }
      }
    }
    warn(`llamada ${rec.tag}: cerrada${reason ? ` (${reason})` : ''}`);
  }

  async function resolveFrom(offer, resolvePn) {
    let digits = null;
    const pn = offer.callerPn;
    if (typeof pn === 'string' && pn.endsWith('@s.whatsapp.net')) digits = jidDigits(pn);
    if (!digits) {
      const caller = offer.caller;
      if (typeof caller === 'string' && caller.endsWith('@lid')) {
        try {
          digits = jidDigits(await withTimeout(Promise.resolve(resolvePn?.(caller)), LID_TIMEOUT_MS));
        } catch {
          digits = null;
        }
      } else if (typeof caller === 'string' && caller.endsWith('@s.whatsapp.net')) {
        digits = jidDigits(caller);
      }
    }
    return digits && /^\d{8,15}$/.test(digits) ? digits : null;
  }

  // Contrato A. Sin reintento; cualquier fallo es `ignore` (la llamada sigue sonando en el celular).
  async function postOffer(rec, from, offer) {
    try {
      const response = await fetchImpl(offerUrl, {
        method: 'POST',
        headers: { 'content-type': 'application/json', authorization: `Bearer ${token}` },
        body: JSON.stringify({
          session_id: rec.sid,
          call_id: rec.callId,
          from,
          is_video: !!offer.isVideo,
          is_group: !!offer.isGroup,
        }),
        signal: AbortSignal.timeout(offerTimeoutMs),
      });
      if (response?.status !== 200) return null;
      const body = await response.json();
      if (body?.action !== 'accept') return null;
      const text = (v) => typeof v === 'string' && v.length > 0;
      if (![body.conversation_id, body.room, body.token, body.livekit_url].every(text)) return null;
      return body;
    } catch {
      return null;
    }
  }

  // Contrato C: abre el WebSocket, manda {livekit_url, room, token} y espera `ready`.
  function connectBridge(rec, answer) {
    return new Promise((resolve, reject) => {
      let ready = false;
      let settled = false;
      const settle = (fn, value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        fn(value);
      };
      const timer = setTimeout(() => settle(reject, new Error('ready_timeout')), readyTimeoutMs);
      timer.unref?.();
      let ws;
      try {
        ws = new WebSocketImpl(`${mediaUrl}/calls/${encodeURIComponent(answer.conversation_id)}`, {
          headers: { authorization: `Bearer ${mediaToken}` },
          handshakeTimeout: 5000,
          maxPayload: 1 << 16,
          perMessageDeflate: false,
        });
      } catch (error) {
        settle(reject, error);
        return;
      }
      rec.ws = ws;
      ws.on('error', (error) => {
        warn(`llamada ${rec.tag}: error del puente (${error?.code || error?.name || 'error'})`);
        settle(reject, error);
      });
      ws.on('open', () => {
        try {
          ws.send(JSON.stringify({ livekit_url: answer.livekit_url, room: answer.room, token: answer.token }));
        } catch (error) {
          settle(reject, error);
        }
      });
      ws.on('message', (data, isBinary) => {
        try {
          if (isBinary) {
            if (ready) onBridgeAudio(rec, data);
            return;
          }
          if (!ready && JSON.parse(data.toString())?.type === 'ready') {
            ready = true;
            settle(resolve);
          }
        } catch {
          // un cuadro roto no corta la llamada
        }
      });
      ws.on('close', (code) => {
        if (!ready) {
          settle(reject, new Error(`bridge_closed_${code}`));
          return;
        }
        void onBridgeClosed(rec, code);
      });
    });
  }

  // Audio del agente: se guardan hasta MAX_FRAMES cuadros y un reloj los pasa al player de a uno solo cuando
  // el recurso está vacío, para que un tirón del túnel no acumule retraso.
  function onBridgeAudio(rec, data) {
    if (rec.done) return;
    const frame = Buffer.isBuffer(data) ? data : Buffer.concat(data);
    rec.frames.push(frame);
    while (rec.frames.length > MAX_FRAMES) rec.frames.shift();
  }

  function startMedia(rec, voip) {
    const feed = new Readable({ read() {} });
    feed.on('error', () => {});
    rec.feed = feed;
    const resource = voip.createAudioResource(feed, { inputType: voip.StreamType.Raw });
    const player = voip.createAudioPlayer();
    player.on('error', (error) => warn(`llamada ${rec.tag}: error del player (${error?.name || 'error'})`));
    rec.player = player;
    rec.sub = rec.call.subscribe(player);
    player.play(resource);
    rec.pump = setInterval(() => {
      if (rec.done) return;
      if (!resource.readable && rec.frames.length > 0) feed.push(rec.frames.shift());
    }, pumpMs);
    rec.pump.unref?.();
    // Audio de quien llama hacia el puente: si el túnel frena, se descarta en vez de acumular.
    const rx = rec.call.receiver.subscribe();
    rx.on('error', () => {});
    rx.on('data', (chunk) => {
      const ws = rec.ws;
      if (rec.done || ws?.readyState !== WebSocket.OPEN) return;
      if (ws.bufferedAmount > MAX_WS_BACKLOG_BYTES) return;
      try { ws.send(chunk); } catch { /* el cierre lo maneja onBridgeClosed */ }
    });
    rec.rx = rx;
  }

  async function onBridgeClosed(rec, code) {
    if (rec.done) return;
    // 4003: cortó el agente o la API (room cerrada). Cualquier otro cierre inesperado es un puente caído.
    await finish(rec, { reason: code === 4003 ? null : 'bridge_failed', hangup: true });
  }

  // Estados previos a la conexión: missed/endedElsewhere pueden llegar durante la oferta, el accept o la espera.
  function onNotice(callId, reason) {
    const rec = recs.get(String(callId));
    if (!rec || rec.live || rec.done) return;
    rec.notice ||= reason;
    if (rec.conversationId) void finish(rec, { reason: rec.notice, hangup: !!rec.call });
  }

  async function handleOffer(sid, offer, helpers, voip) {
    const callId = String(offer.id);
    if (recs.has(callId)) return;
    const rec = {
      sid, callId, tag: callId.slice(0, 6), frames: [], done: false, live: false,
      conversationId: null, call: null, ws: null, notice: null,
    };
    recs.set(callId, rec);
    try {
      const from = await resolveFrom(offer, helpers.resolvePn);
      if (!from) {
        recs.delete(callId);
        warn(`llamada ${rec.tag}: sin teléfono resuelto; suena en el celular`);
        return;
      }
      const answer = await postOffer(rec, from, offer);
      if (!answer) {
        recs.delete(callId);
        return; // ignore: nunca reject(), sigue sonando en los otros dispositivos
      }
      rec.conversationId = answer.conversation_id;
      if (rec.notice) {
        await finish(rec, { reason: rec.notice });
        return;
      }
      const maxSeconds = Number(answer.max_seconds);
      if (Number.isFinite(maxSeconds) && maxSeconds > 0) {
        rec.maxTimer = setTimeout(() => { void finish(rec, { hangup: true }); }, maxSeconds * 1000 + maxMarginMs);
        rec.maxTimer.unref?.();
      }
      try {
        rec.call = await offer.accept();
      } catch (error) {
        warn(`llamada ${rec.tag}: accept falló (${error?.name || 'error'})`);
        await finish(rec, { reason: rec.notice || 'accept_failed' });
        return;
      }
      // La librería emite `call media failed: ...` si el canal al relay no abre; el mensaje no lleva teléfonos.
      rec.call.on('error', (error) => warn(`llamada ${rec.tag}: error de la llamada (${error?.message || error?.name || 'error'})`));
      rec.call.on('stateChange', (_old, state) => {
        if (state?.status !== voip.CallStatus.Ended) return;
        // Cuelga quien llama (o se pierde la conexión): sin conexión al puente es call_end; con ella, el cierre del
        // WebSocket hace salir al puente y el worker corta por la salida del participante.
        // Sin aviso del manager (missed/endedElsewhere) y sin conexión, el cierre es un fallo de medios.
        void finish(rec, { reason: rec.live ? null : (rec.notice || 'not_active') });
      });
      if (rec.done) return;
      try {
        await voip.entersState(rec.call, voip.CallStatus.Active, activeTimeoutMs);
      } catch {
        await finish(rec, { reason: rec.notice || 'not_active', hangup: true });
        return;
      }
      if (rec.done) return;
      try {
        await connectBridge(rec, answer);
      } catch (error) {
        warn(`llamada ${rec.tag}: puente no disponible (${error?.message || 'error'})`);
        await finish(rec, { reason: 'bridge_failed', hangup: true });
        return;
      }
      if (rec.done) return;
      rec.live = true;
      startMedia(rec, voip);
      warn(`llamada ${rec.tag}: en curso`);
    } catch (error) {
      warn(`llamada ${rec.tag}: error (${error?.name || 'error'})`);
      await finish(rec, { reason: 'bridge_failed', hangup: true }).catch(() => {});
    }
  }

  return {
    // Engancha el manager de baileys-voip al socket de una sesión. Devuelve el desenganche, que cierra el
    // manager y las llamadas de esa sesión (el socket se cierra o se reconecta).
    async attach(sid, sock, { resolvePn } = {}) {
      const voip = await getVoip();
      const manager = voip.createCallManager(sock, { dialRelay: voip.createNodeDatachannelDialer() });
      manager.on('error', (error) => warn(`manager de llamadas (${error?.name || 'error'})`));
      manager.on('incoming', (offer) => {
        try {
          void handleOffer(sid, offer, { resolvePn }, voip).catch((error) => {
            warn(`oferta de llamada (${error?.name || 'error'})`);
          });
        } catch (error) {
          warn(`oferta de llamada (${error?.name || 'error'})`);
        }
      });
      manager.on('missed', (callId) => {
        try { onNotice(callId, 'missed'); } catch { /* sin efecto */ }
      });
      manager.on('endedElsewhere', (callId) => {
        try { onNotice(callId, 'ended_elsewhere'); } catch { /* sin efecto */ }
      });
      return async () => {
        const mine = [...recs.values()].filter((rec) => rec.sid === sid);
        await Promise.allSettled(mine.map((rec) => finish(rec, { reason: rec.live ? null : 'bridge_failed', hangup: true })));
        try { await withTimeout(Promise.resolve(manager.destroy()), HANGUP_TIMEOUT_MS); } catch { /* ya cerrado */ }
      };
    },

    // SIGTERM: cuelga todas y encola call_end `shutdown` antes de cerrar las sesiones.
    async shutdown() {
      await Promise.allSettled([...recs.values()].map((rec) => finish(rec, { reason: 'shutdown', hangup: true })));
    },

    get size() {
      return recs.size;
    },
  };
}
