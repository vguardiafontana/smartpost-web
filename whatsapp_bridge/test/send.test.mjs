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
