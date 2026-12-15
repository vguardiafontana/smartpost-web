import { renameSync } from 'node:fs';
import makeWASocket, { DisconnectReason as Reason, jidNormalizedUser, makeCacheableSignalKeyStore } from 'baileys';
import QRCode from 'qrcode';
import { openAuth } from './auth.mjs';
import { listGroups, resolveDestination } from './destinations.mjs';
import { ProtocolError } from './protocol.mjs';
import { send } from './send.mjs';

const delays = [2, 4, 8, 16, 30];
const terminal = new Set([Reason.loggedOut, Reason.connectionReplaced, Reason.forbidden, Reason.multideviceMismatch]);
const transient = new Set([Reason.timedOut, Reason.connectionLost, Reason.connectionClosed, Reason.unavailableService, Reason.badSession, 513]);
const silent = { level: 'silent' };
for (const level of ['trace', 'debug', 'info', 'warn', 'error', 'fatal']) silent[level] = () => {};
silent.child = () => silent;

export function createEngine(folder, event, { socketFactory = makeWASocket, authFactory = openAuth,
  retryDelays = delays, version, refreshVersion } = {}) {
  let auth = authFactory(folder);
  let socket, generation = 0, connectionEpoch = 0, attempt;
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

  function diagnostic(code, action) {
    // Sólo metadatos técnicos. Nunca registrar JIDs, credenciales ni mensajes.
    event('session.diagnostic', { status_code: Number.isInteger(code) ? code : null, action });
  }

  function invalidateConnection() {
    ++connectionEpoch;
    ++qrSequence;
    destinations.clear();
    invalidateGroups();
    groupFetch = undefined;
  }

  async function stop() {
    ++generation;
    invalidateConnection();
    const old = socket;
    socket = undefined;
    if (old) {
      try { await old.destroy(); }
      catch { /* El socket ya se separó de la sesión activa. */ }
      if (paired()) {
        try { auth.save(); }
        catch { diagnostic(null, 'AUTH_STORAGE'); }
      }
    }
  }

  function reconnectPolicy({ statusCode, initiatedBy, attempt: n, isLoggedIn }) {
    if (closed || initiatedBy === 'local' || terminal.has(statusCode) || statusCode === 405) return false;
    if ((!isLoggedIn && !paired() && !attempt && statusCode !== Reason.restartRequired) || n > retryDelays.length) {
      status('bloqueado', 'RECONNECT_FAILED');
      diagnostic(statusCode, 'RECONNECT_EXHAUSTED');
      return false;
    }
    status('reconectando', 'RECONNECTING');
    diagnostic(statusCode, 'RECONNECT');
    return statusCode === Reason.restartRequired && n === 1 ? 0 : retryDelays[n - 1] * 1000;
  }

  function connectClient(client, current) {
    // connect() sólo termina cuando abre la sesión o se agotan los reintentos.
    // El puente debe seguir respondiendo mientras el operador escanea el QR.
    void Promise.resolve().then(() => {
      if (!closed && current === generation && socket === client) return client.connect();
    }).catch(() => {
      if (closed || current !== generation || socket !== client) return;
      if (state.estado === 'conectando' || (state.estado === 'reconectando' && !versionRefreshed)) {
        status('bloqueado', 'RECONNECT_FAILED');
        diagnostic(null, 'CONNECT_FAILED');
      }
    });
  }

  function start() {
    if (closed) throw new ProtocolError('BRIDGE_CLOSED');
    const current = ++generation;
    status('conectando');
    let client;
    try {
      client = socketFactory({
        auth: { ...auth.state, keys: auth.state.keys ? makeCacheableSignalKeyStore(auth.state.keys, silent) : undefined },
        logger: silent, connectTimeoutMs: 25000, defaultQueryTimeoutMs: 25000,
        autoConnect: false, reconnect: info => current === generation && socket === client ? reconnectPolicy(info) : false,
        ...(version ? { version } : {}),
        syncFullHistory: false, shouldSyncHistoryMessage: () => false,
        cachedGroupMetadata: async jid => groupCacheUntil > Date.now() ? groupCache?.[jid] : undefined,
        getMessage: async key => {
          const item = messages.get(key.id);
          return key.fromMe === true && key.remoteJid && item?.destinations.has(jidNormalizedUser(key.remoteJid)) ? item.message : undefined;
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
    connectClient(client, current);
    return state;
  }

  async function handleUpdate(update, current, client) {
    if (current !== generation || closed) return;
    if (update.isNewLogin) {
      ++qrSequence;
      status('conectando');
    } else if (update.qr) {
      if (!attempt) {
        status(paired() ? 'bloqueado' : 'sin_vincular', paired() ? 'PAIRING_REQUIRED' : 'UNLINKED');
        diagnostic(null, 'QR_REQUIRED');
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
      versionRefreshed = false;
      const account = jidNormalizedUser(client.user?.id || auth.state.creds.me?.id);
      if (!account) {
        status('bloqueado', 'ENGINE_ERROR');
        diagnostic(null, 'MISSING_ACCOUNT');
        await stop();
        return;
      }
      status('vinculado', null, account);
      diagnostic(null, 'CONNECTED');
      attempt = undefined;
      return;
    }
    if (update.connection !== 'close') return;
    const code = update.lastDisconnect?.error?.output?.statusCode;
    invalidateConnection();
    diagnostic(code, 'DISCONNECTED');
    if (update.lastDisconnect?.initiatedBy === 'local') return;
    if (code === 405 && refreshVersion && !versionRefreshed) {
      versionRefreshed = true;
      status('reconectando', 'RECONNECTING');
      const stoppedGeneration = generation + 1;
      await stop();
      const latest = await refreshVersion().catch(() => undefined);
      if (closed || generation !== stoppedGeneration) return;
      if (latest) {
        version = latest;
        start();
      } else {
        status('bloqueado', 'VERSION_UNSUPPORTED');
      }
    } else if (code === Reason.loggedOut) {
      status('sin_vincular', 'UNLINKED');
    } else if (code === 405 || terminal.has(code)) {
      const cause = code === 405 ? 'VERSION_UNSUPPORTED' : code === Reason.connectionReplaced ? 'REPLACED' :
        code === Reason.forbidden ? 'RESTRICTED' : 'PAIRING_REQUIRED';
      status('bloqueado', cause);
    } else {
      // 500 (badSession), 408, 428, 503, 513 y otros fallos de transporte
      // no revocan credenciales. Baileys reconecta el mismo socket.
      status('reconectando', 'RECONNECTING');
    }
  }

  function requireOnline() {
    if (!socket || state.estado !== 'vinculado') {
      const code = state.codigo || (paired() || state.estado === 'conectando' ? 'RECONNECTING' : 'UNLINKED');
      throw new ProtocolError(code, 'pre_dispatch', code === 'RECONNECTING');
    }
    return socket;
  }

  async function fetchGroups(client, force = false) {
    if (!force && groupCache && groupCacheUntil > Date.now()) return groupCache;
    const current = connectionEpoch;
    if (!groupFetch || groupFetch.generation !== current) {
      const promise = client.groupFetchAllParticipating();
      groupFetch = { generation: current, promise };
    }
    const pending = groupFetch;
    try {
      const groups = await pending.promise;
      if (current !== connectionEpoch) throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
      groupCache = groups;
      groupCacheUntil = Date.now() + 60000;
      return groups;
    } catch (error) {
      if (current !== connectionEpoch || transient.has(error?.output?.statusCode)) {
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
      if (['UNLINKED', 'PAIRING_REQUIRED'].includes(state.codigo) && paired()) {
        await stop();
        auth.close();
        renameSync(folder, folder + '.anterior-' + Date.now());
        auth = authFactory(folder);
      }
      attempt = id;
      versionRefreshed = false;
      if (!socket) return start();
      status('conectando');
      connectClient(socket, generation);
      return state;
    },
    async cancel(id) {
      if (attempt !== id) return state;
      attempt = undefined;
      if (paired()) return state;
      await stop();
      return status('sin_vincular');
    },
    async reconnect() {
      if (['RESTRICTED', 'REPLACED', 'AUTH_STORAGE', 'PAIRING_REQUIRED'].includes(state.codigo)) throw new ProtocolError(state.codigo);
      if (state.estado === 'vinculado') return state;
      if (state.codigo === 'UNLINKED' || !paired()) throw new ProtocolError('UNLINKED');
      if (['conectando', 'reconectando'].includes(state.estado)) return state;
      versionRefreshed = false;
      if (!socket) return start();
      status('conectando');
      connectClient(socket, generation);
      return state;
    },
    groups: () => { const client = requireOnline(); return listGroups(client, force => fetchGroups(client, force)); },
    async resolve(destination) {
      const client = requireOnline();
      const current = connectionEpoch;
      let resolved;
      try { resolved = await resolveDestination(client, destination, force => fetchGroups(client, force)); }
      catch (error) {
        if (current !== connectionEpoch || transient.has(error?.output?.statusCode)) {
          throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
        }
        throw error;
      }
      if (current !== connectionEpoch) throw new ProtocolError('RECONNECTING', 'pre_dispatch', true);
      destinations.set(resolved.jid, resolved);
      if (destinations.size > 500) destinations.delete(destinations.keys().next().value);
      return { tipo: destination.tipo, id_opaco: resolved.jid, etiqueta: resolved.label,
        cuenta: state.cuenta, motor: 'baileys' };
    },
    async send(method, args) {
      const client = requireOnline();
      const current = connectionEpoch;
      const dest = destinations.get(args.id_opaco);
      if (!dest) throw new ProtocolError('DESTINATION_EXPIRED', 'pre_dispatch', true);
      const result = await send(client, method, args, dest, event, messages, undefined, {
        beforeDispatch: () => {
          if (requireOnline() !== client || current !== connectionEpoch) throw new ProtocolError('DESTINATION_EXPIRED', 'pre_dispatch', true);
        },
      });
      if (result.codigo === 'SUBMIT_TIMEOUT' && socket === client) {
        status('reconectando', 'RECONNECTING');
        try {
          await client.disconnect();
          if (!closed && socket === client) connectClient(client, generation);
        } catch {
          diagnostic(null, 'RECONNECT_FAILED');
          if (!closed && socket === client) status('bloqueado', 'RECONNECT_FAILED');
        }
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
