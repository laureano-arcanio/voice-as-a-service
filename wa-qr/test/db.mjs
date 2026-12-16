import crypto from 'node:crypto';
import pg from 'pg';

export const TEST_DSN = process.env.WA_QR_TEST_DB_DSN || '';
// Claves solo de test (32 bytes en base64).
export const KEY_A = Buffer.alloc(32, 0xa1).toString('base64');
export const KEY_B = Buffer.alloc(32, 0xb2).toString('base64');
export const TEST_STORE_KEY = KEY_A;

export function newSid() {
  return `qr${crypto.randomBytes(15).toString('hex')}`;
}

export async function ensureSchema() {
  if (!TEST_DSN) throw new Error('falta WA_QR_TEST_DB_DSN (correr con make wa-qr-test)');
  const pool = new pg.Pool({ connectionString: TEST_DSN });
  try {
    await pool.query(`CREATE TABLE IF NOT EXISTS wa_qr_auth (
      session_id varchar(32) NOT NULL,
      kind varchar(32) NOT NULL,
      key_id varchar(255) NOT NULL,
      value bytea NOT NULL,
      updated_at timestamp NOT NULL DEFAULT now(),
      PRIMARY KEY (session_id, kind, key_id)
    )`);
  } finally {
    await pool.end();
  }
}

export async function dbQuery(sql, params = []) {
  const pool = new pg.Pool({ connectionString: TEST_DSN });
  try {
    return await pool.query(sql, params);
  } finally {
    await pool.end();
  }
}
