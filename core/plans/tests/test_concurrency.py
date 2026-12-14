"""Real concurrency on PostgreSQL: threads with their own DB connections.

TransactionTestCase is required (each thread must see committed data); it flushes
the DB afterwards, so the price rows seeded by the data migration are restored
through ``serialized_rollback`` and re-created defensively in setUp.
"""

import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from django.db import connection, connections
from django.test import TransactionTestCase

from plans.models import ActorRole, PlanNotification, PlanPrice, PlanRequest, PlanStatusLog
from plans.services import capacity
from plans.services.exceptions import CapacityFull, TransitionNotAllowed
from plans.services.state_machine import transition
from plans.tests.factories import PRICES, configure_plans, make_request
from plans.tests.helpers import image_upload

C = ActorRole.CUSTOMER


class ConcurrencyBase(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        super().setUp()
        for plan_type, price in PRICES.items():
            PlanPrice.objects.get_or_create(
                plan_type=plan_type,
                defaults={"title": plan_type, "base_price": Decimal(price), "is_active": True},
            )
        import shutil
        import tempfile

        from django.test import override_settings

        self.media_root, self.private_root = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, True)
        self.addCleanup(shutil.rmtree, self.private_root, True)
        self.enterContext(override_settings(MEDIA_ROOT=self.media_root, PRIVATE_MEDIA_ROOT=self.private_root))

    def race(self, jobs):
        """Run callables simultaneously (barrier start); return their outcomes."""
        barrier = threading.Barrier(len(jobs))

        def run(job):
            try:
                barrier.wait(timeout=30)
                job()
                return "ok"
            except CapacityFull:
                return "full"
            except TransitionNotAllowed as exc:
                return f"not_allowed:{exc.code}"
            except Exception as exc:  # noqa: BLE001 - surfaced through the assertions
                return f"error:{exc!r}"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            return list(pool.map(run, jobs))

    @staticmethod
    def t1_job(pk):
        def job():
            req = PlanRequest.objects.get(pk=pk)
            transition(req, "awaiting_payment", actor=req.user, actor_role=C, accept_terms=True)

        return job


class CapacityRaceTests(ConcurrencyBase):
    def test_more_than_the_limit_can_never_be_created(self):
        configure_plans(max_concurrent=10)
        pks = [make_request("submitted").pk for _ in range(14)]
        outcomes = Counter(self.race([self.t1_job(pk) for pk in pks]))
        self.assertEqual(outcomes, Counter(ok=10, full=4), outcomes)
        self.assertEqual(capacity.used_slots(), 10)
        self.assertEqual(PlanRequest.objects.filter(status="awaiting_payment").count(), 10)
        self.assertEqual(PlanRequest.objects.filter(status="submitted").count(), 4)

    def test_only_the_remaining_slot_is_given_out(self):
        configure_plans(max_concurrent=10)
        for _ in range(9):
            make_request("in_progress")
        pks = [make_request("submitted").pk for _ in range(8)]
        outcomes = Counter(self.race([self.t1_job(pk) for pk in pks]))
        self.assertEqual(outcomes, Counter(ok=1, full=7), outcomes)
        self.assertEqual(capacity.used_slots(), 10)

    def test_repeated_rounds_never_exceed_the_limit(self):
        configure_plans(max_concurrent=4)
        for _ in range(3):
            pks = [make_request("submitted").pk for _ in range(6)]
            self.race([self.t1_job(pk) for pk in pks])
            self.assertLessEqual(capacity.used_slots(), 4)
        self.assertEqual(capacity.used_slots(), 4)

    def test_rejected_requests_stay_submitted_with_nothing_frozen(self):
        configure_plans(max_concurrent=1)
        pks = [make_request("submitted").pk for _ in range(5)]
        self.race([self.t1_job(pk) for pk in pks])
        losers = PlanRequest.objects.filter(status="submitted")
        self.assertEqual(losers.count(), 4)
        for loser in losers:
            self.assertIsNone(loser.payment_deadline)
            self.assertIsNone(loser.validity_weeks)
            self.assertEqual(PlanStatusLog.objects.filter(request=loser).count(), 1)  # creation only


class IdempotencyRaceTests(ConcurrencyBase):
    def test_double_submit_of_the_same_request_applies_once(self):
        configure_plans()
        pk = make_request("submitted").pk
        outcomes = Counter(self.race([self.t1_job(pk), self.t1_job(pk), self.t1_job(pk)]))
        self.assertEqual(outcomes["ok"], 1, outcomes)
        self.assertEqual(outcomes["not_allowed:already"], 2, outcomes)
        self.assertEqual(PlanStatusLog.objects.filter(request_id=pk, to_status="awaiting_payment").count(), 1)
        self.assertEqual(PlanNotification.objects.filter(request_id=pk).count(), 1)

    def test_double_receipt_upload_creates_one_receipt(self):
        from plans.services import payments

        configure_plans()
        req = make_request("awaiting_payment")

        def upload():
            payments.submit_receipt(PlanRequest.objects.get(pk=req.pk), user=req.user, image=image_upload("r.jpg", "JPEG"))

        outcomes = Counter(self.race([upload, upload]))
        self.assertEqual(outcomes["ok"], 1, outcomes)
        self.assertEqual(req.receipts.count(), 1)
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "awaiting_verification")

    def test_payment_and_expiry_sweeper_race_has_one_winner(self):
        from datetime import timedelta

        from django.utils import timezone

        from plans.models import PaymentReceipt
        from plans.services import requests as request_service

        configure_plans()
        req = make_request("awaiting_payment")
        PaymentReceipt.objects.create(request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price)
        deadline = req.payment_deadline

        def pay():
            transition(PlanRequest.objects.get(pk=req.pk), "awaiting_verification",
                       actor=req.user, actor_role=C, now=deadline)

        def sweep():
            from plans.models import ActorRole

            transition(PlanRequest.objects.get(pk=req.pk), "cancelled",
                       actor_role=ActorRole.SYSTEM, now=deadline + timedelta(seconds=1))

        outcomes = self.race([pay, sweep])
        final = PlanRequest.objects.get(pk=req.pk).status
        self.assertIn(final, {"awaiting_verification", "cancelled"})
        self.assertEqual(outcomes.count("ok"), 1, outcomes)
        self.assertEqual(PlanStatusLog.objects.filter(request=req).exclude(from_status="").count(), 1)
