const CACHE='smartpost-shell-equipo-1';
const ASSETS=['/','/static/app.css?v=reportes-filtros-2','/static/app.js?v=equipo-1','/static/operations.js?v=equipo-1','/static/operations.css?v=equipo-1','/static/InterVariable.woff2','/static/manifest.webmanifest','/static/icon-180.png','/static/icon-512.png'];
self.addEventListener('install',e=>e.waitUntil(caches.open(CACHE).then(c=>c.addAll(ASSETS)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{
  if(e.request.url.includes('/api/'))return;
  if(e.request.mode==='navigate'){
    e.respondWith(fetch(e.request).catch(()=>caches.match('/')));
    return;
  }
  e.respondWith(caches.open(CACHE).then(cache=>cache.match(e.request)).then(r=>r||fetch(e.request)));
});
