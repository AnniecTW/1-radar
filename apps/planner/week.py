"""Time rules for My Week that need no database: the week shown, free times, overlaps and the calendar layout.

All times are campus time (Central). A week runs Monday 00:00 to the next Monday 00:00.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
# Each part of the day the user can mark as free, in hours on a 24-hour clock.
BLOCKS = {'morning': (8, 12), 'afternoon': (12, 17), 'evening': (17, 22)}
BLOCK_LABELS = {'morning': ('Morning', '8 AM – 12 PM'), 'afternoon': ('Afternoon', '12 – 5 PM'),
                'evening': ('Evening', '5 – 10 PM')}
SLOT_KEYS = [f'{day}_{block}' for day in DAYS for block in BLOCKS]
# The calendar always shows 8 AM to 10 PM, and grows to fit an event outside those hours.
FIRST_HOUR, LAST_HOUR = 8, 22


@dataclass(frozen=True)
class Week:
    monday: date
    start: datetime  # Monday 00:00, campus time (aware)
    end: datetime    # The next Monday 00:00

    @property
    def days(self) -> list[date]:
        return [self.monday + timedelta(days=offset) for offset in range(7)]


def week_of(now: datetime, tz: ZoneInfo, offset: int = 0) -> Week:
    """The Monday-to-Sunday week that contains `now`, or `offset` weeks after it (1 is next week)."""
    monday = now.astimezone(tz).date()
    monday += timedelta(days=7 * offset - monday.weekday())
    start = datetime.combine(monday, time.min, tzinfo=tz)
    # Add days to the date, not hours to the time, so a daylight-saving change can't shift midnight.
    return Week(monday, start, datetime.combine(monday + timedelta(days=7), time.min, tzinfo=tz))


def clean_free_slots(values) -> list[str]:
    """Known slot keys only, in calendar order, without repeats."""
    chosen = set(values or [])
    return [key for key in SLOT_KEYS if key in chosen]


def free_hours(free_slots) -> dict[int, list[tuple[int, int]]]:
    """For each weekday (0 = Monday), its free time as (start hour, end hour) ranges. Touching blocks merge,
    so a free afternoon and evening make one range from 12 to 22."""
    chosen = set(free_slots or [])
    ranges = {}
    for weekday, day in enumerate(DAYS):
        merged = []
        for block, (start, end) in BLOCKS.items():
            if f'{day}_{block}' not in chosen:
                continue
            if merged and merged[-1][1] == start:
                merged[-1] = (merged[-1][0], end)
            else:
                merged.append((start, end))
        ranges[weekday] = merged
    return ranges


def _hours(moment: datetime) -> float:
    return moment.hour + moment.minute / 60 + moment.second / 3600


def fits_free_time(start: datetime, end: datetime, ranges: dict, tz: ZoneInfo) -> bool:
    """True when the whole event falls inside one free range on its day. An event that runs past midnight
    never fits, since no free range does."""
    local_start, local_end = start.astimezone(tz), end.astimezone(tz)
    if local_start.date() != local_end.date():
        return False
    begin, finish = _hours(local_start), _hours(local_end)
    return any(low <= begin and finish <= high for low, high in ranges.get(local_start.weekday(), []))


def overlaps(a_start, a_end, b_start, b_end) -> bool:
    """Events that only touch (one ends as the next starts) don't overlap."""
    return a_start < b_end and b_start < a_end


def hours_between(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 3600


def lay_out_lanes(items: list, start_of, end_of) -> dict:
    """Side-by-side lanes for overlapping events on one day, like most calendars. Returns {id(item): (lane,
    lane count)}: events in a cluster of overlaps share the cluster's lane count."""
    placed, cluster, lanes, cluster_end = {}, [], [], None

    def close():
        for item in cluster:
            placed[id(item)] = (placed[id(item)], len(lanes))

    for item in sorted(items, key=lambda x: (start_of(x), -end_of(x).timestamp())):
        if cluster and start_of(item) >= cluster_end:
            close()
            cluster, lanes, cluster_end = [], [], None
        lane = next((index for index, lane_end in enumerate(lanes) if lane_end <= start_of(item)), len(lanes))
        if lane == len(lanes):
            lanes.append(end_of(item))
        else:
            lanes[lane] = end_of(item)
        placed[id(item)] = lane
        cluster.append(item)
        cluster_end = end_of(item) if cluster_end is None else max(cluster_end, end_of(item))
    if cluster:
        close()
    return placed


def calendar_hours(events, tz: ZoneInfo) -> tuple[int, int]:
    """First and last hour the calendar shows: 8 AM to 10 PM, widened to fit every event."""
    first, last = FIRST_HOUR, LAST_HOUR
    for start, end in events:
        local_start, local_end = start.astimezone(tz), end.astimezone(tz)
        first = min(first, local_start.hour)
        if local_end.date() != local_start.date():
            last = 24
        else:
            last = max(last, local_end.hour + (1 if local_end.minute or local_end.second else 0))
    return first, last
