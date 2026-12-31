"""Synthetic arrival histories for pattern recognition and past-only replay."""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from backend.forecast import MAX_EVENTS, forecast, similar_start_gap, weekday_outlook

IST = timezone(timedelta(hours=5, minutes=30))
MONDAY = datetime(2026, 11, 2, tzinfo=IST)


def daily(hours):
    return [MONDAY + timedelta(days=day, hours=hour) for day, hour in enumerate(hours)]


def from_gaps(gaps):
    arrivals = [MONDAY + timedelta(hours=6)]
    for gap in gaps:
        arrivals.append(arrivals[-1] + timedelta(hours=gap))
    return arrivals


def weekly():
    # Local Mondays at midnight are still Sunday in UTC. Other days vary by minutes.
    reports = daily([0, 11, 6, 19, 7, 12, 15] * 4)
    return [
        (time + timedelta(minutes=0 if day % 7 == 0 else (day * 3) % 5 - 2))
        .astimezone(timezone.utc)
        for day, time in enumerate(reports)
    ]


def broken_weeks():
    # Finish on a Monday. The two prior Tuesdays were both in the evening.
    hours = [7, 18, 11, 19, 6, 9, 14]
    return [MONDAY + timedelta(days=i, hours=hours[i % 7])
            for i in range(29) if i not in {3, 8, 12, 16, 19, 22, 25}]


class PatternTests(TestCase):
    def test_interrupted_schedule_learns_what_follows_each_morning(self):
        # Two same-time repeats interrupt the 6 / 11 alternation.
        reports = daily([6, 11, 6, 11, 6, 6, 11, 6, 11, 6, 11, 11, 6, 11])
        result = forecast(reports)
        self.assertEqual(result["forecast_method"], "similar_start")
        self.assertIsNone(result["pattern_period"])
        self.assertEqual(result["next_gap_hours"], 19)
        self.assertEqual(result["predicted_next_arrival"], MONDAY + timedelta(days=14, hours=6))
        self.assertEqual(result["candidate_hours"]["similar_start"], 19)
        # Changing the unseen next arrival can change only its score.
        for hour in (6, 17):
            trial = forecast(reports + [MONDAY + timedelta(days=14, hours=hour)])["trials"][-1]
            self.assertEqual(trial["method"], result["forecast_method"])
            self.assertEqual(trial["predicted_hours"], result["next_gap_hours"])
            self.assertEqual(trial["error_hours"], hour - 6)

    def test_matches_wrap_midnight_and_preserve_next_clock_time(self):
        # 23:40 and 00:20 are 40 minutes apart. Following starts are at 06:00.
        local = [MONDAY + timedelta(days=d, minutes=m)
                 for d in (1, 2, 3) for m in (-20, 360)]
        local.append(MONDAY + timedelta(days=4, minutes=20))
        utc = [t.astimezone(timezone.utc) for t in local]
        self.assertAlmostEqual(similar_start_gap(utc), 5 + 40/60)
        self.assertIsNone(similar_start_gap(utc[2:]))

    def test_matching_starts_need_distinct_days_and_consistent_successors(self):
        burst = [MONDAY + timedelta(minutes=m) for m in (0, 20, 40, 60)]
        self.assertIsNone(similar_start_gap(burst + [MONDAY + timedelta(days=1)]))
        # A midpoint between two split groups would be an unsupported clock time.
        self.assertIsNone(similar_start_gap(daily([6, 10, 6, 18, 6, 10, 6, 18, 6])))

    def test_candidate_needs_prior_wins_and_ties_keep_the_baseline(self):
        reports = daily([6, 11, 6, 11, 6, 6, 11, 6])
        result = forecast(reports)
        self.assertIn("similar_start", result["candidate_hours"])
        self.assertNotEqual(result["forecast_method"], "similar_start")
        self.assertEqual(forecast(daily([6] * 25))["forecast_method"], "median")

    def test_alternating_mornings_after_eight_days(self):
        reports = daily([6, 11] * 4)
        result = forecast(reports)
        self.assertEqual(result["forecast_method"], "cycle")
        self.assertEqual(result["pattern_period"], 2)
        self.assertEqual(result["next_gap_hours"], 19)
        self.assertEqual(result["predicted_next_arrival"], MONDAY + timedelta(days=8, hours=6))

    def test_three_daily_times_return_to_midnight(self):
        reports = daily([6, 0, 11] * 3 + [6])
        result = forecast(reports)
        self.assertEqual(result["forecast_method"], "cycle")
        self.assertEqual(result["pattern_period"], 3)
        self.assertEqual(result["next_gap_hours"], 18)
        self.assertEqual(result["predicted_next_arrival"], MONDAY + timedelta(days=10))

    def test_two_to_seven_gap_cycles_require_three_repetitions(self):
        for period in range(2, 8):
            with self.subTest(period=period):
                clocks = [6, 11, 8, 13, 7, 12, 9][:period]
                reports = daily(clocks * 3 + [clocks[0]])
                # An empty day breaks the calendar-week rule but keeps this cycle.
                reports[-1] += timedelta(days=1)
                self.assertNotEqual(forecast(reports[:-1])["forecast_method"], "cycle")
                result = forecast(reports)
                self.assertEqual(result["forecast_method"], "cycle")
                self.assertEqual(result["pattern_period"], period)
                self.assertEqual(result["next_gap_hours"], 24 + clocks[1] - clocks[0])

    def test_weekday_uses_indian_dates_and_survives_missing_days(self):
        reports = weekly()
        self.assertNotEqual(forecast(reports[:14])["forecast_method"], "weekday")
        result = forecast(reports[:21])
        self.assertEqual(result["forecast_method"], "weekday")
        self.assertEqual(result["predicted_next_arrival"], MONDAY + timedelta(weeks=3))
        self.assertEqual(result["weekday_samples"], 3)
        # Dropping Thursday cannot shift a Tuesday to a different weekday.
        with_missing_day = reports[:10] + reports[11:22]
        self.assertEqual(forecast(with_missing_day)["forecast_method"], "weekday")
        self.assertEqual(forecast(with_missing_day)["predicted_next_arrival"],
                         forecast(reports[:22])["predicted_next_arrival"])

    def test_two_matching_tuesdays_can_override_a_monday_morning(self):
        reports = broken_weeks()
        result = forecast(reports)
        self.assertEqual((result["forecast_method"], result["weekday_samples"]), ("weekday", 2))
        self.assertEqual(result["predicted_next_arrival"], MONDAY + timedelta(days=29, hours=18))
        self.assertEqual(result["skipped_days"], 7)
        self.assertEqual(result["timing"], "pattern")
        # Repeated times and nearby starts give each Tuesday one vote.
        first = MONDAY + timedelta(days=1, hours=18)
        crowded = forecast(reports + [first] * 12 + [first + timedelta(minutes=20)])
        self.assertEqual(crowded["weekday_samples"], 2)
        self.assertEqual(crowded["predicted_next_arrival"],
                         result["predicted_next_arrival"] + timedelta(minutes=5))

    def test_no_guess_for_a_missing_conflicting_or_split_weekday(self):
        reports = broken_weeks()
        tuesday = MONDAY + timedelta(days=15, hours=18)
        reports.remove(tuesday)
        morning = tuesday - timedelta(hours=12)
        for change in ([], [morning], [morning, tuesday], [morning] * 20):
            result = forecast(reports + change)
            self.assertNotEqual(result["forecast_method"], "weekday")
            self.assertEqual(result["timing"], "uncertain")
            self.assertIsNone(result["prediction_window_start"])
            self.assertIsNone(result["forecast_period"])
            self.assertIsNone(result["recent_gap_example"])

    def test_two_recent_weeks_can_replace_an_old_weekday_slot(self):
        reports = broken_weeks()
        reports.extend(MONDAY + timedelta(days=d, hours=h)
                       for d, h in [(29, 6), (35, 7), (36, 7), (42, 7)])
        result = forecast(reports)
        self.assertEqual(result["weekday_samples"], 2)
        self.assertEqual(result["predicted_next_arrival"],
                         MONDAY + timedelta(days=43, hours=6, minutes=30))

    def test_calendar_hint_after_a_gap_never_moves_the_scored_estimate(self):
        reports = broken_weeks()
        result = forecast(reports)
        tuesday = MONDAY + timedelta(days=29, hours=18)
        wednesday = MONDAY + timedelta(days=30, hours=11)
        self.assertIsNone(weekday_outlook(result, tuesday))
        early = (wednesday - timedelta(hours=10)).astimezone(timezone.utc)
        self.assertEqual(weekday_outlook(result, early),
                         {"predicted_at": wednesday, "samples": 3})
        self.assertIsNone(weekday_outlook(result, wednesday))
        self.assertIsNone(weekday_outlook(result, MONDAY + timedelta(days=32)))
        self.assertEqual(result["predicted_next_arrival"], tuesday)
        later = forecast(reports + [wednesday])
        self.assertEqual(later["trials"][-1]["error_hours"], 17)
        self.assertIsNone(later["prediction_window_end"])

    def test_multiple_daily_supplies_and_old_history_never_create_a_weekday_rule(self):
        reports = broken_weeks()
        doubled = reports + [dt + timedelta(hours=2) for dt in reports]
        self.assertNotEqual(forecast(doubled)["forecast_method"], "weekday")
        stale = reports + [reports[-1] + timedelta(weeks=10)]
        self.assertNotEqual(forecast(stale)["forecast_method"], "weekday")

    def test_bound_replay_after_grouping(self):
        reports = daily([7] * (MAX_EVENTS + 2))
        result = forecast(reports + [reports[-1]] * 100)
        self.assertEqual(result["observations"], MAX_EVENTS)
        self.assertEqual(result["reports_used"], MAX_EVENTS + 100)
        self.assertEqual(result["arrival_groups"][0]["first"], reports[2])

    def test_large_disruption_ends_alternation(self):
        result = forecast(from_gaps([29, 19] * 4 + [65]))
        self.assertNotEqual(result["forecast_method"], "cycle")
        self.assertIsNone(result["pattern_period"])
        self.assertEqual(result["timing"], "uncertain")

    def test_sparse_erratic_reports_do_not_suggest_precision(self):
        for gaps in ([18, 35], [30, 23], [9, 64], [7, 54, 11]):
            with self.subTest(gaps=gaps):
                result = forecast(from_gaps(gaps))
                self.assertEqual(result["timing"], "uncertain")
                self.assertIsNone(result["pattern_period"])
                self.assertIsNone(result["prediction_window_start"])
                self.assertIsNone(result["prediction_window_end"])

    def test_recent_weighting_tracks_a_schedule_change(self):
        old = forecast(from_gaps([24] * 6))
        new = forecast(from_gaps([24] * 6 + [26, 26]))
        candidates = new["candidate_hours"]
        methods = {"median", "mean", "last_interval", "recent_weighted"}
        self.assertTrue(methods.issubset(candidates))
        self.assertTrue((methods | {"policy"}).issubset(new["backtest_mae_hours"]))
        self.assertEqual(old["candidate_hours"]["recent_weighted"], 24)
        self.assertGreater(candidates["recent_weighted"], candidates["mean"])
        self.assertLessEqual(candidates["recent_weighted"], 26)
        self.assertGreater(new["backtest_mae_hours"]["recent_weighted"], 0)

    def test_gap_example_is_separate_from_prediction_and_preserves_minutes(self):
        times = from_gaps([6 + 3/60, 43, 5 + 47/60, 17])
        result = forecast(times)
        self.assertEqual(result["timing"], "uncertain")
        self.assertEqual(result["skipped_days"], 1)
        self.assertEqual(result["recent_gap_example"], {
            "gap_count": 4,
            "start": times[-1] + timedelta(hours=5, minutes=47),
            "end": times[-1] + timedelta(hours=19),
        })
        self.assertEqual(result["backtest_count"], 2)
        self.assertEqual(result["checks_for_range"], 5)
        self.assertIsNone(result["prediction_window_start"])
        self.assertIsNone(result["prediction_window_end"])
        self.assertEqual(result["predicted_next_arrival"], times[-1] + timedelta(hours=11, minutes=31, seconds=30))

    def test_no_example_when_sparse_regular_or_patterned(self):
        for gaps in ([], [18, 35], [24] * 7, [29, 19] * 4):
            self.assertIsNone(forecast(from_gaps(gaps))["recent_gap_example"])

    def test_recent_average_can_win_and_be_replayed(self):
        reports = from_gaps([24] * 5 + [26, 25])
        result = forecast(reports)
        self.assertEqual(result["forecast_method"], "recent_weighted")
        self.assertEqual(result["next_gap_hours"], 24.846)
        outcome = reports[-1] + timedelta(hours=29)
        trial = forecast(reports + [outcome])["trials"][-1]
        self.assertEqual(trial["method"], "recent_weighted")
        self.assertEqual(trial["predicted_hours"], result["next_gap_hours"])

    def test_replay_matches_forecasts_made_before_each_arrival(self):
        for name, reports in (
            ("alternating", from_gaps([29, 19] * 5 + [65, 24])),
            ("interrupted", daily([6, 11, 6, 11, 6, 6, 11, 6, 11, 6, 11, 11, 6, 11, 6])),
            ("weekly", weekly()),
            ("missing weekdays", broken_weeks()),
        ):
            trials = forecast(reports)["trials"]
            self.assertEqual(len(trials), len(reports) - 3)
            for index, trial in enumerate(trials, start=3):
                with self.subTest(history=name, known_arrivals=index):
                    prior = forecast(reports[:index])
                    self.assertEqual(trial["report_number"], index + 1)
                    self.assertEqual(trial["method"], prior["forecast_method"])
                    self.assertEqual(trial["predicted_hours"], prior["next_gap_hours"])
