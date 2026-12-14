from datetime import timedelta
from itertools import product

from django.utils import timezone

from plans.models import (
    ActorRole,
    PaymentReceipt,
    PlanNotification,
    PlanRequest,
    PlanSettings,
    PlanStatusLog,
    RequestStatus,
)
from plans.services.exceptions import TransitionBlocked, TransitionNotAllowed
from plans.services.state_machine import TRANSITIONS, allowed_targets, transition
from plans.tests.factories import (
    configure_plans,
    make_customer,
    make_request,
    make_staff,
)
from plans.tests.helpers import PlansTestCase, image_upload

STATUSES = [s.value for s in RequestStatus]
C, A, SYS = ActorRole.CUSTOMER, ActorRole.ADMIN, ActorRole.SYSTEM

# Independent statement of the architecture's T1-T12 table:
# (from, to) -> (code, roles, permission, superuser_only)
EXPECTED = {
    ("submitted", "awaiting_payment"): ("T1", {C}, None, False),
    ("submitted", "cancelled"): ("T2", {C, SYS}, None, False),
    ("awaiting_payment", "awaiting_verification"): ("T3", {C}, None, False),
    ("awaiting_payment", "cancelled"): ("T4", {C, SYS}, None, False),
    ("awaiting_verification", "in_progress"): ("T5", {A}, "plans.verify_payment", False),
    ("awaiting_verification", "awaiting_payment"): ("T6", {A}, "plans.verify_payment", False),
    ("in_progress", "delivered"): ("T7", {A}, "plans.change_planversion", False),
    ("delivered", "revision_requested"): ("T8", {C}, None, False),
    ("revision_requested", "delivered"): ("T9", {A}, "plans.change_planversion", False),
    ("delivered", "closed"): ("T10", {SYS, A}, "plans.change_planrequest", False),
    ("awaiting_verification", "cancelled"): ("T11", {A}, "plans.cancel_request", False),
    ("in_progress", "cancelled"): ("T11", {A}, "plans.cancel_request", False),
    ("revision_requested", "cancelled"): ("T11", {A}, "plans.cancel_request", False),
    ("delivered", "cancelled"): ("T12", {A}, "plans.cancel_request", True),
}

# Extra context each allowed transition needs, per acting role.
EXTRA = {
    ("submitted", "awaiting_payment"): {"accept_terms": True},
    ("awaiting_verification", "awaiting_payment"): {"note": "رسید ناخوانا است"},
    ("delivered", "revision_requested"): {"message": "لطفاً روز دوم را تغییر دهید"},
    ("awaiting_verification", "cancelled"): {"note": "درخواست مشتری"},
    ("in_progress", "cancelled"): {"note": "عدم امکان ارائه"},
    ("revision_requested", "cancelled"): {"note": "عدم امکان ارائه"},
    ("delivered", "cancelled"): {"note": "خطای ثبت"},
}


def prepare(req, frm, to, role):
    """Adjust a request so the (frm, to, role) transition is currently possible."""
    now = timezone.now()
    if (frm, to) == ("awaiting_payment", "awaiting_verification"):
        PaymentReceipt.objects.create(
            request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price
        )
    if (frm, to) == ("awaiting_payment", "cancelled") and role == SYS:
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=now - timedelta(hours=1))
    if (frm, to) == ("delivered", "closed") and role == SYS:
        PlanRequest.objects.filter(pk=req.pk).update(valid_until=now - timedelta(hours=1))


def actor_for(role, req, spec):
    if role == SYS:
        return None
    if role == C:
        return req.user
    code, _roles, perm, superuser_only = spec
    if superuser_only:
        return make_staff(superuser=True)
    return make_staff(perm.split(".")[1])


class TablePinningTests(PlansTestCase):
    def test_table_matches_the_architecture_exactly(self):
        self.assertEqual(set(TRANSITIONS), set(EXPECTED))
        for pair, (code, roles, perm, superuser_only) in EXPECTED.items():
            spec = TRANSITIONS[pair]
            with self.subTest(pair=pair):
                self.assertEqual(spec.code, code)
                self.assertEqual({ActorRole(r) for r in spec.roles}, roles)
                self.assertEqual(spec.permission, perm)
                self.assertEqual(spec.superuser_only, superuser_only)

    def test_allowed_targets(self):
        self.assertEqual(set(allowed_targets("delivered")), {"revision_requested", "closed", "cancelled"})
        self.assertEqual(allowed_targets("closed"), [])
        self.assertEqual(allowed_targets("cancelled"), [])
        # closed is reachable only from delivered (never during a revision).
        self.assertEqual([f for (f, t) in TRANSITIONS if t == "closed"], ["delivered"])


class AllowedTransitionTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_every_allowed_transition_succeeds_for_every_allowed_role(self):
        for (frm, to), (code, roles, perm, superuser_only) in EXPECTED.items():
            for role in sorted(roles):
                with self.subTest(code=code, frm=frm, to=to, role=role):
                    req = make_request(frm)
                    prepare(req, frm, to, role)
                    spec = EXPECTED[(frm, to)]
                    actor = actor_for(role, req, spec)
                    before = PlanStatusLog.objects.filter(request=req).count()
                    result = transition(
                        req, to, actor=actor, actor_role=role, **EXTRA.get((frm, to), {})
                    )
                    self.assertEqual(result.status, to)
                    self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, to)
                    log = PlanStatusLog.objects.filter(request=req).latest("id")
                    self.assertEqual(PlanStatusLog.objects.filter(request=req).count(), before + 1)
                    self.assertEqual((log.from_status, log.to_status), (frm, to))
                    self.assertEqual(log.actor_role, role)
                    self.assertEqual(log.actor, actor)
                    self.assertFalse(log.is_forced)
                    self.assertEqual(log.meta["transition"], code)

    def test_returned_request_is_the_refreshed_object(self):
        req = make_request("submitted")
        out = transition(req, "awaiting_payment", actor=req.user, actor_role=C, accept_terms=True)
        self.assertIs(out, req)
        self.assertEqual(req.status, "awaiting_payment")
        self.assertIsNotNone(req.payment_deadline)


class DisallowedTransitionTests(PlansTestCase):
    @classmethod
    def setUpTestData(cls):
        # Not safe with TestCase-level class data for files, so built in setUp below.
        pass

    def setUp(self):
        super().setUp()
        configure_plans()
        self.requests = {s: make_request(s) for s in STATUSES}
        self.superuser = make_staff(superuser=True)

    def test_every_other_status_pair_is_rejected_for_every_role(self):
        disallowed = [p for p in product(STATUSES, STATUSES) if p not in EXPECTED]
        self.assertEqual(len(disallowed), 64 - len(EXPECTED))
        for frm, to in disallowed:
            req = self.requests[frm]
            for role, actor in ((C, req.user), (A, self.superuser), (SYS, None)):
                with self.subTest(frm=frm, to=to, role=role):
                    logs = PlanStatusLog.objects.filter(request=req).count()
                    with self.assertRaises(TransitionNotAllowed):
                        transition(
                            req, to, actor=actor, actor_role=role,
                            note="x", message="x", accept_terms=True,
                        )
                    req.refresh_from_db()
                    self.assertEqual(req.status, frm)
                    self.assertEqual(PlanStatusLog.objects.filter(request=req).count(), logs)

    def test_same_status_is_reported_as_already(self):
        req = self.requests["awaiting_payment"]
        with self.assertRaises(TransitionNotAllowed) as ctx:
            transition(req, "awaiting_payment", actor=req.user, actor_role=C)
        self.assertEqual(ctx.exception.code, "already")

    def test_unknown_target_status(self):
        req = self.requests["submitted"]
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "banana", actor=req.user, actor_role=C)

    def test_customers_cannot_cancel_after_payment(self):
        for status in ("awaiting_verification", "in_progress", "delivered", "revision_requested"):
            req = self.requests[status]
            with self.subTest(status=status):
                with self.assertRaises(TransitionNotAllowed):
                    transition(req, "cancelled", actor=req.user, actor_role=C, note="x")
                req.refresh_from_db()
                self.assertEqual(req.status, status)

    def test_terminal_statuses_have_no_exit(self):
        for status in ("closed", "cancelled"):
            self.assertEqual(allowed_targets(status), [])


class RoleAndPermissionTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_wrong_roles_are_rejected(self):
        for (frm, to), (code, roles, perm, superuser_only) in EXPECTED.items():
            for role in {C, A, SYS} - roles:
                with self.subTest(code=code, frm=frm, to=to, role=role):
                    req = make_request(frm)
                    prepare(req, frm, to, SYS)
                    if role == C:
                        actor = req.user
                    elif role == A:
                        actor = make_staff(superuser=True)
                    else:
                        actor = None
                    with self.assertRaises(TransitionNotAllowed):
                        transition(req, to, actor=actor, actor_role=role, **EXTRA.get((frm, to), {}))
                    self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, frm)

    def test_admin_without_the_permission_is_rejected(self):
        for (frm, to), (code, roles, perm, superuser_only) in EXPECTED.items():
            if A not in roles:
                continue
            with self.subTest(code=code, frm=frm, to=to):
                req = make_request(frm)
                nobody = make_staff()  # staff, but no plans permission at all
                with self.assertRaises(TransitionNotAllowed) as ctx:
                    transition(req, to, actor=nobody, actor_role=A, **EXTRA.get((frm, to), {}))
                self.assertIn(ctx.exception.code, {"permission_denied", "superuser_only"})
                # holding some other plans permission does not help either
                other = make_staff("view_planrequest")
                with self.assertRaises(TransitionNotAllowed):
                    transition(req, to, actor=other, actor_role=A, **EXTRA.get((frm, to), {}))

    def test_t12_needs_a_superuser_even_with_cancel_permission(self):
        req = make_request("delivered")
        staff = make_staff("cancel_request", "change_planrequest", "change_planversion", "verify_payment")
        with self.assertRaises(TransitionNotAllowed) as ctx:
            transition(req, "cancelled", actor=staff, actor_role=A, note="x")
        self.assertEqual(ctx.exception.code, "superuser_only")
        transition(req, "cancelled", actor=make_staff(superuser=True), actor_role=A, note="x")

    def test_customer_must_own_the_request(self):
        req = make_request("submitted")
        stranger = make_customer()
        with self.assertRaises(TransitionNotAllowed) as ctx:
            transition(req, "awaiting_payment", actor=stranger, actor_role=C, accept_terms=True)
        self.assertEqual(ctx.exception.code, "not_owner")
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "awaiting_payment", actor=None, actor_role=C, accept_terms=True)

    def test_inactive_admin_is_rejected(self):
        req = make_request("awaiting_verification")
        staff = make_staff("verify_payment")
        staff.is_active = False
        staff.save()
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "in_progress", actor=staff, actor_role=A)

    def test_system_role_cannot_carry_an_actor(self):
        req = make_request("submitted")
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "cancelled", actor=req.user, actor_role=SYS)


class IdempotencyTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_second_identical_call_is_rejected_and_changes_nothing(self):
        req = make_request("awaiting_verification")
        staff = make_staff("verify_payment")
        transition(req, "in_progress", actor=staff, actor_role=A)
        stale = PlanRequest.objects.get(pk=req.pk)
        stale._loaded_status = "awaiting_verification"  # a stale in-memory copy
        stale.status = "awaiting_verification"
        with self.assertRaises(TransitionNotAllowed):
            transition(stale, "in_progress", actor=staff, actor_role=A)
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="in_progress").count(), 1)
        self.assertEqual(req.versions.count(), 1)

    def test_decision_is_based_on_the_locked_row_not_the_callers_copy(self):
        req = make_request("awaiting_payment")
        PlanRequest.objects.filter(pk=req.pk).update(status="cancelled")  # someone else won the race
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "awaiting_verification", actor=req.user, actor_role=C)

    def test_failed_transition_leaves_no_partial_state(self):
        req = make_request("in_progress")
        staff = make_staff("change_planversion")
        draft = req.versions.get()
        draft.training_plan.days.all().first().exercises.all().delete()
        with self.assertRaises(TransitionBlocked):
            transition(req, "delivered", actor=staff, actor_role=A)
        req.refresh_from_db()
        self.assertEqual(req.status, "in_progress")
        self.assertIsNone(req.delivered_at)
        self.assertEqual(req.versions.get().status, "draft")


class ForceTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.root = make_staff(superuser=True)

    def test_force_requires_a_superuser(self):
        req = make_request("submitted")
        staff = make_staff("force_status", "cancel_request", "change_planrequest")
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "closed", actor=staff, actor_role=A, force=True, note="x")
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "closed", actor=req.user, actor_role=C, force=True, note="x")
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "closed", actor=None, actor_role=SYS, force=True, note="x")

    def test_force_needs_a_reason_and_a_real_change(self):
        req = make_request("submitted")
        with self.assertRaises(TransitionBlocked):
            transition(req, "in_progress", actor=self.root, actor_role=A, force=True)
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "submitted", actor=self.root, actor_role=A, force=True, note="x")

    def test_forced_change_is_logged_as_forced(self):
        req = make_request("submitted")
        transition(req, "in_progress", actor=self.root, actor_role=A, force=True, note="اصلاح دستی")
        log = PlanStatusLog.objects.filter(request=req).latest("id")
        self.assertTrue(log.is_forced)
        self.assertEqual((log.from_status, log.to_status, log.actor), ("submitted", "in_progress", self.root))
        self.assertEqual(log.meta["forced_from"], "submitted")
        self.assertNotIn("transition", log.meta)

    def test_forced_cancel_after_payment_sets_refund_pending(self):
        for status in ("awaiting_verification", "in_progress", "delivered", "closed"):
            with self.subTest(status=status):
                req = make_request(status)
                transition(req, "cancelled", actor=self.root, actor_role=A, force=True, note="x")
                self.assertEqual(req.refund_state, "pending")
                self.assertEqual(req.cancel_reason, "x")

    def test_forced_cancel_without_payment_needs_no_refund(self):
        for status in ("submitted", "awaiting_payment"):
            with self.subTest(status=status):
                req = make_request(status)
                transition(req, "cancelled", actor=self.root, actor_role=A, force=True, note="x")
                self.assertEqual(req.refund_state, "none")

    def test_forced_revival_of_a_pending_refund_clears_it(self):
        req = make_request("in_progress")
        transition(req, "cancelled", actor=self.root, actor_role=A, force=True, note="x")
        self.assertEqual(req.refund_state, "pending")
        transition(req, "in_progress", actor=self.root, actor_role=A, force=True, note="اشتباه بود")
        self.assertEqual((req.status, req.refund_state), ("in_progress", "none"))

    def test_cannot_revive_a_request_whose_refund_was_paid(self):
        from plans.services import payments

        req = make_request("in_progress")
        transition(req, "cancelled", actor=self.root, actor_role=A, force=True, note="x")
        payments.mark_refunded(req, actor=self.root, refund_reference="TRK-1")
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "in_progress", actor=self.root, actor_role=A, force=True, note="x")
        self.assertEqual(ctx.exception.code, "refund_completed")
        req.refresh_from_db()
        self.assertEqual((req.status, req.refund_state), ("cancelled", "completed"))

    def test_refund_state_is_never_inconsistent_after_any_forced_move(self):
        for start, target in product(STATUSES, STATUSES):
            if start == target:
                continue
            with self.subTest(start=start, target=target):
                req = make_request(start)
                if start == "cancelled":
                    PlanRequest.objects.filter(pk=req.pk).update(refund_state="pending")
                transition(req, target, actor=self.root, actor_role=A, force=True, note="x")
                req.refresh_from_db()
                if req.status != "cancelled":
                    self.assertEqual(req.refund_state, "none")
                else:
                    self.assertIn(req.refund_state, {"none", "pending"})


class NotificationTests(PlansTestCase):
    EXPECTED_EVENTS = {
        ("submitted", "awaiting_payment"): ("payment_instructions", "customer"),
        ("awaiting_payment", "awaiting_verification"): ("receipt_received_admin", "admin"),
        ("awaiting_verification", "in_progress"): ("payment_verified", "customer"),
        ("awaiting_verification", "awaiting_payment"): ("receipt_rejected", "customer"),
        ("in_progress", "delivered"): ("delivered", "customer"),
        ("delivered", "revision_requested"): ("revision_requested_admin", "admin"),
        ("revision_requested", "delivered"): ("delivered", "customer"),
        ("awaiting_verification", "cancelled"): ("cancelled", "customer"),
        ("in_progress", "cancelled"): ("cancelled", "customer"),
        ("revision_requested", "cancelled"): ("cancelled", "customer"),
        ("delivered", "cancelled"): ("cancelled", "customer"),
    }

    def setUp(self):
        super().setUp()
        s = configure_plans()
        s.notify_emails = "coach@example.invalid"
        s.save()

    def test_each_transition_queues_the_right_email_after_commit(self):
        for pair, (event, audience) in self.EXPECTED_EVENTS.items():
            frm, to = pair
            code, roles, perm, superuser_only = EXPECTED[pair]
            role = sorted(roles)[0] if A not in roles else A
            with self.subTest(pair=pair):
                req = make_request(frm)
                prepare(req, frm, to, role)
                actor = actor_for(role, req, EXPECTED[pair])
                with self.captureOnCommitCallbacks(execute=True):
                    transition(req, to, actor=actor, actor_role=role, **EXTRA.get(pair, {}))
                rows = PlanNotification.objects.filter(request=req)
                self.assertEqual([r.event for r in rows], [event])
                expected_to = req.user.email if audience == "customer" else "coach@example.invalid"
                self.assertEqual(rows[0].to_email, expected_to)
                self.assertEqual(rows[0].status, "sent")

    def test_transitions_without_email_queue_nothing(self):
        for pair in (("submitted", "cancelled"), ("awaiting_payment", "cancelled"), ("delivered", "closed")):
            with self.subTest(pair=pair):
                frm, to = pair
                req = make_request(frm)
                role = C if C in EXPECTED[pair][1] else A
                actor = actor_for(role, req, EXPECTED[pair])
                with self.captureOnCommitCallbacks(execute=True):
                    transition(req, to, actor=actor, actor_role=role)
                self.assertEqual(PlanNotification.objects.filter(request=req).count(), 0)

    def test_nothing_is_queued_when_the_transition_fails(self):
        req = make_request("awaiting_verification")
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with self.assertRaises(TransitionBlocked):
                transition(req, "awaiting_payment", actor=make_staff("verify_payment"), actor_role=A)
        self.assertEqual(callbacks, [])
        self.assertEqual(PlanNotification.objects.count(), 0)

    def test_payment_instructions_contain_amount_and_card_from_settings(self):
        req = make_request("submitted")
        with self.captureOnCommitCallbacks(execute=True):
            transition(req, "awaiting_payment", actor=req.user, actor_role=C, accept_terms=True)
        body = PlanNotification.objects.get(request=req).body_text
        self.assertIn("۱,۰۰۰,۰۰۰", body)
        self.assertIn("۶۰۳۷ ۹۹۱۱ ۱۱۱۱ ۲۲۲۲", body)
        self.assertIn("صاحب کارت آزمایشی", body)

    def test_admin_audience_falls_back_to_superusers(self):
        PlanSettings.objects.update(notify_emails="")
        root = make_staff(superuser=True)
        req = make_request("awaiting_payment")
        PaymentReceipt.objects.create(
            request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price
        )
        with self.captureOnCommitCallbacks(execute=True):
            transition(req, "awaiting_verification", actor=req.user, actor_role=C)
        self.assertEqual(list(PlanNotification.objects.values_list("to_email", flat=True)), [root.email])

    def test_outbox_failure_never_breaks_the_transition(self):
        from unittest import mock

        req = make_request("submitted")
        with mock.patch("plans.notifications.PlanNotification", create=True), mock.patch(
            "plans.models.PlanNotification.objects"
        ) as objects:
            objects.create.side_effect = RuntimeError("db down")
            with self.assertLogs("plans.notifications", level="ERROR"):
                with self.captureOnCommitCallbacks(execute=True):
                    transition(req, "awaiting_payment", actor=req.user, actor_role=C, accept_terms=True)
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "awaiting_payment")
