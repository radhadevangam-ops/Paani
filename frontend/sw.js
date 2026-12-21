"use strict";
// Keep all API requests, reports and forecasts on the network. A failed launch
// should never present a cached water prediction as current.
self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET" || request.mode !== "navigate") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || !["/app/", "/app/index.html"].includes(url.pathname))
    return;
  event.respondWith(
    fetch(request).catch(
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
    ),
  );
});

// Replace the previous navigation-only worker even if a dashboard tab is still open.
self.addEventListener("install", (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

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
      icon: "/app/icon-192.png",
      tag: data.test ? "paani-test" : "paani-water-" + data.report_id,
      data: { locality: data.locality_id },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL("/app/", self.location.origin);
  const id = event.notification.data?.locality;
  if (Number.isSafeInteger(id) && id > 0) target.searchParams.set("locality", String(id));
  // Open the resident view in the correct area without replacing a report in progress.
  event.waitUntil(self.clients.openWindow(target.href));
});
