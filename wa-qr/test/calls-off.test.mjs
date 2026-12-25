import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import test from 'node:test';

// Hook de loader en un hijo: registra todo lo que se resuelve. No depende de cómo esté construido el sidecar.
const HOOK = `data:text/javascript,${encodeURIComponent(`
  export async function resolve(spec, ctx, next) { process.stderr.write('RESOLVED ' + spec + '\\n'); return next(spec, ctx); }
`)}`;
const CHILD = `
  import { register } from 'node:module';
  register(${JSON.stringify(HOOK)});
  const { createCallsFromEnv } = await import('./src/server.mjs');
  await import('./src/sessions.mjs');
  await import('./src/baileys.mjs');
  const logs = [];
  const calls = createCallsFromEnv(JSON.parse(process.env.CASE_ENV), { appUrl: 'http://x', token: 't', emit: () => {}, log: { warn: (l) => logs.push(l) } });
  console.log(JSON.stringify({ calls: calls === null, logs }));
  process.exit(0);
`;

for (const [name, env] of [
  ['sin definir', {}],
  ['false', { WA_QR_CALLS_ENABLED: 'false' }],
  ['prendido sin WA_QR_MEDIA_TOKEN', { WA_QR_CALLS_ENABLED: 'true' }],
]) {
  test(`llamadas apagadas (${name}): sin calls, sin baileys-voip, sin manager`, () => {
    const run = spawnSync(process.execPath, ['--input-type=module', '-e', CHILD], {
      cwd: new URL('..', import.meta.url), encoding: 'utf8', env: { ...process.env, CASE_ENV: JSON.stringify(env) },
    });
    assert.equal(run.status, 0, run.stderr);
    const out = JSON.parse(run.stdout.trim().split('\n').pop());
    assert.equal(out.calls, true);
    assert.ok(!/RESOLVED baileys-voip/.test(run.stderr), 'se importó baileys-voip');
    assert.ok(/RESOLVED baileys\b/.test(run.stderr), 'el hook no registró imports (la prueba no mide nada)');
    if (name.includes('sin WA_QR_MEDIA_TOKEN')) assert.equal(out.logs.length, 1);
  });
}

test('control: prendido con token sí crea calls (el hijo mide algo)', () => {
  const run = spawnSync(process.execPath, ['--input-type=module', '-e', CHILD], {
    cwd: new URL('..', import.meta.url), encoding: 'utf8',
    env: { ...process.env, CASE_ENV: JSON.stringify({ WA_QR_CALLS_ENABLED: 'true', WA_QR_MEDIA_TOKEN: 'm' }) },
  });
  assert.equal(run.status, 0, run.stderr);
  assert.equal(JSON.parse(run.stdout.trim().split('\n').pop()).calls, false);
});
