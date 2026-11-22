// BIZORA service worker: lets the salesman's order page open without a network.
// Pages: network first, cached copy when offline. Static files: cache first. Never touches POSTs or the API.
// Besides our own origin, only the two CDNs the pages load Bootstrap and fonts from are cached, so the order
// screen still opens styled with no signal once it has been visited online.
const CACHE = 'bizora-v11';
const CDN = ['https://cdn.jsdelivr.net', 'https://fonts.googleapis.com', 'https://fonts.gstatic.com'];
const PRECACHE = ['/static/css/app.css', '/static/js/order.js', '/static/js/app.js', '/static/img/bizora-logo.svg', '/static/manifest.webmanifest'];
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;                                            // never touch POSTs
  const cdn = CDN.includes(url.origin);
  if (url.origin !== self.location.origin && !cdn) return;                            // any other site: browser default
  if (cdn || url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request).then(r => { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request, c)); return r; })));
    return;
  }
  if (url.pathname === '/orders/new' || url.pathname === '/orders/') {
    e.respondWith(fetch(e.request).then(r => { if (r.ok) { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request, c)); } return r; })
      .catch(() => caches.match(e.request)));
  }
});
