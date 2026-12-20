"""Use synthetic input in memory and the disposable local database only."""

import os
import secrets
import unittest
from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path

import psycopg
from openpyxl import Workbook
from psycopg.conninfo import conninfo_to_dict

from archive.import_records import HEADERS, IST, append, review

ROOT = Path(__file__).resolve().parents[1]
DSN = os.getenv("PAANI_TEST_DSN")
ALIAS = "Pilot area"
EXAMPLE = ("TEST-01", ALIAS, "Documented", date(2020, 1, 5), time(6, 15), 30, None, None)


def workbook(*rows):
    out = BytesIO()
    book = Workbook()
    sheet = book.active
    sheet.title = "Arrivals"
    for i in range(5):
        sheet.append([])
    for row in (HEADERS, *rows):
        sheet.append([None, *row])
    book.save(out)
    out.seek(0)
    return out


class ArchiveInputTests(unittest.TestCase):
    def test_records_skipped_and_original_submission_unknown(self):
        rows, skipped = review(workbook(
            EXAMPLE, ("MEM", ALIAS, "Recollection"), ("TEST", ALIAS, "Simulation")
        ), ALIAS)
        self.assertEqual(skipped, 2)
        self.assertEqual(rows, [("TEST-01", datetime(2020, 1, 5, 6, 15, tzinfo=IST), 30, None, None)])

    def test_duplicate_source_or_arrival_rejected(self):
        for other in [
            ("test-01", ALIAS, "Documented", date(2020, 1, 6), time(6, 15)),
            ("TEST-02", *EXAMPLE[1:]),
        ]:
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                review(workbook(EXAMPLE, other), ALIAS)

    def test_incomplete_or_unreasonable_entry_stops_batch(self):
        for col, bad in [
            (0, "Private source name"), (1, "Other"), (2, "Unknown"),
            (3, "=TODAY()"), (4, None), (5, 0), (5, 2.1), (6, date(2020, 1, 1)), (7, time(7)),
        ]:
            with self.subTest(column=col), self.assertRaises(ValueError):
                row = list(EXAMPLE)
                row[col] = bad
                review(workbook(row), ALIAS)

    def test_day_only_does_not_create_an_original_time(self):
        row = (*EXAMPLE[:6], date(2020, 1, 5), None)
        rows, _ = review(workbook(row), ALIAS)
        self.assertEqual(rows[0][-2:], (date(2020, 1, 5), None))


@unittest.skipUnless(DSN, "Use a disposable local paani_test database")
class ArchiveDatabaseTests(unittest.TestCase):
    def setUp(self):
        cfg = conninfo_to_dict(DSN)
        if (cfg.get("host") != "127.0.0.1" or cfg.get("dbname") != "paani_test"
                or "hostaddr" in cfg or "service" in cfg):
            raise RuntimeError("Requires local disposable paani_test.")
        self.db = psycopg.connect(DSN, sslmode="disable")
        self.addCleanup(self.db.close)
        self.db.execute((ROOT / "schema.sql").read_text(), prepare=False)
        self.addCleanup(self.db.rollback)
        for _ in range(2):
            self.db.execute((ROOT / "archive/setup.sql").read_text(), prepare=False)
        self.area = "Test-" + secrets.token_hex(6)
        self.lid = self.db.execute(
            "INSERT INTO public.localities(name) VALUES (%s) RETURNING id", (self.area,)
        ).fetchone()[0]
        self.rows = review(workbook(EXAMPLE), ALIAS)[0]

    def test_isolated_and_duplicate_batch_does_not_overwrite(self):
        db = self.db
        before = db.execute("SELECT clock_timestamp()").fetchone()[0]
        append(db, self.lid, self.area, self.rows)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            ref, dt, *rest = self.rows[0]
            append(db, self.lid, self.area, [
                ("TEST-02", dt + timedelta(days=1), *rest),
                (ref, dt + timedelta(days=2), *rest),
            ])
        archived = db.execute(
            """SELECT source_id,actual_arrival,original_date_ist,original_time_ist,imported_at
               FROM paani_archive.prototype_one WHERE locality_id=%s""", (self.lid,)
        ).fetchall()
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0][:4], (ref, dt, None, None))
        self.assertGreaterEqual(archived[0][-1], before)
        for table in ("reports", "paani_forecasts"):
            self.assertEqual(db.execute(
                f"SELECT count(*) FROM public.{table} WHERE locality_id=%s", (self.lid,)
            ).fetchone()[0], 0)

    def test_database_controls_receipt_clock(self):
        before = self.db.execute("SELECT clock_timestamp()").fetchone()[0]
        stored = self.db.execute(
            """INSERT INTO paani_archive.prototype_one(locality_id,source_id,actual_arrival,imported_at)
               VALUES (%s,'TEST-01',%s,'2000-01-01') RETURNING imported_at""",
            (self.lid, self.rows[0][1]),
        ).fetchone()[0]
        self.assertGreaterEqual(stored, before)
        self.assertEqual(self.db.execute(
            """UPDATE paani_archive.prototype_one SET imported_at='2000-01-01'
               WHERE locality_id=%s RETURNING imported_at""", (self.lid,)
        ).fetchone()[0], stored)

    def test_locality_id_and_alias_must_agree(self):
        with self.assertRaises(ValueError):
            append(self.db, self.lid, "Other", self.rows)

    def test_legacy_workbook_after_mandalapalli_rename(self):
        with self.assertRaises(ValueError):
            append(self.db, self.lid, ALIAS, self.rows)
        self.db.execute("UPDATE public.localities SET name='Mandalapalli' WHERE id=%s", (self.lid,))
        with self.assertRaises(ValueError):
            append(self.db, self.lid, "Other", self.rows)
        append(self.db, self.lid, ALIAS, self.rows)
        self.assertEqual(self.db.execute(
            "SELECT count(*) FROM paani_archive.prototype_one WHERE locality_id=%s", (self.lid,)
        ).fetchone()[0], 1)
