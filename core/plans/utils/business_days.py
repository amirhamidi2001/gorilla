"""Business-day arithmetic in Iran local time (``Asia/Tehran``).

The project-wide ``TIME_ZONE`` stays ``UTC``; this module converts explicitly so
the SLA deadline falls on the customer's calendar day, not the UTC day.

Weekdays use Python numbering (Monday=0 ... Sunday=6). The default working week
is Saturday-Wednesday.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")

# Saturday, Sunday, Monday, Tuesday, Wednesday
DEFAULT_WORKING_WEEKDAYS = (5, 6, 0, 1, 2)

WEEKDAY_LABELS = {
    5: "شنبه",
    6: "یکشنبه",
    0: "دوشنبه",
    1: "سه‌شنبه",
    2: "چهارشنبه",
    3: "پنجشنبه",
    4: "جمعه",
}

_MAX_SCAN_DAYS = 3660  # safety net against pathological holiday sets


def parse_weekdays(value):
    """``"5,6,0,1,2"`` -> ``(5, 6, 0, 1, 2)``; empty/invalid -> the default week."""
    try:
        days = tuple(
            dict.fromkeys(int(p) for p in str(value or "").split(",") if p.strip())
        )
    except ValueError:
        return DEFAULT_WORKING_WEEKDAYS
    if not days or any(d < 0 or d > 6 for d in days):
        return DEFAULT_WORKING_WEEKDAYS
    return days


def format_weekdays(days):
    return ",".join(str(int(d)) for d in days)


def to_tehran(value):
    """Return ``value`` as an aware Tehran ``datetime``. Naive values are rejected."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone-aware datetime is required.")
        return value.astimezone(TEHRAN)
    raise TypeError("Expected a datetime.")


def tehran_date(value):
    """Calendar date in Tehran of an aware datetime (a plain ``date`` is returned as is)."""
    if isinstance(value, datetime):
        return to_tehran(value).date()
    return value


def end_of_day(day):
    """23:59:59 of ``day`` in Tehran."""
    return datetime.combine(day, time(23, 59, 59), tzinfo=TEHRAN)


def is_business_day(day, weekdays=DEFAULT_WORKING_WEEKDAYS, holidays=()):
    return day.weekday() in weekdays and day not in holidays


def add_business_days(
    value, n, weekdays=DEFAULT_WORKING_WEEKDAYS, holidays=()
):
    """Deadline = 23:59:59 (Tehran) of the ``n``-th business day AFTER ``value``'s day.

    ``value`` is an aware datetime (converted to Tehran first, so 00:30 Tehran
    that is still the previous day in UTC counts as the new day) or a ``date``.
    The day of ``value`` itself never counts, whether or not it is a working day.
    Examples (Saturday-Wednesday week, n=3): verified Saturday -> Tuesday,
    verified Tuesday -> Sunday.

    :param holidays: iterable of ``date`` objects that are not working days.
    """
    if n < 0:
        raise ValueError("n must be >= 0")
    weekdays = tuple(weekdays)
    if not weekdays:
        raise ValueError("At least one working weekday is required.")
    holiday_set = {h.date() if isinstance(h, datetime) else h for h in holidays}
    day = tehran_date(value)
    if not isinstance(day, date):
        raise TypeError("Expected a datetime or date.")

    remaining = n
    for _ in range(_MAX_SCAN_DAYS):
        if remaining == 0:
            return end_of_day(day)
        day += timedelta(days=1)
        if is_business_day(day, weekdays, holiday_set):
            remaining -= 1
    raise ValueError("No business day found; check the working weekdays/holidays.")
