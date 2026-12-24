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
  unresolvedLid,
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

test('LID con remoteJidAlt de teléfono usa el teléfono como wa_id', () => {
  assert.deepEqual(resolveContact('123456789012345@lid', '5493511234567@s.whatsapp.net'), {
    waId: '5493511234567',
    jid: '5493511234567@s.whatsapp.net',
  });
  assert.deepEqual(resolveContact('5493511234567@s.whatsapp.net', '123456789012345@lid'), {
    waId: '5493511234567',
    jid: '5493511234567@s.whatsapp.net',
  });
  // Sin alt de teléfono no usa los dígitos del LID como wa_id.
  assert.equal(resolveContact('123456789012345@lid'), null);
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

test('LID resuelto por el mapeo: wa_id es el teléfono y se responde al LID', () => {
  const lidJid = '123456789012345@lid';
  const pnJid = '5493511234567@s.whatsapp.net';
  assert.equal(unresolvedLid(lidJid, undefined), lidJid);
  assert.equal(unresolvedLid(lidJid, pnJid), null);
  assert.deepEqual(resolveContact(lidJid, null, pnJid), {
    waId: '5493511234567',
    jid: lidJid,
  });

  const lid = message({
    key: { id: 'L2', remoteJid: lidJid, fromMe: false },
  });
  const contacts = [];
  const events = eventsFromUpsert({ type: 'notify', messages: [lid] }, {
    nowSeconds: NOW,
    lidPhones: new Map([[lidJid, pnJid]]),
    onContact: (waId, jid) => contacts.push([waId, jid]),
  });
  assert.equal(events.length, 1);
  assert.equal(events[0].from, '5493511234567');
  assert.notEqual(events[0].from, '123456789012345');
  assert.deepEqual(contacts, [['5493511234567', lidJid]]);
});

test('LID sin teléfono no emite mensaje, eco ni estado y avisa sin datos', () => {
  const lidJid = '123456789012345@lid';
  const unresolved = [];
  const contacts = [];
  const entries = [
    message({ key: { id: 'L3', remoteJid: lidJid, fromMe: false }, message: { conversation: 'privado' } }),
    message({ key: { id: 'L4', remoteJid: lidJid, fromMe: true }, message: { conversation: 'eco privado' } }),
  ];
  const upsertEvents = eventsFromUpsert({ type: 'notify', messages: entries }, {
    nowSeconds: NOW,
    lidPhones: new Map(),
    onUnresolved: () => unresolved.push(1),
    onContact: (waId, jid) => contacts.push([waId, jid]),
  });
  assert.deepEqual(upsertEvents, []);
  assert.equal(unresolved.length, 2);
  assert.deepEqual(contacts, []);

  const updateEvents = eventsFromUpdates([
    { key: { id: 'L5', remoteJid: lidJid, fromMe: true }, update: { status: 3 } },
  ], {
    lidPhones: new Map(),
    onUnresolved: () => unresolved.push(1),
    onContact: (waId, jid) => contacts.push([waId, jid]),
  });
  assert.deepEqual(updateEvents, []);
  assert.equal(unresolved.length, 3);
  assert.deepEqual(contacts, []);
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
    { key: { id: 'M1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true }, update: { status: 3 } },
    { key: { id: 'M2', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true }, update: { status: 1 } },
    { key: { id: 'M3', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true }, update: {} },
  ]);
  assert.deepEqual(events, [{ type: 'status', id: 'M1', to: '5493511234567', status: 'delivered' }]);
});

test('estados: sin recibidos ni chat propio (por teléfono o LID resuelto)', () => {
  const own = '5493513962553';
  const lid = '999@lid';
  const events = eventsFromUpdates([
    { key: { id: 'R1', remoteJid: '5493511234567@s.whatsapp.net', fromMe: false }, update: { status: 3 } },
    { key: { id: 'S1', remoteJid: `${own}@s.whatsapp.net`, fromMe: true }, update: { status: 3 } },
    { key: { id: 'S2', remoteJid: lid, fromMe: true }, update: { status: 3 } },
    { key: { id: 'OK', remoteJid: '5493511234567@s.whatsapp.net', fromMe: true }, update: { status: 4 } },
  ], { ownPhone: own, lidPhones: new Map([[lid, `${own}@s.whatsapp.net`]]) });
  assert.deepEqual(events, [{ type: 'status', id: 'OK', to: '5493511234567', status: 'read' }]);
});
