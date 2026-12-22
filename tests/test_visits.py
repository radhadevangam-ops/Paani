"""Optional visit-counter integration tests for the disposable local paani_test DB."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend import store
from backend.guard import DASHBOARD_ORIGIN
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
        self.assertNotIn("set-cookie", response.headers)
        data = response.json()
        self.assertEqual(set(data), {"total_visits", "started_at"})
        return data

    def prime(self, client):
        response = client.get("/visits?open=1")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("set-cookie", response.headers)
        data = response.json()
        self.assertEqual(set(data), {"total_visits", "started_at", "token"})
        self.assertIsInstance(data["token"], str)
        self.assertTrue(data["token"])
        return data["token"]

    def confirm(self, client, token):
        response = client.post("/visits", json={"token": token})
        self.assertTrue(response.is_success, response.text)
        self.assertNotIn("set-cookie", response.headers)

    def test_reads_and_demo_do_not_count(self):
        client = self.browser()
        for path in ("/app/?demo=1", "/health", "/visits"):
            self.assertEqual(client.get(path).status_code, 200)
        response = client.post("/demo/replay", json={"reports": []})
        self.assertEqual(response.status_code, 200, response.text)
        self.prime(client)
        self.assertEqual(self.stats(), self.before)

    def test_each_immediate_reload_counts_despite_legacy_cookie(self):
        client = self.browser()
        client.cookies.set("paani_visit", "active", path="/visits")
        tokens = set()
        for i in range(1, 4):
            token = self.prime(client)
            self.assertNotIn(token, tokens)
            tokens.add(token)
            self.confirm(client, token)
            self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + i)

    def test_schema_reinstall_preserves_count_and_start(self):
        client = self.browser()
        self.confirm(client, self.prime(client))
        counted = self.stats()
        self.assertEqual(counted["total_visits"], self.before["total_visits"] + 1)
        self.assertIsNotNone(counted["started_at"])
        with store.connect() as db:
            db.execute(schema.read_text(), prepare=False)
        self.assertEqual(self.stats(), counted)

    def test_two_browsers_count_independently(self):
        for client in (self.browser(), self.browser()):
            self.confirm(client, self.prime(client))
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 2)

    def test_static_dashboard_obeys_privacy_and_single_use_rules(self):
        client = self.browser()
        client.headers.update({"Origin": DASHBOARD_ORIGIN, "Sec-Fetch-Site": "cross-site"})
        token = self.prime(client)
        self.confirm(client, token)
        self.confirm(client, token)
        for signal in ("DNT", "Sec-GPC"):
            response = client.get("/visits?open=1", headers={signal: "1"})
            self.assertNotIn("token", response.json())
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 1)

    def test_two_tabs_in_one_browser_count_independently(self):
        client = self.browser()
        with ThreadPoolExecutor(max_workers=2) as pool:
            tokens = list(pool.map(self.prime, [client, client]))
            self.assertNotEqual(*tokens)
            list(pool.map(self.confirm, [client, client], tokens))
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 2)

    def test_one_token_can_only_count_once_even_on_concurrent_replay(self):
        client = self.browser()
        payload = {"token": self.prime(client)}
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: client.post("/visits", json=payload), range(2)))
        self.assertTrue(any(r.is_success for r in replies))
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 1)
        client.post("/visits", json=payload)
        self.assertEqual(self.stats()["total_visits"], self.before["total_visits"] + 1)

    def test_expired_confirmation_is_ignored(self):
        client = self.browser()
        token = self.prime(client)
        with patch("backend.visits.monotonic", return_value=float("inf")):
            client.post("/visits", json={"token": token})
        self.assertEqual(self.stats(), self.before)

    def test_missing_or_unissued_token_does_not_count(self):
        client = self.browser()
        for payload in ({}, {"token": "x" * 32}):
            with self.subTest(payload=payload):
                client.post("/visits", json=payload)
                self.assertEqual(self.stats(), self.before)

    def test_ineligible_requests_get_no_token_and_cannot_confirm(self):
        for headers in (
            {"User-Agent": "Googlebot/2.1"},
            {"DNT": "1"},
            {"Sec-GPC": "1"},
            {"Sec-Purpose": "prefetch"},
            {"Origin": "https://other.example", "Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(headers=headers):
                client = self.browser()
                response = client.get("/visits?open=1", headers=headers)
                if response.is_success:
                    self.assertFalse(response.json().get("token"))
                token = self.prime(client)
                client.post("/visits", json={"token": token}, headers=headers)
                self.assertEqual(self.stats(), self.before)

    def test_foreign_origin_cannot_confirm_even_without_cross_site_hint(self):
        client = self.browser()
        token = self.prime(client)
        client.post("/visits", json={"token": token}, headers={"Origin": "https://other.example"})
        self.assertEqual(self.stats(), self.before)

    def test_totals_and_dates_cannot_be_supplied(self):
        client = self.browser()
        for fields in ({"total_visits": 100}, {"started_at": "2026-11-01"}):
            with self.subTest(fields=fields):
                payload = {"token": self.prime(client), **fields}
                response = client.post("/visits", json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.stats(), self.before)
