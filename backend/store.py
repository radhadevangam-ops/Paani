"""PostgreSQL operations for the resident workflow. The replay never calls these."""

import os
from collections import Counter

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from .forecast import HALF_MINUTE, empty_summary, forecast, score
from .schedule import half, opposite_reference

HISTORY_LIMIT = 250
# A busy supply can have dozens of distinct starts. Keep several weeks for
# weekday learning even when the visible history covers just a few days.
TIMING_LIMIT = 2000


def connect():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, "Resident storage is disabled. Use the simulation.")
    return psycopg.connect(
        url,
        row_factory=dict_row,
        connect_timeout=7,
        sslmode=os.getenv("PAANI_SSLMODE", "require"),
        prepare_threshold=None,
    )


def check_locality(db, lid, *, lock=False):
    sql = "SELECT id FROM public.localities WHERE id = %s"
    if lock:
        sql += " FOR UPDATE"
    if not db.execute(sql, (lid,)).fetchone():
        raise HTTPException(404, "Locality not found.")


def history(db, lid, source="resident", *, include_excluded=False):
    return db.execute(
        """
        SELECT id, actual_arrival, duration_minutes, source, excluded,
               (received_at AT TIME ZONE 'Asia/Kolkata')::date >
               (actual_arrival AT TIME ZONE 'Asia/Kolkata')::date AS added_later
        FROM public.reports WHERE locality_id = %s AND source = %s
        AND (NOT excluded OR %s)
        ORDER BY actual_arrival DESC, id DESC LIMIT %s
    """,
        (lid, source, include_excluded, HISTORY_LIMIT),
    ).fetchall()


def timing_history(db, lid, source="resident", rows=None):
    """Reuse a short page only when it contains the entire history."""
    if rows is not None and len(rows) < HISTORY_LIMIT:
        return rows
    return db.execute(
        """
        SELECT DISTINCT ON (actual_arrival) actual_arrival, duration_minutes,
               count(*) OVER (PARTITION BY actual_arrival) AS report_count
        FROM public.reports WHERE locality_id=%s AND source=%s AND NOT excluded
        ORDER BY actual_arrival DESC, id ASC LIMIT %s
        """,
        (lid, source, TIMING_LIMIT),
    ).fetchall()


def calculate(rows):
    # Keep the first active report's duration at each start. A repeat cannot
    # retroactively split or merge supplies. Simulation ties retain input order.
    times, durations = Counter(), {}
    for row in sorted(rows, key=lambda r: r.get("id", 0)):
        start = row["actual_arrival"]
        times[start] += row.get("report_count", 1)
        durations.setdefault(start, row.get("duration_minutes"))
    return forecast(times, durations)


def ledger(db, lid):
    # Preserve forecasts as issued, but hide moderated arrival times in either role.
    rows = db.execute(
        """
        SELECT f.id, f.issued_at, f.predicted_at, f.method, f.status,
               f.window_start, f.window_end, r.actual_arrival,
               CASE WHEN EXISTS (
                 SELECT 1 FROM public.reports b
                 WHERE b.locality_id = f.locality_id AND b.source = 'resident'
                   AND NOT b.excluded AND b.actual_arrival = f.based_on
               ) THEN f.based_on END AS based_on
        FROM public.paani_forecasts f
        LEFT JOIN public.reports r ON r.id = f.outcome_report_id
          AND r.locality_id = f.locality_id AND r.source = 'resident'
          AND NOT r.excluded AND f.status IN ('matched', 'late')
        WHERE f.locality_id = %s ORDER BY f.id DESC LIMIT 25
    """,
        (lid,),
    ).fetchall()
    for row in rows:
        actual = row["actual_arrival"]
        if (
            row["status"] == "matched" and actual is not None
            and actual > row["issued_at"] and row["predicted_at"] > row["issued_at"]
        ):
            row.update(score(row["predicted_at"] - actual))
        else:
            # Status 'late' is a backfilled report, not a late prediction.
            row.update(error_hours=None, signed_error_hours=None, direction=None)
    return rows


def ledger_summary(db, lid):
    """All prospective matches in one locality, independent of the 25-row display."""
    return db.execute(
        """
        WITH matches AS (
            SELECT f.predicted_at - r.actual_arrival AS delta
            FROM public.paani_forecasts f
            JOIN public.reports r ON r.id = f.outcome_report_id
            WHERE f.locality_id = %s AND r.locality_id = f.locality_id
              AND f.status = 'matched' AND r.source = 'resident' AND NOT r.excluded
              AND r.actual_arrival > f.issued_at AND f.predicted_at > f.issued_at
        )
        SELECT count(*) AS count,
               count(*) FILTER (WHERE delta <= %s) AS early,
               count(*) FILTER (WHERE delta >= %s) AS late,
               count(*) FILTER (WHERE delta > %s AND delta < %s) AS on_time,
               round(avg(abs(extract(epoch FROM delta))) / 3600, 3)::float8 AS mae_hours,
               round(max(abs(extract(epoch FROM delta))) / 3600, 3)::float8 AS worst_error_hours
        FROM matches
        """,
        (lid, -HALF_MINUTE, HALF_MINUTE, -HALF_MINUTE, HALF_MINUTE),
    ).fetchone()


def issue(db, lid, prediction):
    when = prediction["predicted_next_arrival"]
    if when is None:
        return
    # Keep a real report as the ledger reference. A median can fall between
    # two reports and can move as neighbours enter more times for this supply.
    anchor = prediction["arrival_groups"][-1]["first"]
    # Do not backdate forecasts created by entering old history.
    db.execute(
        """
        INSERT INTO public.paani_forecasts
        (locality_id, issued_at, based_on, predicted_at, method, window_start, window_end)
        SELECT %s, ts, %s, %s, %s, %s, %s FROM (SELECT clock_timestamp() AS ts) t
        WHERE %s > ts
    """,
        (
            lid,
            anchor,
            when,
            prediction["forecast_method"],
            prediction["prediction_window_start"],
            prediction["prediction_window_end"],
            when,
        ),
    )


def first_at(db, lid, arrival):
    """The locality lock serializes changes, including simultaneous submissions."""
    return db.execute(
        """SELECT duration_minutes FROM public.reports WHERE locality_id=%s
           AND source='resident' AND actual_arrival=%s AND NOT excluded
           ORDER BY id LIMIT 1""",
        (lid, arrival),
    ).fetchone()


def save_report(db, report, *, undo_hash=None):
    lid = report.locality_id
    check_locality(db, lid, lock=True)  # Serialize reports for this locality only.
    arrival = report.actual_arrival
    repeated = first_at(db, lid, arrival) is not None
    # Recheck against this locality under the same lock as the insert. An
    # unconfirmed clock flip must not save, score a forecast or send a push.
    period = half(arrival)
    if not repeated:
        timing = timing_history(db, lid)
        if getattr(report, "confirmed_period", None) != period:
            prior = [r["actual_arrival"] for r in reversed(timing)]
            reference = opposite_reference(prior, arrival)
            if reference:
                raise HTTPException(409, {
                    "code": "check_period", "period": period, "reference": reference.isoformat()
                })
    # The unique pending index permits at most one match per locality.
    # Save the undo digest and fetch the pending round in the same trip.
    row = db.execute(
        """
        WITH saved AS (
            INSERT INTO public.reports (locality_id, actual_arrival, duration_minutes,
                                        source, received_at, undo_hash)
            VALUES (%s, %s, %s, 'resident', clock_timestamp(), %s)
            RETURNING id, locality_id, actual_arrival, duration_minutes
        )
        SELECT s.id, s.actual_arrival, s.duration_minutes,
               f.id AS pending_id, f.based_on, f.issued_at
        FROM saved s LEFT JOIN public.paani_forecasts f
          ON f.locality_id = s.locality_id AND f.status = 'pending'
        """,
        (lid, arrival, report.duration_minutes, undo_hash),
    ).fetchone()
    if repeated:
        # This row has its own undo receipt. It cannot close a round or
        # replace a pending forecast, even when it repeats an older start.
        return row["id"], True
    # No other writer can change this locality while we hold the lock.
    # The prior distinct starts are newest first, including for backfills.
    if len(timing) < TIMING_LIMIT:
        timing.append(row)
    elif arrival > timing[-1]["actual_arrival"]:
        timing[-1] = row
    prediction = calculate(timing)
    pending_id = row["pending_id"]
    # Recompute the live estimate, but never score a forecast against another
    # account of its own supply. This also covers earlier starts reported later.
    latest = prediction["arrival_groups"][-1]
    in_latest = latest["first"] <= arrival <= latest["last"]
    if (pending_id is not None and in_latest
            and latest["first"] <= row["based_on"] <= latest["last"]):
        return row["id"], False
    if pending_id is not None and in_latest and latest["first"] > row["based_on"]:
        # A late entry for an event before issue cannot demonstrate predictive skill.
        status = "matched" if arrival > row["issued_at"] else "late"
        db.execute(
            """UPDATE public.paani_forecasts SET status=%s, outcome_report_id=%s
                      WHERE id=%s""",
            (status, row["id"], pending_id),
        )
    elif pending_id is not None:
        db.execute(
            "UPDATE public.paani_forecasts SET status='revised' WHERE id=%s", (pending_id,)
        )
    issue(db, lid, prediction)
    return row["id"], False


def moderate(db, lid, report_id, excluded):
    check_locality(db, lid, lock=True)
    row = db.execute(
        """SELECT excluded, actual_arrival FROM public.reports
                        WHERE id=%s AND locality_id=%s AND source='resident'""",
        (report_id, lid),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Resident report not found.")
    if row["excluded"] == excluded:
        return
    prior = first_at(db, lid, row["actual_arrival"])
    db.execute("UPDATE public.reports SET excluded=%s WHERE id=%s", (excluded, report_id))
    # Never rewrite old predictions. Retire open or invalidated checks explicitly.
    db.execute(
        """UPDATE public.paani_forecasts SET status='excluded'
                  WHERE outcome_report_id=%s""",
        (report_id,),
    )
    if first_at(db, lid, row["actual_arrival"]) == prior:
        # A matching time with the same duration still represents this supply.
        return
    db.execute(
        """UPDATE public.paani_forecasts SET status='revised'
                  WHERE locality_id=%s AND status='pending'""",
        (lid,),
    )
    issue(db, lid, calculate(timing_history(db, lid)))
