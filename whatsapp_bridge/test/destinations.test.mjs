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

test('resuelve un contacto con LID registrado para su número', async () => {
  const socket = {
    onWhatsApp: async () => [{ exists: true, jid: '5491123456789@s.whatsapp.net' }],
    signalRepository: { lidMapping: { getLIDForPN: async () => '412@lid' } },
  };
  assert.equal((await resolveDestination(socket, { tipo: 'telefono', valor: '+5491123456789' })).jid, '412@lid');
});
