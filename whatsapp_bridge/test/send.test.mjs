import assert from 'node:assert/strict';
import { test } from 'node:test';
import { EventEmitter } from 'node:events';
import { WAMessageStatus } from 'baileys';
import { send } from '../send.mjs';

for (const unrelated of [false, true]) {
  test(unrelated ? 'un ACK ajeno no confirma el envío' : 'correlaciona ACK anterior al retorno', async () => {
    const ev = new EventEmitter();
    const socket = {
      user: { id: '55@s.whatsapp.net' }, ev,
      async sendMessage(jid, body, { messageId }) {
        const key = { id: messageId, fromMe: true, remoteJid: unrelated ? '77@lid' : jid };
        ev.emit('messages.update', [{ key, update: { status: WAMessageStatus.SERVER_ACK } }]);
        return { key, message: body };
      },
    };
    const result = await send(socket, 'text.send', { id_envio: 'test', texto: 'prueba' },
      { jid: '11@lid' }, () => {}, new Map(), 20);
    assert.equal(result.estado, unrelated ? 'unconfirmed' : 'sent');
    assert.equal(ev.listenerCount('messages.update'), 0);
  });
}

test('el recibo de un integrante confirma el envío del grupo correcto', async () => {
    const ev = new EventEmitter();
    const socket = {
        user: { id: '55@s.whatsapp.net' }, ev,
        async sendMessage(jid, body, { messageId }) {
            const key = { id: messageId, fromMe: true, remoteJid: jid };
            ev.emit('message-receipt.update', [{ key, receipt: { receiptTimestamp: 123 } }]);
            return { key, message: body };
        },
    };
    const result = await send(socket, 'text.send', { id_envio: 'test', texto: 'prueba' },
        { jid: '11@g.us' }, () => {}, new Map(), 20);
    assert.equal(result.estado, 'sent');
    assert.equal(ev.listenerCount('message-receipt.update'), 0);
});

test('el ACK positivo del servidor confirma un adjunto aunque Baileys no emita messages.update', async () => {
  const ev = new EventEmitter(), ws = new EventEmitter();
  const socket = {
    user: { id: '55@s.whatsapp.net' }, ev, ws,
    async sendMessage(jid, content, { messageId }) {
      ws.emit('CB:ack,class:message', { attrs: { id: messageId, from: 'otro@g.us' } });
      ws.emit('CB:ack,class:message', { attrs: { id: messageId, from: jid } });
      return { key: { id: messageId }, message: content };
    },
  };
  const result = await send(socket, 'file.send', {
    id_envio: 'test', texto: 'prueba', ruta: import.meta.filename, nombre: 'reporte.xlsx',
    mime: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  }, { jid: '11@g.us' }, () => {}, new Map(), 20);
  assert.equal(result.estado, 'sent');
  assert.equal(ws.listenerCount('CB:ack,class:message'), 0);
});

test('un envío colgado vence sin confirmarse ni dejar listeners activos', async () => {
  const ev = new EventEmitter(), ws = new EventEmitter();
  const socket = {
    user: { id: '55@s.whatsapp.net' }, ev, ws,
    sendMessage: () => new Promise(() => {}),
  };
  const result = await send(socket, 'text.send', { id_envio: 'test', texto: 'prueba' },
    { jid: '11@g.us' }, () => {}, new Map(), 20, { submitTimeout: 10 });
  assert.equal(result.estado, 'unconfirmed');
  assert.equal(result.codigo, 'SUBMIT_TIMEOUT');
  assert.equal(ws.listenerCount('CB:ack,class:message'), 0);
});

test('conserva una confirmación positiva aunque falle luego la respuesta local', async () => {
  const ev = new EventEmitter(), ws = new EventEmitter();
  const socket = {
    user: { id: '55@s.whatsapp.net' }, ev, ws,
    async sendMessage(jid, content, { messageId }) {
      ws.emit('CB:ack,class:message', { attrs: { id: messageId, from: jid } });
      throw new Error('Se perdió la respuesta local');
    },
  };
  const result = await send(socket, 'text.send', { id_envio: 'test', texto: 'prueba' },
    { jid: '11@g.us' }, () => {}, new Map(), 20);
  assert.equal(result.estado, 'sent');
});

test('un ACK con un nodo de error no confirma el envío', async () => {
  const ev = new EventEmitter(), ws = new EventEmitter();
  const socket = {
    user: { id: '55@s.whatsapp.net' }, ev, ws,
    async sendMessage(jid, body, { messageId }) {
      ws.emit('CB:ack,class:message', { attrs: { id: messageId, from: jid }, content: [{ tag: 'error' }] });
      return { key: { id: messageId }, message: body };
    },
  };
  const result = await send(socket, 'text.send', { id_envio: 'test', texto: 'prueba' },
    { jid: '11@g.us' }, () => {}, new Map(), 20);
  assert.equal(result.estado, 'unconfirmed');
  assert.equal(result.codigo, 'SEND_ERROR');
});
