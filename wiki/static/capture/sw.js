// The capture app's service worker: keeps the app's own page and files on the
// phone so it opens with no network. It never touches uploads or anything
// else on the wiki. Served as /capture/sw.js.
"use strict";
const CACHE = "wiki-capture-v2";
const SHELL = [
  "/capture",
  "/static/app.css",
  "/static/theme.js",
  "/static/wiki.css",
  "/static/scale.js",
  "/static/capture/capture.css",
  "/static/capture/cookbook.js",
  "/static/capture/queue.js",
  "/static/capture/app.js",
  "/static/capture/manifest.webmanifest",
  "/static/capture/icon-192.png",
  "/static/capture/icon-180.png",
];

async function store(cache, path) {
  // redirect: "error" so the login page is never saved in place of the app.
  const res = await fetch(new Request(path, { redirect: "error", cache: "reload", credentials: "same-origin" }));
  if (!res.ok) throw new Error(path + " answered " + res.status);
  await cache.put(path, res);
}

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => Promise.all(SHELL.map((p) => store(cache, p))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((n) => n.startsWith("wiki-capture-") && n !== CACHE).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});

function timeout(ms) { return new Promise((_, reject) => setTimeout(() => reject(new Error("slow")), ms)); }

// The network first, so a new version of the app is picked up at once; the
// saved copy when the wiki does not answer within a few seconds.
async function fresh(request, path) {
  const cache = await caches.open(CACHE);
  try {
    const res = await Promise.race([fetch(request), timeout(4000)]);
    if (res.ok) { cache.put(path, res.clone()); return res; }
    if (res.type === "opaqueredirect" || res.status < 500) return res;   // e.g. on to the login page
    throw new Error("server error");
  } catch (e) {
    const saved = await cache.match(path);
    if (saved) return saved;
    return new Response("The wiki cannot be reached and this phone has no saved copy of the capture app.",
      { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  }
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (!SHELL.includes(url.pathname)) return;
  event.respondWith(fresh(event.request, url.pathname));
});
