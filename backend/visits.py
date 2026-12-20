"""One public aggregate. No visit history or persistent visitor identifiers."""

import secrets
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from . import store

router = APIRouter()
COOKIE = "paani_visit"
WINDOW = 30 * 60
PENDING_SECONDS = 60
# The pilot runs a single worker. Pending requests contain only a random
# challenge and its expiry. The read quota bounds their number to 600.
pending: dict[str, float] = {}
pending_lock = Lock()


class PageOpen(BaseModel):
    # Clients cannot set a count, an event date or a visitor identity.
    model_config = ConfigDict(extra="forbid")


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
        and headers.get("sec-fetch-site", "same-origin") == "same-origin"
        and headers.get("dnt") != "1"
        and headers.get("sec-gpc") != "1"
    )


def marker(request: Request, response: Response, value: str, seconds: int):
    response.set_cookie(
        COOKIE, value, max_age=seconds, path="/visits", httponly=True,
        secure=request.url.hostname not in {"127.0.0.1", "localhost", "::1"},
        samesite="strict",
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
def total(request: Request, response: Response, opening: bool = Query(False, alias="open")):
    # Ordinary reads and automatic updates never start or extend a session.
    result = counter()
    if opening and eligible(request) and request.cookies.get(COOKIE) != "active":
        marker(request, response, issue_challenge(), PENDING_SECONDS)
    return result


@router.post("/visits", include_in_schema=False)
def opened(request: Request, response: Response, payload: PageOpen):
    host = request.headers.get("host", "")
    allowed = {f"https://{host}"}
    if request.url.hostname in {"127.0.0.1", "localhost", "::1"}:
        allowed.add(f"http://{host}")
    cookie = request.cookies.get(COOKIE, "")
    if (
        not eligible(request)
        or request.headers.get("origin") not in allowed
        or (cookie != "active" and not consume(cookie))
    ):
        return counter()
    result = counter(increment=cookie != "active")
    # After confirmation every browser has the same non-identifying marker.
    marker(request, response, "active", WINDOW)
    return result
