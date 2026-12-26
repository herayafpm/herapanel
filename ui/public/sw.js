const CACHE = "hera-static-v1";
const STATIC_ROOT = ["/", "/app.js", "/manifest.webmanifest"];

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)));
    await self.clients.claim();
  })());
});
self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (url.pathname.startsWith("/assets/")) {
    event.respondWith((async () => {
      const cached = await caches.match(request);
      if (cached) return cached;
      const response = await fetch(request);
      if (response.ok) await caches.open(CACHE).then((cache) => cache.put(request, response.clone()));
      return response;
    })());
    return;
  }
  if (request.mode === "navigate" || STATIC_ROOT.includes(url.pathname)) {
    event.respondWith((async () => {
      try {
        const response = await fetch(request);
        if (response.ok) await caches.open(CACHE).then((cache) => cache.put(request.mode === "navigate" ? "/" : request, response.clone()));
        return response;
      } catch {
        const cached = await caches.match(request.mode === "navigate" ? "/" : request);
        return cached || Response.error();
      }
    })());
  }
});
