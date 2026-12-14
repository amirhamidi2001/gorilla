"""Request lifecycle helpers: creation, price/terms lock, renewal, sweepers."""

from datetime import timedelta
from decimal import Decimal

import os

from accounts.models import Profile
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from plans.models import (
    ATTACHMENT_LIMITS,
    ActorRole,
    AttachmentKind,
    PlanHoliday,
    PlanPrice,
    PlanRequest,
    PlanRequestAttachment,
    PlanRequestItem,
    PlanSettings,
    PlanStatusLog,
    PlanType,
    RequestOrigin,
    RequestStatus,
)
from plans.utils.business_days import add_business_days, tehran_date

from .exceptions import InvalidRequest, PlanError

PLAN_TYPE_VALUES = {value for value, _label in PlanType.choices}
RENEWABLE_STATUSES = (RequestStatus.DELIVERED, RequestStatus.CLOSED)


def _types_label(plan_types):
    labels = dict(PlanType.choices)
    return "، ".join(str(labels.get(t, t)) for t in plan_types)


def _normalise_types(plan_types):
    types = list(dict.fromkeys(str(t) for t in plan_types or []))
    if not types:
        raise InvalidRequest("دست‌کم یک نوع برنامه را انتخاب کنید.", code="no_items")
    unknown = [t for t in types if t not in PLAN_TYPE_VALUES]
    if unknown:
        raise InvalidRequest("نوع برنامه‌ی انتخاب‌شده معتبر نیست.", code="unknown_type")
    return types


def sellable_prices():
    """``{plan_type: PlanPrice}`` for plan types that are active and have a price."""
    return {
        p.plan_type: p
        for p in PlanPrice.objects.filter(is_active=True, base_price__gt=0)
    }


def price_problems(req):
    """Reasons why the request's items cannot be priced right now (empty = ok)."""
    types = list(req.items.values_list("plan_type", flat=True))
    if not types:
        return ["هیچ برنامه‌ای در این درخواست انتخاب نشده است."]
    sellable = sellable_prices()
    missing = [t for t in types if t not in sellable]
    if missing:
        return [f"برنامه‌ی «{_types_label(missing)}» در حال حاضر قابل سفارش نیست."]
    return []


def account_profile_complete(user):
    """True when the account has first name, last name and phone number."""
    acc = Profile.objects.filter(user_id=user.pk).first()
    return bool(
        acc and acc.first_name.strip() and acc.last_name.strip() and acc.phone_number.strip()
    )


def build_profile_snapshot(user, profile, plan_types, now=None):
    """JSON copy of the customer's data kept on the request (H6).

    ``minor_with_supplement`` flags under-18 customers who ordered a
    supplement/drug plan, so the coach can treat the request with extra care.
    """
    now = now or timezone.now()
    acc = Profile.objects.filter(user_id=user.pk).first()
    snapshot = profile.to_snapshot()
    age = profile.age_on(tehran_date(now))
    snapshot.update(
        age=age,
        full_name=f"{acc.first_name} {acc.last_name}".strip() if acc else "",
        phone=acc.phone_number if acc else "",
        email=user.email,
        minor_with_supplement=bool(age < 18 and PlanType.SUPPLEMENT in set(plan_types)),
    )
    return snapshot


def create_request(
    user, plan_types, *, origin=RequestOrigin.NEW, parent=None, profile=None
):
    """Create a ``submitted`` request with one item per plan type (prices snapshotted).

    With ``profile`` (a ``ClientProfile``) a snapshot of it is stored on the request.
    """
    types = _normalise_types(plan_types)
    sellable = sellable_prices()
    missing = [t for t in types if t not in sellable]
    if missing:
        raise InvalidRequest(
            f"برنامه‌ی «{_types_label(missing)}» در حال حاضر قابل سفارش نیست.",
            code="unavailable",
        )
    with transaction.atomic():
        total = sum((sellable[t].base_price for t in types), Decimal("0"))
        req = PlanRequest.objects.create(
            user=user,
            origin=origin,
            parent=parent,
            total_price=total,
            profile_snapshot=(
                build_profile_snapshot(user, profile, types) if profile is not None else {}
            ),
        )
        for plan_type in types:
            PlanRequestItem.objects.create(
                request=req, plan_type=plan_type, unit_price=sellable[plan_type].base_price
            )
        PlanStatusLog.objects.create(
            request=req,
            from_status="",
            to_status=RequestStatus.SUBMITTED,
            actor=user,
            actor_role=ActorRole.CUSTOMER,
            meta={"origin": str(origin)},
        )
    return req


def add_attachment(req, *, kind, file):
    """Store a body photo / blood test on a request, enforcing the count limit.

    The count is checked under a row lock on the request, so two simultaneous
    uploads cannot exceed the limit. Files are validated and converted by
    ``PrivateUploadField`` (images -> WebP, PDF only for blood tests).
    """
    kind = AttachmentKind(kind)
    limit = ATTACHMENT_LIMITS[kind]
    with transaction.atomic():
        locked = PlanRequest.objects.select_for_update().get(pk=req.pk)
        if locked.is_terminal:
            raise InvalidRequest("این درخواست بسته شده و پیوست جدید نمی‌پذیرد.", code="closed")
        existing = locked.attachments.filter(kind=kind, purged_at__isnull=True).count()
        if existing >= limit:
            raise InvalidRequest(
                f"حداکثر {limit} فایل از نوع «{kind.label}» مجاز است.", code="attachment_limit"
            )
        attachment = PlanRequestAttachment(
            request=locked,
            kind=kind,
            file=file,
            original_name=os.path.basename(getattr(file, "name", "") or "")[:255],
        )
        try:
            attachment.full_clean(exclude=["request"])
        except ValidationError as exc:
            raise InvalidRequest(reasons=exc.messages, code="invalid_file") from exc
        attachment.save()
    return attachment


def create_request_with_uploads(
    user, plan_types, *, profile, uploads=(), origin=RequestOrigin.NEW, parent=None
):
    """Create a request together with its optional attachments, all or nothing.

    ``uploads`` is an iterable of ``(kind, file)``. If anything fails, the DB work
    is rolled back and files already written to private storage are removed.
    """
    stored = []
    try:
        with transaction.atomic():
            req = create_request(
                user, plan_types, origin=origin, parent=parent, profile=profile
            )
            for kind, file in uploads:
                stored.append(add_attachment(req, kind=kind, file=file))
    except Exception:
        for attachment in stored:
            if attachment.file and attachment.file.name:
                attachment.file.storage.delete(attachment.file.name)
        raise
    return req


def lock_price(req, settings=None):
    """Freeze unit prices, total price and commercial terms on the request (H7).

    Called by the ``submitted -> awaiting_payment`` transition. Does not save ``req``.
    """
    settings = settings or PlanSettings.load()
    problems = price_problems(req)
    if problems:
        raise InvalidRequest(reasons=problems, code="unavailable")
    sellable = sellable_prices()
    total = Decimal("0")
    for item in req.items.select_for_update():
        item.unit_price = sellable[item.plan_type].base_price
        item.save(update_fields=["unit_price"])
        total += item.unit_price
    req.total_price = total
    req.validity_weeks = settings.validity_weeks
    req.free_revisions_allowed = settings.free_revisions
    req.sla_business_days = settings.sla_business_days


def check_renewable(old, *, lock=False):
    """Raise ``InvalidRequest`` unless ``old`` may be renewed right now.

    With ``lock=True`` the row of ``old`` is locked (call inside ``atomic``), so two
    simultaneous renewals cannot both pass the "no open renewal" check.
    """
    if lock:
        old = PlanRequest.objects.select_for_update().get(pk=old.pk)
    if old.status not in RENEWABLE_STATUSES:
        raise InvalidRequest("فقط برنامه‌ی تحویل‌شده یا بسته‌شده قابل تمدید است.", code="not_renewable")
    open_renewal = old.renewals.exclude(
        status__in=[RequestStatus.CLOSED, RequestStatus.CANCELLED]
    ).exists()
    if open_renewal:
        raise InvalidRequest("یک درخواست تمدید در جریان دارد.", code="renewal_open")
    return old


def renewal_price(old):
    """Full CURRENT price of the plan types of ``old`` (only sellable types count)."""
    sellable = sellable_prices()
    types = [t for t in old.items.values_list("plan_type", flat=True) if t in sellable]
    return types, sum((sellable[t].base_price for t in types), Decimal("0"))


def renew(old, *, user, plan_types=None):
    """Start a renewal of a delivered/closed request. Costs the full price again."""
    if old.user_id != user.pk:
        raise PermissionDenied
    with transaction.atomic():
        check_renewable(old, lock=True)
        if plan_types is None:
            plan_types = list(old.items.values_list("plan_type", flat=True))
        return create_request(user, plan_types, origin=RequestOrigin.RENEWAL, parent=old)


def compute_due_at(now, business_days):
    """Deadline: 23:59:59 Tehran time of the n-th working day after ``now``'s day."""
    settings = PlanSettings.load()
    holidays = set(
        PlanHoliday.objects.filter(date__gte=tehran_date(now) - timedelta(days=1)).values_list(
            "date", flat=True
        )
    )
    return add_business_days(now, business_days, settings.working_weekdays_tuple, holidays)


# -- sweepers (run by the ``sweep_plan_requests`` command) ----------------------


def expire_overdue_payments(now=None):
    """Cancel ``awaiting_payment`` requests whose deadline passed (T4, system)."""
    from .state_machine import transition

    now = now or timezone.now()
    ids = list(
        PlanRequest.objects.filter(
            status=RequestStatus.AWAITING_PAYMENT, payment_deadline__lt=now
        ).values_list("pk", flat=True)
    )
    done = 0
    for pk in ids:
        try:
            req = PlanRequest.objects.get(pk=pk)
            transition(
                req, RequestStatus.CANCELLED, actor_role=ActorRole.SYSTEM,
                note="انقضای مهلت پرداخت", now=now,
            )
            done += 1
        except (PlanError, PlanRequest.DoesNotExist):
            continue  # changed concurrently (paid / cancelled): nothing to do
    return done


def close_expired_deliveries(now=None):
    """Close ``delivered`` requests whose validity ended (T10, system)."""
    from .state_machine import transition

    now = now or timezone.now()
    ids = list(
        PlanRequest.objects.filter(
            status=RequestStatus.DELIVERED, valid_until__lt=now
        ).values_list("pk", flat=True)
    )
    done = 0
    for pk in ids:
        try:
            req = PlanRequest.objects.get(pk=pk)
            transition(
                req, RequestStatus.CLOSED, actor_role=ActorRole.SYSTEM,
                note="پایان مدت اعتبار", now=now,
            )
            done += 1
        except (PlanError, PlanRequest.DoesNotExist):
            continue
    return done


def queue_overdue_notices(now=None):
    """Tell the admin about requests past ``due_at`` that are still being worked on.

    One notice per ``due_at``: a request already announced (a notice created after its
    ``due_at``) is skipped, so running this often is harmless. A revision sets a new,
    later ``due_at`` and can therefore be announced again. Returns the number queued.
    """
    from plans import notifications

    now = now or timezone.now()
    ids = list(
        PlanRequest.objects.filter(
            status__in=[RequestStatus.IN_PROGRESS, RequestStatus.REVISION_REQUESTED],
            due_at__lt=now,
        ).values_list("pk", flat=True)
    )
    queued = 0
    for pk in ids:
        with transaction.atomic():
            req = PlanRequest.objects.select_for_update().select_related("user").get(pk=pk)
            if req.status not in (RequestStatus.IN_PROGRESS, RequestStatus.REVISION_REQUESTED):
                continue
            if req.due_at is None or req.due_at >= now:
                continue
            if req.notifications.filter(
                event=notifications.EVENT_OVERDUE_ADMIN, created_at__gte=req.due_at
            ).exists():
                continue
            rows = notifications.queue_now(
                notifications.EVENT_OVERDUE_ADMIN, req, context={"due_at": req.due_at}
            )
            notifications.deliver_after_commit(rows)
            queued += 1
    return queued
