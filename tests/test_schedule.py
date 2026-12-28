"""AM/PM and missing days are evaluated in the locality's time zone."""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from backend.forecast import forecast
from backend.schedule import IST, compact_dates, half, opposite_reference


def at(day, hour, minute=0):
    local = datetime(2026, 1, 1, hour, minute, tzinfo=IST) + timedelta(days=day)
    return local.astimezone(timezone.utc)


class ScheduleTests(TestCase):
    def test_unanimous_period_even_when_projected_gap_crosses_noon_or_midnight(self):
        for hours, slot in [([6, 11], "AM"), ([11, 1], "AM"), ([14, 22], "PM"),
                            ([22, 13], "PM"), ([0, 0], "AM"), ([12, 12], "PM")]:
            with self.subTest(hours=hours):
                p = forecast([at(day, h) for day, h in enumerate(hours)])
                next_time = p["predicted_next_arrival"]
                self.assertEqual(half(next_time), slot)
                self.assertEqual(p["forecast_period"], slot)
                self.assertEqual(next_time.astimezone(IST).day, 3)

    def test_one_and_two_empty_dates_do_not_affect_any_timing_method(self):
        # A 1-day and a 2-day blank, including a month boundary.
        clocks = [6, 6, 8, 4, 8, 5, 8, 6, 6]
        continuous = forecast([at(i+28, h) for i, h in enumerate(clocks)])
        for missing in (1, 2):
            entries = [at(i+28+(missing if i >= 3 else 0), h) for i, h in enumerate(clocks)]
            p = forecast(entries)
            for k in ("timing", "next_gap_hours", "forecast_method", "forecast_period",
                      "candidate_hours", "variability_percent", "observations", "backtest_count"):
                self.assertEqual(p[k], continuous[k], k)
            for k in ("predicted_next_arrival", "prediction_window_start", "prediction_window_end"):
                self.assertEqual(p[k], continuous[k] + timedelta(days=missing))
            self.assertEqual(p["skipped_days"], missing)
            self.assertEqual(p["trials"][0]["skipped_days"], missing)
            self.assertEqual(p["trials"][0]["actual_hours"], 20 + 24*missing)
            self.assertEqual(p["trials"][0]["predicted_hours"], 25)
            self.assertEqual(p["trials"][0]["error_hours"], 24*missing - 5)
            self.assertEqual([g["actual_arrival"] for g in p["arrival_groups"]], entries)

    def test_consistent_after_gaps_including_midnight_and_noon_ist(self):
        for h in [0, 6, 12, 18, 23]:
            entries = [at(day, h) for day in [0, 1, 3, 6]]
            p = forecast(entries)
            self.assertEqual(p["predicted_next_arrival"], at(7, h))
            self.assertEqual(p["reports_used"], 4)
            self.assertEqual((p["skipped_days"], p["last_skipped_days"]), (3, 2))
            self.assertEqual(p["backtest_summary"]["worst_error_hours"], 48)

    def test_skip_dates_only_after_grouping_and_never_remove_real_same_day_gaps(self):
        times = [at(0, 6), at(0, 18), at(2, 6), at(5, 18)]
        compact, skipped = compact_dates(times)
        self.assertEqual(compact, [at(0, 6), at(0, 18), at(1, 6), at(2, 18)])
        self.assertEqual(skipped, [0, 1, 2])
        p = forecast([at(0, 23, 55), at(1, 0, 5), at(3, 0)])
        self.assertEqual((p["observations"], p["skipped_days"]), (2, 1))
        self.assertEqual(p["predicted_next_arrival"], at(4, 0))

    def test_genuine_period_changes_with_matching_reports_in_both_directions(self):
        for old, new in [(6, 18), (18, 6), (0, 12), (12, 0)]:
            with self.subTest(old=old, new=new):
                entries = [at(0, old), at(1, old), at(4, new)]
                pending = forecast(entries)
                self.assertEqual(pending["period_evidence"], "checking")
                self.assertEqual(pending["timing"], "uncertain")
                self.assertIsNone(pending["recent_gap_example"])
                self.assertIsNone(pending["prediction_window_start"])
                p = forecast(entries + [at(4, new, 20), at(4, new, 10)])
                self.assertEqual(p["period_evidence"], "shift")
                self.assertEqual(p["forecast_period"], half(at(4, new)))
                self.assertEqual((p["reports_used"], p["observations"]), (5, 3))
                self.assertEqual(p["predicted_next_arrival"], at(5, new, 10))
                self.assertEqual(p["last_skipped_days"], 2)
                repeated = forecast(entries + [at(6, new)])
                self.assertEqual(repeated["period_evidence"], "shift")
                self.assertEqual(repeated["predicted_next_arrival"], at(7, new))
                self.assertEqual(repeated["trials"][-1]["predicted_hours"], pending["next_gap_hours"])

    def test_one_conflicting_start_does_not_shift_a_supported_group(self):
        for h in (6, 18):
            conflicting = [at(0, 6), at(0, 18)]
            self.assertEqual(forecast(conflicting)["period_evidence"], "mixed")
            p = forecast(conflicting + [at(0, h, 10)])
            self.assertEqual(p["observations"], 2)
            self.assertEqual(p["period_evidence"], "stronger_group")
            self.assertEqual(p["predicted_next_arrival"], at(1, h, 5))

    def test_false_precision_across_noon_is_suppressed(self):
        p = forecast([at(i, h) for i, h in enumerate([9, 9, 11, 7, 11, 8, 11, 9, 9])])
        self.assertEqual(p["forecast_period"], "AM")
        self.assertIsNone(p["prediction_window_end"])
        self.assertIsNone(p["recent_gap_example"])

    def test_repeating_am_pm_schedule_survives_blank_days(self):
        times = [at(i + (2 if i >= 3 else 0), h) for i, h in enumerate([6, 18]*4)]
        p = forecast(times)
        self.assertEqual(p["forecast_method"], "cycle")
        self.assertEqual(p["predicted_next_arrival"], at(10, 6))

    def test_period_prompt_uses_local_dates_known_at_the_time(self):
        am = [at(0, 6), at(2, 6, 10)]
        self.assertEqual(opposite_reference(am, at(5, 18)), am[-1])
        self.assertIsNone(opposite_reference(am, at(5, 20)))
        self.assertIsNone(opposite_reference(am + [at(5, 18)], at(5, 18, 5)))
        self.assertIsNone(opposite_reference(am + [at(5, 18)], at(6, 18, 5)))
        self.assertIsNone(opposite_reference(am, at(-1, 18)))
        self.assertIsNone(opposite_reference([at(0, 6), at(0, 6, 5)], at(2, 18)))
        self.assertEqual(opposite_reference([at(1, 18)], at(1, 6)), at(1, 18))
