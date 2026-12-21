"""Forecast the next *reported* arrival. All intervals and errors are in hours."""

from datetime import timedelta, timezone
from math import ceil
from statistics import mean, median, pstdev

GROUP = timedelta(minutes=15)
OVERLAP_LIMIT = timedelta(hours=1)
HALF_MINUTE = timedelta(seconds=30)
MIN_CHECKS = 5
METHODS = ("median", "mean", "last_interval", "recent_weighted")
IST = timezone(timedelta(hours=5, minutes=30))
RANGE_HISTORY = 12
GAP_DECAY = 0.65
ERROR_DECAY = 0.85
JITTER_HOURS = 1.5


def score(delta):
    """Forecast minus reported arrival. Direction uses the nearest minute."""
    # A negative error means PAANI was early and the reported arrival was later.
    if delta <= -HALF_MINUTE:
        direction = "early"
    elif delta >= HALF_MINUTE:
        direction = "late"
    else:
        direction = "on_time"
    hours = delta.total_seconds() / 3600
    return {
        "direction": direction,
        "signed_error_hours": round(hours, 3),
        "error_hours": round(abs(hours), 3),
    }


def empty_summary():
    """Distinguish no observations from a measured zero error."""
    return {
        "count": 0,
        "early": 0,
        "late": 0,
        "on_time": 0,
        "mae_hours": None,
        "worst_error_hours": None,
    }


def replay_summary(trials, errors):
    summary = empty_summary()
    for trial in trials:
        summary[trial["direction"]] += 1
    if errors:
        # Aggregate the original errors, before rounding individual rows for display.
        summary.update(
            count=len(errors),
            mae_hours=round(mean(errors), 3),
            worst_error_hours=round(max(errors), 3),
        )
    return summary


def same_supply(start, other, durations):
    """Compare both reports to the first start only. Durations are optional minutes."""
    delay = other - start
    if delay <= GROUP:
        return True
    first, second = durations.get(start), durations.get(other)
    if delay >= OVERLAP_LIMIT or not first or not second:
        return False
    # Use the longer duration to avoid merging a short, distinct supply into a long one.
    overlap = min(first * 60 - delay.total_seconds(), second * 60)
    return overlap >= 0.75 * max(first, second) * 60


def arrival_events(times, durations=None):
    """Anchor each group at its first report, so a chain cannot grow without limit."""
    durations = durations or {}
    events = []
    for time in sorted(times):
        if not events or not same_supply(events[-1], time, durations):
            events.append(time)
    return events


def weighted(values, decay):
    """A normalized geometric average. The latest observation has weight one."""
    total = weight = 0.0
    for value in values:
        total = decay * total + value
        weight = decay * weight + 1
    return total / weight


def candidates(history):
    return {
        "median": median(history),
        "mean": mean(history),
        "last_interval": history[-1],
        "recent_weighted": weighted(history, GAP_DECAY),
    }


def spread(values):
    return max(values) - min(values)


def weekday_gap(events):
    """Require three entire weeks, one arrival per IST date, with stable weekdays."""
    if len(events) < 21:
        return None
    days = [e.astimezone(IST) for e in events[-21:]]
    if any((b.date() - a.date()).days != 1 for a, b in zip(days, days[1:])):
        return None
    clocks = [d.hour + d.minute / 60 + d.second / 3600 for d in days]
    by_day = [clocks[i::7] for i in range(7)]
    if any(spread(group) > JITTER_HOURS for group in by_day):
        return None
    if spread([median(group) for group in by_day]) < 2:
        return None
    # Tomorrow has the weekday of the first observation in this 21-day slice.
    return 24 - clocks[-1] + median(by_day[0])


def cycle_gap(history):
    """Three complete cycles, shortest qualifying period first."""
    for period in range(2, min(7, len(history) // 3) + 1):
        tail = history[-3 * period:]
        phases = [tail[i::period] for i in range(period)]
        if any(spread(group) > JITTER_HOURS for group in phases):
            continue
        typical = [median(group) for group in phases]
        if spread(typical) >= 2:
            return typical[0], period
    return None, None


def select(history, events, errors):
    options = candidates(history)
    weekly = weekday_gap(events)
    if weekly is not None:
        return "weekday", weekly, 7, options
    gap, period = cycle_gap(history)
    if period:
        return "cycle", gap, period, options
    # The charts show overall MAE. Selection puts more weight on recent misses.
    method = "median"
    if len(errors["median"]) >= MIN_CHECKS:
        method = min(METHODS, key=lambda key: round(weighted(errors[key], ERROR_DECAY), 9))
    return method, options[method], None, options


def evaluate_intervals(intervals, events):
    """At each step run the same selection logic as a live forecast, then score."""
    errors = {key: [] for key in (*METHODS, "policy")}
    trials = []
    for i in range(2, len(intervals)):
        method, prediction, period, estimates = select(intervals[:i], events[:i + 1], errors)
        actual = intervals[i]  # No input to select() includes this outcome.
        for key, value in estimates.items():
            errors[key].append(abs(actual - value))
        errors["policy"].append(abs(actual - prediction))
        trials.append(
            {
                "report_number": i + 2,
                "method": method,
                "pattern_period": period,
                "predicted_hours": round(prediction, 3),
                "actual_hours": round(actual, 3),
                **score(timedelta(hours=prediction) - timedelta(hours=actual)),
            }
        )
    return errors, trials


def error_radius(errors):
    """Recent 80th percentile, never a probability of future coverage."""
    if len(errors) < MIN_CHECKS:
        return None, "Too few checks for a range."
    recent = errors[-RANGE_HISTORY:]
    radius = sorted(recent)[ceil(0.8 * len(recent)) - 1]
    if radius == 0:
        return None, "Past errors give no useful range."
    return radius, "This range reflects past errors. Future gaps may differ."


def timing(gaps, errors, period, radius):
    # Suppress a clock time for erratic sparse data or a new, unexplained shock.
    tail = gaps[-6:]
    typical = median(tail)
    irregular = spread(tail) >= max(2, 0.20 * typical)
    shock = errors and errors[-1] >= max(2, 0.25 * typical, 2 * (radius or 0))
    if period:
        return "pattern"
    if (len(errors) < MIN_CHECKS and irregular) or shock:
        return "uncertain"
    if len(errors) < MIN_CHECKS:
        return "provisional"
    if not radius:
        return "date_only"
    if radius >= min(6, typical * 0.25):
        return "broad"
    return "range"


def forecast(times, durations=None):
    times = list(times)
    events = arrival_events(times, durations)
    result = {
        "timing": "waiting",
        "pattern_period": None,
        "observations": len(events),
        "reports_used": len(times),
        "latest_arrival": events[-1] if events else None,
        "predicted_next_arrival": None,
        "prediction_window_start": None,
        "prediction_window_end": None,
        "recent_gap_example": None,
        "checks_for_range": MIN_CHECKS,
        "backtest_count": 0,
        "backtest_summary": empty_summary(),
        "trials": [],
        "data_note": "A missing report cannot tell us whether water arrived.",
    }
    if len(events) < 2:
        return {**result, "window_note": "Two separate arrivals are needed."}

    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(events, events[1:])]
    errors, trials = evaluate_intervals(gaps, events)
    method, hours, period, options = select(gaps, events, errors)
    policy_errors = errors["policy"]
    summary = replay_summary(trials, policy_errors)
    radius, note = error_radius(policy_errors)
    display = timing(gaps, policy_errors, period, radius)
    if display == "uncertain":
        radius = None
        note = "Recent arrivals are too variable for a useful time estimate."
        # This is a description of past gaps, separate from the scored estimate.
        # It must never be used as an error-based window or stored in the ledger.
        recent = gaps[-6:]
        if len(recent) >= 3 and min(recent) < max(recent):
            result["recent_gap_example"] = {
                "gap_count": len(recent),
                "start": events[-1] + timedelta(hours=min(recent)),
                "end": events[-1] + timedelta(hours=max(recent)),
            }
    estimate = events[-1] + timedelta(hours=hours)
    if radius is not None:
        result["prediction_window_start"] = max(events[-1], estimate - timedelta(hours=radius))
        result["prediction_window_end"] = estimate + timedelta(hours=radius)
    return {
        **result,
        "predicted_next_arrival": estimate,
        "forecast_method": method,
        "pattern_period": period,
        "timing": display,
        "recent_gap_min": round(min(gaps[-6:]), 3),
        "recent_gap_max": round(max(gaps[-6:]), 3),
        "next_gap_hours": round(hours, 3),
        "candidate_hours": {k: round(v, 3) for k, v in options.items()},
        "median_interval_hours": round(options["median"], 3),
        "average_interval_hours": round(options["mean"], 3),
        "variability_percent": round(100 * pstdev(gaps) / mean(gaps), 2),
        "backtest_count": summary["count"],
        "backtest_summary": summary,
        "trials": trials,
        "backtest_mae_hours": {k: round(mean(e), 3) if e else None for k, e in errors.items()},
        "worst_error_hours": summary["worst_error_hours"],
        "window_note": note,
        "prediction_type": "experimental",
    }
