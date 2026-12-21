"""Web Push tests. No test contacts a push provider or a resident phone."""
import json
import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import http_ece
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend import alerts, store
from backend.forecast import IST
from main import app

dsn = os.getenv("PAANI_TEST_DSN")


def phone():
    key = ec.generate_private_key(ec.SECP256R1())
    auth = secrets.token_bytes(16)
    return {
        "endpoint": "https://fcm.googleapis.com/fcm/send/" + secrets.token_urlsafe(30),
        "p256dh": alerts.encode(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
        "auth": alerts.encode(auth),
    }, key, auth


def provider(status):
    response = requests.Response()
    response.status_code = status
    response._content = b""
    return response


class PushTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(app, "middleware_stack", None))
        self.client = TestClient(app)

    def test_only_browser_push_services_and_keys(self):
        device, _, _ = phone()
        for url in (
            "https://web.push.apple.com/abc",
            "https://updates.push.services.mozilla.com/wpush/v2/abc",
            "https://wns2-bl2p.notify.windows.com/w/?token=xyz%3D",
        ):
            self.assertEqual(alerts.Device(**dict(device, endpoint=url)).endpoint, url)
        with patch("backend.store.connect", side_effect=AssertionError("opened storage")):
            for other in (
                {"endpoint": "http://web.push.apple.com/abc"},
                {"endpoint": "https://example.org/abc"},
                {"endpoint": "https://fcm.googleapis.com/fcm/send/../other"},
                {"endpoint": "https://web.push.apple.com@localhost/abc"},
                {"endpoint": "https://fcm.googleapis.com/other"},
                {"p256dh": "A" * 87}, {"auth": "bad"}, {"text": "Custom message"},
            ):
                r = self.client.post("/push/status", json={**device, **other})
                self.assertEqual(r.status_code, 422)
                self.assertNotIn(device["auth"], r.text)
                self.assertNotIn(device["endpoint"], r.text)

    def test_encrypted_delivery_and_ttl(self):
        device, key, auth = phone()
        signer = alerts.Vapid()
        signer.generate_keys()
        payload = {"time": "6:15 AM", "name": "గ్రామం"}
        with patch("requests.Session.post", return_value=provider(201)) as post:
            self.assertEqual(alerts.deliver(alerts.Device(**device), signer, payload), "sent")
            kwargs = post.call_args.kwargs
            self.assertFalse(kwargs["allow_redirects"])
            self.assertEqual(kwargs["headers"]["ttl"], "60")
            self.assertEqual(kwargs["headers"]["urgency"], "high")
            self.assertIn("vapid ", kwargs["headers"]["authorization"])
            body = http_ece.decrypt(kwargs["data"], private_key=key, auth_secret=auth)
            self.assertEqual(json.loads(body), payload)
            self.assertEqual(alerts.deliver(
                alerts.Device(**device), signer, payload, datetime.now(timezone.utc)
            ), "expired")
            post.assert_called_once()

    def test_failed_report_and_replay_never_dispatch(self):
        when = datetime.now(timezone.utc).isoformat()
        with patch("backend.alerts.notify_arrival") as notify:
            for extra in ({"source": "simulated"}, {"actual_arrival": "bad"}):
                r = self.client.post("/reports", json={"locality_id": 1, "actual_arrival": when, **extra})
                self.assertEqual(r.status_code, 422)
            self.assertEqual(self.client.post("/demo/replay", json={"reports": [
                {"actual_arrival": when, "duration_minutes": 1}
            ]}).status_code, 200)
            notify.assert_not_called()


@unittest.skipUnless(dsn, "Use a disposable local paani_test database")
class PushDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options = conninfo_to_dict(dsn)
        if (options.get("host") != "127.0.0.1" or options.get("dbname") != "paani_test"
                or "hostaddr" in options or "service" in options):
            raise RuntimeError("Use only a disposable paani_test database on 127.0.0.1.")
        cls.enterClassContext(patch.dict(os.environ, DATABASE_URL=dsn, PAANI_SSLMODE="disable"))
        with store.connect() as db:
            db.execute((Path(__file__).resolve().parents[1] / "schema.sql").read_text(), prepare=False)

    def setUp(self):
        self.enterContext(patch.object(app, "middleware_stack", None))
        self.post = self.enterContext(patch("requests.Session.post", return_value=provider(201)))
        self.client = TestClient(app)
        with store.connect() as db:
            self.lid, self.other = [
                db.execute("INSERT INTO public.localities (name) VALUES (%s) RETURNING id",
                           ("Test-" + secrets.token_hex(5),)).fetchone()["id"] for _ in range(2)
            ]
        self.first, self.private, self.auth = phone()
        self.now = datetime.now(timezone.utc)
        self.subscribe(self.first, self.lid)

    def subscribe(self, device, lid, lang="te"):
        r = self.client.post("/push/subscribe", json={**device, "locality_id": lid, "language": lang})
        self.assertEqual(r.json(), {"locality_id": lid, "language": lang})
        self.assertIn("no-store", r.headers["cache-control"])

    def report(self, minutes, duration=None):
        r = self.client.post("/reports", json={
            "locality_id": self.lid,
            "actual_arrival": (self.now - timedelta(minutes=minutes)).isoformat(),
            "duration_minutes": duration,
        })
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def payload(self):
        return json.loads(http_ece.decrypt(
            self.post.call_args.kwargs["data"], private_key=self.private, auth_secret=self.auth
        ))

    def test_stable_key_and_subscription_ownership(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            keys = list(pool.map(lambda _: self.client.get("/push/key").json(), range(3)))
        self.assertTrue(all(item == keys[0] for item in keys))
        self.assertEqual(set(keys[0]), {"key"})
        self.assertEqual(len(keys[0]["key"]), 87)
        wrong = dict(self.first, auth=phone()[0]["auth"])
        self.assertIsNone(self.client.post("/push/status", json=wrong).json()["locality_id"])
        self.assertEqual(self.client.post("/push/subscribe", json={
            **wrong, "locality_id": self.other, "language": "te"
        }).status_code, 409)
        self.client.post("/push/unsubscribe", json=wrong)
        self.assertEqual(self.client.post("/push/status", json=self.first).json()["locality_id"], self.lid)
        self.subscribe(self.first, self.other, "en")
        self.report(1)
        self.post.assert_not_called()
        self.client.post("/push/unsubscribe", json=self.first)
        self.assertIsNone(self.client.post("/push/status", json=self.first).json()["locality_id"])

    def test_private_test_is_limited_and_creates_no_report(self):
        self.subscribe(phone()[0], self.lid)
        r = self.client.post("/push/test", json=self.first)
        self.assertEqual(r.json(), {"accepted": True})
        self.assertEqual(self.payload(), {"test": True, "locality_id": self.lid, "language": "te"})
        self.assertEqual(self.client.post("/push/test", json=self.first).status_code, 429)
        self.assertEqual(self.client.get(f"/localities/{self.lid}/reports").json(), [])
        self.post.assert_called_once()

    def test_fresh_ongoing_local_reports_only_and_one_per_hour(self):
        self.subscribe(self.first, self.lid)
        self.subscribe(phone()[0], self.other)
        self.report(16)
        self.report(5, 2)
        self.post.assert_not_called()
        first = self.report(3)
        expected = (self.now - timedelta(minutes=3)).astimezone(IST).strftime("%I:%M %p").lstrip("0")
        self.assertEqual(self.payload()["time"], expected)
        self.assertEqual(self.payload()["report_id"], first["report_id"])
        self.assertEqual(self.payload()["language"], "te")
        self.assertLessEqual(int(self.post.call_args.kwargs["headers"]["ttl"]), 720)
        self.report(1)
        self.post.assert_called_once()
        with store.connect() as db:
            db.execute("UPDATE paani_push.last_alert SET sent_at=now()-interval '61 minutes' "
                       "WHERE locality_id=%s", (self.lid,))
        self.report(0)
        self.assertEqual(self.post.call_count, 2)

    def test_concurrent_reports_send_one_alert_to_each_subscriber(self):
        self.subscribe(phone()[0], self.lid)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.report, [1, 2]))
        self.assertEqual(len({call.args[0] for call in self.post.call_args_list}), 2)
        self.assertEqual(self.post.call_count, 2)

    def test_undo_before_dispatch_stops_notification(self):
        with patch("backend.alerts.notify_arrival"):
            receipt = self.report(1)
        rid = receipt.pop("report_id")
        self.assertEqual(self.client.post(f"/reports/{rid}/undo", json=receipt).status_code, 200)
        alerts.notify_arrival(self.lid, rid)
        self.post.assert_not_called()

    def test_gone_is_removed_and_outage_preserves_reports(self):
        self.post.return_value = provider(410)
        self.assertEqual(self.client.post("/push/test", json=self.first).status_code, 410)
        self.assertIsNone(self.client.post("/push/status", json=self.first).json()["locality_id"])
        self.subscribe(self.first, self.lid)
        self.post.side_effect = requests.Timeout()
        with self.assertLogs("backend.alerts", level="WARNING"):
            receipt = self.report(2)
        self.assertEqual(self.client.get(f"/localities/{self.lid}/reports").json()[0]["id"],
                         receipt["report_id"])
        self.assertEqual(self.client.post("/push/status", json=self.first).json()["locality_id"], self.lid)
