// Service worker: keeps the page itself, so the app also starts while the PC is off and then connects by itself.
// Live data and everything else goes straight to the network.
const CACHE = "sc-shell-1";
const SHELL = ["/", "/manifest.webmanifest", "/icon-192.png"];
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.mode !== "navigate" || u.origin !== location.origin || u.pathname !== "/") return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const net = fetch(e.request).then((r) => {
      if (r.ok) e.waitUntil(cache.put("/", r.clone())); // always under "/": the address may carry the key once
      return r; // a 403 (key changed) is shown, not hidden behind the saved page
    });
    net.catch(() => {});
    const saved = await cache.match("/");
    if (!saved) return net;
    const slow = new Promise((ok) => setTimeout(ok, 4000, saved));
    return Promise.race([net, slow]).catch(() => saved);
  })());
});
