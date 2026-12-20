"""Forecast the next *reported* arrival. All intervals and errors are in hours."""

from datetime import timedelta
from math import ceil
from statistics import mean, median, pstdev

GROUP = timedelta(minutes=15)
HALF_MINUTE = timedelta(seconds=30)
MIN_CHECKS = 5
METHODS = ("median", "mean", "last_interval")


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


def arrival_events(times):
    """Anchor each group at its first report, so a chain cannot grow without limit."""
    events = []
    for time in sorted(times):
        if not events or time - events[-1] > GROUP:
            events.append(time)
    return events


def candidates(history):
    return {"median": median(history), "mean": mean(history), "last_interval": history[-1]}


def choose(errors):
    # Keep the median during warm-up and on a tie. Each rule has the same count.
    if len(errors["median"]) < MIN_CHECKS:
        return "median"
    return min(METHODS, key=lambda name: sum(errors[name]))


def evaluate_intervals(intervals):
    """Expanding history. Score the choice we could actually make at each step."""
    errors = {key: [] for key in (*METHODS, "policy")}
    trials = []
    for i in range(2, len(intervals)):
        history = intervals[:i]
        estimates = candidates(history)
        method = choose(errors)
        prediction = estimates[method]

        actual = intervals[i]  # Reveal this gap only after choosing.
        for key, value in estimates.items():
            errors[key].append(abs(actual - value))
        errors["policy"].append(abs(actual - prediction))
        trials.append(
            {
                "report_number": i + 2,
                "method": method,
                "predicted_hours": round(prediction, 3),
                "actual_hours": round(actual, 3),
                **score(timedelta(hours=prediction) - timedelta(hours=actual)),
            }
        )
    return errors, trials


def error_radius(errors):
    """Descriptive 80th percentile, never a probability of future coverage."""
    if len(errors) < MIN_CHECKS:
        return None, "Too few checks for a range."
    radius = sorted(errors)[ceil(0.8 * len(errors)) - 1]
    if radius == 0:
        return None, "The error range collapsed to a single time."
    return radius, "This range reflects past errors. Future gaps may differ."


def forecast(times):
    times = list(times)
    events = arrival_events(times)
    result = {
        "observations": len(events),
        "reports_used": len(times),
        "latest_arrival": events[-1] if events else None,
        "predicted_next_arrival": None,
        "prediction_window_start": None,
        "prediction_window_end": None,
        "backtest_count": 0,
        "backtest_summary": empty_summary(),
        "trials": [],
        "data_note": "A missing report cannot tell us whether water arrived.",
    }
    if len(events) < 2:
        return {**result, "window_note": "Two separate arrivals are needed."}

    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(events, events[1:])]
    errors, trials = evaluate_intervals(gaps)
    method = choose(errors)
    options = candidates(gaps)
    hours = options[method]
    policy_errors = errors["policy"]
    summary = replay_summary(trials, policy_errors)
    radius, note = error_radius(policy_errors)
    estimate = events[-1] + timedelta(hours=hours)
    if radius is not None:
        result["prediction_window_start"] = max(events[-1], estimate - timedelta(hours=radius))
        result["prediction_window_end"] = estimate + timedelta(hours=radius)
    return {
        **result,
        "predicted_next_arrival": estimate,
        "forecast_method": method,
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
