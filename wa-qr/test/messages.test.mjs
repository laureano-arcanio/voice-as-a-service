import assert from 'node:assert/strict';
import test from 'node:test';
import {
  eventsFromUpdates,
  eventsFromUpsert,
  isValidSid,
  jidDigits,
  MAX_AGE_SECONDS,
  messageContent,
  normalizePhone,
  resolveContact,
  statusFromCode,
} from '../src/messages.mjs';

const NOW = 1_800_000_000;
const SID = `qr${'a'.repeat(30)}`;

function message(overrides = {}) {
  return {
    key: { id: 'ABC', remoteJid: '5493511234567@s.whatsapp.net', fromMe: false, ...(overrides.key ?? {}) },
    messageTimestamp: NOW - 10,
    pushName: 'Cliente',
    message: { conversation: 'hola' },
    ...overrides,
  };
}

test('sid válido: qr + 30 hex', () => {
  assert.equal(isValidSid(SID), true);
  assert.equal(isValidSid('qr' + 'A'.repeat(30)), false);
  assert.equal(isValidSid('qr' + 'a'.repeat(29)), false);
  assert.equal(isValidSid('qr' + 'g'.repeat(30)), false);
  assert.equal(isValidSid('../qr' + 'a'.repeat(30)), false);
  assert.equal(isValidSid(''), false);
});

test('telefono normalizado a digitos', () => {
  assert.equal(normalizePhone('+54 9 351 700-2592'), '5493517002592');
  assert.equal(normalizePhone('short'), null);
  assert.equal(normalizePhone('123'), null);
  assert.equal(normalizePhone('5493517002592123456'), null);
});

test('traduce messages.upsert notify a evento message', () => {
  const events = eventsFromUpsert({ type: 'notify', messages: [message()] }, { nowSeconds: NOW });
  assert.deepEqual(events, [{
    type: 'message',
    id: 'ABC',
    from: '5493511234567',
    name: 'Cliente',
    timestamp: NOW - 10,
    message_type: 'text',
    text: 'hola',
  }]);
});

test('descarta upsert que no es notify y mensajes viejos', () => {
  assert.deepEqual(eventsFromUpsert({ type: 'append', messages: [message()] }, { nowSeconds: NOW }), []);
  const old = message({ messageTimestamp: NOW - MAX_AGE_SECONDS - 1 });
  assert.deepEqual(eventsFromUpsert({ type: 'notify', messages: [old] }, { nowSeconds: NOW }), []);
  const edge = message({ messageTimestamp: NOW - MAX_AGE_SECONDS });
  assert.equal(eventsFromUpsert({ type: 'notify', messages: [edge] }, { nowSeconds: NOW }).length, 1);
});

test('descarta grupos, difusiones y canales', () => {
  for (const remoteJid of ['12345@g.us', 'status@broadcast', '123@newsletter']) {
    const events = eventsFromUpsert({
      type: 'notify',
      messages: [message({ key: { id: 'ABC', remoteJid, fromMe: false } })],
    }, { nowSeconds: NOW });
    assert.deepEqual(events, [], remoteJid);
  }
});

test('fromMe propio (enviado por el sidecar) no se emite; otro fromMe es echo', () => {
  const sent = new Map([['SENT1', Date.now()]]);
  const own = message({ key: { id: 'SENT1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true } });
  assert.deepEqual(eventsFromUpsert({ type: 'notify', messages: [own] }, { nowSeconds: NOW, sentIds: sent }), []);

  const echo = message({ key: { id: 'ECHO1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true } });
  assert.deepEqual(eventsFromUpsert({ type: 'notify', messages: [echo] }, { nowSeconds: NOW, sentIds: sent }), [{
    type: 'echo',
    id: 'ECHO1',
    to: '5493511234567',
    timestamp: NOW - 10,
    message_type: 'text',
    text: 'hola',
  }]);
});

test('LID: usa remoteJidAlt de teléfono si viene, si no el LID', () => {
  assert.deepEqual(resolveContact('123456789012345@lid', '5493511234567@s.whatsapp.net'), {
    waId: '5493511234567',
    jid: '5493511234567@s.whatsapp.net',
  });
  assert.deepEqual(resolveContact('5493511234567@s.whatsapp.net', '123456789012345@lid'), {
    waId: '5493511234567',
    jid: '5493511234567@s.whatsapp.net',
  });
  assert.deepEqual(resolveContact('123456789012345@lid'), {
    waId: '123456789012345',
    jid: '123456789012345@lid',
  });
  assert.equal(jidDigits('5493511234567:12@s.whatsapp.net'), '5493511234567');

  const lid = message({
    key: { id: 'L1', remoteJid: '123456789012345@lid', remoteJidAlt: '5493511234567@s.whatsapp.net', fromMe: false },
  });
  const contacts = [];
  const events = eventsFromUpsert({ type: 'notify', messages: [lid] }, {
    nowSeconds: NOW,
    onContact: (waId, jid) => contacts.push([waId, jid]),
  });
  assert.equal(events[0].from, '5493511234567');
  assert.deepEqual(contacts, [['5493511234567', '5493511234567@s.whatsapp.net']]);
});

test('tipos de mensaje', () => {
  assert.deepEqual(messageContent({ conversation: 'x' }), { type: 'text', text: 'x' });
  assert.deepEqual(messageContent({ extendedTextMessage: { text: 'y' } }), { type: 'text', text: 'y' });
  assert.deepEqual(messageContent({ audioMessage: {} }), { type: 'audio' });
  assert.deepEqual(messageContent({ imageMessage: {} }), { type: 'image' });
  assert.deepEqual(messageContent({ videoMessage: {} }), { type: 'video' });
  assert.deepEqual(messageContent({ documentMessage: {} }), { type: 'document' });
  assert.deepEqual(messageContent({ stickerMessage: {} }), { type: 'sticker' });
  assert.deepEqual(messageContent({ locationMessage: {} }), { type: 'location' });
  assert.deepEqual(messageContent({ reactionMessage: { text: '👍' } }), { type: 'reaction', text: '👍' });
  assert.deepEqual(messageContent({ pollCreationMessage: {} }), { type: 'unsupported' });
  assert.deepEqual(messageContent({ ephemeralMessage: { message: { imageMessage: {} } } }), { type: 'image' });
});

test('mapa de estados y messages.update', () => {
  assert.equal(statusFromCode(2), 'sent');
  assert.equal(statusFromCode(3), 'delivered');
  assert.equal(statusFromCode(4), 'read');
  assert.equal(statusFromCode(5), 'read');
  assert.equal(statusFromCode(1), null);

  const events = eventsFromUpdates([
    { key: { id: 'M1', remoteJid: '5493511234567@s.whatsapp.net' }, update: { status: 3 } },
    { key: { id: 'M2', remoteJid: '5493511234567@s.whatsapp.net' }, update: { status: 1 } },
    { key: { id: 'M3', remoteJid: '5493511234567@s.whatsapp.net' }, update: {} },
  ]);
  assert.deepEqual(events, [{ type: 'status', id: 'M1', to: '5493511234567', status: 'delivered' }]);
});
