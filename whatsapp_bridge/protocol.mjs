const LIMIT = 1024 * 1024;
const REQUEST_ID = /^[a-f0-9]{32}$/;
const fields = {
  hello: ['mode', 'session_dir', 'app_pid'],
  'session.status': [],
  'session.link': ['attempt_id'],
  'session.cancel': ['attempt_id'],
  'session.reconnect': [],
  'groups.list': [],
  'destination.resolve': ['tipo', 'valor', 'rol'],
  'text.send': ['id_envio', 'id_opaco', 'texto'],
  'file.send': ['id_envio', 'id_opaco', 'ruta', 'nombre', 'mime', 'texto'],
  shutdown: [],
};

export class ProtocolError extends Error {
  constructor(code, stage = 'pre_dispatch', retryable = false) {
    super(code);
    Object.assign(this, { code, stage, retryable });
  }
}

export function request(line) {
  if (line.length > LIMIT) throw new ProtocolError('BAD_REQUEST');
  let parsed;
  try { parsed = JSON.parse(line.toString('utf8')); }
  catch { throw new ProtocolError('BAD_REQUEST'); }
  if (!parsed || parsed.v !== 1 || typeof parsed.id !== 'string' ||
      !REQUEST_ID.test(parsed.id) || !Object.hasOwn(fields, parsed.method)) {
    throw new ProtocolError('BAD_REQUEST');
  }
  const { params, method } = parsed;
  const keys = fields[method];
  if (!params || Array.isArray(params) || typeof params !== 'object' ||
      Object.keys(params).length !== keys.length ||
      !keys.every(key => Object.hasOwn(params, key) && (
        key === 'app_pid' ? Number.isSafeInteger(params[key]) && params[key] > 0 :
        typeof params[key] === 'string' || (key === 'rol' && params[key] === null)
      ))) throw new ProtocolError('BAD_REQUEST');
  return parsed;
}

export function write(frame) {
  const line = JSON.stringify({ v: 1, ...frame }) + '\n';
  if (Buffer.byteLength(line) > LIMIT) throw new ProtocolError('BAD_REQUEST');
  process.stdout.write(line);
}

export async function* lines(stream) {
  let pending = Buffer.alloc(0);
  for await (const chunk of stream) {
    let start = 0;
    while (start < chunk.length) {
      const end = chunk.indexOf(10, start);
      const part = chunk.subarray(start, end === -1 ? chunk.length : end);
      if (pending.length + part.length > LIMIT) throw new ProtocolError('BAD_REQUEST');
      pending = Buffer.concat([pending, part]);
      if (end === -1) break;
      yield pending;
      pending = Buffer.alloc(0);
      start = end + 1;
    }
  }
}
