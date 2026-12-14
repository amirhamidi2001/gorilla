"""Payment receipts: submit, approve, reject, and the refund bookkeeping."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from plans import notifications
from plans.models import (
    ActorRole,
    PaymentReceipt,
    PlanRequest,
    PlanStatusLog,
    ReceiptStatus,
    RefundState,
    RequestStatus,
)

from .exceptions import InvalidRequest, TransitionBlocked, TransitionNotAllowed

REFUND_PERMISSION = "plans.refund_request"
CLOCK_SKEW = timedelta(minutes=5)


def payment_received(req):
    """True when money was (claimed to be) paid: verified, or a receipt is on file."""
    if req.payment_verified_at is not None:
        return True
    return req.receipts.filter(
        status__in=[ReceiptStatus.PENDING, ReceiptStatus.APPROVED]
    ).exists()


# -- helpers used by the state machine -----------------------------------------


def pending_receipt(req):
    return req.receipts.filter(status=ReceiptStatus.PENDING).first()


def approve_pending_receipt(req, actor, now):
    receipt = pending_receipt(req)
    receipt.status = ReceiptStatus.APPROVED
    receipt.reviewed_by = actor if actor is not None and actor.pk else None
    receipt.reviewed_at = now
    receipt.save(update_fields=["status", "reviewed_by", "reviewed_at"])
    return receipt


def reject_pending_receipt(req, actor, now, reason):
    receipt = pending_receipt(req)
    receipt.status = ReceiptStatus.REJECTED
    receipt.reviewed_by = actor if actor is not None and actor.pk else None
    receipt.reviewed_at = now
    receipt.reject_reason = reason
    receipt.save(update_fields=["status", "reviewed_by", "reviewed_at", "reject_reason"])
    return receipt


# -- public operations -----------------------------------------------------------


def submit_receipt(req, *, user, image, tracking_code="", paid_at=None, now=None):
    """Customer uploads a receipt: stores it and runs T3 in one transaction.

    The request is looked up with ``user=user``: someone else's request raises
    ``PlanRequest.DoesNotExist`` (the views turn that into a 404).
    """
    from .state_machine import transition

    now = now or timezone.now()
    receipt = None
    try:
        with transaction.atomic():
            locked = PlanRequest.objects.select_for_update().get(pk=req.pk, user=user)
            if locked.status != RequestStatus.AWAITING_PAYMENT:
                raise TransitionNotAllowed("برای این درخواست پرداختی انتظار نمی‌رود.")
            if locked.payment_deadline is None or now > locked.payment_deadline:
                raise TransitionBlocked("مهلت پرداخت به پایان رسیده است.", code="payment_expired")
            if paid_at is not None and paid_at > now + CLOCK_SKEW:
                raise InvalidRequest("زمان پرداخت نمی‌تواند در آینده باشد.", code="paid_in_future")
            receipt = PaymentReceipt(
                request=locked,
                image=image,
                tracking_code=(tracking_code or "").strip(),
                paid_at=paid_at,
                expected_amount=locked.total_price,
            )
            try:
                receipt.full_clean(exclude=["request"])
            except ValidationError as exc:
                raise InvalidRequest(reasons=exc.messages, code="invalid_receipt") from exc
            receipt.save()
            transition(
                locked, RequestStatus.AWAITING_VERIFICATION,
                actor=user, actor_role=ActorRole.CUSTOMER, now=now,
            )
    except Exception:
        # The DB rolled back, but the converted image was already written to disk.
        if receipt is not None and receipt.image and getattr(receipt.image, "_committed", False):
            receipt.image.storage.delete(receipt.image.name)
        raise
    req.refresh_from_db()
    return receipt


def approve(req, *, actor, now=None):
    """T5: verify the pending receipt and start the work."""
    from .state_machine import transition

    return transition(
        req, RequestStatus.IN_PROGRESS, actor=actor, actor_role=ActorRole.ADMIN, now=now
    )


def reject(req, *, actor, reason, now=None):
    """T6: reject the pending receipt (reason is mandatory) and reopen payment."""
    from .state_machine import transition

    return transition(
        req, RequestStatus.AWAITING_PAYMENT, actor=actor, actor_role=ActorRole.ADMIN,
        note=reason, now=now,
    )


def mark_refunded(req, *, actor, refund_reference, now=None):
    """Record that the full paid amount was refunded (not a status change)."""
    now = now or timezone.now()
    reference = (refund_reference or "").strip()
    if actor is None or not actor.has_perm(REFUND_PERMISSION):
        raise PermissionDenied
    if not reference:
        raise InvalidRequest("ثبت کد پیگیری بازپرداخت الزامی است.", code="reference_required")
    with transaction.atomic():
        locked = PlanRequest.objects.select_for_update().get(pk=req.pk)
        if locked.status != RequestStatus.CANCELLED or locked.refund_state != RefundState.PENDING:
            raise TransitionNotAllowed("این درخواست در انتظار بازپرداخت نیست.")
        locked.refund_state = RefundState.COMPLETED
        locked.refund_reference = reference
        locked.refunded_at = now
        locked.save()
        PlanStatusLog.objects.create(
            request=locked,
            from_status=RequestStatus.CANCELLED,
            to_status=RequestStatus.CANCELLED,
            actor=actor,
            actor_role=ActorRole.ADMIN,
            note=f"بازپرداخت کامل ثبت شد: {reference}",
            meta={"event": "refund_completed", "amount": str(locked.total_price)},
        )
        notifications.notify(
            notifications.EVENT_REFUNDED, locked, context={"note": reference}
        )
    req.refresh_from_db()
    return req
