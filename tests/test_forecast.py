from datetime import datetime, timedelta, timezone
from unittest import TestCase
from backend.forecast import arrival_events, candidates, error_radius, forecast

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
        self.assertEqual(data["next_gap_hours"], 49)
        self.assertEqual(data["backtest_count"], 0)

    def test_anchored_grouping(self):
        arrivals = [START + timedelta(minutes=i) for i in (30, 0, 1, 15, 0)]
        self.assertEqual(arrival_events(arrivals), [START, arrivals[0]])

    def test_overlap_is_anchored_and_requires_both_durations(self):
        arrivals = [START + timedelta(minutes=i) for i in (0, 30, 60)]
        durations = dict.fromkeys(arrivals, 180)
        # The second report must never extend the hour starting at the first.
        self.assertEqual(arrival_events(arrivals[::-1], durations), [START, arrivals[2]])
        self.assertEqual(arrival_events(arrivals[:2], {START: 180}), arrivals[:2])
        self.assertEqual(arrival_events(arrivals[:2], {arrivals[1]: 180}), arrivals[:2])

    def test_short_or_lightly_overlapping_reports_stay_distinct(self):
        later = START + timedelta(minutes=30)
        for first, second in [(180, 30), (30, 180), (90, 90), (30, 30)]:
            self.assertEqual(arrival_events([START, later], {START: first, later: second}),
                             [START, later])
        self.assertEqual(arrival_events([START, later], {START: 120, later: 120}), [START])

    def test_long_gap_changes_methods(self):
        options = candidates([24, 24, 48])
        self.assertAlmostEqual(options.pop("recent_weighted"), 35.580217129)
        self.assertEqual(options, {"median": 24, "mean": 32, "last_interval": 48})

    def test_zero_width_after_day_long_miss(self):
        data = forecast(times([24, 24, 48, 24, 24, 24, 24]))
        self.assertEqual([t["error_hours"] for t in data["trials"]], [24, 0, 0, 0, 0])
        self.assertEqual(
            data["backtest_mae_hours"],
            {"median": 4.8, "mean": 9.36, "last_interval": 9.6, "recent_weighted": 9.747,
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
        self.assertEqual((a["method"], a["predicted_hours"]), ("last_interval", 32))
        self.assertEqual((a["error_hours"], b["error_hours"]), (2, 28))

    def test_warmup_is_part_of_score(self):
        p = forecast(times([20, 22, 24, 26, 28, 30, 32, 34]))
        self.assertEqual([t["method"] for t in p["trials"]], ["median"] * 5 + ["last_interval"])
        self.assertEqual(p["backtest_mae_hours"]["last_interval"], 2)
        self.assertEqual(p["backtest_mae_hours"]["policy"], 4.5)
