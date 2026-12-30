/* Keep the installed shell together, and retain a small public forecast
 * cache for offline launches. Cross-origin requests are refused independently
 * of the page's CSP so the app never hands a third party a phone's IP or
 * coordinates. */
'use strict';

const VERSION = '__SHELL_VERSION__';
const BUILD = __BUILD_VERSION__;
const worker = /** @type {ServiceWorkerGlobalScope} */ (/** @type {unknown} */ (self));
const SCOPE = new URL(worker.registration.scope).pathname;
const OWNER = 'cm-weather:' + SCOPE + ':';
const SHELL = OWNER + VERSION + '-' + BUILD + '-shell';
const DATA = OWNER + 'forecast';
const ART = OWNER + 'scenes-v3';
const ART_PATH = SCOPE + 'scenes/v3/';
const RETIRED_SCENE = ART_PATH + 'winter-overcast.webp';
const LEGACY = /^yw-[0-9a-f]{12}-(shell|data)$/;
const DATA_PATHS = ['api/weather', 'api/cities'].map((path) => SCOPE + path);
const CORE = ['', 'app.js', 'clouds.avif', 'config.js', 'manifest.webmanifest',
  'manifest.webmanifest?lang=en', 'icons/icon-192.png'].map((path) => SCOPE + path);

/** @param {Response | undefined} response @returns {response is Response} */
const cacheable = (response) => !!response?.ok
  && !/\bno-store\b/i.test(response.headers.get('cache-control') || '');

worker.addEventListener('install', (event) => {
  // An old window must keep its old HTML and JS together. Let the waiting
  // worker activate after those windows close instead of claiming them here.
  event.waitUntil(caches.open(SHELL).then((cache) =>
    cache.addAll(CORE.map((path) => new Request(path, { cache: 'reload' })))));
});

/** @param {Cache} cache @param {Request} request @param {Response} response */
async function remember(cache, request, response, limit = 8) {
  await cache.put(request, response);
  const keys = await cache.keys();
  await Promise.all(keys.slice(0, -limit).map((key) => cache.delete(key)));
}

/** @param {Request} request */
async function sceneResponse(request) {
  const cache = await caches.open(ART);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (cacheable(response) && response.headers.get('content-type') === 'image/webp') {
    await remember(cache, request, response.clone(), 20).catch(() => {});
  }
  return response;
}

/** @param {string} name */
async function adoptLegacy(name) {
  const legacy = await caches.open(name);
  const target = await caches.open(DATA);
  for (const request of await legacy.keys()) {
    const url = new URL(request.url);
    if (url.origin !== self.location.origin || !DATA_PATHS.includes(url.pathname)) continue;
    const response = await legacy.match(request);
    if (cacheable(response) && !await target.match(request)) {
      await remember(target, request, response);
    }
  }
}

worker.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    // Legacy names all belonged to Weather. Preserve public data before
    // removing that cache format so an update can start offline.
    for (const name of names.filter((name) => LEGACY.test(name) && name.endsWith('-data'))) {
      await adoptLegacy(name);
    }
    await Promise.all(names.filter((name) => LEGACY.test(name)
      || (name.startsWith(OWNER) && name !== SHELL && name !== DATA && name !== ART))
      .map((name) => caches.delete(name)));
    if (names.includes(ART)) {
      await (await caches.open(ART)).delete(RETIRED_SCENE);
    }
    await worker.clients.claim();
  })());
});

worker.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  if (url.origin !== self.location.origin) {
    event.respondWith(new Response('blocked: cross-origin request', {
      status: 403, statusText: 'Forbidden by service worker',
    }));
    return;
  }
  if (request.method !== 'GET' || request.cache === 'no-store'
      || request.headers.has('Authorization') || request.headers.has('X-Debug-Token')) return;

  if (url.pathname === RETIRED_SCENE) {
    event.respondWith(new Response(null, { status: 404 }));
    return;
  }
  if (!url.search && url.pathname.startsWith(ART_PATH)
      && /^[a-z-]+\.webp$/.test(url.pathname.slice(ART_PATH.length))) {
    event.respondWith(sceneResponse(request));
    return;
  }

  if (DATA_PATHS.includes(url.pathname)) {
    const pending = fetch(request);
    event.waitUntil(pending.then(async (response) => {
      if (!cacheable(response)) return;
      const copy = response.clone();
      await remember(await caches.open(DATA), request, copy);
    }).catch(() => {}));
    event.respondWith(pending.catch(async () => {
      const cached = await (await caches.open(DATA)).match(request);
      if (cached && !request.headers.has('X-Weather-Refresh')) return cached;
      return new Response(JSON.stringify({
        health: { status: 'down', warnings: ['Нет сети и нет кэша'] },
      }), { status: 503, headers: { 'Content-Type': 'application/json', 'X-Weather-Offline': '1' } });
    }));
    return;
  }

  const key = shellKey(url);
  if (CORE.includes(key)) {
    event.respondWith(caches.open(SHELL).then(async (cache) =>
      await cache.match(key) || fetch(request)));
  }
});

/** @param {URL} url */
function shellKey(url) {
  if (url.pathname === SCOPE + 'index.html') return SCOPE;
  if (url.pathname === SCOPE + 'manifest.webmanifest' && url.searchParams.get('lang') === 'en') {
    return url.pathname + '?lang=en';
  }
  return url.pathname;
}
