/* Bodyline Kundenportal – Service Worker.
   Seiten: zuerst Netzwerk, bei Offline die zuletzt geladene Fassung.
   Der Ausweis bleibt so auch ohne Empfang im Keller nutzbar. */
const VERSION = 'bl-portal-v1';
const SHELL = ['/portal/offline', '/static/css/bootstrap.min.css', '/static/css/bodyline.css',
  '/static/portal/portal.css', '/static/img/logo.svg', '/static/js/bootstrap.bundle.min.js',
  '/static/portal/icon-192.png'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  // PDFs und Anmeldung nie zwischenspeichern
  if (url.pathname.endsWith('.pdf') || url.pathname.startsWith('/portal/l/') || url.pathname.startsWith('/portal/code')) return;

  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
      return res;
    })));
    return;
  }
  if (req.mode === 'navigate' && url.pathname.startsWith('/portal')) {
    e.respondWith(fetch(req).then((res) => {
      // nur erfolgreiche, angemeldete Seiten merken (keine Weiterleitung zum Login)
      if (res.ok && !res.redirected) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req).then((hit) => hit || caches.match('/portal/offline'))));
  }
});
