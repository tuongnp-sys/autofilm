// Caches only the app shell so AutoFilm opens offline. Films live in IndexedDB.
const CACHE = "autofilm-shell-v2";
const SHELL = ["/", "/manifest.webmanifest", "/icon-180.png", "/icon-192.png", "/icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== location.origin) return;
  const key = request.mode === "navigate" ? "/" : url.pathname;
  if (!SHELL.includes(key)) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(key);
    const network = fetch(key, { cache: "no-cache" }).then(async (response) => {
      if (response.ok) await cache.put(key, response.clone());
      return response;
    });
    if (!cached) return network;
    // Prefer a fresh copy, but fall back quickly when the network is slow or absent.
    const timeout = new Promise((resolve) => setTimeout(() => resolve(cached), 2500));
    event.waitUntil(network.catch(() => {}));
    return Promise.race([network.then((r) => (r.ok ? r : cached), () => cached), timeout]);
  })());
});
