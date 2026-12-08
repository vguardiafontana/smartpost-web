import { renameSync } from 'node:fs';
import makeWASocket, { DisconnectReason as Reason, jidNormalizedUser } from 'baileys';
import QRCode from 'qrcode';
import { openAuth } from './auth.mjs';
import { listGroups, resolveDestination } from './destinations.mjs';
import { ProtocolError } from './protocol.mjs';
import { send } from './send.mjs';

const delays = [2, 4, 8, 16, 30];
const transient = new Set([Reason.timedOut, Reason.connectionLost, Reason.connectionClosed, Reason.unavailableService]);
const silent = { level: 'silent' };
for (const level of ['trace', 'debug', 'info', 'warn', 'error', 'fatal']) silent[level] = () => {};
silent.child = () => silent;

export function createEngine(folder, event, { socketFactory = makeWASocket, authFactory = openAuth,
  retryDelays = delays, version, refreshVersion } = {}) {
  let auth = authFactory(folder);
  let socket, generation = 0, retry, attempt, reconnects = 0, restartUsed = false;
  let state = { motor: 'baileys', estado: 'sin_vincular', cuenta: null, codigo: null };
  let closed = false;
  let versionRefreshed = false;
  let qrSequence = 0;
  const destinations = new Map();
  const messages = new Map();
  let groupCache, groupCacheUntil = 0, groupFetch;
  const invalidateGroups = () => { groupCache = undefined; groupCacheUntil = 0; };
  // Baileys puede completar el emparejamiento sin actualizar registered todavía.
  const paired = () => Boolean(auth.state.creds.registered ||
    (auth.state.creds.me?.id && auth.state.creds.account));

  function status(estado, codigo = null, cuenta = null) {
    state = { motor: 'baileys', estado, cuenta, codigo };
    event('session.status', { ...state, attempt_id: attempt ?? null });
    return state;
  }

  async function stop() {
    ++generation;
    clearTimeout(retry);
    destinations.clear();
    invalidateGroups();
    const old = socket;
    socket = undefined;
    if (old) {
      try { await old.end(undefined); }
      catch { /* El socket ya se separó de la sesión activa. */ }
    }
  }

  function start() {
    if (closed) throw new ProtocolError('BRIDGE_CLOSED');
    const current = ++generation;
    status('conectando');
    let client;
    try {
      client = socketFactory({
        auth: auth.state, logger: silent, connectTimeoutMs: 25000, defaultQueryTimeoutMs: 25000,
        ...(version ? { version } : {}),
        syncFullHistory: false, shouldSyncHistoryMessage: () => false,
        cachedGroupMetadata: async jid => groupCacheUntil > Date.now() ? groupCache?.[jid] : undefined,
        getMessage: async key => {
          const item = messages.get(key.id);
          return item?.destinations.has(jidNormalizedUser(key.remoteJid)) ? item.message : undefined;
        },
      });
    } catch {
      return status('bloqueado', 'ENGINE_ERROR');
    }
    socket = client;
    client.ev.on('groups.update', invalidateGroups);
    client.ev.on('group-participants.update', invalidateGroups);
    client.ev.on('creds.update', patch => {
      if (current !== generation || closed) return;
      Object.assign(auth.state.creds, patch);
      try { auth.save(); }
      catch {
        status('bloqueado', 'AUTH_STORAGE');
        void stop();
      }
    });
    client.ev.on('connection.update', update => {
      void handleUpdate(update, current, client).catch(() => {
        if (current !== generation || closed) return;
        status('bloqueado', 'ENGINE_ERROR');
        void stop();
      });
    });
    return state;
  }

  async function handleUpdate(update, current, client) {
    if (current !== generation || closed) return;
    if (update.isNewLogin) {
      ++qrSequence;
      status('conectando');
    } else if (update.qr) {
      if (!attempt) {
        status('sin_vincular', 'UNLINKED');
        await stop();
        return;
      }
      status('esperando_qr');
      const active = attempt;
      const sequence = ++qrSequence;
      const png = await QRCode.toBuffer(update.qr, { width: 280, margin: 3 });
      if (generation === current && attempt === active && qrSequence === sequence && state.estado === 'esperando_qr') {
        event('session.qr', { attempt_id: active, png_b64: png.toString('base64') });
      }
    }
    if (current !== generation || closed) return;
    if (update.connection === 'open') {
      try { auth.save(); }
      catch {
        status('bloqueado', 'AUTH_STORAGE');
        await stop();
        return;
      }
      reconnects = 0;
      restartUsed = false;
      versionRefreshed = false;
      const account = jidNormalizedUser(client.user?.id);
      if (!paired() || !account) {
        status('sin_vincular', 'UNLINKED');
        await stop();
        return;
      }
      status('vinculado', null, account);
      attempt = undefined;
      return;
    }
    if (update.connection !== 'close') return;
    const code = update.lastDisconnect?.error?.output?.statusCode;
    const stoppedGeneration = generation + 1;
    await stop();
    if (closed || generation !== stoppedGeneration) return;
    if (code === 405 && refreshVersion && !versionRefreshed) {
      versionRefreshed = true;
      status('reconectando', 'RECONNECTING');
      const latest = await refreshVersion().catch(() => undefined);
      if (closed || generation !== stoppedGeneration) return;
      if (latest) {
        version = latest;
        start();
      } else {
        status('bloqueado', 'VERSION_UNSUPPORTED');
      }
    } else if (code === Reason.restartRequired && !restartUsed) {
      restartUsed = true;
      start();
    } else if (transient.has(code) && reconnects < retryDelays.length) {
      status('reconectando', 'RECONNECTING');
      retry = setTimeout(start, retryDelays[reconnects++] * 1000);
    } else if ([Reason.loggedOut, Reason.badSession, Reason.multideviceMismatch].includes(code)) {
      status('sin_vincular', 'UNLINKED');
    } else {
      const cause = code === 405 ? 'VERSION_UNSUPPORTED' : code === Reason.connectionReplaced ? 'REPLACED' :
        code === Reason.forbidden ? 'RESTRICTED' : 'RECONNECT_FAILED';
      status('bloqueado', cause);
    }
  }

  function requireOnline() {
    if (!socket || state.estado !== 'vinculado') {
      const code = state.codigo || (state.estado === 'conectando' ? 'RECONNECTING' : 'UNLINKED');
      throw new ProtocolError(code, 'pre_dispatch', code === 'RECONNECTING');
    }
    return socket;
  }

  async function fetchGroups(client, force = false) {
    if (!force && groupCache && groupCacheUntil > Date.now()) return groupCache;
    const current = generation;
    if (!groupFetch || groupFetch.generation !== current) {
      const promise = client.groupFetchAllParticipating();
      groupFetch = { generation: current, promise };
    }
    const pending = groupFetch;
    try {
      const groups = await pending.promise;
      if (current !== generation) throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
      groupCache = groups;
      groupCacheUntil = Date.now() + 60000;
      return groups;
    } catch (error) {
      if (current !== generation || transient.has(error?.output?.statusCode)) {
        throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
      }
      throw error;
    } finally {
      if (groupFetch === pending) groupFetch = undefined;
    }
  }

  if (paired()) start();
  return {
    status: () => state,
    async link(id) {
      if (state.estado === 'vinculado') return state;
      if (attempt && attempt !== id) throw new ProtocolError('BUSY');
      if (['RESTRICTED', 'AUTH_STORAGE'].includes(state.codigo)) throw new ProtocolError(state.codigo);
      if (paired() && ['conectando', 'reconectando'].includes(state.estado)) {
        attempt = id;
        return state;
      }
      await stop();
      if (state.codigo === 'UNLINKED' && paired()) {
        auth.close();
        renameSync(folder, folder + '.anterior-' + Date.now());
        auth = authFactory(folder);
      }
      attempt = id;
      reconnects = 0;
      restartUsed = false;
      versionRefreshed = false;
      return start();
    },
    async cancel(id) {
      if (attempt !== id) return state;
      attempt = undefined;
      await stop();
      return status('sin_vincular');
    },
    async reconnect() {
      if (['RESTRICTED', 'REPLACED', 'AUTH_STORAGE'].includes(state.codigo)) throw new ProtocolError(state.codigo);
      if (state.estado === 'vinculado') return state;
      if (state.codigo === 'UNLINKED' || !paired()) throw new ProtocolError('UNLINKED');
      await stop();
      reconnects = 0;
      versionRefreshed = false;
      return start();
    },
    groups: () => { const client = requireOnline(); return listGroups(client, force => fetchGroups(client, force)); },
    async resolve(destination) {
      const client = requireOnline();
      const current = generation;
      let resolved;
      try { resolved = await resolveDestination(client, destination, force => fetchGroups(client, force)); }
      catch (error) {
        if (current !== generation || transient.has(error?.output?.statusCode)) {
          throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
        }
        throw error;
      }
      if (current !== generation) throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
      destinations.set(resolved.jid, resolved);
      if (destinations.size > 500) destinations.delete(destinations.keys().next().value);
      return { tipo: destination.tipo, id_opaco: resolved.jid, etiqueta: resolved.label,
        cuenta: state.cuenta, motor: 'baileys' };
    },
    async send(method, args) {
      const client = requireOnline();
      const dest = destinations.get(args.id_opaco);
      if (!dest) throw new ProtocolError('DESTINATION_EXPIRED', 'pre_dispatch', true);
      const result = await send(client, method, args, dest, event, messages, undefined, {
        beforeDispatch: () => {
          if (requireOnline() !== client) throw new ProtocolError('DESTINATION_EXPIRED', 'pre_dispatch', true);
        },
      });
      if (result.codigo === 'SUBMIT_TIMEOUT' && socket === client) {
        await stop();
        if (!closed) start();
      }
      return result;
    },
    async close() {
      closed = true;
      await stop();
      messages.clear();
      auth.close();
    },
  };
}
