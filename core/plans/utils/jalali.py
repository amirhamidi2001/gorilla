"""Pure-Python Jalali (Solar Hijri) <-> Gregorian conversion and parsing.

The Gregorian -> Jalali direction uses the same arithmetic 33-year-cycle
algorithm as ``admin_panel.templatetags.admin_extras`` so dates entered through
the forms and dates rendered by the ``jalali`` filter always agree. The reverse
direction is derived from it (Nowruz lookup), which makes the pair consistent
by construction. Supported range: Jalali years 1200-1700.
"""

import re
from datetime import date, timedelta
from functools import lru_cache

MIN_JALALI_YEAR = 1200
MAX_JALALI_YEAR = 1700

_PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
_TO_ASCII = str.maketrans(_PERSIAN_DIGITS + _ARABIC_DIGITS, "0123456789" * 2)
_TO_PERSIAN = str.maketrans("0123456789", _PERSIAN_DIGITS)
# Invisible direction/joiner marks that show up in pasted Persian text.
_INVISIBLE = dict.fromkeys(map(ord, "\u200c\u200e\u200f\u202a\u202b\u202c\ufeff"))

_DATE_RE = re.compile(r"^(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})$")

MSG_BAD_DATE = "تاریخ نامعتبر است. تاریخ را به شکل ۱۴۰۳/۰۵/۱۲ وارد کنید."


def to_ascii_digits(text):
    """Convert Persian/Arabic-Indic digits to ASCII digits."""
    return str(text).translate(_TO_ASCII)


def to_persian_digits(text):
    """Convert ASCII digits to Persian digits."""
    return str(text).translate(_TO_PERSIAN)


def gregorian_to_jalali(gy, gm, gd):
    """Return ``(jy, jm, jd)`` for a Gregorian date."""
    g_days_in_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    j_days_in_month = [31, 31, 31, 31, 31, 31, 30, 30, 30, 30, 30, 29]

    gy2, gm2, gd2 = gy - 1600, gm - 1, gd - 1
    g_day_no = 365 * gy2 + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
    for i in range(gm2):
        g_day_no += g_days_in_month[i]
    if gm2 > 1 and ((gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0):
        g_day_no += 1
    g_day_no += gd2

    j_day_no = g_day_no - 79
    j_np, j_day_no = divmod(j_day_no, 12053)
    jy = 979 + 33 * j_np + 4 * (j_day_no // 1461)
    j_day_no %= 1461
    if j_day_no >= 366:
        jy += (j_day_no - 1) // 365
        j_day_no = (j_day_no - 1) % 365

    jm = 12
    for i in range(11):
        if j_day_no < j_days_in_month[i]:
            jm = i + 1
            break
        j_day_no -= j_days_in_month[i]
    return jy, jm, j_day_no + 1


@lru_cache(maxsize=None)
def _nowruz(jy):
    """Gregorian ``date`` of 1 Farvardin of Jalali year ``jy``."""
    target = (jy, 1, 1)
    candidate = date(jy + 621, 3, 21)
    for _ in range(5):
        current = gregorian_to_jalali(candidate.year, candidate.month, candidate.day)
        if current == target:
            return candidate
        candidate += timedelta(days=-1 if current > target else 1)
    raise ValueError(f"Cannot locate Nowruz of Jalali year {jy}")


def _check_year(jy):
    if not MIN_JALALI_YEAR <= jy <= MAX_JALALI_YEAR:
        raise ValueError(MSG_BAD_DATE)


def is_jalali_leap(jy):
    _check_year(jy)
    return (_nowruz(jy + 1) - _nowruz(jy)).days == 366


def jalali_month_length(jy, jm):
    if not 1 <= jm <= 12:
        raise ValueError(MSG_BAD_DATE)
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_jalali_leap(jy) else 29


def jalali_to_gregorian(jy, jm, jd):
    """Return ``(gy, gm, gd)`` for a Jalali date; ``ValueError`` if it does not exist."""
    _check_year(jy)
    if not 1 <= jm <= 12 or not 1 <= jd <= jalali_month_length(jy, jm):
        raise ValueError(MSG_BAD_DATE)
    offset = sum(jalali_month_length(jy, m) for m in range(1, jm)) + jd - 1
    result = _nowruz(jy) + timedelta(days=offset)
    return result.year, result.month, result.day


def parse_jalali_date(text):
    """Parse ``YYYY/MM/DD`` (Persian or Latin digits) into a Gregorian ``date``.

    ``-`` and ``.`` are accepted as separators too. Raises ``ValueError`` (with a
    Persian message) for malformed or non-existent dates.
    """
    cleaned = to_ascii_digits(text or "").translate(_INVISIBLE).strip()
    match = _DATE_RE.match(cleaned)
    if not match:
        raise ValueError(MSG_BAD_DATE)
    jy, jm, jd = (int(part) for part in match.groups())
    return date(*jalali_to_gregorian(jy, jm, jd))


def format_jalali(value, *, persian_digits=False):
    """Format a ``date``/``datetime`` as ``YYYY/MM/DD`` (Jalali)."""
    jy, jm, jd = gregorian_to_jalali(value.year, value.month, value.day)
    out = f"{jy:04d}/{jm:02d}/{jd:02d}"
    return to_persian_digits(out) if persian_digits else out
