
import os
from datetime import datetime, timedelta
from statistics import median
from math import ceil

import psycopg
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation, ForeignKeyViolation
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is not configured")

app = FastAPI(
    title="Paani API",
    description="Water supply monitoring and prediction platform",
    version="1.0.0"
)


# PostgreSQL database connection
def get_connection():
    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        sslmode="require"
    )


# Request formats
class Locality(BaseModel):
    name: str


class SupplyReport(BaseModel):
    locality_id: int
    actual_arrival: datetime
    duration_minutes: int = Field(gt=0)
    source: str = "resident"


# Home endpoint
@app.get("/")
def home():
    return {
        "message": "Welcome to Paani!",
        "status": "running"
    }


# Add a locality
@app.post("/localities")
def add_locality(locality: Locality):
    name = locality.name.strip()

    if not name:
        raise HTTPException(
            status_code=422,
            detail="Locality name cannot be empty"
        )

    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO localities (name)
                    VALUES (%s)
                    RETURNING id
                    """,
                    (name,)
                )
                locality_id = cursor.fetchone()["id"]

        return {
            "message": "Locality added successfully",
            "id": locality_id,
            "name": name
        }

    except UniqueViolation:
        raise HTTPException(
            status_code=409,
            detail="This locality already exists"
        )


# Retrieve all localities
@app.get("/localities")
def get_localities():
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, name FROM localities ORDER BY id"
            )
            rows = cursor.fetchall()

    return rows


# Add a water-supply report
@app.post("/reports")
def add_report(report: SupplyReport):
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM localities WHERE id = %s",
                    (report.locality_id,)
                )

                if cursor.fetchone() is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Locality not found"
                    )

                cursor.execute(
                    """
                    INSERT INTO reports (
                        locality_id,
                        actual_arrival,
                        duration_minutes,
                        source
                    )
                    VALUES (%s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        report.locality_id,
                        report.actual_arrival,
                        report.duration_minutes,
                        report.source
                    )
                )

                report_id = cursor.fetchone()["id"]

        return {
            "message": "Water-supply report saved successfully",
            "report_id": report_id,
            "locality_id": report.locality_id
        }

    except ForeignKeyViolation:
        raise HTTPException(
            status_code=404,
            detail="Locality not found"
        )


# Retrieve all reports
@app.get("/reports")
def get_reports():
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    reports.id,
                    localities.name AS locality,
                    reports.actual_arrival,
                    reports.duration_minutes,
                    reports.source
                FROM reports
                JOIN localities
                    ON reports.locality_id = localities.id
                ORDER BY reports.id DESC
                """
            )
            rows = cursor.fetchall()

    return rows


# Retrieve reports for one locality
@app.get("/localities/{locality_id}/reports")
def get_locality_reports(locality_id: int):
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM localities WHERE id = %s",
                (locality_id,)
            )

            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=404,
                    detail="Locality not found"
                )

            cursor.execute(
                """
                SELECT
                    id,
                    actual_arrival,
                    duration_minutes,
                    source
                FROM reports
                WHERE locality_id = %s
                ORDER BY id DESC
                """,
                (locality_id,)
            )
            rows = cursor.fetchall()

    return rows


# Walk-forward evaluation: each forecast uses only earlier observed intervals.
# These are gaps between reports, not necessarily every actual supply event.
def evaluate_intervals(intervals):
    errors = {"median": [], "mean": [], "last_interval": []}
    records = []
    for i in range(2, len(intervals)):
        history = intervals[:i]
        actual = intervals[i]
        forecasts = {
            "median": median(history),
            "mean": sum(history) / len(history),
            "last_interval": history[-1],
        }
        for method, forecast in forecasts.items():
            errors[method].append(abs(actual - forecast))
        records.append({"actual_interval_hours": actual,
                        "predicted_interval_hours": forecasts["median"]})

    count = len(records)
    mae = {method: round(sum(values) / count, 2) if count else None
           for method, values in errors.items()}
    # An empirical error band, not a calibrated probability or guarantee.
    radius = None
    if count >= 5:
        ordered = sorted(errors["median"])
        radius = ordered[ceil(0.8 * count) - 1]
    return count, mae, radius


# Water-arrival prediction
@app.get("/localities/{locality_id}/prediction")
def predict_next_arrival(locality_id: int, source: str = "resident"):
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM localities WHERE id = %s",
                (locality_id,)
            )

            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=404,
                    detail="Locality not found"
                )

            cursor.execute(
                """
                SELECT DISTINCT actual_arrival
                FROM reports
                WHERE locality_id = %s AND source = %s
                ORDER BY actual_arrival ASC
                """,
                (locality_id, source)
            )
            rows = cursor.fetchall()

    if len(rows) < 2:
        raise HTTPException(
            status_code=422,
            detail="At least two observations are required"
        )

    arrivals = [
        row["actual_arrival"]
        for row in rows
    ]

    intervals = []

    for i in range(1, len(arrivals)):
        difference = (
            arrivals[i] - arrivals[i - 1]
        ).total_seconds() / 3600

        if difference > 0:
            intervals.append(difference)

    if not intervals:
        raise HTTPException(
            status_code=422,
            detail="No valid arrival intervals found"
        )

    sorted_intervals = sorted(intervals)

    average_hours = sum(intervals) / len(intervals)
    median_hours = median(sorted_intervals)

    variance = sum(
        (value - average_hours) ** 2
        for value in intervals
    ) / len(intervals)

    standard_deviation = variance ** 0.5

    variability_percent = (
        standard_deviation / average_hours * 100
        if average_hours > 0
        else 0
    )

    if len(arrivals) >= 20 and variability_percent <= 10:
        reliability = "high"
    elif len(arrivals) >= 10 and variability_percent <= 20:
        reliability = "medium"
    else:
        reliability = "low"

    latest_arrival = arrivals[-1]

    predicted_arrival = (
        latest_arrival + timedelta(hours=median_hours)
    )

    backtest_count, backtest_mae, radius = evaluate_intervals(intervals)
    window_start = None
    window_end = None
    if radius is not None:
        window_start = latest_arrival + timedelta(hours=max(0, median_hours - radius))
        window_end = latest_arrival + timedelta(hours=median_hours + radius)

    return {
        "locality_id": locality_id,
        "observations": len(arrivals),
        "average_interval_hours": round(average_hours, 2),
        "median_interval_hours": round(median_hours, 2),
        "variability_percent": round(variability_percent, 2),
        "reliability": reliability,
        "latest_arrival": latest_arrival.isoformat(),
        "predicted_next_arrival": predicted_arrival.isoformat(),
        "prediction_type": "experimental",
        "data_source": source,
        "forecast_method": "median_interval",
        "backtest_count": backtest_count,
        "backtest_mae_hours": backtest_mae,
        "prediction_window_start": window_start.isoformat() if window_start else None,
        "prediction_window_end": window_end.isoformat() if window_end else None,
        "window_method": "empirical_80th_percentile_absolute_error" if radius is not None else None,
        "window_note": "Provisional range based on past reported gaps, not a calibrated probability." if radius is not None else "Insufficient backtest history for a range.",
        "data_note": "Missing reports do not establish that no water arrived."
    }


from pathlib import Path
from fastapi.staticfiles import StaticFiles

frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="frontend")
