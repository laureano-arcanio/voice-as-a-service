import assert from 'node:assert/strict';
import test from 'node:test';
import { createStoreCipher, parseStoreKeys, StoreCryptoError } from '../src/crypto.mjs';

const KEY_A = Buffer.alloc(32, 0x11).toString('base64');
const KEY_B = Buffer.alloc(32, 0x22).toString('base64');
const SID_A = `qr${'a'.repeat(30)}`;
const SID_B = `qr${'b'.repeat(30)}`;

function cipher(keys) {
  return createStoreCipher(keys);
}

test('ida y vuelta, nonce al azar y dato asociado completo', () => {
  const c = cipher(KEY_A);
  const plaintext = Buffer.from('{"creds":true}', 'utf8');
  const a = c.encrypt(plaintext, { sessionId: SID_A, kind: 'creds', keyId: 'creds' });
  const b = c.encrypt(plaintext, { sessionId: SID_A, kind: 'creds', keyId: 'creds' });
  assert.notDeepEqual(a, b);
  assert.ok(!a.toString('utf8').includes('creds'));
  assert.deepEqual(c.decrypt(a, { sessionId: SID_A, kind: 'creds', keyId: 'creds' }), plaintext);

  // Mover el blob a otra sesión, a otro kind o a otra key_id falla.
  assert.throws(() => c.decrypt(a, { sessionId: SID_B, kind: 'creds', keyId: 'creds' }), StoreCryptoError);
  assert.throws(() => c.decrypt(a, { sessionId: SID_A, kind: 'pre-key', keyId: 'creds' }), StoreCryptoError);
  assert.throws(() => c.decrypt(a, { sessionId: SID_A, kind: 'creds', keyId: 'otro' }), StoreCryptoError);
});

test('rotación: la primera cifra y todas descifran', () => {
  const oldCipher = cipher(KEY_A);
  const oldBlob = oldCipher.encrypt(Buffer.from('viejo'), { sessionId: SID_A, kind: 'pre-key', keyId: '1' });

  const rotated = cipher(`${KEY_B},${KEY_A}`);
  assert.equal(rotated.keyIds.length, 2);
  assert.deepEqual(rotated.decrypt(oldBlob, { sessionId: SID_A, kind: 'pre-key', keyId: '1' }), Buffer.from('viejo'));

  const newBlob = rotated.encrypt(Buffer.from('nuevo'), { sessionId: SID_A, kind: 'pre-key', keyId: '1' });
  assert.deepEqual(cipher(KEY_B).decrypt(newBlob, { sessionId: SID_A, kind: 'pre-key', keyId: '1' }), Buffer.from('nuevo'));
  assert.throws(() => cipher(KEY_A).decrypt(newBlob, { sessionId: SID_A, kind: 'pre-key', keyId: '1' }), StoreCryptoError);
});

test('blob alterado o clave desconocida no descifra', () => {
  const c = cipher(KEY_A);
  const blob = c.encrypt(Buffer.from('hola'), { sessionId: SID_A, kind: 'session', keyId: 'x' });
  const tampered = Buffer.from(blob);
  tampered[tampered.length - 1] ^= 0x01;
  assert.throws(() => c.decrypt(tampered, { sessionId: SID_A, kind: 'session', keyId: 'x' }), StoreCryptoError);
  assert.throws(() => cipher(KEY_B).decrypt(blob, { sessionId: SID_A, kind: 'session', keyId: 'x' }), StoreCryptoError);
  assert.throws(() => c.decrypt(Buffer.alloc(3), { sessionId: SID_A, kind: 'session', keyId: 'x' }), StoreCryptoError);
});

test('valida las claves del entorno', () => {
  assert.throws(() => parseStoreKeys(''), StoreCryptoError);
  assert.throws(() => parseStoreKeys('no-es-base64'), StoreCryptoError);
  assert.throws(() => parseStoreKeys(Buffer.alloc(31, 1).toString('base64')), StoreCryptoError);
  assert.equal(parseStoreKeys(`${KEY_A}, ${KEY_B}`).length, 2);
});
