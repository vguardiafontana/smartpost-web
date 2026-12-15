import assert from 'node:assert/strict';
import { test } from 'node:test';
import { EventEmitter } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DisconnectReason, makeWASocket } from 'baileys';
import { createEngine } from '../socket.mjs';
import { openAuth } from '../auth.mjs';

function mockSocket(options, extra = {}) {
  return { options, ev: new EventEmitter(), user: { id: '123:1@s.whatsapp.net' },
    async connect() {}, async destroy() {}, async disconnect() {}, ...extra };
}

function drop(socket, code, attempt = 1) {
  socket.ev.emit('connection.update', { connection: 'close', lastDisconnect: { error: { output: { statusCode: code } } } });
  return socket.options.reconnect({ statusCode: code, initiatedBy: 'server', attempt, isLoggedIn: true });
}

test('SQLite restaura buffers y claves de Baileys al reabrir', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'sp-wa-test-'));
  try {
    let auth = openAuth(folder);
    await auth.state.keys.set({ tctoken: { id: { token: Buffer.from([1, 2]), timestamp: '1' } },
      'lid-mapping': { id: 'lid' }, 'device-list': { id: ['1'] }, 'message-secret': { id: { secret: Buffer.from([1, 2]) } } });
    auth.state.creds.registered = true;
    auth.save();
    auth.close();
    auth = openAuth(folder);
    assert.equal(auth.state.creds.registered, true);
    assert.deepEqual((await auth.state.keys.get('tctoken', ['id'])).id.token, Buffer.from([1, 2]));
    assert.deepEqual((await auth.state.keys.get('device-list', ['id'])).id, ['1']);
    const ids = [];
    for await (const id of auth.state.keys.listIds('message-secret')) ids.push(id);
    assert.deepEqual(ids, ['id']);
    await auth.state.keys.set({ 'lid-mapping': { id: null } });
    assert.equal((await auth.state.keys.get('lid-mapping', ['id'])).id, undefined);
    auth.close();
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

test('el motor real y el almacenamiento de sesión se pueden inicializar sin red', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'sp-wa-real-offline-'));
  const auth = openAuth(folder);
  let socket;
  try {
    socket = makeWASocket({ auth: auth.state, autoConnect: false });
    assert.equal(typeof socket.connect, 'function');
    assert.equal(typeof socket.destroy, 'function');
    await auth.state.keys.set({ 'app-state-sync-key': { test: { keyData: Buffer.from([2, 3]) } } });
    const result = await auth.state.keys.get('app-state-sync-key', ['test']);
    assert.deepEqual(Buffer.from(result.test.keyData), Buffer.from([2, 3]));
  } finally {
    if (socket) await socket.destroy();
    auth.close();
    rmSync(folder, { recursive: true, force: true });
  }
});

test('emite QR de prueba, recupera el socket y conserva el estado vinculado', async () => {
  const events = [];
  const sockets = [];
  const creds = { registered: false };
  let saved = 0;
  const engine = createEngine('ignored', (name, data) => events.push([name, data]), {
    authFactory: () => ({ state: { creds }, save: () => saved++, close() {} }),
    socketFactory: options => {
      const socket = mockSocket(options);
      sockets.push(socket);
      return socket;
    },
  });
  try {
    await engine.link('t1');
    sockets[0].ev.emit('connection.update', { qr: 'simulación' });
    for (let i = 0; i < 100 && !events.some(([name]) => name === 'session.qr'); i++) {
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    assert.ok(events.some(([name, data]) => name === 'session.qr' && data.attempt_id === 't1'));
    sockets[0].ev.emit('creds.update', { registered: true });
    assert.equal(drop(sockets[0], DisconnectReason.restartRequired), 0);
    assert.equal(sockets.length, 1);
    sockets[0].ev.emit('connection.update', { connection: 'open' });
    assert.equal(engine.status().estado, 'vinculado');
    assert.ok(saved >= 2);
    await engine.cancel('t1');
    assert.equal(engine.status().estado, 'vinculado');
  } finally { await engine.close(); }
});

test('reconoce y restaura una sesión emparejada aunque registered siga en false', async () => {
  const sockets = [];
  const creds = { registered: false, me: { id: '123:1@s.whatsapp.net' }, account: {} };
  const engine = createEngine('ignored', () => {}, {
    authFactory: () => ({ state: { creds }, save() {}, close() {} }),
    socketFactory: options => {
      const socket = mockSocket(options);
      sockets.push(socket);
      return socket;
    },
  });
  try {
    assert.equal(sockets.length, 1);
    sockets[0].ev.emit('connection.update', { connection: 'open' });
    assert.equal(engine.status().estado, 'vinculado');
  } finally { await engine.close(); }
});

test('usa la versión consultada al iniciar el socket y en la reconexión', async () => {
  const sockets = [], versions = [];
  const creds = { registered: false };
  const engine = createEngine('ignored', () => {}, {
    version: [2, 3000, 1234567890],
    authFactory: () => ({ state: { creds }, save() {}, close() {} }),
    socketFactory: options => {
      versions.push(options.version);
      const socket = mockSocket(options);
      sockets.push(socket); return socket;
    },
  });
  try {
    await engine.link('t1');
    sockets[0].ev.emit('creds.update', { registered: true });
    assert.equal(drop(sockets[0], DisconnectReason.restartRequired), 0);
    assert.deepEqual(versions, [[2, 3000, 1234567890]]);
  } finally { await engine.close(); }
});

test('muestra una causa clara cuando WhatsApp rechaza la versión', async () => {
  const sockets = [];
  const engine = createEngine('ignored', () => {}, {
    authFactory: () => ({ state: { creds: {} }, save() {}, close() {} }),
    socketFactory: options => { const socket = mockSocket(options); sockets.push(socket); return socket; },
  });
  try {
    await engine.link('t1');
    sockets[0].ev.emit('connection.update', { connection: 'close',
      lastDisconnect: { error: { output: { statusCode: 405 } } } });
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(engine.status().codigo, 'VERSION_UNSUPPORTED');
  } finally { await engine.close(); }
});

test('refresca la versión tras un 405 y conserva el intento de vinculación', async () => {
  const sockets = [], versions = [];
  let qrReady;
  const qr = new Promise(resolve => { qrReady = resolve; });
  const engine = createEngine('ignored', (type, data) => {
    if (type === 'session.qr') qrReady(data.attempt_id);
  }, {
    version: [2, 3000, 1],
    refreshVersion: async () => [2, 3000, 2],
    authFactory: () => ({ state: { creds: {} }, save() {}, close() {} }),
    socketFactory: options => {
      versions.push(options.version);
      const socket = mockSocket(options);
      sockets.push(socket);
      return socket;
    },
  });
  try {
    await engine.link('prueba');
    sockets[0].ev.emit('connection.update', { connection: 'close',
      lastDisconnect: { error: { output: { statusCode: 405 } } } });
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(versions, [[2, 3000, 1], [2, 3000, 2]]);
    sockets[1].ev.emit('connection.update', { qr: 'prueba' });
    assert.equal(await qr, 'prueba');
  } finally { await engine.close(); }
});

test('reutiliza grupos y actualiza la caché cuando cambian los participantes', async () => {
  let client, options, calls = 0;
  const engine = createEngine('ignored', () => {}, {
    authFactory: () => ({ state: { creds: { registered: true } }, save() {}, close() {} }),
    socketFactory: config => {
      options = config;
      client = mockSocket(config, {
        async groupFetchAllParticipating() {
          calls++;
          return { '1@g.us': { id: '1@g.us', subject: 'Grupo de prueba', participants: [{ id: '1@s.whatsapp.net' }] } };
        } });
      return client;
    },
  });
  try {
    client.ev.emit('connection.update', { connection: 'open' });
    const destination = { tipo: 'grupo', valor: 'Grupo de prueba' };
    await engine.resolve(destination);
    await engine.resolve(destination);
    assert.equal(calls, 1);
    assert.equal((await options.cachedGroupMetadata('1@g.us')).id, '1@g.us');
    client.ev.emit('group-participants.update', { id: '1@g.us' });
    assert.equal(await options.cachedGroupMetadata('1@g.us'), undefined);
    await engine.resolve(destination);
    assert.equal(calls, 2);
  } finally { await engine.close(); }
});

test('un 500/408 mantiene el perfil y utiliza el mismo socket; sólo 401 solicita un QR', async () => {
  let client, created = 0, closed = 0;
  const creds = { registered: false, me: { id: '123:1@s.whatsapp.net' }, account: {} };
  const engine = createEngine('ignored', () => {}, {
    authFactory: () => ({ state: { creds }, save() {}, close() { closed++ } }),
    socketFactory: options => { created++; client = mockSocket(options); return client; },
    retryDelays: [1, 2],
  });
  try {
    const current = client;
    client.ev.emit('connection.update', { connection: 'open' });
    for (const code of [DisconnectReason.badSession, DisconnectReason.connectionLost, 513, DisconnectReason.connectionClosed]) {
      assert.equal(drop(client, code), 1000);
      assert.equal(engine.status().estado, 'reconectando');
      assert.equal(engine.status().codigo, 'RECONNECTING');
      client.ev.emit('connection.update', { connection: 'open' });
      assert.equal(engine.status().estado, 'vinculado');
    }
    assert.equal(client, current);
    assert.equal(created, 1);
    assert.equal(closed, 0);
    assert.equal(drop(client, DisconnectReason.loggedOut), false);
    assert.equal(engine.status().codigo, 'UNLINKED');
    assert.equal(closed, 0); // Sólo se reemplaza el perfil al pedir vincular explícitamente.
  } finally { await engine.close(); }
});

test('cancelar el diálogo durante una reconexión conserva las credenciales', async () => {
  let client;
  const creds = { registered: true };
  const engine = createEngine('ignored', () => {}, {
    authFactory: () => ({ state: { creds }, save() {}, close() {} }),
    socketFactory: options => (client = mockSocket(options)),
  });
  try {
    client.ev.emit('connection.update', { connection: 'open' });
    drop(client, 500);
    await engine.link('usuario');
    await engine.cancel('usuario');
    assert.equal(engine.status().estado, 'reconectando');
    client.ev.emit('connection.update', { connection: 'open' });
    assert.equal(engine.status().estado, 'vinculado');
  } finally { await engine.close(); }
});
