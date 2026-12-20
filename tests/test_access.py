"""Check the install and sharing assets through the local ASGI app."""

import struct
import unittest
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from fastapi.testclient import TestClient

from main import app

dashboard = "https://testserver/app/"
manifest_url = urljoin(dashboard, "manifest.webmanifest")


class AssetLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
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
        for field in ("id", "start_url", "scope"):
            with self.subTest(field=field):
                self.assertEqual(urljoin(manifest_url, manifest[field]), dashboard)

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
