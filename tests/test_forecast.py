from datetime import datetime, timedelta, timezone
from unittest import TestCase
from backend.forecast import arrival_events, arrival_groups, candidates, error_radius, forecast

START = datetime(2026, 12, 1, 6, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def times(gaps):
    reports = [START]
    for hours in gaps:
        reports.append(reports[-1] + timedelta(hours=hours))
    return reports


class ForecastTests(TestCase):
    def test_no_unsupported_estimate(self):
        for reports in ([], [START], [START, START]):
            self.assertIsNone(forecast(reports)["predicted_next_arrival"])

    def test_original_demo(self):
        data = forecast(times([48, 50]))
        self.assertEqual(data["next_gap_hours"], 25)
        self.assertEqual(data["skipped_days"], 2)
        self.assertEqual(data["predicted_next_arrival"], START + timedelta(days=5, hours=3))
        self.assertEqual(data["backtest_count"], 0)

    def test_anchored_grouping_counts_repeats_without_weighting_them(self):
        arrivals = [START + timedelta(minutes=i) for i in (60, 0, 1, 45, 0)]
        self.assertEqual(arrival_events(arrivals), [arrivals[2], arrivals[0]])
        group = arrival_groups(arrivals)[0]
        self.assertEqual(group["report_count"], 4)
        self.assertEqual(group["distinct_start_count"], 3)

    def test_two_reports_use_the_midpoint_even_across_midnight(self):
        before = START.replace(hour=23, minute=55)
        after = before + timedelta(minutes=15)
        middle = before + timedelta(minutes=7, seconds=30)
        p = forecast([after.astimezone(timezone.utc), before])
        self.assertEqual(p["arrival_groups"], [
            {"first": before, "last": after, "report_count": 2, "distinct_start_count": 2, "actual_arrival": middle},
        ])
        self.assertEqual(p["latest_arrival"], middle)
        self.assertIsNone(p["predicted_next_arrival"])

    def test_one_supply_reported_by_four_homes_without_durations(self):
        starts = [START + timedelta(minutes=m) for m in (35, 39, 50, 66)]
        self.assertEqual(arrival_events(reversed(starts)), [START + timedelta(minutes=44, seconds=30)])

    def test_median_counters_outliers_and_full_groups_get_one_vote(self):
        reports = [START + timedelta(days=d, minutes=m)
                   for d, minutes in enumerate(((10,), (0, 10, 40), (1, 4, 10, 12, 45)))
                   for m in minutes]
        p = forecast(reversed(reports))
        self.assertEqual((p["reports_used"], p["observations"]), (9, 3))
        self.assertEqual(p["next_gap_hours"], 24)
        self.assertEqual(p["predicted_next_arrival"], START + timedelta(days=3, minutes=10))
        self.assertEqual(p["backtest_count"], 0)

    def test_repeated_time_is_not_independent_evidence_of_a_clock_change(self):
        evening = START + timedelta(days=2, hours=12)
        times = [START, START + timedelta(days=1), evening]
        once, repeated = forecast(times), forecast(times + [evening] * 12)
        self.assertEqual(repeated["reports_used"], 15)
        self.assertEqual(repeated["period_evidence"], "checking")
        self.assertEqual(repeated["arrival_groups"][-1]["report_count"], 13)
        for key in ("observations", "timing", "predicted_next_arrival", "trials", "period_evidence"):
            self.assertEqual(once[key], repeated[key])
        self.assertEqual(forecast(times + [evening, evening + timedelta(minutes=5)])["period_evidence"],
                         "shift")

    def test_morning_and_evening_are_never_averaged_into_noon(self):
        reports = [START + timedelta(days=d, hours=h, minutes=m)
                   for d in range(5) for h in (0, 12) for m in (0, 10, 35)]
        p = forecast(reports)
        self.assertEqual((p["observations"], p["backtest_count"]), (10, 7))
        self.assertEqual(p["timing"], "steady")
        self.assertIsNone(p["prediction_window_start"])
        self.assertEqual(p["predicted_next_arrival"], START + timedelta(days=5, minutes=10))

    def test_grouped_arrivals_also_drive_replay_without_leaking_next_time(self):
        first = [START + timedelta(days=d, minutes=m)
                 for d in range(3) for m in (0, 10, 40)]
        forecast_before = forecast(first)
        for extra in ((0, 10, 40), (10, 30, 35)):
            outcome = [START + timedelta(days=3, minutes=m) for m in extra]
            trial = forecast(first + outcome)["trials"][0]
            self.assertEqual(trial["predicted_hours"], forecast_before["next_gap_hours"])
            self.assertEqual(trial["error_hours"], round((extra[1] - 10) / 60, 3))

    def test_overlap_is_anchored_and_requires_both_durations(self):
        arrivals = [START + timedelta(minutes=i) for i in (0, 50, 60)]
        durations = dict.fromkeys(arrivals, 240)
        # The second report must never extend the hour starting at the first.
        self.assertEqual(arrival_events(arrivals[::-1], durations),
                         [START + timedelta(minutes=25), arrivals[2]])
        self.assertEqual(arrival_events(arrivals[:2], {START: 240}), arrivals[:2])
        self.assertEqual(arrival_events(arrivals[:2], {arrivals[1]: 240}), arrivals[:2])

    def test_short_or_lightly_overlapping_reports_stay_distinct(self):
        later = START + timedelta(minutes=48)
        for first, second in [(180, 30), (30, 180), (90, 90), (30, 30)]:
            self.assertEqual(arrival_events([START, later], {START: first, later: second}),
                             [START, later])
        self.assertEqual(arrival_events([START, later], {START: 192, later: 192}),
                         [START + timedelta(minutes=24)])
        for delay in (10, 30, 45):
            later = START + timedelta(minutes=delay)
            self.assertEqual(arrival_events([START, later], {START: 10}), [START, later])

    def test_long_gap_changes_methods(self):
        options = candidates([24, 24, 48])
        self.assertAlmostEqual(options.pop("recent_weighted"), 35.580217129)
        self.assertEqual(options, {"median": 24, "mean": 32, "last_interval": 48})

    def test_zero_width_after_day_long_miss(self):
        data = forecast(times([24, 24, 48, 24, 24, 24, 24]))
        self.assertEqual([t["error_hours"] for t in data["trials"]], [24, 0, 0, 0, 0])
        self.assertEqual(
            data["backtest_mae_hours"],
            {"median": 4.8, "mean": 4.8, "last_interval": 4.8, "recent_weighted": 4.8,
             "policy": 4.8},
        )
        self.assertIsNone(data["prediction_window_start"])
        self.assertIsNone(data["prediction_window_end"])
        self.assertEqual(data["worst_error_hours"], 24)

    def test_variable_gaps(self):
        p = forecast(times([24, 26, 20, 28, 21, 27, 22, 24]))
        self.assertEqual(p["forecast_method"], "mean")
        self.assertEqual(
            p["prediction_window_end"] - p["prediction_window_start"], timedelta(hours=8)
        )

    def test_equal_errors_keep_median(self):
        self.assertEqual(forecast(times([24] * 10))["forecast_method"], "median")
        self.assertIsNone(error_radius([0] * 8)[0])

    def test_change_hidden_outcome(self):
        # Identical histories must yield identical estimates even when outcomes differ.
        history = [20, 22, 24, 26, 28, 30, 32]
        a = forecast(times(history + [34]))["trials"][-1]
        b = forecast(times(history + [60]))["trials"][-1]
        self.assertEqual(a["method"], b["method"])
        self.assertEqual(a["predicted_hours"], b["predicted_hours"])
        self.assertEqual((a["method"], a["predicted_hours"]), ("recent_clock", 20))
        self.assertEqual((a["error_hours"], b["error_hours"]), (14, 40))

    def test_warmup_is_part_of_score(self):
        p = forecast(times([23, 23.25, 23.5, 23.75, 24, 24.25, 24.5, 24.75]))
        self.assertEqual([t["method"] for t in p["trials"]], ["median"] * 5 + ["last_interval"])
        self.assertEqual(p["backtest_mae_hours"]["last_interval"], 0.25)
        self.assertEqual(p["backtest_mae_hours"]["policy"], 0.562)
