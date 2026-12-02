import { isAbsolute } from 'node:path';
import { lines, ProtocolError, request, write } from './protocol.mjs';

let engine;
let closed = false;
let activeSend = false;
const handlers = new Set();
const event = (name, data) => write({ event: name, data });
const session = estado => ({ motor: 'baileys', estado, cuenta: null, codigo: null });

function fakeEngine() {
  let state = session('sin_vincular');
  const groups = [{ id_opaco: '100@g.us', titulo: 'Grupo de prueba' }];
  return {
    status: () => state,
    async link(attempt_id) {
      state = { ...session('vinculado'), cuenta: 'fake' };
      event('session.status', { ...state, attempt_id });
      return state;
    },
    cancel: () => state,
    reconnect: () => state,
    groups: async () => groups,
    async resolve(dest) {
      return { tipo: dest.tipo, id_opaco: dest.tipo === 'grupo' ? groups[0].id_opaco : '100@lid',
        etiqueta: dest.valor, cuenta: 'fake', motor: 'baileys' };
    },
    async send(method, data) {
      return { estado: 'sent', id_envio: data.id_envio, referencia: 'fake-' + data.id_envio };
    },
    async close() {},
  };
}

async function shutdown() {
  if (closed) return;
  closed = true;
  await engine?.close();
}

async function dispatch({ method, params }) {
  if (method === 'hello') {
    if (engine || !['live', 'fake'].includes(params.mode) || !isAbsolute(params.session_dir) ||
        (process.env.SMARTPOST_WA_TEST_ONLY === '1' && params.mode !== 'fake')) {
      throw new ProtocolError('BAD_REQUEST');
    }
    if (params.mode === 'fake') {
      engine = fakeEngine();
    } else {
      // La versión incluida en Baileys puede quedar vieja y WhatsApp devuelve 405.
      // Consultamos el dato oficial antes de iniciar, sin registrar la sesión ni el QR.
      const { fetchLatestWaWebVersion } = await import('baileys');
      let version;
      try {
        const latest = await fetchLatestWaWebVersion({ signal: AbortSignal.timeout(6000) });
        if (latest.isLatest && Array.isArray(latest.version) && latest.version.length === 3 &&
            latest.version.every(Number.isSafeInteger)) version = latest.version;
      } catch { /* Baileys usará su versión incorporada si falla la consulta. */ }
      engine = (await import('./socket.mjs')).createEngine(params.session_dir, event, { version });
    }
    return { protocol: 1, node_version: process.versions.node, baileys_version: '7.0.0-rc14' };
  }
  if (!engine) throw new ProtocolError('BAD_REQUEST');
  switch (method) {
    case 'session.status': return engine.status();
    case 'session.link': return engine.link(params.attempt_id);
    case 'session.cancel': return engine.cancel(params.attempt_id);
    case 'session.reconnect': return engine.reconnect();
    case 'groups.list': return { groups: await engine.groups() };
    case 'destination.resolve': return engine.resolve(params);
    case 'file.send':
    case 'text.send':
      if (activeSend) throw new ProtocolError('BUSY');
      activeSend = true;
      try { return await engine.send(method, params); }
      finally { activeSend = false; }
    case 'shutdown':
      await shutdown();
      return { closing: true };
    default: throw new ProtocolError('BAD_REQUEST');
  }
}

async function handle(line) {
  let id = null;
  try {
    const frame = request(line);
    id = frame.id;
    const result = await dispatch(frame);
    if (!closed || frame.method === 'shutdown') write({ id, ok: true, result });
    if (frame.method === 'shutdown') {
      process.stdin.destroy();
      process.exitCode = 0;
    }
  } catch (error) {
    const err = error instanceof ProtocolError ? error : new ProtocolError('ENGINE_ERROR', 'unknown');
    if (!closed) write({ id, ok: false, error: { code: err.code, stage: err.stage, retryable: err.retryable } });
  }
}

try {
  for await (const line of lines(process.stdin)) {
    if (handlers.size >= 8) throw new ProtocolError('BUSY');
    const work = handle(line).finally(() => handlers.delete(work));
    handlers.add(work);
  }
} catch {
  process.exitCode = closed ? 0 : 1;
} finally {
  await shutdown();
  await Promise.race([
    Promise.allSettled(handlers),
    new Promise(resolve => setTimeout(resolve, 1000).unref()),
  ]);
}
