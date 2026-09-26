from django import template
from django.utils import timezone

register = template.Library()

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _gregorian_to_jalali(gy, gm, gd):
    """Pure-python Gregorian -> Jalali (Solar Hijri) conversion."""
    g_days_in_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    j_days_in_month = [31, 31, 31, 31, 31, 31, 30, 30, 30, 30, 30, 29]

    gy2 = gy - 1600
    gm2 = gm - 1
    gd2 = gd - 1

    g_day_no = 365 * gy2 + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
    for i in range(gm2):
        g_day_no += g_days_in_month[i]
    if gm2 > 1 and ((gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0):
        g_day_no += 1
    g_day_no += gd2

    j_day_no = g_day_no - 79

    j_np = j_day_no // 12053
    j_day_no %= 12053

    jy = 979 + 33 * j_np + 4 * (j_day_no // 1461)
    j_day_no %= 1461

    if j_day_no >= 366:
        jy += (j_day_no - 1) // 365
        j_day_no = (j_day_no - 1) % 365

    for i in range(11):
        if j_day_no < j_days_in_month[i]:
            jm = i + 1
            jd = j_day_no + 1
            break
        j_day_no -= j_days_in_month[i]
    else:
        jm = 12
        jd = j_day_no + 1

    return jy, jm, jd


@register.filter
def jalali(value, with_time=True):
    """Render a datetime/date as a Persian (Jalali) date string with Persian digits."""
    if not value:
        return ""
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    jy, jm, jd = _gregorian_to_jalali(value.year, value.month, value.day)
    date_str = f"{jy:04d}/{jm:02d}/{jd:02d}"
    if with_time and hasattr(value, "hour"):
        date_str += f" - {value.hour:02d}:{value.minute:02d}"
    return date_str.translate(_FA_DIGITS)


@register.filter
def fadigits(value):
    """Convert ASCII digits in a value to Persian digits."""
    return str(value).translate(_FA_DIGITS)


@register.filter
def toman(value):
    """Format a number as a thousands-separated Toman amount with Persian digits."""
    try:
        amount = int(value)
    except (TypeError, ValueError):
        return value
    formatted = f"{amount:,}".translate(_FA_DIGITS)
    return f"{formatted} تومان"


@register.filter
def get_item(dictionary, key):
    if not dictionary:
        return None
    return dictionary.get(key)
