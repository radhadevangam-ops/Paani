import os
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from unittest.mock import patch
from fastapi.testclient import TestClient

from main import app
from backend.main import app as backend_app

client = TestClient(app)
base = {"actual_arrival": "2026-12-01T06:00:00+05:30", "duration_minutes": 90}


class ReplayTests(unittest.TestCase):
    def test_simulation_link_is_inside_the_guide_only(self):
        html = client.get("/app/").text
        header = html.split("</header>")[0]
        guide = html.split('<dialog id="about"', 1)[1].split("</dialog>", 1)[0]
        self.assertNotIn('href="?demo=1"', header)
        self.assertEqual(html.count('href="?demo=1"'), 1)
        self.assertIn('href="?demo=1"', guide)
        self.assertIn('id="resident-view"', header)

    def test_both_entrypoints_and_ui(self):
        self.assertIs(backend_app, app)
        self.assertIn("Water supply tracker", client.get("/app/").text)
        self.assertEqual(client.get("/app/script.js").status_code, 200)

    def test_dashboard_omits_the_visit_counter(self):
        html = client.get("/app/").text
        for label in ('id="visits"', 'id="visit-total"', 'id="visit-since"',
                      "Total page views", "పేజీని చూసిన మొత్తం సార్లు"):
            self.assertNotIn(label, html)

    def test_dashboard_assets_refresh_after_release(self):
        html = client.get("/app/").text
        for file in ("script.js", "style.css"):
            self.assertIn(f'{file}?v={app.version}"', html)
        for file in ("", "admin.html", "script.js", "style.css"):
            response = client.get("/app/" + file + "?v=" + app.version)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-cache", response.headers["cache-control"])
        self.assertIn("reset-demo", client.get("/app/script.js?v=" + app.version).text)

    def test_form_controls_do_not_hide_the_browser_reset_method(self):
        # An input or button with id/name "reset" masks form.reset() in the browser.
        conflicts = []

        class Controls(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag in {"button", "input", "select", "textarea"}:
                    for key, value in attrs:
                        if key in {"id", "name"} and value == "reset":
                            conflicts.append((tag, key))

        Controls().feed(client.get("/app/").text)
        self.assertEqual(conflicts, [])

    def test_replay_never_touches_storage(self):
        with patch("backend.store.connect", side_effect=AssertionError("used storage")):
            response = client.post("/demo/replay", json={"reports": [base]})
        self.assertEqual(response.json()["prediction"]["data_source"], "simulated")
        self.assertEqual(response.json()["ledger"], [])

    def test_unknown_timezone_rejected(self):
        row = dict(base, actual_arrival="2026-12-01T06:00:00")
        self.assertEqual(client.post("/demo/replay", json={"reports": [row]}).status_code, 422)

    def test_four_overlapping_reports_cannot_generate_a_short_cycle(self):
        rows = [
            {"actual_arrival": f"2026-12-01T06:{minute:02}:00+05:30", "duration_minutes": duration}
            for minute, duration in [(0, 180), (10, 180), (22, 165), (34, 150)]
        ]
        data = client.post("/demo/replay", json={"reports": rows}).json()
        self.assertEqual(len(data["reports"]), 4)
        self.assertEqual(data["prediction"]["reports_used"], 4)
        self.assertEqual(data["prediction"]["observations"], 1)
        group = data["prediction"]["arrival_groups"][0]
        self.assertEqual(group["report_count"], 4)
        self.assertEqual(datetime.fromisoformat(group["actual_arrival"].replace("Z", "+00:00")),
                         datetime(2026, 12, 1, 0, 46, tzinfo=timezone.utc))
        self.assertEqual(group["first"], data["reports"][-1]["actual_arrival"])
        self.assertEqual(group["last"], data["reports"][0]["actual_arrival"])
        self.assertIsNone(data["prediction"]["predicted_next_arrival"])

    def test_duplicate_instants_in_other_timezone(self):
        row = dict(base, actual_arrival="2026-12-01T00:30:00Z")
        result = client.post("/demo/replay", json={"reports": [row, base]})
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(len(data["reports"]), 2)
        p = data["prediction"]
        self.assertEqual((p["reports_used"], p["observations"]), (2, 1))
        self.assertEqual(p["arrival_groups"][0]["report_count"], 2)
        self.assertIsNone(p["predicted_next_arrival"])

    def test_repeat_duration_does_not_split_the_supply(self):
        other = dict(base, actual_arrival="2026-12-01T06:30:00+05:30")
        repeat = dict(base, duration_minutes=5)
        result = client.post("/demo/replay", json={"reports": [base, other, repeat]})
        self.assertEqual(result.status_code, 200)
        p = result.json()["prediction"]
        self.assertEqual((p["reports_used"], p["observations"]), (3, 1))
        self.assertEqual(p["arrival_groups"][0]["distinct_start_count"], 2)
        self.assertEqual(datetime.fromisoformat(p["latest_arrival"].replace("Z", "+00:00")),
                         datetime(2026, 12, 1, 0, 45, tzinfo=timezone.utc))

    def test_bad_input_cannot_enter_resident_db(self):
        future = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
        for fields in (
            {"source": "simulated"},
            {"duration_minutes": 0},
            {"actual_arrival": future},
        ):
            data = {**base, "locality_id": 1, **fields}
            self.assertEqual(client.post("/reports", json=data).status_code, 422)

    def test_disabled_admin_and_resident_modes(self):
        with patch.dict(os.environ, {"DATABASE_URL": "", "PAANI_ADMIN_KEY": ""}):
            self.assertEqual(client.get("/localities").status_code, 503)
            self.assertEqual(client.post("/localities", json={"name": "A"}).status_code, 403)

    def test_health_only_discloses_configuration_flags(self):
        for database, key, enabled in [
            ("", "dummy-admin", False),
            ("dummy-database", "", False),
            ("dummy-database", "dummy-admin", True),
        ]:
            with patch.dict(os.environ, DATABASE_URL=database, PAANI_ADMIN_KEY=key):
                self.assertEqual(client.get("/health").json(), {
                    "status": "running",
                    "resident_configured": bool(database),
                    "admin_configured": enabled,
                })
