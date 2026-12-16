// Store del sidecar de WhatsApp por QR en Postgres (wa_qr_auth): credenciales de Baileys (creds y
// claves de Signal) y mapa de contactos (kind=contact), cifrados con AES-256-GCM.
import pg from 'pg';
import { BufferJSON, initAuthCreds, proto } from 'baileys';
import { createStoreCipher, StoreCryptoError } from './crypto.mjs';

const { Pool } = pg;

const UPSERT = `INSERT INTO wa_qr_auth (session_id, kind, key_id, value, updated_at)
  VALUES ($1, $2, $3, $4, NOW())
  ON CONFLICT (session_id, kind, key_id) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()`;
const DELETE_ROW = 'DELETE FROM wa_qr_auth WHERE session_id = $1 AND kind = $2 AND key_id = $3';
// Topes de conexión y consulta del store: una base trabada no frena la sesión ni el apagado.
const DB_TIMEOUT_MS = 5000;

export class StoreUnreadableError extends Error {
  constructor(cause) {
    super('store_unreadable');
    this.name = 'StoreUnreadableError';
    if (cause) this.cause = cause;
  }
}

export function isStoreUnreadable(error) {
  return error instanceof StoreUnreadableError
    || error instanceof StoreCryptoError
    || error?.name === 'StoreUnreadableError';
}

const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Espera a que la base responda al arrancar, con espera creciente (no loguea el DSN).
export async function waitForDb(check, {
  log = console,
  sleep = defaultSleep,
  initialDelayMs = 1000,
  maxDelayMs = 30000,
} = {}) {
  let delay = initialDelayMs;
  for (let attempt = 1;; attempt++) {
    try {
      await check();
      return;
    } catch (error) {
      const auth = error?.code === '28P01'
        ? ' autenticacion rechazada (28P01)'
        : '';
      log.warn(`wa-qr: base no disponible${auth} (intento ${attempt}, reintento en ${Math.round(delay / 1000)} s)`);
      await sleep(delay);
      delay = Math.min(maxDelayMs, delay * 2);
    }
  }
}

export function createStore({
  dsn,
  storeKey,
  log = console,
  pool: providedPool,
  dbTimeoutMs = DB_TIMEOUT_MS,
} = {}) {
  if (!dsn) throw new Error('falta WA_QR_DB_DSN');
  const cipher = createStoreCipher(storeKey);
  const pool = providedPool || new Pool({
    connectionString: dsn,
    max: 4,
    connectionTimeoutMillis: dbTimeoutMs,
    statement_timeout: dbTimeoutMs,
    query_timeout: dbTimeoutMs,
  });
  if (!providedPool) {
    pool.on('error', (error) => {
      log.warn(`wa-qr: error en la conexion a la base (${error?.code || error?.name || 'error'})`);
    });
  }
  const sessionLocks = new Map();

  function withSessionLock(sessionId, fn) {
    const previous = sessionLocks.get(sessionId) || Promise.resolve();
    const run = previous.then(fn, fn);
    const tail = run.then(() => {}, () => {});
    sessionLocks.set(sessionId, tail);
    tail.then(() => {
      if (sessionLocks.get(sessionId) === tail) sessionLocks.delete(sessionId);
    });
    return run;
  }

  async function flush(sessionId) {
    while (sessionLocks.has(sessionId)) {
      await sessionLocks.get(sessionId);
    }
  }

  async function flushAll() {
    while (sessionLocks.size > 0) {
      await Promise.all([...sessionLocks.values()]);
    }
  }

  async function transaction(work) {
    const client = await pool.connect();
    let failed = null;
    try {
      await client.query('BEGIN');
      const result = await work(client);
      await client.query('COMMIT');
      return result;
    } catch (error) {
      // Un cliente con query_timeout puede seguir trabado en la base: se libera con error
      // para que el pool lo destruya (el servidor revierte la transacción al cortar).
      failed = error;
      throw error;
    } finally {
      if (failed) client.release(failed);
      else client.release();
    }
  }

  function encryptRecord(sessionId, kind, keyId, data) {
    const json = JSON.stringify(data, BufferJSON.replacer);
    if (json === undefined) throw new Error('valor no serializable');
    const value = cipher.encrypt(Buffer.from(json, 'utf8'), { sessionId, kind, keyId });
    return Buffer.from(value);
  }

  function decryptRecord(sessionId, kind, keyId, value) {
    let plaintext;
    try {
      plaintext = cipher.decrypt(value, { sessionId, kind, keyId });
    } catch (error) {
      throw new StoreUnreadableError(error);
    }
    try {
      return JSON.parse(plaintext.toString('utf8'), BufferJSON.reviver);
    } catch (error) {
      throw new StoreUnreadableError(error);
    }
  }

  async function readCreds(sessionId) {
    const { rows } = await pool.query(
      "SELECT value FROM wa_qr_auth WHERE session_id = $1 AND kind = 'creds' AND key_id = 'creds'",
      [sessionId],
    );
    if (rows.length === 0) return initAuthCreds();
    return decryptRecord(sessionId, 'creds', 'creds', rows[0].value);
  }

  function keysFor(sessionId) {
    return {
      async get(type, ids) {
        const list = Array.isArray(ids) ? ids.map((id) => String(id)) : [];
        if (list.length === 0) return {};
        const { rows } = await pool.query(
          'SELECT key_id, value FROM wa_qr_auth WHERE session_id = $1 AND kind = $2 AND key_id = ANY($3::text[])',
          [sessionId, String(type), list],
        );
        const out = {};
        for (const row of rows) {
          let value = decryptRecord(sessionId, String(type), row.key_id, row.value);
          if (type === 'app-state-sync-key' && value) {
            value = proto.Message.AppStateSyncKeyData.fromObject(value);
          }
          out[row.key_id] = value;
        }
        return out;
      },
      async set(data) {
        return withSessionLock(sessionId, () => transaction(async (client) => {
          for (const [type, bucket] of Object.entries(data || {})) {
            if (!bucket) continue;
            for (const [id, value] of Object.entries(bucket)) {
              const keyId = String(id);
              if (value === null || value === undefined) {
                await client.query(DELETE_ROW, [sessionId, String(type), keyId]);
              } else {
                const encrypted = encryptRecord(sessionId, String(type), keyId, value);
                await client.query(UPSERT, [sessionId, String(type), keyId, encrypted]);
              }
            }
          }
        }));
      },
      async clear() {
        return withSessionLock(sessionId, async () => {
          await pool.query(
            "DELETE FROM wa_qr_auth WHERE session_id = $1 AND kind <> 'creds' AND kind <> 'contact'",
            [sessionId],
          );
        });
      },
      async *list(type) {
        const { rows } = await pool.query(
          'SELECT key_id, value FROM wa_qr_auth WHERE session_id = $1 AND kind = $2 ORDER BY key_id',
          [sessionId, String(type)],
        );
        for (const row of rows) {
          let value = decryptRecord(sessionId, String(type), row.key_id, row.value);
          if (type === 'app-state-sync-key' && value) {
            value = proto.Message.AppStateSyncKeyData.fromObject(value);
          }
          yield [row.key_id, value];
        }
      },
      async *listIds(type) {
        const { rows } = await pool.query(
          'SELECT key_id FROM wa_qr_auth WHERE session_id = $1 AND kind = $2 ORDER BY key_id',
          [sessionId, String(type)],
        );
        for (const row of rows) yield row.key_id;
      },
    };
  }

  async function authState(sessionId) {
    const creds = await readCreds(sessionId);
    const state = { creds, keys: keysFor(sessionId) };
    async function saveCreds() {
      return withSessionLock(sessionId, async () => {
        const encrypted = encryptRecord(sessionId, 'creds', 'creds', state.creds);
        await pool.query(UPSERT, [sessionId, 'creds', 'creds', encrypted]);
      });
    }
    return { state, saveCreds };
  }

  async function listSessions() {
    const { rows } = await pool.query(
      "SELECT DISTINCT session_id FROM wa_qr_auth WHERE kind = 'creds' ORDER BY session_id",
    );
    return rows.map((row) => row.session_id);
  }

  async function deleteSession(sessionId) {
    return withSessionLock(sessionId, async () => {
      await pool.query('DELETE FROM wa_qr_auth WHERE session_id = $1', [sessionId]);
    });
  }

  async function loadContacts(sessionId) {
    const { rows } = await pool.query(
      "SELECT key_id, value FROM wa_qr_auth WHERE session_id = $1 AND kind = 'contact'",
      [sessionId],
    );
    const contacts = new Map();
    for (const row of rows) {
      const jid = decryptRecord(sessionId, 'contact', row.key_id, row.value);
      if (typeof jid === 'string') contacts.set(row.key_id, jid);
    }
    return contacts;
  }

  async function saveContacts(sessionId, { upserts = new Map(), deletes = [] } = {}) {
    const entries = upserts instanceof Map ? [...upserts.entries()] : Object.entries(upserts || {});
    const removed = [...(deletes || [])];
    if (entries.length === 0 && removed.length === 0) return;
    return withSessionLock(sessionId, () => transaction(async (client) => {
      for (const [waId, jid] of entries) {
        if (typeof jid !== 'string') continue;
        const keyId = String(waId);
        const encrypted = encryptRecord(sessionId, 'contact', keyId, jid);
        await client.query(UPSERT, [sessionId, 'contact', keyId, encrypted]);
      }
      for (const waId of removed) {
        await client.query(
          "DELETE FROM wa_qr_auth WHERE session_id = $1 AND kind = 'contact' AND key_id = $2",
          [sessionId, String(waId)],
        );
      }
    }));
  }

  async function ping() {
    const client = await pool.connect();
    let failed = null;
    try {
      await client.query('SELECT 1');
    } catch (error) {
      failed = error;
      throw error;
    } finally {
      if (failed) client.release(failed);
      else client.release();
    }
  }

  async function close() {
    await flushAll();
    await pool.end();
  }

  return {
    authState,
    listSessions,
    deleteSession,
    loadContacts,
    saveContacts,
    ping,
    flush,
    flushAll,
    close,
    _pool: pool,
  };
}
