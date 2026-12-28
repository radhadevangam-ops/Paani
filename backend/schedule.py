"""Local calendar and AM/PM checks. All public inputs are timezone-aware."""
from datetime import timedelta, timezone
from statistics import median

IST = timezone(timedelta(hours=5, minutes=30))
HOUR = timedelta(hours=1)
FLIP_TOLERANCE = 1  # hours either side of the opposite clock reading


def hour(value):
    local = value.astimezone(IST)
    return (local - local.replace(hour=0, minute=0, second=0, microsecond=0)) / HOUR


def half(value):
    return "AM" if value.astimezone(IST).hour < 12 else "PM"


def clock_distance(a, b):
    difference = abs(a - b)
    return min(difference, 24 - difference)


def compact_dates(events):
    """Remove empty local dates from the learning timeline only.

    Midnight is a real date boundary. 6 AM Monday to 6 PM Tuesday is 36 h.
    6 AM Monday to 6 AM Wednesday is 24 h for timing, 48 h in the audit.
    """
    compact = []
    skipped = []
    total = 0
    previous = None
    for value in events:
        day = value.astimezone(IST).date()
        if previous is not None:
            missing = max(0, (day - previous).days - 1)
            skipped.append(missing)
            total += missing
        compact.append(value - timedelta(days=total))
        previous = day
    return compact, skipped


def recent_dates(events, limit=4):
    """Indices for each of the most recent reported dates, newest date first."""
    result = {}
    for i in range(len(events) - 1, -1, -1):
        day = events[i].astimezone(IST).date()
        if day not in result and len(result) == limit:
            break
        result.setdefault(day, []).append(i)
    return result


def opposite_reference(events, candidate):
    """Find a reason to check a possible flip, never guess which entry is wrong."""
    date = candidate.astimezone(IST).date()
    prior = [e for e in events if e.astimezone(IST).date() <= date]
    by_date = recent_dates(prior)
    today = by_date.pop(date, [])
    days = list(by_date.values())[:3]
    clock = hour(candidate)

    def near(indices):
        return any(clock_distance(hour(prior[i]), clock) <= FLIP_TOLERANCE for i in indices)

    def opposite(indices):
        return next((prior[i] for i in indices
                     if abs(abs(hour(prior[i]) - clock) - 12) <= FLIP_TOLERANCE), None)

    # A matching report or recent repeated slot supports the entered period.
    if near(today) or (days and near(days[0])) or sum(map(near, days)) >= 2:
        return None
    other = opposite(today)
    if other:
        return other
    matches = [ref for day in days if (ref := opposite(day))]
    return matches[0] if len(matches) >= 2 else None


def clock_choice(events, counts, hours, pattern):
    """Constrain an implausible projection using only this forecast's prefix.

    Returns (replacement gap or None, supported half or None, evidence).
    Each group contributes one time. Extra reports can support a change
    without giving a popular day extra weight in the clock calculation.
    """
    latest = events[-1]
    dates = list(recent_dates(events, 7).items())
    day, today = dates[0]
    proposed = latest + hours * HOUR
    tomorrow = day + timedelta(days=1)

    def next_at(clock):
        return 24 + clock - hour(latest)

    def periods(indices):
        return {half(events[i]) for i in indices}

    current = periods(today)
    # Do not force a single slot onto a demonstrated twice-daily schedule.
    prior_split = len(dates) > 1 and len(periods(dates[1][1])) == 2
    if len(current) == 2:
        if prior_split or pattern:
            return None, None, None
        if len(today) == 2 and abs(abs(hour(latest) - hour(events[today[1]])) - 12) <= FLIP_TOLERANCE:
            supported = [i for i in today if counts[i] >= 2]
            if len(supported) == 1:
                selected = events[supported[0]]
                return next_at(hour(selected)), half(selected), "stronger_group"
            if not supported:
                return None, None, "mixed"
        return None, None, None

    slot = half(latest)
    # A real repeating AM/PM or weekly pattern outranks a single day's period.
    unanimous = all(half(value) == slot for value in events)
    if not unanimous and (pattern or prior_split):
        return None, None, None

    run = []
    for _, indices in dates:
        if periods(indices) != {slot}:
            break
        run.append(median(hour(events[i]) for i in indices))

    clock = median(run[:3])
    if len(run) < len(dates):
        old = dates[len(run)][1]
        # A recent switch gets its own clock. Do not blend an old 6 AM
        # schedule with a new 6 PM one and predict noon.
        if len(run) <= 3 and clock_distance(clock, hour(events[old[0]])) >= 6:
            corroborated = counts[-1] >= 2 or len(run) >= 2 or len(today) >= 2
            if not corroborated and opposite_reference(events[:-1], latest):
                return next_at(clock), slot, "checking"
            if corroborated and max(run) - min(run) <= 1.5:
                return next_at(clock), slot, "shift"
            return next_at(clock), slot, "provisional"

    daily = all(len(indices) == 1 for _, indices in dates[:3])
    wrong_date = proposed.astimezone(IST).date() != tomorrow
    if half(proposed) != slot or (daily and wrong_date):
        return next_at(clock), slot, "clock"
    return None, slot, "consistent"
