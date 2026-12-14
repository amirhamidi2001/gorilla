"""The request state machine (T1-T12) - the ONLY place that changes ``status``.

``transition()`` runs in ``transaction.atomic`` with a row lock on the request,
re-reads the status under that lock (so a double click or a racing sweeper
cannot apply a transition twice), checks role/permission and business guards,
applies the effects, writes a ``PlanStatusLog`` row and queues notifications
after commit.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable, Optional

from accounts.models import Profile
from django.db import transaction
from django.utils import timezone

from plans import notifications
from plans.models import (
    ActorRole,
    ClientProfile,
    PlanRequest,
    PlanSettings,
    PlanStatusLog,
    RefundState,
    RequestStatus,
)
from plans.utils.business_days import tehran_date

from . import capacity, payments, requests, versions
from . import completeness
from .exceptions import TransitionBlocked, TransitionNotAllowed

S = RequestStatus
R = ActorRole

MIN_AGE = 14
MAX_AGE = 80


@dataclass
class TransitionContext:
    now: Any
    actor: Any
    actor_role: str
    note: str
    data: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Transition:
    code: str
    sources: tuple
    target: str
    roles: tuple
    permission: Optional[str] = None
    superuser_only: bool = False
    guard: Optional[Callable] = None
    effect: Optional[Callable] = None
    notifications: tuple = ()  # ((event, audience), ...)


# -- shared guard helpers ---------------------------------------------------------


def _blocked(*reasons, code=None):
    raise TransitionBlocked(reasons=list(reasons), code=code)


def _require_note(ctx, message):
    if not ctx.note:
        _blocked(message, code="note_required")


# -- T1: submitted -> awaiting_payment ------------------------------------------------


def _profile_problems(req, now):
    problems = []
    acc = Profile.objects.filter(user_id=req.user_id).first()
    if acc is None or not (
        acc.first_name.strip() and acc.last_name.strip() and acc.phone_number.strip()
    ):
        problems.append("نام، نام خانوادگی و شماره موبایل در حساب کاربری تکمیل نشده است.")
    profile = ClientProfile.objects.filter(user_id=req.user_id).first()
    if profile is None:
        problems.append("پروفایل ورزشی تکمیل نشده است.")
    else:
        try:
            profile.full_clean(exclude=["user"])
        except Exception:  # noqa: BLE001 - any validation error means "incomplete"
            problems.append("اطلاعات پروفایل ورزشی کامل یا معتبر نیست.")
        else:
            age = profile.age_on(tehran_date(now))
            if not MIN_AGE <= age <= MAX_AGE:
                problems.append(f"سن باید بین {MIN_AGE} تا {MAX_AGE} سال باشد.")
    return problems


def _guard_submit(req, ctx):
    problems = list(requests.price_problems(req))
    problems += _profile_problems(req, ctx.now)
    if not (req.terms_accepted_at or ctx.data.get("accept_terms")):
        problems.append("پذیرش قوانین و شرایط الزامی است.")
    if not PlanSettings.load().payment_configured:
        problems.append("روش پرداخت هنوز تنظیم نشده است؛ لطفاً بعداً دوباره تلاش کنید.")
    if problems:
        raise TransitionBlocked(reasons=problems)
    # Last, so the settings-row lock is held as briefly as possible before the write.
    capacity.ensure_free_slot(ctx.now)


def _effect_submit(req, ctx):
    settings = PlanSettings.load()
    requests.lock_price(req, settings)
    profile = ClientProfile.objects.get(user_id=req.user_id)
    types = list(req.items.values_list("plan_type", flat=True))
    snapshot = requests.build_profile_snapshot(req.user, profile, types, ctx.now)
    minor = snapshot["minor_with_supplement"]
    req.profile_snapshot = snapshot
    req.terms_accepted_at = req.terms_accepted_at or ctx.now
    req.payment_deadline = ctx.now + timedelta(hours=settings.payment_window_hours)
    ctx.meta["total_price"] = str(req.total_price)
    if minor:
        ctx.meta["minor_with_supplement"] = True


# -- T2 / T4: cancellations without payment -------------------------------------------


def _effect_cancel_unpaid(req, ctx):
    req.cancel_reason = ctx.note
    req.refund_state = RefundState.NONE


def _guard_expire_or_customer(req, ctx):
    if ctx.actor_role == R.SYSTEM and not (
        req.payment_deadline is not None and ctx.now > req.payment_deadline
    ):
        _blocked("مهلت پرداخت هنوز به پایان نرسیده است.", code="not_expired")


# -- T3: awaiting_payment -> awaiting_verification ---------------------------------------


def _guard_receipt(req, ctx):
    if req.payment_deadline is None or ctx.now > req.payment_deadline:
        _blocked("مهلت پرداخت به پایان رسیده است.", code="payment_expired")
    receipt = payments.pending_receipt(req)
    if receipt is None:
        _blocked("رسید پرداخت ثبت نشده است.", code="receipt_missing")
    if receipt.expected_amount != req.total_price:
        _blocked("مبلغ رسید با مبلغ درخواست مطابقت ندارد.", code="amount_mismatch")


# -- T5 / T6: payment review ----------------------------------------------------------------


def _guard_pending_receipt(req, ctx):
    if payments.pending_receipt(req) is None:
        _blocked("رسید در انتظار بررسی وجود ندارد.", code="receipt_missing")


def _guard_reject(req, ctx):
    _guard_pending_receipt(req, ctx)
    _require_note(ctx, "دلیل رد پرداخت الزامی است.")


def _effect_approve(req, ctx):
    payments.approve_pending_receipt(req, ctx.actor, ctx.now)
    req.payment_verified_at = ctx.now
    req.due_at = requests.compute_due_at(ctx.now, req.sla_business_days)
    draft = versions.create_draft(req)
    ctx.meta.update(version=draft.number, due_at=req.due_at.isoformat())


def _effect_reject(req, ctx):
    settings = PlanSettings.load()
    payments.reject_pending_receipt(req, ctx.actor, ctx.now, ctx.note)
    req.payment_deadline = ctx.now + timedelta(hours=settings.payment_window_hours)


# -- T7 / T9: delivery ------------------------------------------------------------------------


def _guard_deliver(req, ctx):
    draft = versions.current_draft(req)
    if draft is None:
        _blocked("پیش‌نویسی برای تحویل وجود ندارد.", code="no_draft")
    problems = completeness.check_version(draft)
    if problems:
        raise TransitionBlocked(reasons=problems, code="incomplete")


def _publish_and_stamp(req, ctx):
    draft = versions.current_draft(req)
    versions.publish(draft, actor=ctx.actor, now=ctx.now)
    req.delivered_at = ctx.now
    req.delivered_late = req.due_at is not None and ctx.now > req.due_at
    ctx.meta.update(version=draft.number, late=req.delivered_late)


def _effect_first_delivery(req, ctx):
    _publish_and_stamp(req, ctx)
    req.valid_until = ctx.now + timedelta(weeks=req.validity_weeks)
    ctx.meta["valid_until"] = req.valid_until.isoformat()


def _effect_revision_delivery(req, ctx):
    _publish_and_stamp(req, ctx)  # valid_until is deliberately NOT extended


# -- T8: delivered -> revision_requested -----------------------------------------------------------


def _guard_revision(req, ctx):
    if not (ctx.data.get("message") or "").strip():
        _blocked("متن درخواست اصلاح را بنویسید.", code="message_required")
    if req.valid_until is None or ctx.now > req.valid_until:
        _blocked("مدت اعتبار برنامه به پایان رسیده است.", code="validity_expired")
    if req.free_revisions_used >= (req.free_revisions_allowed or 0):
        _blocked("حق اصلاح رایگان شما استفاده شده است.", code="no_free_revision")
    if versions.current_draft(req) is not None:
        _blocked("یک اصلاحیه در جریان است.", code="revision_open")


def _effect_revision(req, ctx):
    message = ctx.data["message"].strip()
    ctx.note = ctx.note or message
    req.free_revisions_used += 1
    draft = versions.clone_for_revision(req, message)
    settings = PlanSettings.load()
    req.due_at = requests.compute_due_at(ctx.now, settings.revision_sla_business_days)
    ctx.meta.update(version=draft.number, due_at=req.due_at.isoformat())


# -- T10: delivered -> closed ----------------------------------------------------------------------------


def _guard_close(req, ctx):
    if ctx.actor_role == R.SYSTEM and not (
        req.valid_until is not None and ctx.now > req.valid_until
    ):
        _blocked("مدت اعتبار برنامه هنوز به پایان نرسیده است.", code="not_expired")


# -- T11 / T12: cancellation after payment ------------------------------------------------------


def _guard_cancel_paid(req, ctx):
    _require_note(ctx, "دلیل لغو الزامی است.")


def _effect_cancel_paid(req, ctx):
    req.cancel_reason = ctx.note
    req.refund_state = (
        RefundState.PENDING if payments.payment_received(req) else RefundState.NONE
    )
    if req.refund_state == RefundState.PENDING:
        ctx.meta.update(refund="pending", amount=str(req.total_price))


# -- the table ----------------------------------------------------------------------------------------------

_ALL = [
    Transition(
        "T1", (S.SUBMITTED,), S.AWAITING_PAYMENT, (R.CUSTOMER,),
        guard=_guard_submit, effect=_effect_submit,
        notifications=((notifications.EVENT_PAYMENT_INSTRUCTIONS, notifications.AUDIENCE_CUSTOMER),),
    ),
    Transition(
        "T2", (S.SUBMITTED,), S.CANCELLED, (R.CUSTOMER, R.SYSTEM),
        effect=_effect_cancel_unpaid,
    ),
    Transition(
        "T3", (S.AWAITING_PAYMENT,), S.AWAITING_VERIFICATION, (R.CUSTOMER,),
        guard=_guard_receipt,
        notifications=((notifications.EVENT_RECEIPT_SUBMITTED, notifications.AUDIENCE_ADMIN),),
    ),
    Transition(
        "T4", (S.AWAITING_PAYMENT,), S.CANCELLED, (R.CUSTOMER, R.SYSTEM),
        guard=_guard_expire_or_customer, effect=_effect_cancel_unpaid,
    ),
    Transition(
        "T5", (S.AWAITING_VERIFICATION,), S.IN_PROGRESS, (R.ADMIN,),
        permission="plans.verify_payment",
        guard=_guard_pending_receipt, effect=_effect_approve,
        notifications=((notifications.EVENT_WORK_STARTED, notifications.AUDIENCE_CUSTOMER),),
    ),
    Transition(
        "T6", (S.AWAITING_VERIFICATION,), S.AWAITING_PAYMENT, (R.ADMIN,),
        permission="plans.verify_payment",
        guard=_guard_reject, effect=_effect_reject,
        notifications=((notifications.EVENT_PAYMENT_REJECTED, notifications.AUDIENCE_CUSTOMER),),
    ),
    Transition(
        "T7", (S.IN_PROGRESS,), S.DELIVERED, (R.ADMIN,),
        permission="plans.change_planversion",
        guard=_guard_deliver, effect=_effect_first_delivery,
        notifications=((notifications.EVENT_PLAN_DELIVERED, notifications.AUDIENCE_CUSTOMER),),
    ),
    Transition(
        "T8", (S.DELIVERED,), S.REVISION_REQUESTED, (R.CUSTOMER,),
        guard=_guard_revision, effect=_effect_revision,
        notifications=((notifications.EVENT_REVISION_REQUESTED, notifications.AUDIENCE_ADMIN),),
    ),
    Transition(
        "T9", (S.REVISION_REQUESTED,), S.DELIVERED, (R.ADMIN,),
        permission="plans.change_planversion",
        guard=_guard_deliver, effect=_effect_revision_delivery,
        notifications=((notifications.EVENT_PLAN_DELIVERED, notifications.AUDIENCE_CUSTOMER),),
    ),
    Transition(
        "T10", (S.DELIVERED,), S.CLOSED, (R.SYSTEM, R.ADMIN),
        permission="plans.change_planrequest", guard=_guard_close,
    ),
    Transition(
        "T11", (S.AWAITING_VERIFICATION, S.IN_PROGRESS, S.REVISION_REQUESTED), S.CANCELLED,
        (R.ADMIN,), permission="plans.cancel_request",
        guard=_guard_cancel_paid, effect=_effect_cancel_paid,
        notifications=((notifications.EVENT_REQUEST_CANCELLED, notifications.AUDIENCE_CUSTOMER),),
    ),
    Transition(
        "T12", (S.DELIVERED,), S.CANCELLED, (R.ADMIN,),
        permission="plans.cancel_request", superuser_only=True,
        guard=_guard_cancel_paid, effect=_effect_cancel_paid,
        notifications=((notifications.EVENT_REQUEST_CANCELLED, notifications.AUDIENCE_CUSTOMER),),
    ),
]

# (from_status, to_status) -> Transition. Each pair appears exactly once.
TRANSITIONS = {}
for _t in _ALL:
    for _source in _t.sources:
        key = (str(_source), str(_t.target))
        assert key not in TRANSITIONS, f"duplicate transition {key}"
        TRANSITIONS[key] = _t


def allowed_targets(status):
    """Statuses reachable from ``status`` (regardless of who may do it)."""
    return [to for (frm, to) in TRANSITIONS if frm == str(status)]


# -- engine ---------------------------------------------------------------------------------------------------


def _check_actor(spec, req, ctx):
    role = ctx.actor_role
    if role not in spec.roles:
        raise TransitionNotAllowed(code="role_not_allowed")
    if role == R.CUSTOMER:
        if ctx.actor is None or ctx.actor.pk != req.user_id:
            raise TransitionNotAllowed(code="not_owner")
    elif role == R.ADMIN:
        actor = ctx.actor
        if actor is None or not actor.is_active:
            raise TransitionNotAllowed(code="actor_required")
        if spec.superuser_only and not actor.is_superuser:
            raise TransitionNotAllowed("فقط ابرکاربر می‌تواند این کار را انجام دهد.", code="superuser_only")
        if spec.permission and not actor.has_perm(spec.permission):
            raise TransitionNotAllowed("دسترسی لازم برای این کار را ندارید.", code="permission_denied")
    elif role == R.SYSTEM and ctx.actor is not None:
        raise TransitionNotAllowed(code="system_has_no_actor")


def _apply_force(req, to_status, ctx):
    """Superuser override: no guards/effects, but refund state stays consistent."""
    actor = ctx.actor
    if ctx.actor_role != R.ADMIN or actor is None or not actor.is_superuser:
        raise TransitionNotAllowed("فقط ابرکاربر می‌تواند وضعیت را اجباری تغییر دهد.", code="force_denied")
    if not ctx.note:
        _blocked("ثبت دلیل برای تغییر اجباری الزامی است.", code="note_required")
    if to_status == req.status:
        raise TransitionNotAllowed("درخواست از قبل در همین وضعیت است.", code="already")
    if to_status == S.CANCELLED:
        req.cancel_reason = ctx.note
        req.refund_state = (
            RefundState.PENDING if payments.payment_received(req) else RefundState.NONE
        )
    elif req.status == S.CANCELLED:
        if req.refund_state == RefundState.COMPLETED:
            _blocked("مبلغ این درخواست بازپرداخت شده و قابل بازگرداندن نیست.", code="refund_completed")
        req.refund_state = RefundState.NONE
        req.refund_reference = ""
        req.refunded_at = None
    ctx.meta["forced_from"] = str(req.status)


def transition(
    req, to_status, *, actor=None, actor_role, note="", force=False, now=None, **ctx_data
):
    """Move ``req`` to ``to_status``. Returns the refreshed request.

    :raises TransitionNotAllowed: no such transition, wrong role/permission/owner,
        or the status already changed (idempotent re-check under the row lock).
    :raises TransitionBlocked: a business rule (guard) failed; ``.messages`` lists why.
    """
    to_status = str(to_status)
    if to_status not in {str(s) for s in S}:
        raise TransitionNotAllowed("وضعیت مقصد معتبر نیست.", code="unknown_status")
    ctx = TransitionContext(
        now=now or timezone.now(),
        actor=actor,
        actor_role=R(actor_role),
        note=(note or "").strip(),
        data=ctx_data,
    )
    with transaction.atomic():
        locked = PlanRequest.objects.select_for_update().get(pk=req.pk)
        from_status = str(locked.status)

        if force:
            spec = None
            _apply_force(locked, to_status, ctx)
        else:
            spec = TRANSITIONS.get((from_status, to_status))
            if spec is None:
                code = "already" if from_status == to_status else "not_allowed"
                raise TransitionNotAllowed(code=code)
            _check_actor(spec, locked, ctx)
            if spec.guard:
                spec.guard(locked, ctx)
            if spec.effect:
                spec.effect(locked, ctx)

        with locked.status_change_allowed():
            locked.status = to_status
            locked.save()

        PlanStatusLog.objects.create(
            request=locked,
            from_status=from_status,
            to_status=to_status,
            actor=actor if actor is not None and actor.pk else None,
            actor_role=ctx.actor_role,
            note=ctx.note,
            is_forced=bool(force),
            meta={**ctx.meta, **({"transition": spec.code} if spec else {})},
        )
        if spec:
            for event, audience in spec.notifications:
                notifications.notify(
                    event, locked, audience=audience, context={"note": ctx.note}
                )
    req.refresh_from_db()
    return req
