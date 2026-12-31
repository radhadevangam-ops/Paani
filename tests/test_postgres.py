"""Optional integration tests. Only run against a disposable local paani_test database."""

import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend import store
from main import app

dsn = os.getenv("PAANI_TEST_DSN")
schema = Path(__file__).resolve().parents[1] / "schema.sql"
client = TestClient(app)


class TimingHistoryTests(unittest.TestCase):
    def test_only_a_short_history_page_is_known_to_be_complete(self):
        db = Mock()
        rows = [{} for _ in range(249)]
        self.assertIs(store.timing_history(db, 5, rows=rows), rows)
        db.execute.assert_not_called()
        rows.append({})
        full = db.execute.return_value.fetchall.return_value
        self.assertIs(store.timing_history(db, 5, rows=rows), full)
        self.assertEqual(db.execute.call_args.args[1], (5, "resident", store.TIMING_LIMIT))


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
        repeated = self.post(dates[0].astimezone(timezone.utc))
        self.assertEqual(repeated.status_code, 201)
        self.assertTrue(repeated.json()["same_time"])
        self.assertEqual(self.view()["prediction"]["observations"], 3)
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
        self.assertEqual(len(self.view()["reports"]), 3)
        self.assertEqual(self.view()["prediction"]["observations"], 2)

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
            # No new period prompt or push is needed for a matching entry.
            sent = notify.call_count
            repeat = client.post("/reports", json=entry)
            self.assertEqual(repeat.status_code, 201)
            self.assertTrue(repeat.json()["same_time"])
            self.assertEqual(notify.call_count, sent)
            other = self.place()
            self.assertEqual(client.post("/reports", json=dict(entry, locality_id=other)).status_code, 201)

    def test_simultaneous_matching_reports_both_save_with_one_notification(self):
        with patch("backend.alerts.notify_arrival") as notify:
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(lambda _: self.post(self.now), range(2)))
            self.assertEqual([r.status_code for r in responses], [201, 201])
            saved = [r.json() for r in responses]
            self.assertEqual(len({r["report_id"] for r in saved}), 2)
            self.assertEqual(len({r["undo_token"] for r in saved}), 2)
            self.assertEqual(sum(bool(r.get("same_time")) for r in saved), 1)
            original = next(r for r in saved if not r.get("same_time"))
            notify.assert_called_once_with(self.lid, original["report_id"])
        view = self.view()
        self.assertEqual(len(view["reports"]), 2)
        self.assertEqual(view["prediction"]["observations"], 1)
        self.assertEqual(view["prediction"]["arrival_groups"][0]["report_count"], 2)
        self.assertEqual(view["ledger"], [])

    def test_repeating_then_undoing_any_start_preserves_the_forecast(self):
        self.seed()
        before = self.view()
        for hours in (1, 25):
            with self.subTest(hours=hours):
                repeat = self.post(self.now - timedelta(hours=hours)).json()
                during = self.view()
                self.assertEqual(len(during["reports"]), 3)
                self.assertEqual(during["ledger"], before["ledger"])
                self.assertEqual(during["comparison"], before["comparison"])
                self.assertEqual(during["prediction"]["predicted_next_arrival"],
                                 before["prediction"]["predicted_next_arrival"])
                path = f'/reports/{repeat["report_id"]}/undo'
                result = client.post(path, json={"locality_id": self.lid, "undo_token": repeat["undo_token"]})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(self.view(), before)

    def test_repeats_do_not_displace_distinct_starts_from_forecast(self):
        self.seed()
        before = self.view()
        with store.connect() as db:
            db.execute("""INSERT INTO public.reports(locality_id, actual_arrival, duration_minutes)
                          SELECT %s, %s, 1 FROM generate_series(1, 250)""",
                       (self.lid, self.now - timedelta(hours=1)))
        result = self.view()
        self.assertEqual(len(result["reports"]), 250)
        p = result["prediction"]
        self.assertEqual((p["observations"], p["reports_used"]), (2, 252))
        self.assertEqual(p["arrival_groups"][-1]["report_count"], 251)
        self.assertEqual(p["predicted_next_arrival"], before["prediction"]["predicted_next_arrival"])

    def test_busy_locality_retains_six_weeks_despite_short_display_history(self):
        with store.connect() as db:
            db.execute(
                """INSERT INTO public.reports(locality_id, actual_arrival)
                   SELECT %s, %s + d * interval '1 day' + m * interval '1 minute'
                   FROM generate_series(0, 41) d CROSS JOIN generate_series(0, 34) m""",
                (self.lid, datetime(2020, 1, 1, 1, tzinfo=timezone.utc)),
            )
        view = self.view()
        self.assertEqual(len(view["reports"]), 250)
        self.assertEqual(view["prediction"]["observations"], 42)
        self.assertEqual(view["prediction"]["reports_used"], 42 * 35)

    def test_today_hint_is_read_only_and_does_not_move_the_original_forecast(self):
        start = datetime.fromisoformat("2026-11-02T00:00:00+05:30")  # Monday
        with store.connect() as db:
            db.cursor().executemany(
                "INSERT INTO public.reports(locality_id, actual_arrival) VALUES (%s, %s)",
                [(self.lid, start + timedelta(days=i, hours=[7, 18, 11, 19, 6, 9, 14][i % 7]))
                 for i in range(29) if i not in (2, 5, 8, 14, 17, 25)],
            )
        with patch("backend.main.datetime") as clock:
            clock.now.return_value = start + timedelta(days=30, hours=9)
            view = self.view()
            hint = view["prediction"].pop("weekday_outlook")
            self.assertEqual(datetime.fromisoformat(hint["predicted_at"]),
                             start + timedelta(days=30, hours=11))
            self.assertEqual(view["ledger"], [])
            clock.now.return_value += timedelta(hours=3)
            self.assertEqual(self.view(), view)

    def test_single_history_read_matches_database_at_distinct_start_limit(self):
        # All times are in the same morning, well before any forecast could be issued.
        start = datetime(2020, 1, 1, 1, tzinfo=timezone.utc)
        with store.connect() as db:
            db.execute("""INSERT INTO public.reports(locality_id, actual_arrival)
                          SELECT %s, %s + n * interval '7 seconds' FROM generate_series(1, %s) n""",
                       (self.lid, start, store.TIMING_LIMIT))
        # Before the oldest, inside the window, and after the newest.
        for seconds in (0, 7 * (store.TIMING_LIMIT // 2) + 1, 7 * (store.TIMING_LIMIT + 1)):
            with (
                patch.object(store, "timing_history", wraps=store.timing_history) as history,
                patch.object(store, "issue", wraps=store.issue) as issue,
            ):
                result = self.post(start + timedelta(seconds=seconds))
                self.assertEqual(result.status_code, 201, result.text)
                history.assert_called_once()
                issue.assert_called_once()
                prediction = issue.call_args.args[2]
            with store.connect() as db:
                fresh = store.timing_history(db, self.lid)
            self.assertEqual(len(fresh), store.TIMING_LIMIT)
            self.assertEqual(prediction, store.calculate(fresh))
        # A repeated report still matches even outside the retained timing window.
        with patch.object(store, "timing_history") as history:
            result = self.post(start)
            self.assertEqual(result.status_code, 201, result.text)
            self.assertTrue(result.json()["same_time"])
            history.assert_not_called()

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
