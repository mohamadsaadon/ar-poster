const CACHE_NAME = "ar-poster-shell-v4";
const CORE_ASSETS = [
  "./",
  "./index.html",
  "./posters.json",
  "./targets.mind",
  "./assets/components/cpu.png",
  "./assets/components/ram.png",
  "./assets/components/rom.png",
  "./assets/components/motherboard.png",
  "./assets/components/ssd.png",
  "./firebase-config.js",
  "./scanner.html",
  "./scanner-build/inferencejs.bundle.js",
  "./manifest.json",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/icon-maskable-192.png",
  "./icons/icon-maskable-512.png"
];
const CORE_PATHS = new Set(
  CORE_ASSETS.map((asset) => new URL(asset, self.registration.scope).pathname)
);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(CORE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((cacheNames) => Promise.all(
        cacheNames
          .filter((cacheName) => cacheName.startsWith("ar-poster-shell-") && cacheName !== CACHE_NAME)
          .map((cacheName) => caches.delete(cacheName))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  const isPosterTargetFile = url.pathname.toLowerCase().endsWith(".mind");
  if (
    request.method !== "GET" ||
    url.origin !== self.location.origin ||
    (!CORE_PATHS.has(url.pathname) && !isPosterTargetFile)
  ) {
    return;
  }

  event.respondWith(
    (async () => {
      let response;
      try {
        response = await fetch(request, { cache: "no-cache" });
      } catch (error) {
        const cachedResponse = await caches.match(request);
        if (cachedResponse) return cachedResponse;
        throw error;
      }

      if (response.ok) {
        try {
          const cache = await caches.open(CACHE_NAME);
          await cache.put(request, response.clone());
        } catch (error) {
          console.error("تعذر تحديث نسخة الملفات المخزنة:", error);
        }
      }
      return response;
    })()
  );
});
