"""Opt-in Web Push for newly reported, still-running water supplies."""

import json
import logging
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Literal

import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import APIRouter, HTTPException
from py_vapid import Vapid
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pywebpush import WebPushException, webpush

from . import store
from .forecast import IST

router = APIRouter(prefix="/push")
logger = logging.getLogger(__name__)
FRESH = timedelta(minutes=15)
# A subscription is untrusted input, never an arbitrary server-side request target.
# Restrict even the Google path to Web Push. Forbid userinfo, ports and fragments.
ENDPOINT = re.compile(
    r"https://(?:fcm\.googleapis\.com/(?:fcm/send|wp)/|web\.push\.apple\.com/"
    r"|updates\.push\.services\.mozilla\.com/(?:w?push)/"
    r"|(?:[a-z0-9-]+\.)*notify\.windows\.com/w/)[a-zA-Z0-9_./?%&+=~:-]+"
)


def encode(data):
    return urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class Device(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    endpoint: str = Field(max_length=2048, repr=False)
    p256dh: str = Field(pattern=r"^[a-zA-Z0-9_-]{87}=?$", repr=False)
    auth: str = Field(pattern=r"^[a-zA-Z0-9_-]{22}(==)?$", repr=False)

    @field_validator("endpoint")
    @classmethod
    def check_service(cls, value):
        if not ENDPOINT.fullmatch(value) or ".." in value:
            raise ValueError("Unsupported push service.")
        return value

    @field_validator("auth", "p256dh")
    @classmethod
    def check_key(cls, value, info):
        data = urlsafe_b64decode(value.rstrip("=") + "==")
        if encode(data) != value.rstrip("="):
            raise ValueError("Invalid key.")
        if info.field_name == "p256dh":
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), data)
        return encode(data)

    def identity(self):
        return self.endpoint, self.p256dh, self.auth


class Subscription(Device):
    locality_id: int = Field(gt=0, le=2**63 - 1)
    language: Literal["en", "te"]


def signing_key(db):
    # Render's local disk is ephemeral. Generate once, even across simultaneous opens.
    query = "SELECT private_pem FROM paani_push.signing_key WHERE singleton"
    saved = db.execute(query).fetchone()
    if saved is None:
        key = Vapid()
        key.generate_keys()
        db.execute(
            """INSERT INTO paani_push.signing_key (private_pem)
               VALUES (%s) ON CONFLICT (singleton) DO NOTHING""",
            (key.private_pem(),),
        )
        saved = db.execute(query).fetchone()
    return Vapid.from_pem(saved["private_pem"])


@router.get("/key")
def public_key():
    with store.connect() as db:
        public = signing_key(db).public_key
    return {"key": encode(public.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))}


@router.post("/subscribe")
def subscribe(device: Subscription):
    with store.connect() as db:
        store.check_locality(db, device.locality_id)
        saved = db.execute(
            """INSERT INTO paani_push.subscriptions AS s
                   (endpoint, p256dh, auth, locality_id, language)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (endpoint) DO UPDATE SET
                   locality_id=excluded.locality_id, language=excluded.language,
                   subscribed_at=CASE WHEN s.locality_id=excluded.locality_id
                                      THEN s.subscribed_at ELSE clock_timestamp() END
               WHERE s.p256dh=excluded.p256dh AND s.auth=excluded.auth
               RETURNING locality_id, language""",
            (*device.identity(), device.locality_id, device.language),
        ).fetchone()
        if not saved:
            raise HTTPException(409, "Renew the notification subscription on this device.")
        return saved


@router.post("/status")
def status(device: Device):
    with store.connect() as db:
        return db.execute(
            """SELECT locality_id, language FROM paani_push.subscriptions
               WHERE endpoint=%s AND p256dh=%s AND auth=%s""",
            device.identity(),
        ).fetchone() or {"locality_id": None}


def remove(device):
    with store.connect() as db:
        db.execute(
            """DELETE FROM paani_push.subscriptions
               WHERE endpoint=%s AND p256dh=%s AND auth=%s""",
            device.identity(),
        )


@router.post("/unsubscribe")
def unsubscribe(device: Device):
    remove(device)
    return {"locality_id": None}


class PushSession(requests.Session):
    def post(self, url, **kwargs):
        return super().post(url, allow_redirects=False, **kwargs)


def deliver(device, key, payload, expires=None):
    """Send a fixed server-generated message. Never log a URL, key or provider body."""
    ttl = 60 if expires is None else int((expires - datetime.now(timezone.utc)).total_seconds())
    if ttl < 1:
        return "expired"
    try:
        with PushSession() as session:
            webpush(
                subscription_info={
                    "endpoint": device.endpoint,
                    "keys": {"auth": device.auth, "p256dh": device.p256dh},
                },
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=key,
                vapid_claims={"sub": "https://paani-yjo1.onrender.com"},
                headers={"Urgency": "high"},
                requests_session=session,
                ttl=ttl,
                timeout=5,
            )
        return "sent"
    except WebPushException as exc:
        code = getattr(exc.response, "status_code", None)
        if code in (404, 410):
            remove(device)
            return "expired"
        logger.warning("Push service rejected a notification (status %s)", code)
    except requests.RequestException:
        logger.warning("Could not reach the push service")
    return "failed"


@router.post("/test")
def test_alert(device: Device):
    # Proof of this subscription is required. There is no broadcast or custom text API.
    with store.connect() as db:
        sub = db.execute(
            """UPDATE paani_push.subscriptions SET tested_at=clock_timestamp()
               WHERE endpoint=%s AND p256dh=%s AND auth=%s
                 AND (tested_at IS NULL OR tested_at < clock_timestamp() - interval '1 minute')
               RETURNING locality_id, language""",
            device.identity(),
        ).fetchone()
        if not sub:
            raise HTTPException(429, "Check your subscription and try again in one minute.")
        key = signing_key(db)
    outcome = deliver(device, key, {"test": True, **sub})
    if outcome == "expired":
        raise HTTPException(410, "Renew alerts on this phone.")
    if outcome != "sent":
        raise HTTPException(502, "The test notification could not be sent.")
    return {"accepted": True}


def claim(db, lid, report_id):
    # Undo and moderation use this lock too. Re-check eligibility after the report commits.
    store.check_locality(db, lid, lock=True)
    report = db.execute(
        """SELECT l.name, r.actual_arrival, r.received_at
           FROM public.reports r JOIN public.localities l ON l.id=r.locality_id
           WHERE r.locality_id=%s AND r.id=%s AND r.source='resident'
             AND NOT r.excluded AND r.duration_minutes IS NULL
             AND r.actual_arrival BETWEEN clock_timestamp() - %s AND clock_timestamp()""",
        (lid, report_id, FRESH),
    ).fetchone()
    if not report:
        return
    phones = db.execute(
        """SELECT endpoint, p256dh, auth, language, locality_id
           FROM paani_push.subscriptions WHERE locality_id=%s AND subscribed_at <= %s""",
        (lid, report["received_at"]),
    ).fetchall()
    if not phones:
        return
    # One hour from the first alert, even if neighbours report at different times.
    claimed = db.execute(
        """INSERT INTO paani_push.last_alert AS a (locality_id) VALUES (%s)
           ON CONFLICT (locality_id) DO UPDATE SET sent_at=clock_timestamp()
           WHERE a.sent_at <= clock_timestamp() - interval '1 hour'
           RETURNING sent_at""",
        (lid,),
    ).fetchone()
    if claimed:
        return report, phones, signing_key(db)


def notify_arrival(lid, report_id):
    """Run after the HTTP response. A push outage must never fail a water report."""
    try:
        with store.connect() as db:
            batch = claim(db, lid, report_id)
        if not batch:
            return
        report, phones, key = batch
        start = report["actual_arrival"]
        payload = {
            "locality_id": lid,
            "name": report["name"],
            "time": start.astimezone(IST).strftime("%I:%M %p").lstrip("0"),
            "report_id": report_id,
        }

        def send(row):
            try:
                phone = Subscription.model_validate(row)
                deliver(phone, key, {**payload, "language": phone.language}, start + FRESH)
            except Exception:
                logger.warning("Could not deliver one arrival notification")

        # No open transaction during network activity. Limit simultaneous connections.
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(send, phones))
    except Exception:
        logger.warning("Water report saved but the notification batch failed")
