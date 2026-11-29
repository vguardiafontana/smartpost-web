const status = document.getElementById('status');
const show = text => {status.textContent = text;};
const TTL = 30 * 60 * 1000;

document.getElementById('load').addEventListener('click', async () => {
  try {
    const raw = await navigator.clipboard.readText();
    const match = /^SMARTPOST_DENUNCIA_V1:(\d{1,5}):([A-Za-z0-9_-]{40,60})$/.exec(raw.trim());
    if (!match || Number(match[1]) < 1 || Number(match[1]) > 65535) throw new Error('Copiá primero los datos desde SmartPost.');
    const response = await fetch(`http://127.0.0.1:${match[1]}/denuncia`, {headers:{Authorization:`Bearer ${match[2]}`},cache:'no-store'});
    if (!response.ok) throw new Error('La clave venció o ya se usó. Volvé a preparar la denuncia en SmartPost.');
    const data = await response.json();
    if (data.type !== 'smartpost-denuncia' || data.version !== 1 || !data.driver || !data.incident || typeof data.narrative !== 'string') throw new Error('Copiá primero los datos desde SmartPost.');
    await chrome.storage.session.set({denuncia: {data, expires: Date.now() + TTL}});
    await chrome.alarms.create('borrar-denuncia', {when: Date.now() + TTL});
    show('Datos cargados. Abrí el formulario y tocá “Completar esta pantalla”.');
  } catch (error) {show(error instanceof SyntaxError ? 'Copiá primero los datos desde SmartPost.' : `No pude cargar los datos: ${error.message}`);}
});

document.getElementById('fill').addEventListener('click', async () => {
  try {
    const {denuncia} = await chrome.storage.session.get('denuncia');
    if (!denuncia || Date.now() > denuncia.expires) {
      await chrome.storage.session.remove('denuncia');
      throw new Error('Los datos vencieron o no están cargados. Volvé a prepararlos en SmartPost.');
    }
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (!tab || !tab.url || new URL(tab.url).origin !== 'https://seguridad.gba.gob.ar') throw new Error('Abrí la página oficial de denuncias y volvé a intentar.');
    const response = await chrome.tabs.sendMessage(tab.id,{type:'smartpost-fill',data:denuncia.data});
    show(response?.message || 'No pude identificar los campos. Revisá la pantalla.');
  } catch (error) {show(`No pude completar la pantalla: ${error.message}`);}
});

document.getElementById('clear').addEventListener('click', async () => {
  await chrome.storage.session.remove('denuncia');
  await chrome.alarms.clear('borrar-denuncia');
  show('Datos temporales borrados.');
});
