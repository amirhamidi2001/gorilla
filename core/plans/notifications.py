"""E-mail notifications (outbox pattern).

``notify()`` never touches the network and never raises. It schedules a
``transaction.on_commit`` callback that (1) stores one ``PlanNotification`` row per
recipient with the rendered HTML + text, then (2) tries to send each row. An SMTP
failure is caught: the row becomes ``failed`` (with the error) and can be retried by
``send_pending_plan_emails``; the business transaction is never affected.

Links are absolute and built from ``settings.SITE_BASE_URL`` (no request exists here).
"""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

logger = logging.getLogger(__name__)

AUDIENCE_CUSTOMER = "customer"
AUDIENCE_ADMIN = "admin"

EVENT_PAYMENT_INSTRUCTIONS = "payment_instructions"
EVENT_RECEIPT_RECEIVED_ADMIN = "receipt_received_admin"
EVENT_RECEIPT_REJECTED = "receipt_rejected"
EVENT_PAYMENT_VERIFIED = "payment_verified"
EVENT_DELIVERED = "delivered"
EVENT_REVISION_REQUESTED_ADMIN = "revision_requested_admin"
EVENT_CANCELLED = "cancelled"
EVENT_REFUNDED = "refunded"
EVENT_OVERDUE_ADMIN = "overdue_admin"

# Names used by the state machine (kept as aliases of the event names above).
EVENT_RECEIPT_SUBMITTED = EVENT_RECEIPT_RECEIVED_ADMIN
EVENT_WORK_STARTED = EVENT_PAYMENT_VERIFIED
EVENT_PAYMENT_REJECTED = EVENT_RECEIPT_REJECTED
EVENT_PLAN_DELIVERED = EVENT_DELIVERED
EVENT_REVISION_REQUESTED = EVENT_REVISION_REQUESTED_ADMIN
EVENT_REQUEST_CANCELLED = EVENT_CANCELLED

EVENT_AUDIENCE = {
    EVENT_PAYMENT_INSTRUCTIONS: AUDIENCE_CUSTOMER,
    EVENT_RECEIPT_RECEIVED_ADMIN: AUDIENCE_ADMIN,
    EVENT_RECEIPT_REJECTED: AUDIENCE_CUSTOMER,
    EVENT_PAYMENT_VERIFIED: AUDIENCE_CUSTOMER,
    EVENT_DELIVERED: AUDIENCE_CUSTOMER,
    EVENT_REVISION_REQUESTED_ADMIN: AUDIENCE_ADMIN,
    EVENT_CANCELLED: AUDIENCE_CUSTOMER,
    EVENT_REFUNDED: AUDIENCE_CUSTOMER,
    EVENT_OVERDUE_ADMIN: AUDIENCE_ADMIN,
}

SUBJECTS = {
    EVENT_PAYMENT_INSTRUCTIONS: "راهنمای پرداخت درخواست {number}",
    EVENT_RECEIPT_RECEIVED_ADMIN: "رسید پرداخت جدید برای درخواست {number}",
    EVENT_RECEIPT_REJECTED: "پرداخت درخواست {number} تأیید نشد",
    EVENT_PAYMENT_VERIFIED: "پرداخت شما تأیید شد - درخواست {number}",
    EVENT_DELIVERED: "برنامه شما آماده است - درخواست {number}",
    EVENT_REVISION_REQUESTED_ADMIN: "درخواست اصلاح جدید برای {number}",
    EVENT_CANCELLED: "درخواست {number} لغو شد",
    EVENT_REFUNDED: "بازپرداخت درخواست {number} انجام شد",
    EVENT_OVERDUE_ADMIN: "تأخیر در تحویل درخواست {number}",
}

# Delivery attempts per row (the first one is made right after commit).
MAX_ATTEMPTS = 5


def build_link(audience, req):
    """Absolute URL of the request page for the audience (customer site or admin panel)."""
    base = str(settings.SITE_BASE_URL).rstrip("/")
    try:
        if audience == AUDIENCE_ADMIN:
            path = reverse("admin_panel:plan_request_detail", args=[req.pk])
        else:
            path = reverse("plans:request_detail", args=[req.pk])
    except NoReverseMatch:  # pragma: no cover - defensive
        path = "/"
    return f"{base}{path}"


def resolve_recipients(audience, req):
    """E-mail addresses for an audience. Admin: PlanSettings list, else superusers."""
    from plans.models import PlanSettings

    if audience == AUDIENCE_CUSTOMER:
        return [req.user.email] if req.user.email else []
    configured = PlanSettings.load().notify_email_list
    if configured:
        return configured
    User = get_user_model()
    return list(
        User.objects.filter(is_superuser=True, is_active=True)
        .exclude(email="")
        .values_list("email", flat=True)
    )


def render_message(event, req, audience, context=None):
    """``(subject, text, html)`` for an event, from ``templates/plans/email/<event>.*``."""
    from plans.models import PlanSettings

    snapshot = req.profile_snapshot or {}
    ctx = {
        "req": req,
        "number": req.request_number,
        "customer_name": snapshot.get("full_name") or req.user.email,
        "plan_settings": PlanSettings.load(),
        "link": build_link(audience, req),
        "site_url": str(settings.SITE_BASE_URL).rstrip("/"),
        "note": "",
        **(context or {}),
    }
    subject = SUBJECTS[event].format(number=req.request_number)
    text = render_to_string(f"plans/email/{event}.txt", ctx).strip()
    html = render_to_string(f"plans/email/{event}.html", ctx)
    return subject, text, html


def queue_now(event, req, *, audience=None, context=None):
    """Store outbox rows immediately (call inside the caller's transaction).

    Returns the new row ids. Nothing is sent here; see ``deliver_after_commit``.
    """
    from plans.models import PlanNotification

    audience = audience or EVENT_AUDIENCE[event]
    subject, text, html = render_message(event, req, audience, context)
    ids = []
    for address in resolve_recipients(audience, req):
        row = PlanNotification.objects.create(
            request=req, event=event, to_email=address,
            subject=subject, body_text=text, body_html=html,
        )
        ids.append(row.pk)
    return ids


def deliver(notification_pk):
    """Send one outbox row. Returns True when sent. Never raises.

    The row is locked (skipping rows another worker holds) and re-checked, so the
    on-commit send and the retry command can never send the same mail twice.
    """
    from plans.models import NotificationStatus, PlanNotification

    try:
        with transaction.atomic():
            row = (
                PlanNotification.objects.select_for_update(skip_locked=True)
                .filter(
                    pk=notification_pk,
                    status__in=[NotificationStatus.PENDING, NotificationStatus.FAILED],
                )
                .first()
            )
            if row is None:
                return False
            row.attempts += 1
            try:
                message = EmailMultiAlternatives(
                    subject=row.subject, body=row.body_text, to=[row.to_email]
                )
                if row.body_html:
                    message.attach_alternative(row.body_html, "text/html")
                message.send(fail_silently=False)
            except Exception as exc:  # noqa: BLE001 - SMTP/network problems are expected
                row.status = NotificationStatus.FAILED
                row.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                row.save(update_fields=["status", "attempts", "last_error"])
                logger.warning("Plan e-mail %s failed: %s", row.pk, exc)
                return False
            row.status = NotificationStatus.SENT
            row.last_error = ""
            row.sent_at = timezone.now()
            row.save(update_fields=["status", "attempts", "last_error", "sent_at"])
            return True
    except Exception:  # noqa: BLE001
        logger.exception("Could not deliver plan notification %s", notification_pk)
        return False


def deliver_after_commit(ids):
    """Schedule delivery of stored rows once the current transaction commits."""
    ids = list(ids)

    def _run():
        for pk in ids:
            deliver(pk)

    transaction.on_commit(_run)


def _queue_and_send(event, request_pk, audience, context):
    try:
        from plans.models import PlanRequest

        req = PlanRequest.objects.select_related("user").get(pk=request_pk)
        ids = queue_now(event, req, audience=audience, context=context)
    except Exception:  # noqa: BLE001 - a notification problem must never surface
        logger.exception("Could not store plan notification %s for request %s", event, request_pk)
        return
    for pk in ids:
        deliver(pk)


def notify(event, req, *, audience=None, context=None):
    """Queue (and, after commit, send) a notification for ``event`` about ``req``."""
    request_pk = req.pk
    audience = audience or EVENT_AUDIENCE[event]
    context = dict(context or {})
    transaction.on_commit(lambda: _queue_and_send(event, request_pk, audience, context))


def send_pending(*, now=None):
    """Retry every ``pending``/``failed`` row that has attempts left.

    Returns ``{"sent": n, "failed": n, "exhausted": n}``; ``exhausted`` counts failed
    rows that reached ``MAX_ATTEMPTS`` and are no longer retried.
    """
    from plans.models import NotificationStatus, PlanNotification

    ids = list(
        PlanNotification.objects.filter(
            status__in=[NotificationStatus.PENDING, NotificationStatus.FAILED],
            attempts__lt=MAX_ATTEMPTS,
        )
        .order_by("id")
        .values_list("pk", flat=True)
    )
    sent = sum(1 for pk in ids if deliver(pk))
    exhausted = PlanNotification.objects.filter(
        status=NotificationStatus.FAILED, attempts__gte=MAX_ATTEMPTS
    ).count()
    return {"sent": sent, "failed": len(ids) - sent, "exhausted": exhausted}
