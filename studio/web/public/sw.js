/* EDOPro Custom Studio Web Service Worker (Wave 4.2) */

const CACHE_PREFIX = "edopro-studio-web-";
const CACHE_NAME = "edopro-studio-web-v1";

const PRECACHE_PATHS = [
  "./",
  "./index.html",
  "./manifest.webmanifest",
  "./runtime/studio_pkg.zip",
  "./runtime/ocgcore.wasm",
  "./runtime/ocgcore.mjs",
  "./assets/official/cards-web.cdb.gz",
  "./assets/official/lua-core.zip",
  "./assets/official/web-assets-manifest.json",
];

// External hosts that must always go directly to the network (OAuth, GitHub API,
// card artwork CDN, Cloudflare edge proxy / relay, Pyodide CDN).
const NEVER_INTERCEPT_HOSTS = new Set([
  "api.github.com",
  "github.com",
  "raw.githubusercontent.com",
  "objects.githubusercontent.com",
  "release-assets.githubusercontent.com",
  "images.ygoprodeck.com",
]);

function getScopeInfo() {
  const scopeUrl = new URL(self.registration.scope);
  const scopePath = scopeUrl.pathname.endsWith("/")
    ? scopeUrl.pathname
    : `${scopeUrl.pathname}/`;
  const trimmedScopePath =
    scopePath.length > 1 ? scopePath.slice(0, -1) : scopePath;
  return { scopeUrl, scopePath, trimmedScopePath };
}

function isCacheableResponse(response) {
  return Boolean(
    response &&
      response.ok &&
      response.status === 200 &&
      response.type === "basic"
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE_NAME);
      const { scopeUrl } = getScopeInfo();
      await Promise.allSettled(
        PRECACHE_PATHS.map(async (relPath) => {
          const targetUrl = new URL(relPath, scopeUrl).href;
          const response = await fetch(
            new Request(targetUrl, { cache: "no-cache" })
          );
          if (isCacheableResponse(response)) {
            await cache.put(targetUrl, response);
          }
        })
      );
      await self.skipWaiting();
    })()
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      );
      await self.clients.claim();
    })()
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    void self.skipWaiting();
  }
});

async function handleNetworkFirst(request, scopeUrl) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const networkResponse = await fetch(request);
    if (isCacheableResponse(networkResponse)) {
      await cache.put(request, networkResponse.clone());
    }
    return networkResponse;
  } catch (_err) {
    const cached =
      (await cache.match(request)) ||
      (await cache.match(new URL("./index.html", scopeUrl).href)) ||
      (await cache.match(new URL("./", scopeUrl).href));
    if (cached) {
      return cached;
    }
    return new Response("Offline", {
      status: 503,
      statusText: "Service Unavailable",
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

async function handleCacheFirst(request, event, revalidateInBackground) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);

  const networkFetch = fetch(request)
    .then(async (networkResponse) => {
      if (isCacheableResponse(networkResponse)) {
        await cache.put(request, networkResponse.clone());
      }
      return networkResponse;
    })
    .catch(() => null);

  if (cached) {
    if (revalidateInBackground) {
      event.waitUntil(networkFetch);
    }
    return cached;
  }

  const networkResponse = await networkFetch;
  if (networkResponse) {
    return networkResponse;
  }

  return new Response("Offline", {
    status: 503,
    statusText: "Service Unavailable",
    headers: { "Content-Type": "text/plain; charset=utf-8" },
  });
}

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Only handle idempotent GET requests; ignore WebSocket upgrades & Range requests.
  if (request.method !== "GET") {
    return;
  }
  const upgradeHeader = request.headers.get("upgrade");
  if (upgradeHeader && upgradeHeader.toLowerCase() === "websocket") {
    return;
  }
  if (request.headers.has("range")) {
    return;
  }

  let url;
  try {
    url = new URL(request.url);
  } catch (_err) {
    return;
  }

  // Never intercept non-HTTP(S) schemes (ws:, wss:, blob:, data:, chrome-extension:).
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    return;
  }

  // Never intercept cross-origin APIs (api.github.com, github.com, edgeProxyUrl,
  // images.ygoprodeck.com, Pyodide CDN, etc.).
  if (url.origin !== self.location.origin) {
    return;
  }
  if (NEVER_INTERCEPT_HOSTS.has(url.hostname)) {
    return;
  }

  const { scopeUrl, scopePath, trimmedScopePath } = getScopeInfo();
  const inScope =
    url.pathname.startsWith(scopePath) || url.pathname === trimmedScopePath;
  if (!inScope) {
    return;
  }

  const relPath = url.pathname.startsWith(scopePath)
    ? url.pathname.slice(scopePath.length)
    : "";

  // Never intercept local backend API routes or edge-proxy / room relay paths.
  if (
    relPath.startsWith("api/") ||
    relPath === "proxy" ||
    relPath.startsWith("proxy/") ||
    relPath.startsWith("room/")
  ) {
    return;
  }

  const isNavigation =
    request.mode === "navigate" ||
    request.destination === "document" ||
    relPath === "" ||
    relPath === "index.html" ||
    relPath.endsWith(".html");

  if (isNavigation) {
    event.respondWith(handleNetworkFirst(request, scopeUrl));
    return;
  }

  // Hashed Vite chunks under ./assets/* (excluding ./assets/official/*) are immutable.
  const isHashedViteAsset =
    relPath.startsWith("assets/") && !relPath.startsWith("assets/official/");
  if (isHashedViteAsset) {
    event.respondWith(handleCacheFirst(request, event, false));
    return;
  }

  // Runtime bundles (./runtime/*), official assets (./assets/official/*), and manifest
  // use cache-first with background revalidation so updates land cleanly.
  const isRuntimeOrOfficial =
    relPath.startsWith("runtime/") ||
    relPath.startsWith("assets/official/") ||
    relPath === "manifest.webmanifest";
  if (isRuntimeOrOfficial) {
    event.respondWith(handleCacheFirst(request, event, true));
    return;
  }

  event.respondWith(handleCacheFirst(request, event, true));
});
