"""Forecast the next *reported* arrival. All intervals and errors are in hours."""

from collections import Counter
from datetime import datetime, time, timedelta
from itertools import pairwise
from math import ceil
from statistics import mean, median, pstdev

from .schedule import IST, clock_choice, compact_dates, half, hour

GROUP = timedelta(minutes=45)
OVERLAP_LIMIT = timedelta(hours=1)
MIN_SIMILAR_GAP = timedelta(minutes=15)
HALF_MINUTE = timedelta(seconds=30)
MIN_CHECKS = 5
METHODS = ("median", "mean", "last_interval", "recent_weighted")
RANGE_HISTORY = 12
GAP_DECAY = 0.65
ERROR_DECAY = 0.85
JITTER_HOURS = 1.5
MATCH_LOOKBACK = 42  # completed transitions, not calendar days
MAX_MATCHES = 7
MIN_MATCHES = 3
CHECK_LOOKBACK = 21
MAX_EVENTS = 250
WEEKDAY_WEEKS = 8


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
    """Use elapsed time, including across midnight. Never slide the start forward."""
    delay = other - start
    first, second = durations.get(start), durations.get(other)
    if first and delay >= timedelta(minutes=first):
        return False
    if delay <= GROUP:
        return True
    if delay >= OVERLAP_LIMIT or not first or not second:
        return False
    # Just outside the usual window, require strong evidence of the same supply.
    overlap = min(first * 60 - delay.total_seconds(), second * 60)
    return overlap >= 0.75 * max(first, second) * 60


def arrival_groups(times, durations=None):
    """Keep the original bounds for membership, and one median instant per supply."""
    durations = durations or {}
    # Show every submission, but give one vote to each distinct time. A
    # resident can repeat a report without changing the median or AM/PM evidence.
    frequency = Counter(times)
    groups = []
    for time in sorted(frequency):
        if not groups or not same_supply(groups[-1][0], time, durations):
            groups.append([])
        groups[-1].append(time)

    result = []
    for starts in groups:
        n = len(starts)
        left, right = starts[(n - 1) // 2], starts[n // 2]
        # The two middle instants can fall on opposite dates. Keep seconds for
        # forecasting instead of rounding each supply to a clock minute.
        result.append({
            "actual_arrival": left + (right - left) / 2,
            "first": starts[0],
            "last": starts[-1],
            "report_count": sum(frequency[t] for t in starts),
            "distinct_start_count": n,
        })
    return result


def arrival_events(times, durations=None):
    return [group["actual_arrival"] for group in arrival_groups(times, durations)]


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


def weekday_estimate(events, target):
    """Return a conditional IST time, or zero samples for an unsupported day
    within a weekly schedule. None means no calendar pattern was established.
    """
    if len(events) < 9:
        return None
    # Dates with multiple supplies have no single representative clock. Never
    # treat two supplies or a busy cluster of reports as two weeks of evidence.
    by_date = {}
    for event in reversed(events):
        day = event.astimezone(IST).date()
        age = (target - day).days
        if age > 7 * WEEKDAY_WEEKS:
            break
        if age > 0:
            by_date[day] = None if day in by_date else hour(event)
    if not by_date or next(iter(by_date.values())) is None:
        return None

    history = [[] for _ in range(7)]
    for day, clock in by_date.items():
        history[day.weekday()].append((day, clock))
    stable = {}
    for weekday, records in enumerate(history):
        if len(records) < 2 or (target - records[0][0]).days > 21:
            continue
        # A conflicting recent time breaks the run. Two consistent new weeks
        # can establish a changed schedule without waiting for old data to age out.
        run = []
        for _, clock in records:
            if clock is None or spread(run + [clock]) > JITTER_HOURS:
                break
            run.append(clock)
        if len(run) >= 2:
            stable[weekday] = run

    # Two coincidental Tuesdays alone are weak evidence. Require a calendar
    # pattern across several days and avoid overriding a steady or split supply.
    repeated = sum(len(records) >= 2 for records in history)
    samples = stable.get(target.weekday())
    if len(stable) < 4 or len(stable) * 3 < repeated * 2:
        return None
    if not any(len(run) >= 3 for run in stable.values()):
        return None
    if spread([median(run) for run in stable.values()]) < 2:
        return None
    # A large new shift can signal that the whole schedule has changed.
    # A modest delay on Monday shouldn't discard the evidence for Tuesday.
    latest = history[next(iter(by_date)).weekday()]
    if len(latest) >= 2 and latest[1][1] is not None and abs(latest[0][1] - latest[1][1]) >= 3:
        return None
    if not samples:
        return {"predicted_at": None, "samples": 0}
    when = datetime.combine(target, time.min, IST) + timedelta(hours=median(samples))
    return {"predicted_at": when, "samples": len(samples)}


def weekday_outlook(prediction, now):
    """A separate, unscored hint for today after one or two blank dates."""
    latest = prediction["latest_arrival"]
    if not latest or not prediction["predicted_next_arrival"]:
        return None
    today = now.astimezone(IST).date()
    if (today - latest.astimezone(IST).date()).days not in (2, 3):
        return None
    end = (prediction["recent_gap_example"] or {}).get("end")
    if (end or prediction["prediction_window_end"] or prediction["predicted_next_arrival"]) > now:
        return None
    events = [g["actual_arrival"] for g in prediction["arrival_groups"]]
    outlook = weekday_estimate(events, today)
    return outlook if outlook and outlook["samples"] and outlook["predicted_at"] > now else None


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


def similar_start_gap(events):
    """Estimate what follows this time of day, even after a broken cycle."""
    recent = events[-(MATCH_LOOKBACK + 1):]
    latest = events[-1]
    aligned = []
    seen_days = set()
    for following, previous in pairwise(reversed(recent)):
        # IST has a fixed offset. Compare clocks across midnight, aligning the
        # *following* arrival by whole days so a late start won't shift it too.
        hours_ago = (latest - previous).total_seconds() / 3600
        days = round(hours_ago / 24)
        if not days or days in seen_days or abs(hours_ago - days * 24) > JITTER_HOURS:
            continue
        seen_days.add(days)
        aligned.append((following - latest).total_seconds() / 3600 + days * 24)
        if len(aligned) == MAX_MATCHES:
            break
    if len(aligned) < MIN_MATCHES:
        return None
    gap = median(aligned)
    # Require agreement around the median and a separate future event.
    support = sum(abs(value - gap) <= JITTER_HOURS for value in aligned)
    if support * 2 < len(aligned) or gap <= MIN_SIMILAR_GAP.total_seconds() / 3600:
        return None
    return gap


def select(history, events, errors):
    options = candidates(history)
    tomorrow = events[-1].astimezone(IST).date() + timedelta(days=1)
    weekly = weekday_estimate(events, tomorrow)
    if weekly and weekly["samples"]:
        gap = (weekly["predicted_at"] - events[-1]).total_seconds() / 3600
        return "weekday", gap, 7, options, weekly["samples"]
    gap, period = cycle_gap(history)
    if period:
        return "cycle", gap, period, options, None
    # The charts show overall MAE. Selection puts more weight on recent misses.
    method = "median"
    if len(errors["median"]) >= MIN_CHECKS:
        method = min(METHODS, key=lambda key: round(weighted(errors[key], ERROR_DECAY), 9))
    return method, options[method], None, options, 0 if weekly else None


def evaluate_intervals(intervals, events, compact, counts, skipped):
    """Learn on the timing of reported days, audit against true elapsed time."""
    errors = {key: [] for key in (*METHODS, "policy")}
    audit = {key: [] for key in errors}
    trials = []
    gains = []
    weekday_errors = []
    for i in range(min(2, len(intervals)), len(intervals) + 1):
        known = events[:i + 1]
        # Weekdays always use real dates. All other rules learn without empty days.
        method, baseline, period, estimates, samples = select(intervals[:i], known, errors)
        prediction = baseline
        similar = None if period else similar_start_gap(compact[:i + 1])
        if similar is not None:
            paired = [g for g in gains[-CHECK_LOOKBACK:] if g is not None]
            if len(paired) >= MIN_CHECKS and weighted(paired, ERROR_DECAY) > 1e-9:
                method, prediction = "similar_start", similar
        replacement, slot, evidence = clock_choice(known, counts[:i + 1], prediction, period)
        if replacement is not None:
            method, prediction, period = "recent_clock", replacement, None
        if samples == 0:
            # Keep a numerical fallback for scoring. A clock inherited from
            # another weekday would be misleading on the resident dashboard.
            slot, evidence = None, "weekday_unknown"
        if i == len(intervals):
            if similar is not None:
                estimates["similar_start"] = similar
            if replacement is not None:
                estimates[method] = prediction
            # A Tuesday forecast cannot be calibrated against a Wednesday
            # arrival. Retain every miss in the audit, including skipped dates.
            window_errors = weekday_errors if method == "weekday" else errors["policy"]
            return window_errors, audit, trials, (method, prediction, period, estimates, slot, evidence, samples)

        # The outcome enters only after the choice. A skipped date still
        # counts in the public error metrics and never moves an issued forecast.
        actual = intervals[i]
        elapsed = (events[i + 1] - events[i]).total_seconds() / 3600
        if method == "weekday" and (events[i + 1].astimezone(IST).date()
                                    - events[i].astimezone(IST).date()).days == 1:
            weekday_errors.append(abs(elapsed - prediction))
        gains.append(None if similar is None else abs(actual - baseline) - abs(actual - similar))
        for key, value in {**estimates, "policy": prediction}.items():
            errors[key].append(abs(actual - value))
            audit[key].append(abs(elapsed - value))
        trials.append(
            {
                "report_number": i + 2,
                "method": method,
                "pattern_period": period,
                "predicted_hours": round(prediction, 3),
                "actual_hours": round(elapsed, 3),
                "skipped_days": skipped[i],
                **score(timedelta(hours=prediction) - timedelta(hours=elapsed)),
            }
        )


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
        # Consistent supplies deserve a clock estimate, not a zero-width window.
        if not irregular and max(errors[-MIN_CHECKS:]) < 0.5:
            return "steady"
        return "date_only"
    if radius >= min(6, typical * 0.25):
        return "broad"
    return "range"


def forecast(times, durations=None):
    # Group first, then bound the quadratic replay independently of how many
    # residents reported each supply.
    groups = arrival_groups(times, durations)[-MAX_EVENTS:]
    events = [group["actual_arrival"] for group in groups]
    compact, skipped = compact_dates(events)
    result = {
        "skipped_days": sum(skipped),
        "last_skipped_days": skipped[-1] if skipped else 0,
        "forecast_period": None,
        "period_evidence": None,
        "timing": "waiting",
        "pattern_period": None,
        "observations": len(events),
        "reports_used": sum(group["report_count"] for group in groups),
        "arrival_groups": groups,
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

    gaps = [(b - a).total_seconds() / 3600 for a, b in pairwise(compact)]
    counts = [group["distinct_start_count"] for group in groups]
    policy_errors, audit, trials, selected = evaluate_intervals(gaps, events, compact, counts, skipped)
    method, hours, period, options, slot, evidence, samples = selected
    summary = replay_summary(trials, audit["policy"])
    radius, note = error_radius(policy_errors)
    display = timing(gaps, policy_errors, period, radius)
    unresolved = evidence in ("checking", "mixed", "provisional", "weekday_unknown")
    if unresolved:
        display, radius = "uncertain", None
    elif evidence in ("shift", "stronger_group"):
        display, radius = "provisional", None
        note = "The reported period changed. More starts are needed for a range."
    if display == "uncertain":
        radius = None
        note = "Recent arrivals are too variable for a useful time estimate."
        # This is a description of past gaps, separate from the scored estimate.
        # It must never be used as an error-based window or stored in the ledger.
        recent = gaps[-6:]
        if not unresolved and len(recent) >= 3 and min(recent) < max(recent):
            result["recent_gap_example"] = {
                "gap_count": len(recent),
                "start": events[-1] + timedelta(hours=min(recent)),
                "end": events[-1] + timedelta(hours=max(recent)),
            }
    estimate = events[-1] + timedelta(hours=hours)
    if radius is not None:
        result["prediction_window_start"] = max(events[-1], estimate - timedelta(hours=radius))
        result["prediction_window_end"] = estimate + timedelta(hours=radius)
    # A very wide window should not suggest the opposite half of the day.
    def crosses_period(start, end):
        return slot and any(half(x) != slot or x.astimezone(IST).date() != estimate.astimezone(IST).date()
                            for x in (start, end))

    example = result["recent_gap_example"]
    if example and crosses_period(example["start"], example["end"]):
        result["recent_gap_example"] = None
    if radius is not None and crosses_period(result["prediction_window_start"], result["prediction_window_end"]):
        result["prediction_window_start"] = result["prediction_window_end"] = None
        display = "uncertain"
        note = "Past errors span different clock periods."
    return {
        **result,
        "forecast_period": slot,
        "period_evidence": evidence,
        "predicted_next_arrival": estimate,
        "forecast_method": method,
        "weekday_samples": samples,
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
        "backtest_mae_hours": {k: round(mean(e), 3) if e else None for k, e in audit.items()},
        "worst_error_hours": summary["worst_error_hours"],
        "window_note": note,
        "prediction_type": "experimental",
    }
