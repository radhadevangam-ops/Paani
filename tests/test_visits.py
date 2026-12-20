"""Optional visit-counter integration tests for the disposable local paani_test DB."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend import store
from main import app

dsn = os.getenv("PAANI_TEST_DSN")
schema = Path(__file__).resolve().parents[1] / "schema.sql"
origin = "https://testserver"


@unittest.skipUnless(dsn, "Set PAANI_TEST_DSN for the disposable local database")
class VisitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings = conninfo_to_dict(dsn)
        if (
            settings.get("host") != "127.0.0.1"
            or settings.get("dbname") != "paani_test"
            or "hostaddr" in settings
            or "service" in settings
        ):
            raise RuntimeError("Use a disposable paani_test database at 127.0.0.1.")
        env = patch.dict(os.environ, DATABASE_URL=dsn, PAANI_SSLMODE="disable")
        env.start()
        cls.addClassCleanup(env.stop)
        with store.connect() as db:
            db.execute(schema.read_text(), prepare=False)

    def browser(self):
        client = TestClient(app, base_url=origin, headers={
            "Origin": origin,
            "Sec-Fetch-Site": "same-origin",
            "User-Agent": "Mozilla/5.0",
        })
        self.addCleanup(client.close)
        return client

    def setUp(self):
        stack = patch.object(app, "middleware_stack", None)
        stack.start()
        self.addCleanup(stack.stop)
        self.reader = self.browser()
        self.before = self.stats()

    def stats(self):
        response = self.reader.get("/visits")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(set(data), {"total_visits", "started_at"})
        return data

    def prime(self, client):
        response = client.get("/visits?open=1")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.cookies)

    def test_reads_and_demo_do_not_count(self):
        client = self.browser()
        for path in ("/app/?demo=1", "/health", "/visits"):
            self.assertEqual(client.get(path).status_code, 200)
        response = client.post("/demo/replay", json={"reports": []})
        self.assertEqual(response.status_code, 200, response.text)
        self.prime(client)
        self.assertEqual(self.stats(), self.before)

    def test_cookie_window_and_schema_reinstall(self):
        client = self.browser()
        self.prime(client)
        response = client.post("/visits", json={})
        self.assertTrue(response.is_success, response.text)
        self.assertIn("max-age=1800", response.headers["set-cookie"].lower())
        counted = self.stats()
        self.assertEqual(counted["total_visits"], self.before["total_visits"] + 1)
        self.assertIsNotNone(counted["started_at"])
        client.post("/visits", json={})
        client.get("/visits?open=1")
        client.post("/visits", json={})
        self.assertEqual(self.stats(), counted)
        with store.connect() as db:
            db.execute(schema.read_text(), prepare=False)
        self.assertEqual(self.stats(), counted)

    def test_two_browsers_count_independently(self):
        clients = [self.browser(), self.browser()]
        for client in clients:
            self.prime(client)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for response in pool.map(lambda c: c.post("/visits", json={}), clients):
                self.assertTrue(response.is_success, response.text)
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 2)

    def test_one_confirmation_can_only_count_once(self):
        clients = [self.browser(), self.browser()]
        self.prime(clients[0])
        clients[1].cookies.update(clients[0].cookies)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda c: c.post("/visits", json={}), clients))
        self.assertTrue(all(r.is_success for r in responses))
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 1)

    def test_new_open_after_expiry(self):
        client = self.browser()
        self.prime(client)
        client.post("/visits", json={})
        client.cookies.clear()
        self.prime(client)
        client.post("/visits", json={})
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 2)

    def test_expired_confirmation_is_ignored(self):
        client = self.browser()
        self.prime(client)
        with patch("backend.visits.monotonic", return_value=float("inf")):
            client.post("/visits", json={})
        self.assertEqual(self.stats(), self.before)

    def test_missing_cookie_does_not_count(self):
        client = self.browser()
        self.prime(client)
        client.cookies.clear()
        client.post("/visits", json={})
        self.assertEqual(self.stats(), self.before)

    def test_ineligible_requests_do_not_count_even_with_cookie(self):
        for headers in (
            {"User-Agent": "Googlebot/2.1"},
            {"DNT": "1"},
            {"Sec-GPC": "1"},
            {"Origin": "https://other.example", "Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(headers=headers):
                client = self.browser()
                self.prime(client)
                client.post("/visits", json={}, headers=headers)
                self.assertEqual(self.stats(), self.before)

    def test_totals_and_dates_cannot_be_supplied(self):
        client = self.browser()
        self.prime(client)
        for payload in ({"total_visits": 100}, {"started_at": "2026-11-01"}):
            with self.subTest(payload=payload):
                response = client.post("/visits", json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.stats(), self.before)
