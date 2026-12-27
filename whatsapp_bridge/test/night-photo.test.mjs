import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { send } from '../send.mjs';

test('los reportes de 21 y 23 viajan como fotos y los demás archivos como documentos', async () => {
  for (const [nombre, photo] of [
    ['Reporte 21 FLEX - Efectividad por zona - 2026-12-24.png', true],
    ['Reporte 21 - Zona.png', true],
    ['Reporte 23 - FLEX.png', true],
    ['Reporte 23 - Same Day - 01 SUR - 02.png', true],
    ['Reporte 210 - otro.png', false],
    ['otro.png', false],
  ]) {
    const ev = new EventEmitter();
    let body, sends = 0;
    const socket = {
      ev, user: { id: '55@s.whatsapp.net' },
      async sendMessage(jid, content, { messageId }) {
        sends++;
        body = content;
        const key = { id: messageId, fromMe: true, remoteJid: jid };
        ev.emit('message-receipt.update', [{ key, receipt: { receiptTimestamp: 123 } }]);
        return { key, message: content };
      },
    };
    const result = await send(socket, 'file.send', {
      id_envio: 'test', texto: 'En ruta', ruta: import.meta.filename, nombre, mime: 'image/png',
    }, { jid: '11@g.us' }, () => {}, new Map(), 20);
    assert.equal(result.estado, 'sent');
    assert.equal(sends, 1);
    assert.equal(body.caption, 'En ruta');
    assert.equal(Boolean(body.image), photo);
    assert.equal(Boolean(body.document), !photo);
  }
});
