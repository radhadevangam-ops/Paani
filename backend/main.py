"""FastAPI app for PAANI. Run from the repository root."""

import os
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Literal

import psycopg
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Depends, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from . import alerts, comparison, store, visits
from .forecast import IST, weekday_outlook
from .guard import PublicGuard, ResidentCors

load_dotenv()
app = FastAPI(title="PAANI", version="2.17.0")
app.add_middleware(PublicGuard)
app.add_middleware(ResidentCors)
app.include_router(visits.router)
app.include_router(comparison.router)
app.include_router(alerts.router)
Source = Literal["resident", "simulated"]


class Arrival(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actual_arrival: AwareDatetime
    duration_minutes: int = Field(gt=0, le=1440, strict=True)

    @field_validator("actual_arrival")
    @classmethod
    def normalize(cls, value):
        try:
            utc = value.astimezone(timezone.utc)
            year = utc.astimezone(IST).year
        except OverflowError:
            raise ValueError("Arrival is outside the supported calendar.") from None
        if not 2000 <= year <= 2100:
            raise ValueError("Arrival is outside the supported calendar.")
        return utc


class SupplyReport(Arrival):
    locality_id: int = Field(gt=0, le=2**63 - 1, strict=True)
    duration_minutes: int | None = Field(default=None, gt=0, le=1440, strict=True)
    source: Literal["resident"] = "resident"
    confirmed_period: Literal["AM", "PM"] | None = None


class UndoReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    locality_id: int = Field(gt=0, le=2**63 - 1)
    undo_token: str = Field(max_length=128, repr=False)


class Replay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reports: list[Arrival] = Field(max_length=250)


class Locality(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def printable(cls, value):
        if not value.isprintable():
            raise ValueError("Invalid locality name.")
        return value


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    excluded: bool


def require_admin(x_admin_key: str = Header(default="")):
    key = os.getenv("PAANI_ADMIN_KEY", "")
    if not key or not secrets.compare_digest(key.encode(), x_admin_key.encode()):
        raise HTTPException(403, "A valid administrator key is required.")


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    # FastAPI's default errors can echo arbitrary request fields and values.
    hints = {
        "duration_minutes": "Enter a whole number of minutes from 1 to 1440.",
        "actual_arrival": "Enter a valid arrival date and time with a time zone.",
        "predicted_at": "Enter a valid estimate with a date, time and time zone.",
        "locality_id": "Select a valid locality.",
        "name": "Use a locality name with 1 to 80 printable characters.",
        "reports": "Send a list of at most 250 simulated reports.",
    }
    errors = exc.errors()
    loc = errors[0].get("loc") if errors else None
    detail = hints.get(loc[-1] if loc else None, "Check the request fields and try again.")
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(psycopg.Error)
async def storage_error(request, exc):
    # Connection errors can contain server details. Do not send those to the page.
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Resident reports are temporarily unavailable. Please try again later."
        },
    )


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/app/")


@app.get("/health")
def health():
    resident = bool(os.getenv("DATABASE_URL"))
    return {
        "status": "running",
        "resident_configured": resident,
        "admin_configured": resident and bool(os.getenv("PAANI_ADMIN_KEY")),
    }


@app.post("/demo/replay")
def replay(payload: Replay):
    # No database call and no user-supplied source. All demo records are simulated.
    rows = [dict(item.model_dump(), source="simulated") for item in payload.reports]
    rows.sort(key=lambda r: r["actual_arrival"], reverse=True)
    return {
        "reports": rows,
        "prediction": dict(store.calculate(rows), data_source="simulated"),
        "ledger": [],
        "ledger_summary": store.empty_summary(),
    }


@app.get("/localities")
def localities():
    with store.connect() as db:
        return db.execute("SELECT id, name FROM public.localities ORDER BY name").fetchall()


@app.post("/localities", dependencies=[Depends(require_admin)])
def add_locality(locality: Locality):
    name = locality.name
    with store.connect() as db:
        row = db.execute(
            """INSERT INTO public.localities (name) VALUES (%s)
                            ON CONFLICT DO NOTHING RETURNING id, name""",
            (name,),
        ).fetchone()
        if not row:
            raise HTTPException(409, "This locality already exists.")
        return row


@app.patch("/admin/{lid}/locality", dependencies=[Depends(require_admin)])
def rename_locality(lid: int, locality: Locality):
    name = locality.name
    try:
        with store.connect() as db:
            store.check_locality(db, lid, lock=True)
            return db.execute(
                """UPDATE public.localities SET name=%s WHERE id=%s
                                 RETURNING id, name""",
                (name, lid),
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "This locality already exists.")


@app.post("/reports", status_code=201)
def add_report(report: SupplyReport, background_tasks: BackgroundTasks):
    now = datetime.now(timezone.utc)
    if report.actual_arrival > now:
        raise HTTPException(422, "Please report an arrival that has already happened.")
    # Historical arrivals keep their real supply time. The database timestamps
    # the submission independently, including for the ten-minute undo window.
    if (
        report.duration_minutes is not None
        and report.actual_arrival + timedelta(minutes=report.duration_minutes) > now
    ):
        raise HTTPException(
            422, "Duration exceeds the time since arrival. Leave it blank if water is still running."
        )
    token = secrets.token_urlsafe(32)
    with store.connect() as db:
        report_id, repeated = store.save_report(
            db, report, undo_hash=sha256(token.encode()).digest()
        )
    # Only committed resident arrivals can notify. Never hold up a report for delivery.
    if not repeated and report.duration_minutes is None and now - report.actual_arrival < alerts.FRESH:
        background_tasks.add_task(alerts.notify_arrival, report.locality_id, report_id)
    receipt = {"report_id": report_id, "locality_id": report.locality_id, "undo_token": token}
    if repeated:
        receipt["same_time"] = True
    return receipt


@app.post("/reports/{report_id}/undo")
def undo_report(report_id: int, receipt: UndoReport):
    unavailable = HTTPException(404, "This report cannot be undone.")
    lid = receipt.locality_id
    digest = sha256(receipt.undo_token.encode()).digest()
    with store.connect() as db:
        # Use the same lock order as submissions and administrative moderation.
        try:
            store.check_locality(db, lid, lock=True)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise unavailable from None
            raise
        row = db.execute(
            """SELECT undo_hash FROM public.reports
               WHERE id=%s AND locality_id=%s AND source='resident' AND NOT excluded
                 AND received_at > clock_timestamp() - interval '10 minutes'
                 AND received_at <= clock_timestamp()
               FOR UPDATE""",
            (report_id, lid),
        ).fetchone()
        expected = row["undo_hash"] if row else None
        if not secrets.compare_digest(digest, expected or bytes(32)) or not expected:
            raise unavailable
        store.moderate(db, lid, report_id, True)
        db.execute("UPDATE public.reports SET undo_hash=NULL WHERE id=%s", (report_id,))
    return {"report_id": report_id, "excluded": True}


@app.get("/reports")
def reports(source: Source = "resident"):
    with store.connect() as db:
        return db.execute(
            """
            SELECT r.id, l.name AS locality, r.actual_arrival, r.duration_minutes, r.source
            FROM public.reports r JOIN public.localities l ON r.locality_id = l.id
            WHERE NOT r.excluded AND r.source=%s ORDER BY r.actual_arrival DESC LIMIT 250
        """,
            (source,),
        ).fetchall()


@app.get("/localities/{lid}/reports")
def locality_reports(lid: int, source: Source = "resident"):
    with store.connect() as db:
        store.check_locality(db, lid)
        return store.history(db, lid, source)


@app.get("/localities/{lid}/prediction")
def prediction(lid: int, source: Source = "resident"):
    return overview(lid, source)["prediction"]


@app.get("/localities/{lid}/overview")
def overview(lid: int, source: Source = "resident"):
    with store.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        store.check_locality(db, lid)
        rows = store.history(db, lid, source)
        timing = store.timing_history(db, lid, source, rows)
        prediction = dict(store.calculate(timing), locality_id=lid, data_source=source)
        if source == "resident":
            # Time-dependent hints must never change the replay or a saved forecast.
            outlook = weekday_outlook(prediction, datetime.now(IST))
            if outlook:
                prediction["weekday_outlook"] = outlook
        return {
            "reports": rows,
            "prediction": prediction,
            "ledger": store.ledger(db, lid) if source == "resident" else [],
            "ledger_summary": (
                store.ledger_summary(db, lid) if source == "resident" else store.empty_summary()
            ),
            **({"comparison": comparison.summary(db, lid)} if source == "resident" else {}),
        }


@app.get("/admin/{lid}/reports", dependencies=[Depends(require_admin)])
def review_reports(lid: int):
    with store.connect() as db:
        store.check_locality(db, lid)
        return store.history(db, lid, include_excluded=True)


@app.patch("/admin/{lid}/reports/{report_id}", dependencies=[Depends(require_admin)])
def review(lid: int, report_id: int, update: Review):
    with store.connect() as db:
        store.moderate(db, lid, report_id, update.excluded)
    return {"report_id": report_id, "excluded": update.excluded}


class DashboardFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        # Keep local copies, but check for a new version before reusing them.
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/app", DashboardFiles(directory=frontend_dir, html=True), name="frontend")
