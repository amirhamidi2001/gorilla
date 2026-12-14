from datetime import timedelta

from django.core.management import call_command
from django.utils import timezone

from plans.models import ActorRole, PlanRequest, PlanSettings
from plans.services import capacity, versions
from plans.services import requests as request_service
from plans.services.exceptions import CapacityFull
from plans.services.state_machine import transition
from plans.tests.factories import configure_plans, fill_content, make_request, make_staff
from plans.tests.helpers import PlansTestCase

C, A, SYS = ActorRole.CUSTOMER, ActorRole.ADMIN, ActorRole.SYSTEM


def occupy(n, status="in_progress"):
    """n requests that hold a slot (rows written directly: setup only)."""
    for _ in range(n):
        make_request(status)


def try_t1(req):
    return transition(req, "awaiting_payment", actor=req.user, actor_role=C, accept_terms=True)


class SlotCountingTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_which_statuses_occupy_a_slot(self):
        counted = ["awaiting_payment", "awaiting_verification", "in_progress", "revision_requested"]
        free = ["submitted", "delivered", "closed", "cancelled"]
        for status in counted + free:
            make_request(status)
        self.assertEqual(capacity.used_slots(), len(counted))

    def test_expired_awaiting_payment_is_not_counted(self):
        live = make_request("awaiting_payment")
        expired = make_request("awaiting_payment")
        PlanRequest.objects.filter(pk=expired.pk).update(payment_deadline=timezone.now() - timedelta(seconds=1))
        self.assertEqual(capacity.used_slots(), 1)
        self.assertEqual(PlanRequest.objects.filter(capacity.slots_q(timezone.now())).get(), live)

    def test_deadline_boundary_matches_the_receipt_window(self):
        req = make_request("awaiting_payment")
        deadline = req.payment_deadline
        self.assertEqual(capacity.used_slots(deadline), 1)  # still can upload a receipt: still a slot
        self.assertEqual(capacity.used_slots(deadline + timedelta(microseconds=1)), 0)

    def test_free_slots_and_is_full(self):
        configure_plans(max_concurrent=3)
        occupy(2)
        self.assertEqual(capacity.free_slots(), 1)
        self.assertFalse(capacity.is_full())
        occupy(1)
        self.assertEqual((capacity.free_slots(), capacity.is_full()), (0, True))

    def test_ensure_free_slot_needs_a_transaction(self):
        from django.db import connection

        # TestCase wraps everything in a transaction, so this must just work here.
        self.assertTrue(connection.in_atomic_block)
        capacity.ensure_free_slot()


class GateTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(max_concurrent=10)

    def test_the_11th_submission_is_rejected(self):
        occupy(9)
        tenth = make_request("submitted")
        try_t1(tenth)
        self.assertEqual(tenth.status, "awaiting_payment")
        self.assertEqual(capacity.used_slots(), 10)
        eleventh = make_request("submitted")
        with self.assertRaises(CapacityFull) as ctx:
            try_t1(eleventh)
        self.assertEqual(ctx.exception.code, "capacity_full")
        eleventh.refresh_from_db()
        self.assertEqual((eleventh.status, eleventh.payment_deadline, eleventh.validity_weeks), ("submitted", None, None))
        self.assertEqual(capacity.used_slots(), 10)

    def test_rejected_request_can_retry_when_a_slot_frees_up(self):
        occupy(10)
        waiting = make_request("submitted")
        with self.assertRaises(CapacityFull):
            try_t1(waiting)
        busy = PlanRequest.objects.filter(status="in_progress").first()
        transition(busy, "cancelled", actor=make_staff("cancel_request"), actor_role=A, note="x")
        try_t1(waiting)
        self.assertEqual(waiting.status, "awaiting_payment")

    def test_deadline_expiry_frees_a_slot(self):
        occupy(9)
        holder = make_request("awaiting_payment")
        newcomer = make_request("submitted")
        with self.assertRaises(CapacityFull):
            try_t1(newcomer)
        PlanRequest.objects.filter(pk=holder.pk).update(payment_deadline=timezone.now() - timedelta(minutes=1))
        # No sweeper has run yet: the expired request is excluded lazily.
        self.assertEqual(PlanRequest.objects.get(pk=holder.pk).status, "awaiting_payment")
        try_t1(newcomer)
        self.assertEqual(newcomer.status, "awaiting_payment")

    def test_sweeper_cancels_expired_requests_and_is_idempotent(self):
        expired = [make_request("awaiting_payment") for _ in range(2)]
        live = make_request("awaiting_payment")
        PlanRequest.objects.filter(pk__in=[r.pk for r in expired]).update(
            payment_deadline=timezone.now() - timedelta(minutes=1)
        )
        self.assertEqual(request_service.expire_overdue_payments(), 2)
        for r in expired:
            r.refresh_from_db()
            self.assertEqual((r.status, r.refund_state, r.cancel_reason), ("cancelled", "none", "انقضای مهلت پرداخت"))
        live.refresh_from_db()
        self.assertEqual(live.status, "awaiting_payment")
        self.assertEqual(request_service.expire_overdue_payments(), 0)

    def test_sweeper_closes_expired_deliveries_but_not_revisions(self):
        old = make_request("delivered")
        revising = make_request("revision_requested")
        fresh = make_request("delivered")
        past = timezone.now() - timedelta(days=1)
        PlanRequest.objects.filter(pk__in=[old.pk, revising.pk]).update(valid_until=past)
        self.assertEqual(request_service.close_expired_deliveries(), 1)
        for r in (old, revising, fresh):
            r.refresh_from_db()
        self.assertEqual((old.status, revising.status, fresh.status), ("closed", "revision_requested", "delivered"))

    def test_sweep_command(self):
        from io import StringIO

        make_request("awaiting_payment")
        expired = make_request("awaiting_payment")
        PlanRequest.objects.filter(pk=expired.pk).update(payment_deadline=timezone.now() - timedelta(minutes=1))
        out = StringIO()
        call_command("sweep_plan_requests", stdout=out)
        expired.refresh_from_db()
        self.assertEqual(expired.status, "cancelled")
        self.assertIn("1 درخواست", out.getvalue())

    def test_changing_the_limit_takes_effect_immediately(self):
        occupy(3)
        PlanSettings.objects.update(max_concurrent=3)
        with self.assertRaises(CapacityFull):
            try_t1(make_request("submitted"))
        PlanSettings.objects.update(max_concurrent=4)
        try_t1(make_request("submitted"))


class RevisionsAreNotGatedTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(max_concurrent=3)

    def test_revision_is_accepted_even_when_every_slot_is_taken(self):
        delivered = make_request("delivered")  # does not occupy a slot
        occupy(3)
        self.assertTrue(capacity.is_full())
        transition(delivered, "revision_requested", actor=delivered.user, actor_role=C, message="اصلاح لازم است")
        self.assertEqual(delivered.status, "revision_requested")
        self.assertEqual(capacity.used_slots(), 4)  # over the cap: allowed by design

    def test_new_requests_stay_blocked_until_revisions_finish(self):
        delivered = make_request("delivered")
        occupy(2)
        transition(delivered, "revision_requested", actor=delivered.user, actor_role=C, message="اصلاح")
        with self.assertRaises(CapacityFull):
            try_t1(make_request("submitted"))
        transition(delivered, "delivered", actor=make_staff("change_planversion"), actor_role=A)
        try_t1(make_request("submitted"))

    def test_other_transitions_are_not_gated(self):
        occupy(5)  # over the limit of 3
        awaiting = make_request("awaiting_verification")
        transition(awaiting, "in_progress", actor=make_staff("verify_payment"), actor_role=A)
        self.assertEqual(awaiting.status, "in_progress")
        fill_content(versions.current_draft(awaiting), ["training"])
        transition(awaiting, "delivered", actor=make_staff("change_planversion"), actor_role=A)
        self.assertEqual(awaiting.status, "delivered")
