import assert from 'node:assert/strict';
import { test } from 'node:test';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { once } from 'node:events';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { request } from '../protocol.mjs';

test('rechaza campos fuera del protocolo', () => {
  const frame = { v: 1, id: 'a'.repeat(32), method: 'session.status', params: { token: 'no' } };
  assert.throws(() => request(Buffer.from(JSON.stringify(frame))), /BAD_REQUEST/);
});

test('los mensajes de dependencias no contaminan el protocolo ni exponen sesiones', async () => {
  const script = `
    await import('./quiet_console.mjs');
    const { write } = await import('./protocol.mjs');
    console.info('Opening session:', { privateKey: 'dato-privado' });
    console.log('mensaje de dependencia');
    write({id:'test', ok:true, result:{estado:'sent'}});
  `;
  const child = spawn(process.execPath, ['--input-type=module', '-e', script], {
    cwd: fileURLToPath(new URL('..', import.meta.url)), stdio: ['ignore', 'pipe', 'pipe'],
  });
  let output = '', errors = '';
  child.stdout.on('data', chunk => { output += chunk; });
  child.stderr.on('data', chunk => { errors += chunk; });
  const [code] = await once(child, 'close');
  assert.equal(code, 0);
  assert.equal(errors, '');
  const lines = output.trim().split('\n');
  assert.equal(lines.length, 1);
  assert.equal(JSON.parse(lines[0]).result.estado, 'sent');
});

test('el puente puede trabajar sin red y termina al cerrar la entrada', async t => {
  const child = spawn(process.execPath, [fileURLToPath(new URL('../bridge.mjs', import.meta.url))], {
    env: { ...process.env, SMARTPOST_WA_TEST_ONLY: '1' }, stdio: ['pipe', 'pipe', 'ignore'],
  });
  t.after(() => { if (child.exitCode === null) child.kill(); });
  const exit = once(child, 'exit');
  const reader = createInterface({ input: child.stdout });
  const frames = reader[Symbol.asyncIterator]();
  const id = 'a'.repeat(32);
  child.stdin.write(JSON.stringify({ v: 1, id, method: 'hello',
    params: { mode: 'fake', session_dir: resolve('dummy'), app_pid: process.pid } }) + '\n');
  const answer = JSON.parse((await frames.next()).value);
  assert.equal(answer.ok, true);
  assert.equal(answer.result.baileys_version, '7.2.3');
  child.stdin.end();
  assert.equal((await exit)[0], 0);
});
