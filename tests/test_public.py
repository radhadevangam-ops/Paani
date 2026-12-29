"""Public HTTP checks. No resident database is opened by these tests."""

import os
import unittest
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.guard import Window
from main import app


class PublicTests(unittest.TestCase):
    def setUp(self):
        # Give each test an isolated in-memory quota, independent of test order.
        stack = patch.object(app, "middleware_stack", None)
        stack.start()
        self.addCleanup(stack.stop)
        self.client = TestClient(app)
        self.now = datetime.now(timezone.utc)
        self.report = {
            "locality_id": 1,
            "actual_arrival": (self.now - timedelta(minutes=1)).isoformat(),
        }

    def test_resident_duration_may_be_unknown(self):
        with (
            patch("backend.store.connect"),
            patch("backend.store.save_report", return_value=(7, False)) as save,
            patch("backend.alerts.notify_arrival") as notify,
        ):
            for extra in ({}, {"duration_minutes": None}, {"duration_minutes": 1}):
                r = self.client.post("/reports", json={**self.report, **extra})
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual(save.call_args.args[1].duration_minutes, extra.get("duration_minutes"))
            self.assertEqual(notify.call_count, 2)
            notify.assert_called_with(1, 7)

    def test_past_arrivals_have_no_rolling_cutoff_or_live_alerts(self):
        now = datetime.fromisoformat("2026-12-24T00:05:00+05:30")
        with (
            patch("backend.main.datetime") as clock,
            patch("backend.store.connect"),
            patch("backend.store.save_report", return_value=(7, False)) as save,
            patch("backend.alerts.notify_arrival") as notify,
        ):
            clock.now.return_value = now
            for arrival in (
                "2026-12-16T00:05:00+05:30", "2026-11-30T23:59:00+05:30",
                "2026-11-20T06:15:00+05:30", "2026-10-31T00:00:00+05:30",
                "2000-01-01T00:00:00+05:30",
            ):
                with self.subTest(arrival=arrival):
                    result = self.client.post("/reports", json={
                        "locality_id": 1, "actual_arrival": arrival,
                    }, headers={"Origin": "https://radhadevangam-ops.github.io"})
                    self.assertEqual(result.status_code, 201, result.text)
                    stored = save.call_args.args[1]
                    self.assertEqual(stored.actual_arrival, datetime.fromisoformat(arrival))
                    self.assertIsNone(stored.duration_minutes)
            notify.assert_not_called()

    def test_duration_cannot_end_in_the_future(self):
        start = (self.now - timedelta(minutes=7)).astimezone(timezone(timedelta(hours=5, minutes=30)))
        row = {"actual_arrival": start.isoformat(), "duration_minutes": 90}
        with patch("backend.store.connect", side_effect=AssertionError("opened database")):
            response = self.client.post("/reports", json={**row, "locality_id": 1})
            self.assertEqual(response.status_code, 422)
            self.assertIn("Leave it blank", response.json()["detail"])
            replay = self.client.post("/demo/replay", json={"reports": [row]})
            self.assertEqual(replay.status_code, 200)
            self.assertEqual(replay.json()["reports"][0]["duration_minutes"], 90)

    def test_finished_duration_at_server_clock_boundary(self):
        row = {**self.report, "actual_arrival": (self.now - timedelta(minutes=90)).isoformat()}
        with (
            patch("backend.main.datetime") as clock,
            patch("backend.store.connect"),
            patch("backend.store.save_report", return_value=(7, False)) as save,
        ):
            clock.now.return_value = self.now
            complete = self.client.post("/reports", json={**row, "duration_minutes": 90})
            self.assertEqual(complete.status_code, 201)
            clock.now.return_value = self.now - timedelta(seconds=1)
            early = self.client.post("/reports", json={**row, "duration_minutes": 90})
            self.assertEqual(early.status_code, 422)
            save.assert_called_once()

    def test_receipt_is_returned_once_and_only_digest_is_stored(self):
        with (
            patch("backend.store.connect") as connect,
            patch("backend.store.save_report", return_value=(7, False)) as save,
            patch("backend.store.check_locality") as locality,
            patch("backend.store.moderate") as moderate,
            patch("backend.alerts.notify_arrival") as notify,
        ):
            db = connect.return_value.__enter__.return_value
            saved = self.client.post("/reports", json=self.report)
            self.assertEqual(saved.status_code, 201)
            self.assertIn("no-store", saved.headers["cache-control"])
            token = saved.json()["undo_token"]
            self.assertEqual(len(token), 43)
            digest = sha256(token.encode()).digest()
            notify.assert_called_once_with(1, 7)
            self.assertEqual(save.call_args.kwargs["undo_hash"], digest)
            db.execute.assert_not_called()  # No follow-up UPDATE to attach the digest.
            db.execute.return_value.fetchone.return_value = {"undo_hash": digest}
            receipt = {"locality_id": 1, "undo_token": token}
            r = self.client.post("/reports/7/undo", json=receipt)
            self.assertEqual(r.json(), {"report_id": 7, "excluded": True})
            locality.assert_called_once_with(db, 1, lock=True)
            moderate.assert_called_once_with(db, 1, 7, True)
            self.assertIn("undo_hash=NULL", db.execute.call_args.args[0])

    def test_undo_failures_are_generic_and_quota_is_separate(self):
        with (
            patch("backend.store.connect") as connect,
            patch("backend.store.check_locality"),
            patch("backend.store.moderate") as moderate,
            patch("backend.alerts.notify_arrival") as notify,
        ):
            db = connect.return_value.__enter__.return_value
            receipt = {"locality_id": 1, "undo_token": "wrong-token"}
            failures = set()
            for i, row in enumerate([None, {"undo_hash": None}, {"undo_hash": bytes(32)}] * 4):
                db.execute.return_value.fetchone.return_value = row
                r = self.client.post(f"/reports/{i + 1}/undo", json=receipt)
                self.assertEqual(r.status_code, 404)
                self.assertNotIn(receipt["undo_token"], r.text)
                failures.add(r.text)
            self.assertEqual(len(failures), 1)
            notify.assert_not_called()
            self.assertEqual(self.client.post("/reports/2/undo", json=receipt).status_code, 429)
            self.assertEqual(self.client.post("/reports", json={}).status_code, 422)
            moderate.assert_not_called()

    def test_resident_validation_precedes_connection(self):
        with patch("backend.store.connect", side_effect=AssertionError("opened database")):
            for extra in (
                {"duration_minutes": True}, {"duration_minutes": 1441},
                {"duration_minutes": 0}, {"duration_minutes": "30"},
                {"actual_arrival": "2026-11-31T00:00:00+05:30"},
                {"actual_arrival": "1999-12-31T23:59:59+05:30"},
                {"received_at": (self.now - timedelta(days=8)).isoformat()},
                {"actual_arrival": (self.now + timedelta(days=1)).isoformat()},
                {"actual_arrival": "0001-01-01T00:00:00+05:30"},
                {"source": "simulated"}, {"locality_id": True},
                {"address": "private data"},
            ):
                r = self.client.post("/reports", json={**self.report, **extra})
                self.assertEqual(r.status_code, 422, r.text)
                self.assertNotIn("private data", r.text)

    def test_ledger_summary_is_resident_only(self):
        with (
            patch("backend.store.connect"),
            patch("backend.store.check_locality"),
            patch("backend.store.history", return_value=[]),
            patch("backend.store.ledger", return_value=[]),
            patch("backend.store.ledger_summary", return_value={"count": 3}) as summary,
        ):
            path = "/localities/1/overview"
            replay = self.client.post("/demo/replay", json={"reports": []}).json()
            simulated = self.client.get(path + "?source=simulated").json()
            self.assertEqual(replay["ledger_summary"]["count"], 0)
            self.assertIsNone(simulated["ledger_summary"]["mae_hours"])
            summary.assert_not_called()
            resident = self.client.get(path).json()
            self.assertEqual(resident["ledger_summary"]["count"], 3)
            summary.assert_called_once()

    def test_replay_duration_still_required(self):
        for extra in ({}, {"duration_minutes": None}):
            row = {"actual_arrival": self.report["actual_arrival"], **extra}
            r = self.client.post("/demo/replay", json={"reports": [row]})
            self.assertEqual(r.status_code, 422)

    def test_size_limit_for_declared_and_streamed_bodies(self):
        for path, size in (("/reports", 4096), ("/demo/replay", 65536)):
            for content in (b"x" * (size + 1), iter([b"x" * size, b"x"])):
                r = self.client.post(
                    path, content=content, headers={"Content-Type": "application/json"}
                )
                self.assertEqual(r.status_code, 413, r.text)

    def test_public_headers_and_no_form_posts(self):
        for path in ("/app/", "/app/admin.html", "/health"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertIn("frame-ancestors 'none'", r.headers["content-security-policy"])
            self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        r = self.client.post("/reports", data=self.report)
        self.assertEqual(r.status_code, 415)
        self.assertIn("no-store", r.headers["cache-control"])

    def test_rate_limit_uses_asgi_client_and_separates_routes(self):
        with patch.dict(os.environ, PAANI_ADMIN_KEY=""), patch("backend.guard.monotonic", return_value=5):
            for i in range(24):
                r = self.client.get("/admin/1/reports", headers={"X-Forwarded-For": f"192.0.2.{i}"})
                self.assertEqual(r.status_code, 403)
            r = self.client.post("/localities", json={"name": "Example"})
            self.assertEqual(r.status_code, 429)
            self.assertEqual(r.headers["retry-after"], "60")
            self.assertEqual(self.client.post("/reports", json={}).status_code, 422)
            self.assertEqual(self.client.post("/demo/replay", json={}).status_code, 422)

    def test_global_window_expiry(self):
        bucket = Window(per_client=2, total=3)
        with patch("backend.guard.monotonic", return_value=10):
            self.assertEqual(bucket.retry_after("a"), 0)
            self.assertEqual(bucket.retry_after("a"), 0)
            self.assertEqual(bucket.retry_after("a"), 60)
            self.assertEqual(bucket.retry_after("b"), 0)
        with patch("backend.guard.monotonic", return_value=67.9):
            self.assertEqual(bucket.retry_after("c"), 3)
        with patch("backend.guard.monotonic", return_value=70):
            self.assertEqual(bucket.retry_after("c"), 0)
            self.assertEqual(bucket.counts, {"c": 1})
