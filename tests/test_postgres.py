"""Optional integration tests. Only run against a disposable local paani_test database."""

import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend import store
from main import app

dsn = os.getenv("PAANI_TEST_DSN")
schema = Path(__file__).resolve().parents[1] / "schema.sql"
client = TestClient(app)


@unittest.skipUnless(dsn, "Set PAANI_TEST_DSN for the disposable local database")
class PostgresTests(unittest.TestCase):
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
        cls.key = secrets.token_urlsafe()
        env = patch.dict(
            os.environ, DATABASE_URL=dsn, PAANI_SSLMODE="disable", PAANI_ADMIN_KEY=cls.key
        )
        env.start()
        cls.addClassCleanup(env.stop)
        with store.connect() as db:
            for _ in range(2):  # A second install must preserve the tables.
                db.execute(schema.read_text(), prepare=False)

    def place(self):
        response = client.post(
            "/localities",
            json={"name": "Test-" + secrets.token_hex(5)},
            headers={"X-Admin-Key": self.key},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def setUp(self):
        stack = patch.object(app, "middleware_stack", None)
        stack.start()
        self.addCleanup(stack.stop)
        self.lid = self.place()
        self.now = datetime.now(timezone.utc)
        self.path = f"/localities/{self.lid}"

    def post(self, dt):
        return client.post(
            "/reports",
            json={
                "locality_id": self.lid,
                "actual_arrival": dt.isoformat(),
                "duration_minutes": 90 if self.now - dt >= timedelta(minutes=90) else None,
            },
        )

    def add(self, hours_ago):
        res = self.post(self.now - timedelta(hours=hours_ago))
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()["report_id"]

    def view(self):
        r = client.get(self.path + "/overview")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def seed(self):
        self.add(25)
        self.add(1)

    def test_log_existed_before_outcome(self):
        self.seed()
        original = self.view()["ledger"][0]
        self.assertEqual(original["status"], "pending")
        actual = datetime.now(timezone.utc)
        self.assertEqual(self.post(actual).status_code, 201)
        first = next(r for r in self.view()["ledger"] if r["id"] == original["id"])
        self.assertEqual(first["predicted_at"], original["predicted_at"])
        self.assertEqual(first["status"], "matched")
        self.assertAlmostEqual(float(first["error_hours"]), 23, places=2)

    def test_backfill_is_not_credit(self):
        self.seed()
        self.add(1/6)  # 50 minutes after the first report, a separate supply.
        previous = self.view()["ledger"][-1]
        self.assertEqual(previous["status"], "late")
        self.assertIsNone(previous["error_hours"])

    def test_old_arrivals_inform_forecast_but_keep_real_submission_times(self):
        # Submit the three starts out of order, across an IST month boundary.
        day = datetime(self.now.year - 1, 11, 29, 0, 10,
                       tzinfo=timezone(timedelta(hours=5, minutes=30)))
        dates = [day + timedelta(days=i) for i in range(3)]
        with patch("backend.alerts.notify_arrival") as notify:
            for i in (2, 0, 1):
                result = self.post(dates[i])
                self.assertEqual(result.status_code, 201, result.text)
            notify.assert_not_called()
        history = self.view()
        self.assertEqual(
            [datetime.fromisoformat(row["actual_arrival"].replace("Z", "+00:00"))
             for row in history["reports"]], list(reversed(dates)),
        )
        self.assertTrue(all(row["added_later"] for row in history["reports"]))
        self.assertEqual(history["prediction"]["observations"], 3)
        self.assertEqual(history["prediction"]["next_gap_hours"], 24)
        self.assertEqual(history["ledger"], [])
        self.assertEqual(history["ledger_summary"]["count"], 0)
        self.assertEqual(self.post(dates[0].astimezone(timezone.utc)).status_code, 409)
        receipt = result.json()
        with store.connect() as db:
            stored = db.execute(
                "SELECT actual_arrival, received_at FROM public.reports WHERE id=%s",
                (receipt["report_id"],)
            ).fetchone()
        self.assertEqual(stored["actual_arrival"], dates[1])
        self.assertGreaterEqual(stored["received_at"], self.now)
        undo = client.post(f'/reports/{receipt["report_id"]}/undo', json={
            "locality_id": self.lid, "undo_token": receipt["undo_token"],
        })
        self.assertEqual(undo.status_code, 200)
        self.assertEqual(len(self.view()["reports"]), 2)

    def test_nearby_reports_keep_pending(self):
        # Fix the minute to keep the test's half-hour change clear of noon and midnight.
        self.now = self.now.astimezone(timezone(timedelta(hours=5, minutes=30))).replace(minute=0)
        self.seed()
        original = self.view()["ledger"][0]
        self.add(0.5)
        state = self.view()
        self.assertEqual(state["ledger"], [original])
        self.assertEqual(state["prediction"]["observations"], 2)
        self.assertEqual(state["prediction"]["next_gap_hours"], 24.25)
        self.assertEqual(state["prediction"]["arrival_groups"][-1]["report_count"], 2)
        estimate = state["prediction"]["predicted_next_arrival"]
        self.assertEqual(datetime.fromisoformat(estimate.replace("Z", "+00:00")),
                         self.now + timedelta(hours=23.5))
        self.add(1.1)  # An earlier start for the same supply, entered out of order.
        current = self.view()
        self.assertEqual(current["ledger"], [original])
        self.assertEqual(current["prediction"]["next_gap_hours"], 24)
        self.assertEqual(current["ledger_summary"]["count"], 0)
        self.assertEqual(self.post(datetime.now(timezone.utc)).status_code, 201)
        self.assertEqual(self.view()["ledger_summary"]["count"], 1)

    def test_forecast_after_undo_keeps_real_anchor_even_with_two_middle_times(self):
        self.seed()
        self.add(0.5)
        rid = self.add(0.7)
        with store.connect() as db:
            store.moderate(db, self.lid, rid, True)
        state = self.view()
        saved = state["ledger"][0]
        self.assertEqual(saved["based_on"], state["reports"][1]["actual_arrival"])
        self.assertNotEqual(saved["based_on"], state["prediction"]["latest_arrival"])
        self.assertEqual(saved["predicted_at"], state["prediction"]["predicted_next_arrival"])
        self.add(0.4)
        self.assertEqual(self.view()["ledger"][0], saved)

    def test_backdated_correction(self):
        self.seed()
        self.add(24)
        self.assertEqual(self.view()["ledger"][-1]["status"], "revised")

    def test_source_and_locality_isolation(self):
        self.seed()
        with store.connect() as db:
            db.execute(
                """INSERT INTO public.reports
                (locality_id,actual_arrival,duration_minutes,source) VALUES (%s,%s,90,'simulated')""",
                (self.lid, self.now),
            )
        self.assertEqual(len(self.view()["reports"]), 2)
        self.assertEqual(len(client.get(self.path + "/reports?source=simulated").json()), 1)
        self.assertFalse(client.get(f"/localities/{self.place()}/overview").json()["reports"])

    def test_exclude_and_restore(self):
        self.add(48)
        rid = self.add(1)
        path = f"/admin/{self.lid}/reports/{rid}"
        self.assertEqual(client.patch(path, json={"excluded": True}).status_code, 403)
        for flag, count in [(True, 1), (False, 2)]:
            r = client.patch(path, json={"excluded": flag}, headers={"X-Admin-Key": self.key})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(len(self.view()["reports"]), count)

    def test_period_check_is_local_and_precedes_writes_and_alerts(self):
        local = timezone(timedelta(hours=5, minutes=30))
        # Two starts one minute apart must be on the same side of noon/midnight.
        current = self.now - timedelta(minutes=3)
        if current.astimezone(local).minute == 0:
            current -= timedelta(minutes=1)
        for hours in (60, 36):
            self.assertEqual(self.post(current - timedelta(hours=hours)).status_code, 201)
        before = self.view()
        period = "AM" if current.astimezone(local).hour < 12 else "PM"
        wrong = "AM" if period == "PM" else "PM"
        entry = {"locality_id": self.lid, "actual_arrival": current.isoformat()}
        with patch("backend.alerts.notify_arrival") as notify:
            for payload in (entry, dict(entry, confirmed_period=wrong)):
                prompt = client.post("/reports", json=payload)
                self.assertEqual(prompt.status_code, 409)
                check = prompt.json()["detail"]
                self.assertEqual((check["code"], check["period"]), ("check_period", period))
                self.assertEqual(datetime.fromisoformat(check["reference"]), current - timedelta(hours=36))
            self.assertEqual(client.post("/reports", json=dict(entry, confirmed_period=True)).status_code, 422)
            self.assertEqual(self.view()["reports"], before["reports"])
            self.assertEqual(self.view()["ledger"], before["ledger"])
            notify.assert_not_called()
            resp = client.post("/reports", json=dict(entry, confirmed_period=period))
            self.assertEqual(resp.status_code, 201)
            notify.assert_called_once_with(self.lid, resp.json()["report_id"])
            self.assertEqual(self.view()["prediction"]["period_evidence"], "checking")
            self.assertEqual(self.post(current - timedelta(minutes=1)).status_code, 201)
            p = self.view()["prediction"]
            self.assertEqual((p["forecast_period"], p["period_evidence"]), (period, "shift"))
            self.assertEqual(p["reports_used"], 4)
            # Duplicate protection still applies after explicit confirmation.
            self.assertEqual(client.post("/reports", json=dict(entry, confirmed_period=period)).status_code, 409)
            other = self.place()
            self.assertEqual(client.post("/reports", json=dict(entry, locality_id=other)).status_code, 201)

    def test_concurrent_duplicate(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: self.post(self.now).status_code, range(2)))
        self.assertEqual(sorted(codes), [201, 409])
        self.assertEqual(len(self.view()["reports"]), 1)

    def test_rename_preserves_history(self):
        self.seed()
        name = "Renamed-" + secrets.token_hex(5)
        path = f"/admin/{self.lid}/locality"
        self.assertEqual(client.patch(path, json={"name": name}).status_code, 403)
        renamed = client.patch(path, json={"name": name}, headers={"X-Admin-Key": self.key})
        self.assertEqual(renamed.json(), {"name": name, "id": self.lid})
        self.assertEqual(len(self.view()["reports"]), 2)

    def test_expired_forecast_is_never_backdated(self):
        self.add(97)
        self.add(49)
        self.assertEqual(self.view()["ledger"], [])
        self.add(1)
        self.assertEqual(self.view()["prediction"]["next_gap_hours"], 24)
        self.assertEqual(self.view()["prediction"]["skipped_days"], 2)
        self.assertEqual([r["status"] for r in self.view()["ledger"]], ["pending"])

    def test_undo_receipt_and_history(self):
        self.add(30)
        report = client.post("/reports", json={
            "locality_id": self.lid, "actual_arrival": (self.now - timedelta(hours=1)).isoformat(),
        })
        self.assertEqual(report.status_code, 201, report.text)
        data = report.json()
        path = f"/reports/{data['report_id']}/undo"
        payload = {"locality_id": self.lid, "undo_token": data["undo_token"]}
        before = self.view()
        self.assertIsNone(before["reports"][0]["duration_minutes"])
        self.assertEqual(before["ledger"][0]["status"], "pending")
        for response in (before, client.get("/reports").json(), client.get(self.path + "/reports").json()):
            self.assertNotIn("undo", str(response))
            self.assertNotIn(data["undo_token"], str(response))
        for wrong in (dict(payload, locality_id=self.place()), dict(payload, undo_token="a" * 43)):
            self.assertEqual(client.post(path, json=wrong).status_code, 404)
        self.assertEqual(client.post(path, json=payload).status_code, 200)
        self.assertEqual(client.post(path, json=payload).status_code, 404)
        after = self.view()
        self.assertEqual(len(after["reports"]), 1)
        self.assertIsNone(after["prediction"]["predicted_next_arrival"])
        self.assertEqual(after["ledger"][0]["status"], "revised")
        self.assertIsNone(after["ledger"][0]["based_on"])

    def test_undo_window_starts_at_submission(self):
        result = self.post(self.now - timedelta(hours=2)).json()
        with store.connect() as db:
            db.execute(
                "UPDATE public.reports SET received_at=clock_timestamp()-interval '11 minutes' WHERE id=%s",
                (result["report_id"],),
            )
        response = client.post(f"/reports/{result['report_id']}/undo", json={
            "locality_id": self.lid, "undo_token": result["undo_token"],
        })
        self.assertEqual(response.status_code, 404)
        self.assertEqual(len(self.view()["reports"]), 1)
