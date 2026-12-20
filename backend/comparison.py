"""Optional resident estimates paired with a fixed, previously issued forecast."""

from datetime import timezone
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from . import store

router = APIRouter()


class Estimate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    forecast_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    predicted_at: AwareDatetime
    receipt: str = Field(strict=True, pattern="^[0-9a-f]{32}$", repr=False)

    @field_validator("predicted_at", mode="before")
    @classmethod
    def require_iso_string(cls, value):
        # Pydantic also accepts Unix timestamps. Require an explicit date and time.
        if not isinstance(value, str) or value[10:11] not in ("T", "t"):
            raise ValueError("Expected an ISO date and time.")
        return value

    @field_validator("predicted_at")
    @classmethod
    def normalize(cls, value):
        try:
            return value.astimezone(timezone.utc)
        except OverflowError:
            raise ValueError("Estimate outside the supported calendar.") from None


@router.post("/localities/{lid}/estimates", status_code=201)
def submit(lid: Annotated[int, Path(gt=0, le=2**63 - 1)], estimate: Estimate):
    # Keep the digest specific to this forecast even if a browser reuses a receipt.
    digest = sha256(f"{estimate.forecast_id}:{estimate.receipt}".encode()).digest()
    with store.connect() as db:
        # Reports, undo, and moderation all acquire this lock before closing a forecast.
        store.check_locality(db, lid, lock=True)
        result = db.execute(
            """
            WITH instant AS (
                SELECT clock_timestamp() AS ts, %s::timestamptz AS guess
            ), candidate AS (
                SELECT * FROM instant WHERE guess > ts AND guess <= ts + interval '720 hours'
            ), saved AS (
                INSERT INTO paani_comparison.resident_estimates
                    (forecast_id, receipt_hash, predicted_at, submitted_at)
                SELECT f.id, %s, c.guess, c.ts
                FROM public.paani_forecasts f CROSS JOIN candidate c
                WHERE f.id = %s AND f.locality_id = %s
                  AND f.status = 'pending' AND f.outcome_report_id IS NULL
                  AND f.issued_at < c.ts AND c.ts < f.predicted_at
                ON CONFLICT DO NOTHING RETURNING forecast_id
            )
            SELECT EXISTS(SELECT 1 FROM candidate) AS valid, EXISTS(SELECT 1 FROM saved) AS saved
            """,
            (estimate.predicted_at, digest, estimate.forecast_id, lid),
        ).fetchone()
        if not result["valid"]:
            raise HTTPException(422, "Choose a future time within the next 30 days.")
        if not result["saved"]:
            raise HTTPException(409, "This round is closed or your estimate was already saved.")
    return {"forecast_id": estimate.forecast_id, "saved": True}


def summary(db, lid):
    # A late report can reveal that an otherwise timely estimate arrived after the
    # water. Keep only estimates made before that actual event. Average within
    # each event first so a popular round has the same weight as any other round.
    return db.execute(
        """
        WITH paired AS (
            SELECT f.id, count(*) AS estimates,
                   abs(extract(epoch FROM f.predicted_at - r.actual_arrival)) AS paani_error,
                   avg(abs(extract(epoch FROM e.predicted_at - r.actual_arrival))) AS human_error
            FROM public.paani_forecasts f
            JOIN public.reports r ON r.id = f.outcome_report_id AND r.locality_id = f.locality_id
            JOIN paani_comparison.resident_estimates e ON e.forecast_id = f.id
            WHERE f.locality_id = %s AND f.status = 'matched'
              AND r.source = 'resident' AND NOT r.excluded
              AND f.issued_at < e.submitted_at AND e.submitted_at < f.predicted_at
              AND e.submitted_at < r.actual_arrival AND r.actual_arrival <= clock_timestamp()
            GROUP BY f.id, f.predicted_at, r.actual_arrival
        )
        SELECT (
            SELECT id FROM public.paani_forecasts
            WHERE locality_id = %s AND status = 'pending' AND outcome_report_id IS NULL
              AND issued_at < clock_timestamp() AND clock_timestamp() < predicted_at
        ) AS open_forecast_id,
        count(*) AS matched_events, coalesce(sum(estimates), 0)::bigint AS estimates,
        round(avg(paani_error) / 3600, 3)::float8 AS paani_mae_hours,
        round(avg(human_error) / 3600, 3)::float8 AS resident_mae_hours
        FROM paired
        """,
        (lid, lid),
    ).fetchone()
