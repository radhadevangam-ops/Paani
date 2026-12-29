"""Check the install and sharing assets through the local ASGI app."""

import struct
import unittest
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from fastapi.testclient import TestClient

from backend.guard import DASHBOARD_ORIGIN
from main import app

dashboard = "https://testserver/app/"
manifest_url = urljoin(dashboard, "manifest.webmanifest")


class AssetLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()
        self.controls = {}

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag in ("button", "input") and "id" in fields:
            self.controls[fields["id"]] = fields
        if tag == "link":
            roles = (fields.get("rel") or "").lower().split()
        elif tag in ("a", "img"):
            roles = ["resource"]
        else:
            return
        target = fields.get("src" if tag == "img" else "href")
        if target:
            url = urlsplit(urljoin(dashboard, target))._replace(query="", fragment="")
            self.links.update((role, url.geturl()) for role in roles)


class AccessTests(unittest.TestCase):
    def setUp(self):
        storage = patch("backend.store.connect", side_effect=AssertionError("used storage"))
        storage.start()
        self.addCleanup(storage.stop)
        self.client = TestClient(app, base_url="https://testserver")
        self.addCleanup(self.client.close)

    def get_asset(self, url, media_type):
        self.assertEqual(urlsplit(url).netloc, "testserver")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        self.assertEqual(response.headers["content-type"].partition(";")[0], media_type, url)
        return response

    def png_size(self, url):
        data = self.get_asset(url, "image/png").content
        self.assertEqual(data[:16], b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", url)
        return struct.unpack_from(">II", data, 16)

    def manifest(self):
        return self.get_asset(manifest_url, "application/manifest+json").json()

    def test_dashboard_links_to_install_and_sharing_assets(self):
        parser = AssetLinks()
        parser.feed(self.get_asset(dashboard, "text/html").text)
        self.assertIn(("manifest", manifest_url), parser.links)
        self.assertIn(("apple-touch-icon", urljoin(dashboard, "apple-touch-icon.png")), parser.links)
        self.assertIn(("resource", urljoin(dashboard, "PAANI-QR.png")), parser.links)

    def test_standalone_launch_uses_clean_dashboard_url(self):
        manifest = self.manifest()
        self.assertEqual(manifest["display"], "standalone")
        for base in (dashboard, DASHBOARD_ORIGIN + "/Paani/frontend/"):
            for field in ("id", "start_url", "scope"):
                with self.subTest(base=base, field=field):
                    url = urljoin(base, "manifest.webmanifest")
                    self.assertEqual(urljoin(url, manifest[field]), base)

    def test_resident_controls_and_comparison_default(self):
        page = self.get_asset(dashboard, "text/html").text
        top, rest = page.split('<div id="dashboard"', 1)
        main, footer = rest.split("<footer>", 1)
        footer = footer.split("</footer>", 1)[0]
        self.assertIn('id="open-alerts"', top)
        self.assertEqual(page.count('id="show-qr"'), 1)
        self.assertIn('id="show-qr"', footer)
        self.assertIn('id="share-dialog"', rest)
        parser = AssetLinks()
        parser.feed(main)
        toggle = parser.controls["estimate-first"]
        self.assertEqual(toggle["type"], "checkbox")
        self.assertNotIn("checked", toggle)

    def test_shared_address_and_cached_layout_match_the_release(self):
        page = self.get_asset(dashboard, "text/html").text
        self.assertIn(f'id="resident-link" href="{DASHBOARD_ORIGIN}/Paani/"', page)
        worker = self.client.get("/app/sw.js").text
        self.assertIn(f'const version = "{app.version}"', worker)
        for asset in ("script.js", "access.js", "comparison.js", "alerts.js",
                      "style.css", "village.webp", "drop.svg", "PAANI-QR.png"):
            self.assertIn(f'{asset}?v={app.version}"', page)
            self.assertIn(f'"{asset}"', worker)

    def test_static_site_can_read_health_and_simulate_without_credentials(self):
        headers = {"Origin": DASHBOARD_ORIGIN}
        responses = [
            self.client.get("/health", headers=headers),
            self.client.post("/demo/replay", headers=headers, json={"reports": []}),
            self.client.post("/reports", headers=headers, json={}),
        ]
        self.assertEqual([r.status_code for r in responses], [200, 200, 422])
        for r in responses:
            self.assertEqual(r.headers["access-control-allow-origin"], DASHBOARD_ORIGIN)
            self.assertNotIn("access-control-allow-credentials", r.headers)
        foreign = self.client.get("/health", headers={"Origin": DASHBOARD_ORIGIN + ".example"})
        self.assertNotIn("access-control-allow-origin", foreign.headers)

    def test_preflight_only_for_public_routes_and_headers(self):
        def preflight(path, method="POST", header="content-type"):
            return self.client.options(path, headers={
                "Origin": DASHBOARD_ORIGIN,
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": header,
            })

        for path in ("/reports", "/reports/7/undo", "/localities/1/estimates", "/visits",
                     "/demo/replay", "/push/subscribe", "/push/status", "/push/unsubscribe",
                     "/push/test"):
            response = preflight(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers["access-control-allow-origin"], DASHBOARD_ORIGIN)
        for path in ("/health", "/localities", "/localities/1/overview", "/visits", "/push/key"):
            self.assertEqual(preflight(path, "GET").status_code, 200)
        for path, method in (("/localities", "POST"), ("/admin/1/reports", "GET"),
                             ("/admin/1/locality", "PATCH"), ("/app/admin.html", "GET")):
            self.assertNotIn("access-control-allow-origin", preflight(path, method).headers)
        self.assertEqual(preflight("/reports", header="x-admin-key").status_code, 400)

    def test_manifest_icons_match_served_pngs(self):
        served = set()
        for icon in self.manifest()["icons"]:
            if icon.get("type") == "image/svg+xml":
                continue
            with self.subTest(src=icon["src"]):
                width, height = self.png_size(urljoin(manifest_url, icon["src"]))
                size = f"{width}x{height}"
                self.assertIn(size, icon["sizes"].split())
                for purpose in icon.get("purpose", "any").split():
                    served.add((purpose, size))
        self.assertIn(("any", "192x192"), served)
        self.assertIn(("any", "512x512"), served)
        self.assertIn(("maskable", "512x512"), served)

    def test_apple_icon_and_qr_dimensions(self):
        self.assertEqual(self.png_size(urljoin(dashboard, "apple-touch-icon.png")), (180, 180))
        width, height = self.png_size(urljoin(dashboard, "PAANI-QR.png"))
        self.assertEqual(width, height)
        self.assertGreaterEqual(width, 900)
