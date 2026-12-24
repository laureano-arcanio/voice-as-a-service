// Traducción y filtros de eventos de WhatsApp a eventos del sidecar.
// Sin dependencias de Baileys: funciones puras salvo los callbacks de contexto.

export const SID_PATTERN = /^qr[0-9a-f]{30}$/;
export const MAX_AGE_SECONDS = 600;

export function isValidSid(sid) {
  return typeof sid === 'string' && SID_PATTERN.test(sid);
}

export function isIgnoredJid(jid) {
  return typeof jid !== 'string'
    || jid.endsWith('@g.us')
    || jid.endsWith('@broadcast')
    || jid.endsWith('@newsletter');
}

function isPhoneJid(jid) {
  return typeof jid === 'string' && jid.endsWith('@s.whatsapp.net');
}

// Parte numérica del jid (sin dispositivo `:0` ni servidor).
export function jidDigits(jid) {
  if (typeof jid !== 'string') return null;
  const at = jid.indexOf('@');
  const user = (at < 0 ? jid : jid.slice(0, at)).split(':')[0].split('_')[0];
  return /^\d+$/.test(user) ? user : null;
}

// LID que necesita pedir el teléfono al mapeo de Baileys (ni remoteJid ni
// remoteJidAlt traen `@s.whatsapp.net`).
export function unresolvedLid(remoteJid, remoteJidAlt) {
  if (isIgnoredJid(remoteJid)) return null;
  const candidates = [remoteJid, remoteJidAlt].filter((jid) => typeof jid === 'string');
  if (candidates.some(isPhoneJid)) return null;
  return candidates.find((jid) => jid.endsWith('@lid')) || null;
}

// En Baileys 7 el chat puede venir direccionado por LID (`@lid`) y traer el
// teléfono en `remoteJidAlt` (o al revés), o sólo el LID que el llamador ya
// resolvió a teléfono con `getPNForLID` (`resolvedPnJid`). El `wa_id` es
// siempre el teléfono; nunca los dígitos del LID. Se contesta al jid original
// cuando el teléfono salió del mapeo (así el LID sigue siendo el destino).
export function resolveContact(remoteJid, remoteJidAlt, resolvedPnJid = null) {
  if (isIgnoredJid(remoteJid)) return null;
  const candidates = [remoteJid, remoteJidAlt].filter((jid) => typeof jid === 'string');
  const pnJid = candidates.find(isPhoneJid);
  if (pnJid) {
    const waId = jidDigits(pnJid);
    if (!waId) return null;
    return { waId, jid: pnJid };
  }
  if (!isPhoneJid(resolvedPnJid)) return null;
  const waId = jidDigits(resolvedPnJid);
  if (!waId) return null;
  return { waId, jid: remoteJid };
}

function contactFor(key, lidPhones) {
  const lid = unresolvedLid(key.remoteJid, key.remoteJidAlt);
  let resolvedPn = null;
  if (lid) {
    if (lidPhones instanceof Map) resolvedPn = lidPhones.get(lid) ?? null;
    else if (typeof lidPhones === 'function') resolvedPn = lidPhones(lid) ?? null;
  }
  return resolveContact(key.remoteJid, key.remoteJidAlt, resolvedPn);
}

export function timestampSeconds(value) {
  if (value == null) return 0;
  if (typeof value === 'object' && typeof value.toNumber === 'function') {
    return Math.trunc(value.toNumber());
  }
  const n = Number(value);
  return Number.isFinite(n) ? Math.trunc(n) : 0;
}

function unwrap(message) {
  let m = message;
  for (let i = 0; i < 4 && m && typeof m === 'object'; i++) {
    if (m.ephemeralMessage?.message) m = m.ephemeralMessage.message;
    else if (m.viewOnceMessage?.message) m = m.viewOnceMessage.message;
    else if (m.viewOnceMessageV2?.message) m = m.viewOnceMessageV2.message;
    else if (m.viewOnceMessageV2Extension?.message) m = m.viewOnceMessageV2Extension.message;
    else if (m.documentWithCaptionMessage?.message) m = m.documentWithCaptionMessage.message;
    else if (m.deviceSentMessage?.message) m = m.deviceSentMessage.message;
    else break;
  }
  return m && typeof m === 'object' ? m : {};
}

// Tipo del mensaje y texto asociado (si corresponde).
export function messageContent(message) {
  const m = unwrap(message);
  if (m.conversation != null) {
    return { type: 'text', text: String(m.conversation) };
  }
  if (m.extendedTextMessage) {
    return { type: 'text', text: m.extendedTextMessage.text ?? '' };
  }
  if (m.audioMessage) return { type: 'audio' };
  if (m.imageMessage) return { type: 'image' };
  if (m.videoMessage) return { type: 'video' };
  if (m.documentMessage) return { type: 'document' };
  if (m.stickerMessage) return { type: 'sticker' };
  if (m.locationMessage || m.liveLocationMessage) return { type: 'location' };
  if (m.reactionMessage) return { type: 'reaction', text: m.reactionMessage.text ?? '' };
  return { type: 'unsupported' };
}

// Sólo `notify`: el resto (append, historial) no es un mensaje nuevo.
// Devuelve eventos `message` (entrante) y `echo` (dueño desde el celular).
// `lidPhones` es la resolución ya hecha (Map lid -> jid de teléfono) antes de armar eventos.
export function eventsFromUpsert(upsert, {
  nowSeconds = Math.floor(Date.now() / 1000),
  maxAgeSeconds = MAX_AGE_SECONDS,
  sentIds,
  lidPhones,
  onContact,
  onKey,
  onUnresolved,
} = {}) {
  if (!upsert || upsert.type !== 'notify' || !Array.isArray(upsert.messages)) return [];
  const events = [];
  for (const msg of upsert.messages) {
    const key = msg?.key;
    if (!key?.id || !key.remoteJid || isIgnoredJid(key.remoteJid)) continue;
    const timestamp = timestampSeconds(msg.messageTimestamp);
    if (!timestamp) continue;
    if (nowSeconds - timestamp > maxAgeSeconds) continue;
    if (key.fromMe && sentIds?.has(key.id)) continue;
    const contact = contactFor(key, lidPhones);
    if (!contact) {
      onUnresolved?.();
      continue;
    }
    onContact?.(contact.waId, contact.jid);
    onKey?.(key.id, key);
    const content = messageContent(msg.message);
    if (key.fromMe) {
      const event = {
        type: 'echo',
        id: key.id,
        to: contact.waId,
        timestamp,
        message_type: content.type,
      };
      if (content.text !== undefined) event.text = content.text;
      events.push(event);
    } else {
      const event = {
        type: 'message',
        id: key.id,
        from: contact.waId,
        name: msg.pushName ?? null,
        timestamp,
        message_type: content.type,
      };
      if (content.text !== undefined) event.text = content.text;
      events.push(event);
    }
  }
  return events;
}

// WAMessageStatus: 2 SERVER_ACK, 3 DELIVERY_ACK, 4 READ, 5 PLAYED.
export function statusFromCode(code) {
  switch (Number(code)) {
    case 2: return 'sent';
    case 3: return 'delivered';
    case 4:
    case 5: return 'read';
    default: return null;
  }
}

// Solo estados de lo que mandamos (`fromMe`) y fuera del chat propio: el resto
// (recibidos, chat con uno mismo) no tiene fila a la que aplicarse. No se filtra
// por `sentIds` (en memoria): tras un reinicio se perderían estados legítimos.
export function eventsFromUpdates(updates, { lidPhones, ownPhone, onContact, onUnresolved } = {}) {
  if (!Array.isArray(updates)) return [];
  const events = [];
  for (const item of updates) {
    const key = item?.key;
    const status = statusFromCode(item?.update?.status);
    if (!status || !key?.id || !key.fromMe || !key.remoteJid || isIgnoredJid(key.remoteJid)) continue;
    const contact = contactFor(key, lidPhones);
    if (!contact) {
      onUnresolved?.();
      continue;
    }
    if (ownPhone && contact.waId === ownPhone) continue;
    onContact?.(contact.waId, contact.jid);
    events.push({ type: 'status', id: key.id, to: contact.waId, status });
  }
  return events;
}

export function normalizePhone(raw) {
  if (typeof raw !== 'string' && typeof raw !== 'number') return null;
  const digits = String(raw).replace(/[^0-9]/g, '');
  return digits.length >= 8 && digits.length <= 15 ? digits : null;
}
