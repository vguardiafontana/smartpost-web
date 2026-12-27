// Reproduce the old cached-script/new-page mismatch without contacting Epresis.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('app/web/static/index.html', 'utf8');
const app = fs.readFileSync('app/web/static/app.js', 'utf8');
const worker = fs.readFileSync('app/web/static/sw.js', 'utf8');

test('the new page requests versioned code instead of the old cached script', () => {
  const script = html.match(/<script src="([^"]+)" defer/)[1];
  const style = html.match(/rel="stylesheet" href="([^"]+)"/)[1];
  const oldCache = new Map([['/static/app.js', 'old JavaScript'], ['/static/app.css', 'old CSS']]);
  assert.notEqual(oldCache.get(script), 'old JavaScript');
  assert.notEqual(oldCache.get(style), 'old CSS');
  assert.ok(worker.includes(`'${script}'`));
  assert.ok(worker.includes(`'${style}'`));
});

test('the current navigation opens the labels screen', () => {
  const ids = ['homeStep', 'composeStep', 'jobStep', 'searchStep', 'reportsStep', 'visitPhotosStep', 'driverMessagesStep', 'denunciasStep', 'etiquetasStep', 'settingsStep'];
  const nodes = Object.fromEntries(ids.map(id => [id, {classList: {hidden: true, toggle(name, value) { this.hidden = value; }}}]));
  nodes.pageTitle = {textContent: ''};
  for (const id of ids) assert.match(html, new RegExp(`id="${id}"`));
  const functionText = app.match(/function step\(name\)\{[^\n]+/)[0];
  const context = {document: {querySelectorAll: () => []}, $: id => nodes[id]};
  vm.runInNewContext(functionText + '; step("etiquetasStep")', context);
  assert.equal(nodes.etiquetasStep.classList.hidden, false);
  assert.equal(nodes.homeStep.classList.hidden, true);
  assert.equal(nodes.pageTitle.textContent, 'Creación de etiquetas');
});

test('navigation tries the network and falls back to the cached page when offline', async () => {
  const handlers = {};
  let offline = false;
  const context = {
    self: {addEventListener: (name, handler) => { handlers[name] = handler; }},
    fetch: async () => { if (offline) throw Error('offline'); return 'fresh page'; },
    caches: {match: async key => key === '/' ? 'cached page' : undefined},
  };
  vm.runInNewContext(worker, context);
  async function navigate() {
    let response;
    handlers.fetch({request: {url: 'https://example.test/', mode: 'navigate'}, respondWith: value => { response = value; }});
    return response;
  }
  assert.equal(await navigate(), 'fresh page');
  offline = true;
  assert.equal(await navigate(), 'cached page');
});
