"""Retention of sensitive request attachments (body photos, blood tests)."""

from datetime import timedelta

from django.conf import settings
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from plans.models import (
    TERMINAL_STATUSES,
    PlanRequestAttachment,
    PlanStatusLog,
)


def retention_days():
    return int(getattr(settings, "PLANS_ATTACHMENT_RETENTION_DAYS", 90))


def purge_expired_attachments(*, now=None, days=None, dry_run=False):
    """Delete the files of attachments whose request became terminal > ``days`` ago.

    Only requests in a terminal status (closed/cancelled) qualify. The moment a
    request became terminal is the newest status-log row into a terminal status
    (falling back to ``updated_at``). The row stays (``purged_at`` set, file cleared)
    so the request history is intact. Already purged rows are skipped (idempotent).
    Returns the number of attachments purged (or that would be, with ``dry_run``).
    """
    now = now or timezone.now()
    days = retention_days() if days is None else days
    cutoff = now - timedelta(days=days)
    terminal_at = (
        PlanStatusLog.objects.filter(request=OuterRef("request_id"), to_status__in=TERMINAL_STATUSES)
        .order_by("-created_at")
        .values("created_at")[:1]
    )
    candidates = (
        PlanRequestAttachment.objects.filter(
            purged_at__isnull=True, request__status__in=TERMINAL_STATUSES
        )
        .select_related("request")
        .annotate(terminal_at=Subquery(terminal_at))
    )
    purged = 0
    for attachment in candidates:
        since = attachment.terminal_at or attachment.request.updated_at
        if since > cutoff:
            continue
        purged += 1
        if dry_run:
            continue
        name = attachment.file.name if attachment.file else ""
        if name:
            attachment.file.storage.delete(name)  # no error if already gone
        # queryset.update(): skip model save() hooks; the row itself is kept.
        PlanRequestAttachment.objects.filter(pk=attachment.pk, purged_at__isnull=True).update(
            purged_at=now, file=""
        )
    return purged
