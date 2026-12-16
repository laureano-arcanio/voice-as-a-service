import assert from 'node:assert/strict';
import pg from 'pg';
import test from 'node:test';
import { createStore, isStoreUnreadable, StoreUnreadableError, waitForDb } from '../src/store.mjs';
import {
  dbQuery,
  ensureSchema,
  KEY_A,
  KEY_B,
  newSid,
  TEST_DSN,
} from './db.mjs';

await ensureSchema();

function storeWith(key = KEY_A) {
  return createStore({
    dsn: TEST_DSN,
    storeKey: key,
    log: { warn: () => {}, error: () => {} },
  });
}

test('creds: ida y vuelta, cifrado en la base y listado de sesiones', async (t) => {
  const sid = newSid();
  const store = storeWith();
  t.after(async () => {
    await store.deleteSession(sid).catch(() => {});
    await store.close();
  });

  const fresh = await store.authState(sid);
  assert.equal(fresh.state.creds.registered, false);
  fresh.state.creds.registered = true;
  fresh.state.creds.me = { id: '5493510001111:1@s.whatsapp.net', name: 'prueba' };
  await fresh.saveCreds();

  const { rows } = await dbQuery(
    "SELECT value FROM wa_qr_auth WHERE session_id = $1 AND kind = 'creds' AND key_id = 'creds'",
    [sid],
  );
  assert.equal(rows.length, 1);
  assert.ok(!rows[0].value.toString('utf8').includes('5493510001111'));

  const reloaded = await store.authState(sid);
  assert.equal(reloaded.state.creds.registered, true);
  assert.equal(reloaded.state.creds.me.id, '5493510001111:1@s.whatsapp.net');
  assert.ok((await store.listSessions()).includes(sid));
});

test('keys: get/set con BufferJSON, borrado y transacción por set', async (t) => {
  const sid = newSid();
  const store = storeWith();
  t.after(async () => {
    await store.deleteSession(sid).catch(() => {});
    await store.close();
  });

  const auth = await store.authState(sid);
  await auth.state.keys.set({
    'pre-key': {
      '1': { public: Buffer.from([1, 2, 3]), private: 'x' },
      '2': { public: Buffer.from('abc') },
    },
    session: { 'addr:1': { record: Buffer.from('rec') } },
  });
  const got = await auth.state.keys.get('pre-key', ['1', '2', '3']);
  assert.deepEqual(got['1'].public, Buffer.from([1, 2, 3]));
  assert.deepEqual(got['2'].public, Buffer.from('abc'));
  assert.equal(got['3'], undefined);
  assert.deepEqual((await auth.state.keys.get('session', ['addr:1']))['addr:1'].record, Buffer.from('rec'));

  await auth.state.keys.set({ 'pre-key': { '1': null } });
  assert.deepEqual(await auth.state.keys.get('pre-key', ['1']), {});

  // Un error en un registro de la transacción no deja escritos los anteriores.
  const tooLong = 'bad'.padEnd(300, 'x');
  await assert.rejects(auth.state.keys.set({
    session: { ok: { record: Buffer.from('no') }, [tooLong]: { record: Buffer.from('tampoco') } },
  }));
  assert.deepEqual(await auth.state.keys.get('session', ['ok']), {});

  const ids = [];
  for await (const id of auth.state.keys.listIds('session')) ids.push(id);
  assert.deepEqual(ids, ['addr:1']);
});

test('otra sesión no ve filas y un blob movido de sesión no descifra', async (t) => {
  const sidA = newSid();
  const sidB = newSid();
  const store = storeWith();
  t.after(async () => {
    await store.deleteSession(sidA).catch(() => {});
    await store.deleteSession(sidB).catch(() => {});
    await store.close();
  });

  const a = await store.authState(sidA);
  await a.saveCreds();
  await a.state.keys.set({ 'pre-key': { k: { public: Buffer.from('valor') } } });
  const b = await store.authState(sidB);
  await b.saveCreds();
  assert.deepEqual(await b.state.keys.get('pre-key', ['k']), {});

  const { rows } = await dbQuery(
    "SELECT value FROM wa_qr_auth WHERE session_id = $1 AND kind = 'pre-key' AND key_id = 'k'",
    [sidA],
  );
  await dbQuery(
    "INSERT INTO wa_qr_auth (session_id, kind, key_id, value, updated_at) VALUES ($1, 'pre-key', 'k', $2, NOW())",
    [sidB, rows[0].value],
  );
  await assert.rejects(b.state.keys.get('pre-key', ['k']), (error) => isStoreUnreadable(error));
  const { rows: still } = await dbQuery(
    "SELECT count(*)::int AS n FROM wa_qr_auth WHERE session_id = $1 AND kind = 'pre-key'",
    [sidB],
  );
  assert.equal(still[0].n, 1);

  await store.deleteSession(sidA);
  assert.ok(!(await store.listSessions()).includes(sidA));
  assert.ok((await store.listSessions()).includes(sidB));
  const { rows: left } = await dbQuery('SELECT count(*)::int AS n FROM wa_qr_auth WHERE session_id = $1', [sidB]);
  assert.ok(left[0].n > 0);
});

test('clave equivocada: store_unreadable sin borrar filas', async (t) => {
  const sid = newSid();
  const storeA = storeWith(KEY_A);
  const storeB = storeWith(KEY_B);
  t.after(async () => {
    await dbQuery('DELETE FROM wa_qr_auth WHERE session_id = $1', [sid]);
    await storeA.close();
    await storeB.close();
  });

  const auth = await storeA.authState(sid);
  await auth.saveCreds();
  await auth.state.keys.set({ session: { s: { record: Buffer.from('x') } } });

  await assert.rejects(() => storeB.authState(sid), (error) => error instanceof StoreUnreadableError);

  const { rows } = await dbQuery('SELECT count(*)::int AS n FROM wa_qr_auth WHERE session_id = $1', [sid]);
  assert.equal(rows[0].n, 2);
});

test('rotación de clave entre escrituras y lecturas', async (t) => {
  const sid = newSid();
  const storeOld = storeWith(KEY_A);
  const storeRotated = storeWith(`${KEY_B},${KEY_A}`);
  const storeNew = storeWith(KEY_B);
  t.after(async () => {
    await storeRotated.deleteSession(sid).catch(() => {});
    await storeOld.close();
    await storeRotated.close();
    await storeNew.close();
  });

  const auth = await storeOld.authState(sid);
  auth.state.creds.registered = true;
  await auth.saveCreds();
  await auth.state.keys.set({ session: { s: { record: Buffer.from('viejo') } } });

  const rotated = await storeRotated.authState(sid);
  assert.equal(rotated.state.creds.registered, true);
  assert.deepEqual((await rotated.state.keys.get('session', ['s']))['s'].record, Buffer.from('viejo'));
  rotated.state.creds.me = { id: '5493510001111:1@s.whatsapp.net' };
  await rotated.saveCreds();

  const byNew = await storeNew.authState(sid);
  assert.equal(byNew.state.creds.me.id, '5493510001111:1@s.whatsapp.net');
  await assert.rejects(byNew.state.keys.get('session', ['s']), (error) => isStoreUnreadable(error));
});

test('contactos: guardar, leer, actualizar, borrar y aislamiento por sesión', async (t) => {
  const sidA = newSid();
  const sidB = newSid();
  const store = storeWith();
  t.after(async () => {
    await store.deleteSession(sidA).catch(() => {});
    await store.deleteSession(sidB).catch(() => {});
    await store.close();
  });

  await store.saveContacts(sidA, {
    upserts: new Map([['5493511234567', '5493511234567@s.whatsapp.net']]),
  });
  assert.deepEqual(await store.loadContacts(sidA), new Map([
    ['5493511234567', '5493511234567@s.whatsapp.net'],
  ]));
  assert.equal((await store.loadContacts(sidB)).size, 0);

  await store.saveContacts(sidA, {
    upserts: new Map([['5493511234567', '123456789012345@lid']]),
  });
  assert.equal((await store.loadContacts(sidA)).get('5493511234567'), '123456789012345@lid');

  await store.saveContacts(sidA, { deletes: ['5493511234567'] });
  assert.equal((await store.loadContacts(sidA)).size, 0);
});

test('base caída al arrancar: reintenta con espera creciente', async () => {
  const delays = [];
  const warnings = [];
  let attempts = 0;
  await waitForDb(async () => {
    attempts += 1;
    if (attempts < 3) throw new Error('conexión rechazada');
  }, {
    sleep: async (ms) => { delays.push(ms); },
    log: { warn: (line) => warnings.push(line) },
  });
  assert.equal(attempts, 3);
  assert.deepEqual(delays, [1000, 2000]);
  assert.equal(warnings.length, 2);
  assert.ok(warnings.every((line) => !line.includes('postgresql://')));
});

test('waitForDb avisa la autenticación rechazada (28P01) sin la clave', async () => {
  const warnings = [];
  let attempts = 0;
  await waitForDb(async () => {
    attempts += 1;
    if (attempts === 1) {
      const error = new Error('password authentication failed for user "wa_qr"');
      error.code = '28P01';
      throw error;
    }
  }, {
    sleep: async () => {},
    log: { warn: (line) => warnings.push(line) },
  });
  assert.equal(attempts, 2);
  assert.equal(warnings.length, 1);
  assert.ok(warnings[0].includes('28P01'));
  assert.ok(!warnings[0].includes('postgresql://'));
  assert.ok(!warnings[0].includes('clave'));
});

test('pool: una consulta que vence por query_timeout no envenena el pool', async (t) => {
  const store = createStore({
    dsn: TEST_DSN,
    storeKey: KEY_A,
    dbTimeoutMs: 120,
    log: { warn: () => {}, error: () => {} },
  });
  t.after(() => store.close());
  const started = Date.now();
  await assert.rejects(
    store._pool.query('SELECT pg_sleep(1)'),
    (error) => /timeout/i.test(String(error?.message || '')),
  );
  assert.ok(Date.now() - started < 1000);
  const result = await store._pool.query('SELECT 42 AS ok');
  assert.equal(result.rows[0].ok, 42);
  await store.ping();
});

test('una transacción que vence no deja el cliente trabado en el pool', async (t) => {
  const store = createStore({
    dsn: TEST_DSN,
    storeKey: KEY_A,
    dbTimeoutMs: 120,
    log: { warn: () => {}, error: () => {} },
  });
  const sid = newSid();
  const auth = await store.authState(sid);
  const locker = new pg.Pool({ connectionString: TEST_DSN });
  const lockClient = await locker.connect();
  let lockHeld = false;
  t.after(async () => {
    if (lockHeld) {
      await lockClient.query('ROLLBACK').catch(() => {});
      lockHeld = false;
      lockClient.release();
    }
    await locker.end().catch(() => {});
    await store.deleteSession(sid).catch(() => {});
    await store.close();
  });
  await lockClient.query('BEGIN');
  await lockClient.query('LOCK TABLE wa_qr_auth IN ACCESS EXCLUSIVE MODE');
  lockHeld = true;
  const started = Date.now();
  await assert.rejects(
    auth.state.keys.set({ session: { s: { record: Buffer.from('x') } } }),
    (error) => /timeout/i.test(String(error?.message || '')),
  );
  assert.ok(Date.now() - started < 1000);
  await lockClient.query('ROLLBACK');
  lockHeld = false;
  lockClient.release();

  await store.ping();
  await auth.state.keys.set({ session: { s: { record: Buffer.from('ok') } } });
  const got = await auth.state.keys.get('session', ['s']);
  assert.deepEqual(got.s.record, Buffer.from('ok'));
});
