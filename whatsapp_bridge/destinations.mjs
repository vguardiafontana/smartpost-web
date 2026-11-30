import { jidNormalizedUser } from 'baileys';
import { ProtocolError } from './protocol.mjs';

export const title = value => value.normalize('NFC').trim();

export async function listGroups(socket) {
  const groups = await socket.groupFetchAllParticipating();
  return Object.values(groups)
    .filter(group => typeof group.id === 'string' && group.id.endsWith('@g.us'))
    .map(group => ({ id_opaco: group.id, titulo: group.subject }));
}

export async function resolveDestination(socket, destination) {
  const { tipo, valor } = destination;
  if (tipo === 'grupo') {
    const groups = await listGroups(socket);
    const selected = groups.filter(group => valor.endsWith('@g.us') ?
      group.id_opaco === valor : title(group.titulo) === title(valor));
    if (selected.length > 1) throw new ProtocolError('GROUP_AMBIGUOUS');
    if (!selected.length) throw new ProtocolError('GROUP_NOT_FOUND');
    return { jid: selected[0].id_opaco, label: selected[0].titulo };
  }
  if (tipo === 'propio') {
    return { jid: jidNormalizedUser(socket.user.lid || socket.user.id), label: 'Mi propio número' };
  }
  if (tipo !== 'telefono' || !/^\+549\d{10}$/.test(valor)) throw new ProtocolError('CONTACT_NOT_FOUND');
  const contacts = (await socket.onWhatsApp(valor) || []).filter(contact =>
    contact.exists && /@(s\.whatsapp\.net|lid)$/.test(contact.jid));
  const jids = new Set(contacts.map(contact => jidNormalizedUser(contact.jid)));
  if (jids.size !== 1) throw new ProtocolError('CONTACT_NOT_FOUND');
  const [resolved] = jids;
  const expected = valor.slice(1) + '@s.whatsapp.net';
  if (resolved.endsWith('@s.whatsapp.net') && resolved !== expected) throw new ProtocolError('CONTACT_NOT_FOUND');
  // El número consultado es el destino del chat; el LID sólo sirve para
  // correlacionar confirmaciones que lleguen con la identidad alternativa.
  const lid = resolved.endsWith('@lid') ? resolved : await socket.signalRepository.lidMapping.getLIDForPN(expected);
  return { jid: expected, alias: lid || undefined, label: valor };
}
