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

test('el puente puede trabajar sin red y termina al cerrar la entrada', async () => {
  const child = spawn(process.execPath, [fileURLToPath(new URL('../bridge.mjs', import.meta.url))], {
    env: { ...process.env, SMARTPOST_WA_TEST_ONLY: '1' }, stdio: ['pipe', 'pipe', 'ignore'],
  });
  const exit = once(child, 'exit');
  const reader = createInterface({ input: child.stdout });
  const frames = reader[Symbol.asyncIterator]();
  const id = 'a'.repeat(32);
  child.stdin.write(JSON.stringify({ v: 1, id, method: 'hello',
    params: { mode: 'fake', session_dir: resolve('dummy'), app_pid: process.pid } }) + '\n');
  const answer = JSON.parse((await frames.next()).value);
  assert.equal(answer.ok, true);
  assert.equal(answer.result.baileys_version, '7.0.0-rc14');
  child.stdin.end();
  assert.equal((await exit)[0], 0);
});
