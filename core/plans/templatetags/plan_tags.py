"""Template filters for the plans module.

``fadigits`` / ``jalali`` / ``toman`` are re-exported from the admin panel so
the plans templates look identical to the rest of the site. ``jalali_tehran``
is the plans-specific variant: it converts to ``Asia/Tehran`` first (the global
``TIME_ZONE`` is UTC, so the stock ``jalali`` filter shows UTC time).
"""

from datetime import datetime

from admin_panel.templatetags.admin_extras import fadigits, jalali, toman
from django import template
from django.utils import timezone

from plans.models import Goal, RefundState, RequestStatus, Sex, TrainingExperience
from plans.utils.business_days import TEHRAN
from plans.utils.jalali import format_jalali, to_persian_digits

register = template.Library()

register.filter("fadigits", fadigits)
register.filter("jalali", jalali)
register.filter("toman", toman)


@register.filter
def jalali_tehran(value, with_time=True):
    """Jalali date (and ``HH:MM``) in Tehran time, with Persian digits."""
    if not value:
        return ""
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value)
        value = value.astimezone(TEHRAN)
    text = format_jalali(value)
    if with_time and isinstance(value, datetime):
        text += f" - {value:%H:%M}"
    return to_persian_digits(text)


STATUS_BADGES = {
    "submitted": "bg-secondary",
    "awaiting_payment": "bg-warning text-dark",
    "awaiting_verification": "bg-info text-dark",
    "in_progress": "bg-primary",
    "delivered": "bg-success",
    "revision_requested": "bg-primary",
    "closed": "bg-dark",
    "cancelled": "bg-danger",
}


@register.filter
def status_badge(status):
    """Bootstrap badge classes for a request status."""
    return STATUS_BADGES.get(str(status), "bg-secondary")


_LABELS = {
    "sex": dict(Sex.choices),
    "experience": dict(TrainingExperience.choices),
    "goal": dict(Goal.choices),
    "status": dict(RequestStatus.choices),
    "refund": dict(RefundState.choices),
}


@register.simple_tag
def choice_label(kind, value):
    """Persian label of a stored choice value (``kind``: sex/experience/goal/status/refund)."""
    return _LABELS.get(kind, {}).get(value, value or "")


@register.filter
def time_left(deadline):
    """Persian "N ساعت و M دقیقه" until ``deadline`` (or "پایان یافته")."""
    if not deadline:
        return ""
    seconds = int((deadline - timezone.now()).total_seconds())
    if seconds <= 0:
        return "پایان یافته"
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    if hours and minutes:
        text = f"{hours} ساعت و {minutes} دقیقه"
    elif hours:
        text = f"{hours} ساعت"
    elif minutes:
        text = f"{minutes} دقیقه"
    else:
        text = "کمتر از یک دقیقه"
    return to_persian_digits(text)


AP_BADGES = {
    "submitted": "ap-badge-info",
    "awaiting_payment": "ap-badge-warning",
    "awaiting_verification": "ap-badge-warning",
    "in_progress": "ap-badge-info",
    "delivered": "ap-badge-success",
    "revision_requested": "ap-badge-info",
    "closed": "ap-badge-success",
    "cancelled": "ap-badge-danger",
}


@register.filter
def ap_status_badge(status):
    """Admin-panel badge class for a request status."""
    return AP_BADGES.get(str(status), "ap-badge-info")


# -- customer status stepper ---------------------------------------------------------

STEPPER = [
    ("submitted", "ثبت درخواست"),
    ("awaiting_payment", "پرداخت"),
    ("awaiting_verification", "تأیید پرداخت"),
    ("in_progress", "تهیه برنامه"),
    ("delivered", "تحویل"),
    ("closed", "پایان"),
]
# A revision is another round of "preparing"; show it on that step.
_STEP_OF = {"revision_requested": "in_progress"}


@register.simple_tag
def request_stepper(status):
    """Steps of the happy path with ``state`` done / current / upcoming.

    A cancelled request has no stepper (the page shows the cancellation notice).
    """
    status = str(status)
    if status == "cancelled":
        return []
    keys = [key for key, _label in STEPPER]
    current = keys.index(_STEP_OF.get(status, status))
    steps = []
    for index, (key, label) in enumerate(STEPPER):
        if status == "closed" or index < current:
            state = "done"
        elif index == current:
            state = "current"
        else:
            state = "upcoming"
        if key == "in_progress" and status == "revision_requested":
            label = "اصلاح برنامه"
        steps.append({"key": key, "label": label, "state": state, "number": index + 1})
    return steps
