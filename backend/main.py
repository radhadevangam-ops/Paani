"""FastAPI app for PAANI. Run from the repository root."""

import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from . import store

load_dotenv()
app = FastAPI(title="PAANI", version="2.0.1")
Source = Literal["resident", "simulated"]


class Arrival(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actual_arrival: AwareDatetime
    duration_minutes: int = Field(gt=0, le=1440, strict=True)

    @field_validator("actual_arrival")
    @classmethod
    def normalize(cls, value):
        utc = value.astimezone(timezone.utc)
        if not 2000 <= utc.year <= 2100:
            raise ValueError("Arrival is outside the supported calendar.")
        return utc


class SupplyReport(Arrival):
    locality_id: int = Field(gt=0)
    source: Literal["resident"] = "resident"


class Replay(BaseModel):
    reports: list[Arrival] = Field(max_length=250)


class Locality(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class Review(BaseModel):
    excluded: bool


def require_admin(x_admin_key: str = Header(default="")):
    key = os.getenv("PAANI_ADMIN_KEY", "")
    if not key or not secrets.compare_digest(key.encode(), x_admin_key.encode()):
        raise HTTPException(403, "A valid administrator key is required.")


@app.exception_handler(psycopg.Error)
async def storage_error(request, exc):
    # Connection errors can contain server details. Do not send those to the page.
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Resident storage unavailable. Check the database connection and schema."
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
    if len({r["actual_arrival"] for r in rows}) != len(rows):
        raise HTTPException(409, "This arrival time is already recorded.")
    return {
        "reports": rows,
        "prediction": dict(store.calculate(rows), data_source="simulated"),
        "ledger": [],
    }


@app.get("/localities")
def localities():
    with store.connect() as db:
        return db.execute("SELECT id, name FROM public.localities ORDER BY name").fetchall()


@app.post("/localities", dependencies=[Depends(require_admin)])
def add_locality(locality: Locality):
    name = locality.name.strip()
    if not name:
        raise HTTPException(422, "Locality name cannot be empty.")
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
    name = locality.name.strip()
    if not name:
        raise HTTPException(422, "Locality name cannot be empty.")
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
def add_report(report: SupplyReport):
    if report.actual_arrival > datetime.now(timezone.utc):
        raise HTTPException(422, "Please report an arrival that has already happened.")
    with store.connect() as db:
        report_id = store.save_report(db, report)
    return {"report_id": report_id, "locality_id": report.locality_id}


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
        return {
            "reports": rows,
            "prediction": dict(store.calculate(rows), locality_id=lid, data_source=source),
            "ledger": store.ledger(db, lid) if source == "resident" else [],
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
