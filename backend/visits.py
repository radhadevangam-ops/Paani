"""Count each resident page view without grouping by browser."""

import secrets
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import store
from .guard import DASHBOARD_ORIGIN

router = APIRouter()
PENDING_SECONDS = 60
# The pilot runs a single worker. Pending requests contain only a random
# challenge and its expiry. The read quota bounds their number to 600.
pending: dict[str, float] = {}
pending_lock = Lock()


class PageOpen(BaseModel):
    # Clients cannot set a count, an event date or a visitor identity.
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=32, repr=False)


def eligible(request: Request):
    headers = request.headers
    ua = headers.get("user-agent", "").lower()
    purpose = (headers.get("purpose", "") + headers.get("sec-purpose", "")).lower()
    return (
        ua
        and not any(word in ua for word in (
            "bot", "crawler", "spider", "preview", "headless", "lighthouse",
            "curl/", "wget/", "python-", "facebookexternalhit", "monitor",
        ))
        and "prefetch" not in purpose
        and "prerender" not in purpose
        and (
            headers.get("sec-fetch-site", "same-origin") == "same-origin"
            or headers.get("origin") == DASHBOARD_ORIGIN
        )
        and headers.get("dnt") != "1"
        and headers.get("sec-gpc") != "1"
    )


def issue_challenge():
    token = secrets.token_urlsafe(24)
    with pending_lock:
        now = monotonic()
        while pending:
            oldest = next(iter(pending))
            if pending[oldest] > now:
                break
            del pending[oldest]
        pending[token] = now + PENDING_SECONDS
    return token


def consume(token: str):
    # Duplicate confirmations, including concurrent deliveries, count at most once.
    with pending_lock:
        return pending.pop(token, 0) > monotonic()


def counter(increment=False):
    with store.connect() as db:
        if increment:
            return db.execute(
                """UPDATE paani_metrics.visit_counter SET total_visits = total_visits + 1
                   WHERE singleton RETURNING total_visits, started_at"""
            ).fetchone()
        return db.execute(
            "SELECT total_visits, started_at FROM paani_metrics.visit_counter WHERE singleton"
        ).fetchone()


@router.get("/visits")
def total(request: Request, opening: bool = Query(False, alias="open")):
    # Each tab gets its own single-use confirmation, including immediate reloads.
    result = counter()
    if opening and eligible(request):
        result["token"] = issue_challenge()
    return result


@router.post("/visits", include_in_schema=False)
def opened(request: Request, payload: PageOpen):
    host = request.headers.get("host", "")
    allowed = {f"https://{host}", DASHBOARD_ORIGIN}
    if request.url.hostname in {"127.0.0.1", "localhost", "::1"}:
        allowed.add(f"http://{host}")
    if (
        not eligible(request)
        or request.headers.get("origin") not in allowed
        or not consume(payload.token)
    ):
        return counter()
    return counter(increment=True)
