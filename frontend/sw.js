"use strict";
const root = new URL(self.registration.scope);
const asset = (file) => new URL(file, root).href;
const version = "2.10.0";
const cacheName = "paani-layout-" + version;
const html = asset("index.html");
// Only the legacy /app/ host can sleep. Pages already serves these files independently.
const useLayout = root.pathname === "/app/";
const layout = new Set([
  ...["style.css", "comparison.js", "script.js", "access.js", "alerts.js",
      "village.webp", "drop.svg", "PAANI-QR.png"].map((name) => asset(name + "?v=" + version)),
  ...["dm-sans.woff2", "manifest.webmanifest", "icon-192.png", "apple-touch-icon.png"].map(asset),
]);

async function saveLayout() {
  // Verify the dashboard before caching it. Never store a provider startup page.
  const page = await fetch(html, { cache: "reload" });
  const markup = await page.clone().text();
  if (!page.ok || !markup.includes('id="report-form"') ||
      !markup.includes('script.js?v=' + version + '"')) return;
  const cache = await caches.open(cacheName);
  await Promise.all([...layout].map(async (url) => {
    const response = await fetch(url, { cache: "reload" });
    if (!response.ok || response.headers.get("content-type")?.includes("text/html"))
      throw Error("Dashboard asset unavailable");
    await cache.put(url, response);
  }));
  // Make the layout available only when every dependent file is present.
  await cache.put(html, page);
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    // Blocked or full storage must not disable device alerts.
    if (useLayout) await saveLayout().catch(() => {});
    await self.skipWaiting();
  })());
});
self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    await self.clients.claim();
    if (useLayout) {
      const keys = await caches.keys();
      await Promise.all(keys.filter((key) => key.startsWith("paani-layout-") && key !== cacheName)
        .map((key) => caches.delete(key)));
    }
  })());
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  const dashboard = request.mode === "navigate" && url.origin === root.origin &&
    [root.pathname, root.pathname + "index.html"].includes(url.pathname);
  // Every API call (including forecasts), admin page and write stays on the network.
  if (!dashboard && !(useLayout && layout.has(url.href))) return;
  event.respondWith((async () => {
    if (useLayout) {
      const stored = await caches.match(dashboard ? html : url.href, { cacheName }).catch(() => null);
      if (stored) return stored;
    }
    if (!dashboard) return fetch(request);
    return fetch(request).catch(
      () =>
        new Response(
          `<!doctype html><html lang="en"><meta charset="utf-8">
          <meta name="viewport" content="width=device-width, initial-scale=1">
          <title>PAANI · Check your connection</title>
          <style>body{background:#f2f8fd;color:#102d54;font:1rem/1.6 system-ui;margin:12vh auto;padding:24px;max-width:28rem}
          h1{letter-spacing:-.04em}a{display:inline-block;padding:12px 18px;border-radius:12px;background:#ffeb64;color:inherit;font-weight:700}</style>
          <h1>PAANI</h1><p>Connect to the internet to check the latest water reports.</p>
          <p lang="te">తాజా నీటి సరఫరా వివరాల కోసం ఇంటర్నెట్‌కు కనెక్ట్ అవ్వండి.</p>
          <a href="">Try again · <span lang="te">మళ్లీ ప్రయత్నించండి</span></a></html>`,
          { headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } },
        ),
    );
  })());
});

self.addEventListener("push", (event) => {
  const data = event.data.json();
  const te = data.language === "te";
  const title = data.test
    ? te ? "PAANI · పరీక్ష అలర్ట్" : "PAANI · Test alert"
    : te ? data.name + "లో నీరు వచ్చినట్లు సమాచారం" : "Water reported in " + data.name;
  const body = data.test
    ? te ? "అలర్ట్‌లు పనిచేస్తున్నాయి. ఇది పరీక్ష మాత్రమే." : "Alerts work on this device. This is only a test."
    : te
      ? "స్థానికుల ప్రకారం " + data.time + " ISTకి నీరు రావడం మొదలైంది. మీ కుళాయి చూడండి."
      : "A resident reported water starting at " + data.time + " IST. Check your tap.";
  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      lang: te ? "te" : "en-IN",
      icon: asset("icon-192.png"),
      tag: data.test ? "paani-test" : "paani-water-" + data.report_id,
      data: { locality: data.locality_id },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(root.href);
  const id = event.notification.data?.locality;
  if (Number.isSafeInteger(id) && id > 0) target.searchParams.set("locality", String(id));
  // Open the resident view in the correct area without replacing a report in progress.
  event.waitUntil(self.clients.openWindow(target.href));
});
