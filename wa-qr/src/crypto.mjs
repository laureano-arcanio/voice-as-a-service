// Cifrado del store del sidecar (wa_qr_auth): AES-256-GCM, nonce al azar y dato asociado
// session_id|kind|key_id. La primera clave de WA_QR_STORE_KEY cifra; todas descifran.
import crypto from 'node:crypto';

const VERSION = 1;
const FP_BYTES = 8;
const NONCE_BYTES = 12;
const TAG_BYTES = 16;
const HEADER_BYTES = 1 + FP_BYTES + NONCE_BYTES + TAG_BYTES;

export class StoreCryptoError extends Error {
  constructor(message = 'store_crypto') {
    super(message);
    this.name = 'StoreCryptoError';
  }
}

function fingerprint(key) {
  return crypto.createHash('sha256').update(key).digest().subarray(0, FP_BYTES);
}

function aadFor(sessionId, kind, keyId) {
  for (const value of [sessionId, kind, keyId]) {
    if (typeof value !== 'string') throw new StoreCryptoError('dato asociado invalido');
  }
  return Buffer.from(`${sessionId}|${kind}|${keyId}`, 'utf8');
}

// Acepta la cadena de WA_QR_STORE_KEY (claves base64 separadas por coma) o una lista.
export function parseStoreKeys(input) {
  const raw = Array.isArray(input) ? input : String(input ?? '').split(',');
  const parts = raw
    .map((part) => (Buffer.isBuffer(part) ? part : String(part).trim()))
    .filter((part) => (Buffer.isBuffer(part) ? part.length > 0 : part.length > 0));
  if (parts.length === 0) throw new StoreCryptoError('WA_QR_STORE_KEY vacia');
  const keys = [];
  for (const part of parts) {
    let key;
    if (Buffer.isBuffer(part)) {
      key = part;
    } else {
      if (!/^[A-Za-z0-9+/]+={0,2}$/.test(part)) throw new StoreCryptoError('WA_QR_STORE_KEY invalida');
      key = Buffer.from(part, 'base64');
    }
    if (key.length !== 32) throw new StoreCryptoError('WA_QR_STORE_KEY invalida (32 bytes en base64)');
    const fp = fingerprint(key);
    keys.push({ key, id: fp, hexId: fp.toString('hex') });
  }
  return keys;
}

export function createStoreCipher(input) {
  const keys = parseStoreKeys(input);
  const byFingerprint = new Map(keys.map((entry) => [entry.hexId, entry.key]));
  const primary = keys[0];

  return {
    keyIds: keys.map((entry) => entry.hexId),
    encrypt(plaintext, { sessionId, kind, keyId } = {}) {
      const data = Buffer.isBuffer(plaintext)
        ? plaintext
        : Buffer.from(String(plaintext ?? ''), 'utf8');
      const nonce = crypto.randomBytes(NONCE_BYTES);
      const cipher = crypto.createCipheriv('aes-256-gcm', primary.key, nonce, { authTagLength: TAG_BYTES });
      cipher.setAAD(aadFor(sessionId, kind, keyId));
      const ciphertext = Buffer.concat([cipher.update(data), cipher.final()]);
      const tag = cipher.getAuthTag();
      return Buffer.concat([Buffer.from([VERSION]), primary.id, nonce, tag, ciphertext]);
    },
    decrypt(value, { sessionId, kind, keyId } = {}) {
      const blob = Buffer.isBuffer(value) ? value : Buffer.from(value ?? []);
      if (blob.length < HEADER_BYTES || blob[0] !== VERSION) throw new StoreCryptoError('blob invalido');
      const key = byFingerprint.get(blob.subarray(1, 1 + FP_BYTES).toString('hex'));
      if (!key) throw new StoreCryptoError('clave desconocida');
      const nonce = blob.subarray(1 + FP_BYTES, 1 + FP_BYTES + NONCE_BYTES);
      const tag = blob.subarray(1 + FP_BYTES + NONCE_BYTES, HEADER_BYTES);
      const ciphertext = blob.subarray(HEADER_BYTES);
      try {
        const decipher = crypto.createDecipheriv('aes-256-gcm', key, nonce, { authTagLength: TAG_BYTES });
        decipher.setAAD(aadFor(sessionId, kind, keyId));
        decipher.setAuthTag(tag);
        return Buffer.concat([decipher.update(ciphertext), decipher.final()]);
      } catch {
        throw new StoreCryptoError('no se pudo descifrar');
      }
    },
  };
}
