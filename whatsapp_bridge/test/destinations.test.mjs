import assert from 'node:assert/strict';
import { test } from 'node:test';
import { resolveDestination } from '../destinations.mjs';

test('rechaza grupos ambiguos y permite un JID de grupo verificado', async () => {
  const socket = { groupFetchAllParticipating: async () => ({
    a: { id: '1@g.us', subject: 'Prueba' }, b: { id: '2@g.us', subject: 'Prueba' },
  }) };
  await assert.rejects(resolveDestination(socket, { tipo: 'grupo', valor: 'Prueba' }), /GROUP_AMBIGUOUS/);
  assert.equal((await resolveDestination(socket, { tipo: 'grupo', valor: '2@g.us' })).jid, '2@g.us');
});

test('envía al número y conserva el LID como identidad alternativa', async () => {
  const socket = {
    onWhatsApp: async () => [{ exists: true, jid: '5491123456789@s.whatsapp.net' }],
    signalRepository: { lidMapping: { getLIDForPN: async () => '412@lid' } },
  };
  const result = await resolveDestination(socket, { tipo: 'telefono', valor: '+5491123456789' });
  assert.equal(result.jid, '5491123456789@s.whatsapp.net');
  assert.equal(result.alias, '412@lid');
});

test('si la consulta devuelve LID usa el número solicitado para el chat', async () => {
  const socket = { onWhatsApp: async () => [{ exists: true, jid: '412@lid' }] };
  const result = await resolveDestination(socket, { tipo: 'telefono', valor: '+5491123456789' });
  assert.equal(result.jid, '5491123456789@s.whatsapp.net');
  assert.equal(result.alias, '412@lid');
});

test('no acepta un número distinto al consultado', async () => {
  const socket = { onWhatsApp: async () => [{ exists: true, jid: '5491188888888@s.whatsapp.net' }] };
  await assert.rejects(resolveDestination(socket, { tipo: 'telefono', valor: '+5491123456789' }), /CONTACT_NOT_FOUND/);
});
