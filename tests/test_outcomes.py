"""Direction is from the forecast's point of view. Replay and issued scores are distinct."""

import os
import secrets
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from backend import store
from backend.forecast import forecast, score

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class OutcomeTests(unittest.TestCase):
    def test_no_check_is_distinct_from_perfect_forecasts(self):
        times = [START + timedelta(days=i) for i in range(4)]
        for length in range(4):
            self.assertEqual(forecast(times[:length])["backtest_summary"], store.empty_summary())
        result = forecast(times)["backtest_summary"]
        self.assertEqual(result["on_time"], 1)
        self.assertEqual(result["mae_hours"], 0)

    def test_equal_absolute_errors_have_opposite_directions(self):
        times = [START + timedelta(hours=i) for i in [0, 24, 48, 73, 96, 120]]
        result = forecast(times)
        self.assertEqual([t["direction"] for t in result["trials"]], ["early", "late", "on_time"])
        self.assertEqual([t["signed_error_hours"] for t in result["trials"]], [-1, 1, 0])
        self.assertEqual(result["backtest_summary"], {
            "count": 3, "early": 1, "late": 1, "on_time": 1,
            "mae_hours": 0.667, "worst_error_hours": 1,
        })
        self.assertEqual(result["backtest_mae_hours"]["policy"], 0.667)

    def test_minute_resolution_does_not_round_the_underlying_errors(self):
        for seconds, direction in [(-30, "early"), (-29, "on_time"), (29, "on_time"), (30, "late")]:
            row = score(timedelta(seconds=seconds))
            self.assertEqual(row["direction"], direction)
            self.assertEqual(row["signed_error_hours"], round(seconds / 3600, 3))

    def test_backfills_and_missing_outcomes_do_not_receive_scores(self):
        db = Mock()
        db.execute.return_value.fetchall.return_value = [
            dict(status=status, actual_arrival=actual, predicted_at=START + timedelta(hours=2),
                 issued_at=START)
            for status, actual in [
                ("matched", START + timedelta(hours=1)),
                ("late", START - timedelta(minutes=5)),
                ("matched", START),
                ("matched", None),
                ("excluded", None),
                ("pending", None),
                ("revised", None),
            ]
        ]
        match, *unscored = store.ledger(db, 5)
        self.assertEqual(match["direction"], "late")
        self.assertEqual(match["signed_error_hours"], 1)
        for row in unscored:
            for key in ("direction", "signed_error_hours", "error_hours"):
                self.assertIsNone(row[key])


DSN = os.getenv("PAANI_TEST_DSN")


@unittest.skipUnless(DSN, "Set PAANI_TEST_DSN for the disposable local database")
class LedgerDatabaseTests(unittest.TestCase):
    def setUp(self):
        settings = conninfo_to_dict(DSN)
        if (
            settings.get("host") != "127.0.0.1"
            or settings.get("dbname") != "paani_test"
            or "hostaddr" in settings
            or "service" in settings
        ):
            raise RuntimeError("Use a disposable paani_test database at 127.0.0.1.")
        self.db = psycopg.connect(DSN, row_factory=dict_row, sslmode="disable")
        self.addCleanup(self.db.close)
        self.db.execute((Path(__file__).resolve().parents[1] / "schema.sql").read_text(), prepare=False)
        self.addCleanup(self.db.rollback)
        self.lid = self.db.execute(
            "INSERT INTO public.localities (name) VALUES (%s) RETURNING id",
            ("Test-" + secrets.token_hex(6),),
        ).fetchone()["id"]

    def add(self, arrival):
        rid, _ = store.save_report(self.db, SimpleNamespace(
            locality_id=self.lid, actual_arrival=arrival, duration_minutes=None,
        ))
        return rid

    def test_prospective_score_and_exclusion(self):
        now = datetime.now(timezone.utc)
        self.add(now - timedelta(hours=25))
        self.add(now - timedelta(hours=1))
        self.assertEqual(store.ledger_summary(self.db, self.lid), store.empty_summary())
        actual = datetime.now(timezone.utc)
        rid = self.add(actual)
        history = store.history(self.db, self.lid)
        self.assertIsNone(history[0]["duration_minutes"])
        self.assertEqual(store.calculate(history)["backtest_summary"]["count"], 0)
        summary = store.ledger_summary(self.db, self.lid)
        self.assertEqual((summary["count"], summary["late"]), (1, 1))
        self.assertAlmostEqual(summary["mae_hours"], 23, places=2)
        store.moderate(self.db, self.lid, rid, True)
        self.assertEqual(store.ledger_summary(self.db, self.lid), store.empty_summary())
        for row in store.ledger(self.db, self.lid):
            self.assertNotIn(actual, (row["actual_arrival"], row["based_on"]))
            self.assertIsNone(row["error_hours"])
        self.add(actual)
        before = store.ledger(self.db, self.lid)
        store.moderate(self.db, self.lid, rid, False)
        rows = store.history(self.db, self.lid)
        self.assertEqual(len(rows), 4)
        self.assertEqual(store.calculate(rows)["observations"], 3)
        self.assertEqual(store.ledger(self.db, self.lid), before)
        self.assertEqual(store.ledger_summary(self.db, self.lid), store.empty_summary())

    def test_summary_spans_more_than_the_latest_page(self):
        # Construct controlled historical cases in the disposable database only.
        self.db.execute(
            """
            WITH events AS (
                INSERT INTO public.reports (locality_id, actual_arrival)
                SELECT %s, now() - n * interval '1 day' FROM generate_series(1, 28) AS n
                RETURNING id, locality_id, actual_arrival
            )
            INSERT INTO public.paani_forecasts
                (locality_id, issued_at, based_on, predicted_at, method, outcome_report_id, status)
            SELECT locality_id, actual_arrival - interval '23 hours',
                   actual_arrival - interval '1 day',
                   actual_arrival + (ARRAY[-30, -29, 29, 30])[1 + (id %% 4)] * interval '1 second',
                   'median', id, 'matched' FROM events
            """,
            (self.lid,),
        )
        self.assertEqual(len(store.ledger(self.db, self.lid)), 25)
        summary = store.ledger_summary(self.db, self.lid)
        self.assertEqual(summary["count"], 28)
        self.assertEqual((summary["early"], summary["late"], summary["on_time"]), (7, 7, 14))
