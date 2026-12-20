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
