"use strict";

const DB_NAME = "pdv";
const DB_VERSION = 2;
const QUEUE_STORE = "sync_queue";
const API_BASE = "/api/v1/pdv";
const SHELL_PATH = "/reservas/pdv";
const SHELL_CACHE = "pdv-shell-v1";

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains("catalog")) db.createObjectStore("catalog");
      if (!db.objectStoreNames.contains(QUEUE_STORE)) db.createObjectStore(QUEUE_STORE, { keyPath: "id" });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
    req.onblocked = () => reject(new Error("IndexedDB upgrade blocked"));
  });
}

async function queueAll() {
  const db = await openDb();
  return await new Promise((resolve, reject) => {
    const req = db.transaction(QUEUE_STORE).objectStore(QUEUE_STORE).getAll();
    req.onsuccess = () => resolve((req.result || []).sort((a, b) => (a.enqueued_at || 0) - (b.enqueued_at || 0)));
    req.onerror = () => reject(req.error);
  });
}

async function queueDelete(id) {
  const db = await openDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(QUEUE_STORE, "readwrite");
    tx.objectStore(QUEUE_STORE).delete(id);
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
}

async function notifyClients(type) {
  const clientsList = await clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of clientsList) client.postMessage({ type });
}

async function drainQueue() {
  const jobs = await queueAll();
  for (const job of jobs) {
    let response;
    try {
      response = await fetch(API_BASE + job.path, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(job.payload),
      });
    } catch {
      break;
    }

    if (!response.ok && ![400, 409].includes(response.status)) break;
    await queueDelete(job.id);
    await notifyClients("PDV_QUEUE_CHANGED");
  }
}

async function cacheShell(request = null) {
  const req = request || new Request(SHELL_PATH, { credentials: "include" });
  const response = await fetch(req);
  if (response.ok && response.headers.get("content-type")?.includes("text/html")) {
    const cache = await caches.open(SHELL_CACHE);
    await cache.put(SHELL_PATH, response.clone());
  }
  return response;
}

async function navigationFallback(request) {
  try {
    return await cacheShell(request);
  } catch {
    const cached = await caches.match(SHELL_PATH);
    if (cached) return cached;
    return new Response("PDV indisponível offline. Abra o PDV uma vez online antes de usar o modo offline.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(clients.claim());
});

self.addEventListener("sync", (event) => {
  if (event.tag === "pdv-sale-sync") event.waitUntil(drainQueue());
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "PDV_QUEUE_DRAIN") event.waitUntil(drainQueue());
  if (event.data?.type === "PDV_CACHE_SHELL") event.waitUntil(cacheShell());
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.mode === "navigate" && url.origin === location.origin && url.pathname === SHELL_PATH) {
    event.respondWith(navigationFallback(event.request));
  }
});
