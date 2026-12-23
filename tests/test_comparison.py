"""Prospective resident estimates. All records here belong to the disposable local test DB."""

import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend import store
from main import app

DSN = os.getenv("PAANI_TEST_DSN")
SCHEMA = Path(__file__).resolve().parents[1] / "schema.sql"
HOUR = timedelta(hours=1)


@unittest.skipUnless(DSN, "Set PAANI_TEST_DSN for the disposable local database")
class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings = conninfo_to_dict(DSN)
        if (
            settings.get("host") != "127.0.0.1"
            or settings.get("dbname") != "paani_test"
            or "hostaddr" in settings
            or "service" in settings
        ):
            raise RuntimeError("Use a disposable paani_test database at 127.0.0.1.")
        env = patch.dict(os.environ, DATABASE_URL=DSN, PAANI_SSLMODE="disable")
        env.start()
        cls.addClassCleanup(env.stop)
        with store.connect() as db:
            for _ in range(2):
                db.execute(SCHEMA.read_text(), prepare=False)

    def setUp(self):
        stack = patch.object(app, "middleware_stack", None)
        stack.start()
        self.addCleanup(stack.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.now = datetime.now(timezone.utc)
        self.lid = self.place()
        self.path = f"/localities/{self.lid}"

    def place(self):
        with store.connect() as db:
            return db.execute(
                "INSERT INTO public.localities (name) VALUES (%s) RETURNING id",
                ("Test-" + secrets.token_hex(6),),
            ).fetchone()["id"]

    def report(self, when, minutes=None):
        r = self.client.post("/reports", json={
            "locality_id": self.lid, "actual_arrival": when.isoformat(),
            "duration_minutes": minutes,
        })
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["report_id"]

    def overview(self):
        r = self.client.get(self.path + "/overview")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def pending(self):
        self.report(self.now - 48 * HOUR)
        self.report(self.now - HOUR)
        fid = self.overview()["comparison"]["open_forecast_id"]
        self.assertIsInstance(fid, int)
        return {
            "forecast_id": fid,
            "predicted_at": (self.now + 6 * HOUR).isoformat(),
            "receipt": secrets.token_hex(16),
        }

    def submit(self, payload):
        return self.client.post(self.path + "/estimates", json=payload)

    def assert_unscored(self):
        result = self.overview()["comparison"]
        self.assertEqual((result["matched_events"], result["estimates"]), (0, 0))
        self.assertIsNone(result["paani_mae_hours"])
        self.assertIsNone(result["resident_mae_hours"])

    def test_no_active_forecast_and_simulation_isolation(self):
        self.assertIsNone(self.overview()["comparison"]["open_forecast_id"])
        self.assert_unscored()
        self.assertNotIn("comparison", self.client.get(self.path + "/overview?source=simulated").json())
        payload = self.pending()
        other = self.place()
        r = self.client.post(f"/localities/{other}/estimates", json=payload)
        self.assertEqual(r.status_code, 409, r.text)

    def test_strict_validation(self):
        payload = self.pending()
        for fields in (
            {"predicted_at": self.now.isoformat()},
            {"predicted_at": (self.now + 31 * 24 * HOUR).isoformat()},
            {"predicted_at": (self.now + HOUR).replace(tzinfo=None).isoformat()},
            {"receipt": "not-a-receipt"},
            {"forecast_id": True},
            {"submitted_at": self.now.isoformat()},
        ):
            with self.subTest(fields=fields):
                response = self.submit(dict(payload, **fields))
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn(payload["receipt"], response.text)
        self.assertEqual(self.submit(payload).status_code, 201)

    def test_duplicate_receipts_and_private_estimates(self):
        payload = self.pending()
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(self.submit, [payload, payload]))
        self.assertEqual(sorted(r.status_code for r in replies), [201, 409])
        self.assertEqual(next(r.json() for r in replies if r.status_code == 201),
                         {"forecast_id": payload["forecast_id"], "saved": True})
        for response in [*replies, self.client.get(self.path + "/overview")]:
            self.assertNotIn(payload["receipt"], response.text)
            self.assertNotIn(payload["predicted_at"][:16], response.text)
        fid = payload["forecast_id"]
        with store.connect() as db:
            rows = db.execute(
                "SELECT receipt_hash FROM paani_comparison.resident_estimates WHERE forecast_id=%s",
                (fid,),
            ).fetchall()
        digest = sha256(f"{fid}:{payload['receipt']}".encode()).digest()
        self.assertEqual(rows, [{"receipt_hash": digest}])
        self.assert_unscored()

    def test_current_match_then_moderation(self):
        payload = self.pending()
        self.assertEqual(self.submit(payload).status_code, 201)
        rid = self.report(datetime.now(timezone.utc))
        matched = self.overview()["comparison"]
        self.assertEqual((matched["matched_events"], matched["estimates"]), (1, 1))
        self.assertAlmostEqual(matched["resident_mae_hours"], 6, places=2)
        self.assertAlmostEqual(matched["paani_mae_hours"], 46, places=2)
        with store.connect() as db:
            store.moderate(db, self.lid, rid, True)
        self.assert_unscored()

    def test_overlapping_supply_preserves_forecast_and_resident_estimate(self):
        self.report(self.now - 48 * HOUR)
        start = self.now - 6 * HOUR
        self.report(start, minutes=180)
        fid = self.overview()["comparison"]["open_forecast_id"]
        saved = self.submit({
            "forecast_id": fid, "receipt": secrets.token_hex(16),
            "predicted_at": (self.now + 6 * HOUR).isoformat(),
        })
        self.assertEqual(saved.status_code, 201, saved.text)
        self.report(start + timedelta(minutes=31), minutes=150)
        view = self.overview()
        self.assertEqual(view["prediction"]["observations"], 2)
        self.assertEqual(view["comparison"]["open_forecast_id"], fid)
        self.assert_unscored()
        self.report(datetime.now(timezone.utc))
        result = self.overview()["comparison"]
        self.assertEqual((result["matched_events"], result["estimates"]), (1, 1))
        self.assertAlmostEqual(result["resident_mae_hours"], 6, places=2)

    def test_late_or_revised_forecasts_do_not_score(self):
        # The pending supply began one hour ago. A 50-minute gap starts a new one.
        for hours, status in [(1/6, "late"), (24, "revised")]:
            with self.subTest(status=status):
                self.lid = self.place()
                self.path = f"/localities/{self.lid}"
                payload = self.pending()
                self.assertEqual(self.submit(payload).status_code, 201)
                self.report(self.now - hours * HOUR)
                self.assertEqual(self.overview()["ledger"][-1]["status"], status)
                payload["receipt"] = secrets.token_hex(16)
                self.assertEqual(self.submit(payload).status_code, 409)
                self.assert_unscored()

    def test_past_machine_forecast_closes_submissions(self):
        payload = self.pending()
        with store.connect() as db:
            db.execute(
                """UPDATE public.paani_forecasts SET issued_at=%s, predicted_at=%s WHERE id=%s""",
                (self.now - 0.75 * HOUR, self.now - 0.25 * HOUR, payload["forecast_id"]),
            )
        self.assertIsNone(self.overview()["comparison"]["open_forecast_id"])
        self.assertEqual(self.submit(payload).status_code, 409)

    def event(self, days_ago, machine_error, guesses, *, submitted_hours=-12, source="resident"):
        """Controlled historical outcomes in local PostgreSQL. Errors are signed hours."""
        actual = self.now - timedelta(days=days_ago)
        with store.connect() as db:
            rid = db.execute(
                """INSERT INTO public.reports (locality_id, actual_arrival, source)
                   VALUES (%s, %s, %s) RETURNING id""", (self.lid, actual, source),
            ).fetchone()["id"]
            fid = db.execute(
                """INSERT INTO public.paani_forecasts
                   (locality_id, based_on, issued_at, predicted_at, method, status, outcome_report_id)
                   VALUES (%s, %s, %s, %s, 'median', 'matched', %s) RETURNING id""",
                (self.lid, actual - 24 * HOUR, actual - 20 * HOUR,
                 actual + machine_error * HOUR, rid),
            ).fetchone()["id"]
            for delta in guesses:
                db.execute(
                    """INSERT INTO paani_comparison.resident_estimates
                       (forecast_id, receipt_hash, predicted_at, submitted_at)
                       VALUES (%s, %s, %s, %s)""",
                    (fid, secrets.token_bytes(32), actual + delta * HOUR,
                     actual + submitted_hours * HOUR),
                )

    def test_equal_event_weights_and_identical_sample(self):
        self.event(4, -2, [-4, 4])
        self.event(3, 6, [2])
        self.event(2, 20, [])  # No resident estimate, so the machine also gets no score.
        self.event(1, 15, [14], source="simulated")
        result = self.overview()["comparison"]
        self.assertEqual((result["matched_events"], result["estimates"]), (2, 3))
        self.assertEqual(result["paani_mae_hours"], 4)
        self.assertEqual(result["resident_mae_hours"], 3)  # ((4 + 4) / 2 + 2) / 2

    def test_only_estimates_in_the_valid_time_interval_count(self):
        self.event(4, 2, [6], submitted_hours=-21)  # Before machine issue.
        self.event(3, 2, [6], submitted_hours=0)  # At the reported arrival.
        self.event(2, 2, [6], submitted_hours=1)  # After water arrived but before the estimate.
        self.event(1, -4, [6], submitted_hours=-3)  # After the machine estimate.
        self.assert_unscored()
