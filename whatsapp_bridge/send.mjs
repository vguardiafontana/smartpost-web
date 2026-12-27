import { stat } from 'node:fs/promises';
import { basename, isAbsolute } from 'node:path';
import { generateMessageIDV2, jidNormalizedUser, WAMessageStatus } from 'baileys';
import { ProtocolError } from './protocol.mjs';

const mimeTypes = new Set([
  'application/pdf', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.ms-excel', 'image/png', 'image/jpeg',
]);

export async function send(socket, method, args, destination, event, messages, timeout = 30000,
  { beforeDispatch = () => {}, submitTimeout = 60000 } = {}) {
  let content;
  if (method === 'text.send') {
    if (!args.texto.trim()) throw new ProtocolError('BAD_REQUEST');
    content = { text: args.texto };
  } else {
    if (!isAbsolute(args.ruta) || basename(args.nombre) !== args.nombre || !mimeTypes.has(args.mime)) {
      throw new ProtocolError('BAD_REQUEST');
    }
    const file = await stat(args.ruta).catch(() => null);
    if (!file?.isFile() || file.size < 1 || file.size > 50 * 1024 * 1024) throw new ProtocolError('FILE_INVALID');
    const nightPhoto = args.mime === 'image/png' && /^Reporte (?:21(?: FLEX)?|23) - .+\.png$/i.test(args.nombre);
    content = nightPhoto
      ? { image: { url: args.ruta }, mimetype: args.mime }
      : { document: { url: args.ruta }, fileName: args.nombre, mimetype: args.mime };
    if (args.texto) content.caption = args.texto;
  }
  beforeDispatch();
  const id = generateMessageIDV2(socket.user.id);
  const destinations = new Set([destination.jid, destination.alias].filter(Boolean).map(jidNormalizedUser));
  let resolveAck;
  let ackOutcome;
  const ack = new Promise(resolve => { resolveAck = resolve; });
  const confirm = outcome => {
    if (ackOutcome === undefined) {
      ackOutcome = outcome;
      resolveAck(outcome);
    }
  };
  const matches = key => key.id === id && key.fromMe === true &&
    destinations.has(jidNormalizedUser(key.remoteJid));
  const receive = updates => {
    for (const { key, update } of updates) {
      if (!matches(key)) continue;
      if (update.status >= WAMessageStatus.SERVER_ACK) confirm('sent');
      if (update.status === WAMessageStatus.ERROR) confirm('SEND_ERROR');
    }
  };
  const receipt = updates => {
    for (const item of updates) {
      if (matches(item.key) && (item.receipt.receiptTimestamp > 0 || item.receipt.readTimestamp > 0)) {
        confirm('sent');
      }
    }
  };
  const closed = ({ connection }) => { if (connection === 'close') confirm('CONNECTION_CLOSED'); };
  // Baileys procesa internamente los ACK de error, pero no siempre publica
  // messages.update al recibir el ACK positivo del servidor.
  const serverAck = ({ attrs, content }) => {
    if (attrs?.id !== id || !destinations.has(jidNormalizedUser(attrs.from))) return;
    confirm(attrs.error || (Array.isArray(content) && content.some(node => node?.tag === 'error')) ? 'SEND_ERROR' : 'sent');
  };
  socket.ev.on('messages.update', receive);
  socket.ev.on('message-receipt.update', receipt);
  socket.ev.on('connection.update', closed);
  socket.ws?.on('CB:ack,class:message', serverAck);
  let timer;
  try {
    event('send.dispatched', { id_envio: args.id_envio, reference: id });
    const expired = Symbol('submit timeout');
    const submitted = await Promise.race([
      socket.sendMessage(destination.jid, content, { messageId: id }),
      new Promise(resolve => { timer = setTimeout(() => resolve(expired), submitTimeout); }),
    ]);
    clearTimeout(timer);
    if (submitted === expired) {
      if (ackOutcome === 'sent') {
        event('send.ack', { id_envio: args.id_envio, reference: id });
        return { estado: 'sent', id_envio: args.id_envio, referencia: id };
      }
      return { estado: 'unconfirmed', id_envio: args.id_envio, referencia: id, codigo: 'SUBMIT_TIMEOUT' };
    }
    if (submitted?.key?.id !== id) throw new Error('MESSAGE_ID_MISMATCH');
    if (submitted.message) {
      messages.set(id, { destinations, message: submitted.message });
      if (messages.size > 100) messages.delete(messages.keys().next().value);
    }
    timer = setTimeout(() => confirm('ACK_TIMEOUT'), timeout);
    const outcome = await ack;
    if (outcome === 'sent') event('send.ack', { id_envio: args.id_envio, reference: id });
    return { estado: outcome === 'sent' ? 'sent' : 'unconfirmed', id_envio: args.id_envio,
      referencia: id, ...(outcome === 'sent' ? {} : { codigo: outcome }) };
  } catch {
    if (ackOutcome === 'sent') {
      event('send.ack', { id_envio: args.id_envio, reference: id });
      return { estado: 'sent', id_envio: args.id_envio, referencia: id };
    }
    return { estado: 'unconfirmed', id_envio: args.id_envio, referencia: id, codigo: 'SEND_ERROR' };
  } finally {
    clearTimeout(timer);
    socket.ev.off('messages.update', receive);
    socket.ev.off('message-receipt.update', receipt);
    socket.ev.off('connection.update', closed);
    socket.ws?.off('CB:ack,class:message', serverAck);
  }
}
