"use strict";

const DB_NAME = "pdv";
const DB_VERSION = 2;
const QUEUE_STORE = "sync_queue";
const API_BASE = "/api/v1/pdv";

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
});
