/* Cache the app shell only. Never cache API responses, tracker data, or the ngrok warning page. */
const CACHE = "reselling-shell-v13";
const SHELL = ["/", "/app.css", "/app.js", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png"];
const SKIP = { "ngrok-skip-browser-warning": "1" };

function isNgrokWarning(text) {
  return /ERR_NGROK|You are about to visit/i.test(text || "");
}

async function fetchShell(pathOrReq) {
  const req = (typeof pathOrReq === "string")
    ? new Request(pathOrReq, { headers: SKIP })
    : pathOrReq;
  const headers = new Headers(req.headers || undefined);
  headers.set("ngrok-skip-browser-warning", "1");
  return fetch(req, { headers });
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const c = await caches.open(CACHE);
    for (const path of SHELL) {
      try {
        const resp = await fetchShell(path);
        if (!resp.ok) continue;
        const copy = resp.clone();
        const text = await copy.text();
        if (isNgrokWarning(text)) continue;
        await c.put(path, new Response(text, { status: resp.status, statusText: resp.statusText, headers: resp.headers }));
      } catch (e) { /* keep going; other shell files may still cache */ }
    }
    await self.skipWaiting();
  })());
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET") return;
  if (url.pathname.startsWith("/api/")) return;
  event.respondWith((async () => {
    try {
      const resp = await fetchShell(event.request);
      if (SHELL.includes(url.pathname) || url.pathname === "/") {
        const copy = resp.clone();
        const text = await copy.text();
        if (isNgrokWarning(text)) {
          return (await caches.match(event.request)) || (await caches.match("/")) || resp;
        }
        if (resp.ok && SHELL.includes(url.pathname)) {
          const cached = new Response(text, { status: resp.status, statusText: resp.statusText, headers: resp.headers });
          const c = await caches.open(CACHE);
          await c.put(event.request, cached);
        }
      }
      return resp;
    } catch (e) {
      return (await caches.match(event.request)) || (await caches.match("/"));
    }
  })());
});
