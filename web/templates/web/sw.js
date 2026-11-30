// RipRaptor's service worker (web/android_app.py). It is registered only when the site is opened as an app
// (install.js), answers page loads only and always asks the network first. It keeps one thing, the offline page:
// shown when the network fails, or when the server answers with an error. A page that is not found is handed on
// with its own words, as found: the Android app treats a 404, a server error or no page offline as a crash.
// It also shows the alerts sent as push notifications (catalogue/push.py) and opens the page a tapped one names;
// for those it is registered in a browser too, when its owner turns them on (push.js).
// Build: {{ build }}
const CACHE = "ripraptor-offline-v1";
const OFFLINE = "{{ offline_url }}";

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.add(new Request(OFFLINE, { cache: "reload" })))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    // The browser starts fetching the page while this worker wakes, so the worker adds no wait to a page load.
    if (self.registration.navigationPreload) await self.registration.navigationPreload.enable();
    const keys = await caches.keys();
    await Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)));
    await self.clients.claim();
  })());
});

// An alert as a notification: its title, a line under it, and the page it opens when tapped. A push with nothing
// the worker can read still shows something, as the browser requires of every push.
self.addEventListener("push", (event) => {
  let news = {};
  try { news = event.data ? event.data.json() : {}; } catch (error) { news = {}; }
  event.waitUntil(self.registration.showNotification(news.title || "{{ site_name }}", {
    body: news.body || "", icon: "{{ icon }}", data: { url: news.url || "/" }, tag: news.url || "alert",
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || "/", self.location.origin);
  if (url.origin !== self.location.origin) return;   // only ever one of the site's own pages
  event.waitUntil(self.clients.openWindow(url.href));
});

const offlinePage = async () => (await caches.match(OFFLINE)) || Response.error();

self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith((async () => {
    try {
      const response = (await event.preloadResponse) || (await fetch(event.request));
      if (response.status === 404) {
        return new Response(response.body, { status: 200, statusText: "OK", headers: response.headers });
      }
      if (response.status >= 500) return offlinePage();
      return response;
    } catch (error) {
      return offlinePage();
    }
  })());
});
