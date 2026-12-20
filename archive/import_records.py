"""Owner-operated offline review. There is no archive upload route on the website."""

import argparse
import os
import re
from datetime import date, datetime, time, timedelta, timezone

import psycopg
from openpyxl import load_workbook

IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = (
    "Source ID", "Area alias", "Record type", "Arrival date", "Arrival time (IST)",
    "Duration (min)", "Recorded date", "Recorded time (IST)",
)
SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def day(value):
    if isinstance(value, datetime) and value.time() == time.min:
        return value.date()
    if type(value) is date:
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError("Enter a date or YYYY-MM-DD.")


def clock(value):
    if isinstance(value, str):
        value = time.fromisoformat(value)
    if type(value) is not time or value.tzinfo is not None:
        raise ValueError("Enter an IST time as HH:MM.")
    return value


def parse(values, alias, now):
    ref, area, kind, arrival_date, arrival_time, minutes, recorded_day, recorded_time = values
    if kind in {"Recollection", "Simulation"}:
        return None
    if kind != "Documented":
        raise ValueError("Choose a record type.")
    if not isinstance(ref, str) or not SOURCE.fullmatch(ref):
        raise ValueError("Use a short alphanumeric source ID without personal information.")
    if not isinstance(area, str) or area.strip().casefold() != alias.casefold():
        raise ValueError("Check the area alias.")
    if minutes is not None:
        if type(minutes) not in {float, int} or not 1 <= minutes <= 1440 or int(minutes) != minutes:
            raise ValueError("Check duration in whole minutes.")
        minutes = int(minutes)
    arrival = datetime.combine(day(arrival_date), clock(arrival_time), IST)
    if arrival > now:
        raise ValueError("Arrival is in the future.")
    recorded_day = day(recorded_day) if recorded_day is not None else None
    recorded_time = clock(recorded_time) if recorded_time is not None else None
    if recorded_day and not arrival.date() <= recorded_day <= now.date():
        raise ValueError("Check original recording date.")
    if recorded_time is not None and (not recorded_day or not
            arrival <= datetime.combine(recorded_day, recorded_time, IST) <= now):
        raise ValueError("Check original recording date and time.")
    return ref.upper(), arrival, minutes, recorded_day, recorded_time


def review(path, alias):
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        sheet = book["Arrivals"]
        data = sheet.iter_rows(min_row=6, min_col=2, max_col=9, values_only=True)
        if next(data, ()) != HEADERS:
            raise ValueError("Check the Arrivals sheet headers in B6:I6.")
        rows, refs, arrivals = [], set(), set()
        excluded = 0
        now = datetime.now(IST)
        for number, cells in enumerate(data, 7):
            if all(v is None or v == "" for v in cells):
                continue
            try:
                row = parse(cells, alias, now)
                if row is None:
                    excluded += 1
                    continue
                if row[0] in refs or row[1] in arrivals:
                    raise ValueError("Duplicate source or arrival. Check the original.")
                rows.append(row)
                refs.add(row[0])
                arrivals.add(row[1])
            except ValueError as exc:
                raise ValueError(f"Row {number}. {exc}") from None
        return rows, excluded
    finally:
        book.close()


def append(db, lid, alias, rows):
    # The INSERT never updates existing rows. A conflict rolls back the whole batch.
    with db.transaction():
        place = db.execute("SELECT name FROM public.localities WHERE id = %s", (lid,)).fetchone()
        if not place:
            raise ValueError("Unknown locality.")
        name = "Pilot area" if place[0] == "string" else place[0]
        # The original workbook used this alias for the same supply area.
        legacy = name.casefold() == "mandalapalli" and alias.casefold() == "pilot area"
        if name.casefold() != alias.casefold() and not legacy:
            raise ValueError("The area does not match the database locality.")
        with db.cursor() as cur:
            cur.executemany(
                """INSERT INTO paani_archive.prototype_one
                   (locality_id, source_id, actual_arrival, duration_minutes,
                    original_date_ist, original_time_ist)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                [(lid, *row) for row in rows],
            )
            if cur.rowcount != len(rows):
                raise RuntimeError("Unexpected row count, cancelling import.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook")
    parser.add_argument("--area", default="Pilot area")
    parser.add_argument("--locality-id", type=int)
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    try:
        rows, excluded = review(args.workbook, args.area)
        print(f"Documented rows: {len(rows)}. Recollections and simulations skipped: {excluded}.")
        if not args.commit or not rows:
            print("No database writes.")
            return
        if not args.locality_id or not os.getenv("PAANI_ARCHIVE_DSN"):
            parser.error("Set PAANI_ARCHIVE_DSN privately and choose --locality-id.")
        with psycopg.connect(os.environ["PAANI_ARCHIVE_DSN"], sslmode="require",
                             connect_timeout=8, prepare_threshold=None) as db:
            append(db, args.locality_id, args.area, rows)
        print(f"Archived {len(rows)} documented rows.")
    except (ValueError, KeyError) as exc:
        parser.error(str(exc))
    except psycopg.errors.UniqueViolation:
        parser.error("An archived source or arrival already exists. Batch rolled back.")
    except psycopg.Error:
        parser.error("Database error. Check the archive before retrying.")


if __name__ == "__main__":
    main()
