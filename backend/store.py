"""PostgreSQL operations for the resident workflow. The replay never calls these."""

import os

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from .forecast import forecast, GROUP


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
        SELECT id, actual_arrival, duration_minutes, source, excluded
        FROM public.reports WHERE locality_id = %s AND source = %s
        AND (NOT excluded OR %s)
        ORDER BY actual_arrival DESC, id DESC LIMIT 250
    """,
        (lid, source, include_excluded),
    ).fetchall()


def calculate(rows):
    return forecast(r["actual_arrival"] for r in rows)


def ledger(db, lid):
    # Keep the prediction as issued. Only an outcome observed after issue is scored.
    return db.execute(
        """
        SELECT f.id, f.issued_at, f.based_on, f.predicted_at, f.method, f.status,
               f.window_start, f.window_end, r.actual_arrival,
               CASE WHEN f.status = 'matched' THEN
                 round(abs(extract(epoch FROM (r.actual_arrival - f.predicted_at))) / 3600, 3)
               END AS error_hours
        FROM public.paani_forecasts f
        LEFT JOIN public.reports r ON r.id = f.outcome_report_id
        WHERE f.locality_id = %s ORDER BY f.id DESC LIMIT 25
    """,
        (lid,),
    ).fetchall()


def issue(db, lid, prediction):
    when = prediction["predicted_next_arrival"]
    if when is None:
        return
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
            prediction["latest_arrival"],
            when,
            prediction["forecast_method"],
            prediction["prediction_window_start"],
            prediction["prediction_window_end"],
            when,
        ),
    )


def save_report(db, report):
    lid = report.locality_id
    check_locality(db, lid, lock=True)  # Serialize reports for this locality only.
    arrival = report.actual_arrival
    if db.execute(
        """SELECT id FROM public.reports WHERE locality_id=%s
                     AND source='resident' AND actual_arrival=%s AND NOT excluded""",
        (lid, arrival),
    ).fetchone():
        raise HTTPException(409, "This arrival time is already recorded.")
    row = db.execute(
        """
        INSERT INTO public.reports (locality_id, actual_arrival, duration_minutes,
                                    source, received_at)
        VALUES (%s, %s, %s, 'resident', clock_timestamp()) RETURNING id
    """,
        (lid, arrival, report.duration_minutes),
    ).fetchone()
    pending = db.execute(
        """SELECT * FROM public.paani_forecasts
                            WHERE locality_id=%s AND status='pending'""",
        (lid,),
    ).fetchone()
    if pending and arrival > pending["based_on"] + GROUP:
        # A late entry for an event before issue cannot demonstrate predictive skill.
        status = "matched" if arrival > pending["issued_at"] else "late"
        db.execute(
            """UPDATE public.paani_forecasts SET status=%s, outcome_report_id=%s
                      WHERE id=%s""",
            (status, row["id"], pending["id"]),
        )
    elif pending and arrival >= pending["based_on"]:
        return row["id"]  # Another report in the same group. Leave the forecast alone.
    elif pending:
        db.execute(
            "UPDATE public.paani_forecasts SET status='revised' WHERE id=%s", (pending["id"],)
        )
    issue(db, lid, calculate(history(db, lid)))
    return row["id"]


def moderate(db, lid, report_id, excluded):
    check_locality(db, lid, lock=True)
    row = db.execute(
        """SELECT excluded FROM public.reports
                        WHERE id=%s AND locality_id=%s AND source='resident'""",
        (report_id, lid),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Resident report not found.")
    if row["excluded"] == excluded:
        return
    db.execute("UPDATE public.reports SET excluded=%s WHERE id=%s", (excluded, report_id))
    # Never rewrite old predictions. Retire open or invalidated checks explicitly.
    db.execute(
        """UPDATE public.paani_forecasts SET status='excluded'
                  WHERE outcome_report_id=%s""",
        (report_id,),
    )
    db.execute(
        """UPDATE public.paani_forecasts SET status='revised'
                  WHERE locality_id=%s AND status='pending'""",
        (lid,),
    )
    issue(db, lid, calculate(history(db, lid)))
