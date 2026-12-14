"""Guards and effects of the individual transitions."""

from datetime import datetime, timedelta
from decimal import Decimal

from accounts.models import Profile
from django.utils import timezone

from plans.models import (
    ActorRole,
    ClientProfile,
    PaymentReceipt,
    PlanHoliday,
    PlanPrice,
    PlanRequest,
    PlanSettings,
    PlanStatusLog,
    PlanVersion,
    SupplementLine,
)
from plans.services import payments, requests as request_service, versions
from plans.services.exceptions import (
    CapacityFull,
    TransitionBlocked,
    TransitionNotAllowed,
)
from plans.services.state_machine import transition
from plans.tests.factories import (
    configure_plans,
    make_customer,
    make_request,
    make_staff,
)
from plans.tests.helpers import PlansTestCase, image_upload
from plans.utils.business_days import TEHRAN

C, A, SYS = ActorRole.CUSTOMER, ActorRole.ADMIN, ActorRole.SYSTEM


def submit(req, **kw):
    return transition(req, "awaiting_payment", actor=req.user, actor_role=C,
                      **{"accept_terms": True, **kw})


class T1GuardTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def blocked(self, req, **kw):
        with self.assertRaises(TransitionBlocked) as ctx:
            submit(req, **kw)
        req.refresh_from_db()
        self.assertEqual(req.status, "submitted")
        return ctx.exception

    def test_happy_path_locks_everything(self):
        req = make_request("submitted", types=("training", "nutrition"))
        now = timezone.now()
        transition(req, "awaiting_payment", actor=req.user, actor_role=C, accept_terms=True, now=now)
        self.assertEqual(req.total_price, Decimal("1700000"))
        self.assertEqual((req.validity_weeks, req.free_revisions_allowed, req.sla_business_days), (4, 1, 3))
        self.assertEqual(req.payment_deadline, now + timedelta(hours=24))
        self.assertEqual(req.terms_accepted_at, now)
        snap = req.profile_snapshot
        self.assertEqual(snap["full_name"], "علی رضایی")
        self.assertEqual(snap["phone"], "09123456789")
        self.assertEqual(snap["medical_conditions"], "ندارم")
        self.assertFalse(snap["minor_with_supplement"])

    def test_terms_must_be_accepted(self):
        req = make_request("submitted")
        exc = self.blocked(req, accept_terms=False)
        self.assertTrue(any("قوانین" in m for m in exc.messages))

    def test_terms_accepted_earlier_are_enough(self):
        req = make_request("submitted")
        PlanRequest.objects.filter(pk=req.pk).update(terms_accepted_at=timezone.now())
        transition(req, "awaiting_payment", actor=req.user, actor_role=C)

    def test_missing_account_name_or_phone(self):
        for field in ("first_name", "last_name", "phone_number"):
            with self.subTest(field=field):
                req = make_request("submitted")
                Profile.objects.filter(user=req.user).update(**{field: ""})
                exc = self.blocked(req)
                self.assertTrue(any("نام" in m for m in exc.messages))

    def test_missing_fitness_profile(self):
        req = make_request("submitted", user=make_customer(complete=False))
        Profile.objects.filter(user=req.user).update(first_name="a", last_name="b", phone_number="09120000000")
        exc = self.blocked(req)
        self.assertTrue(any("پروفایل ورزشی" in m for m in exc.messages))

    def test_blank_medical_conditions_blocks(self):
        req = make_request("submitted")
        ClientProfile.objects.filter(user=req.user).update(medical_conditions="  ")
        self.blocked(req)

    def test_age_limits(self):
        today = datetime.now(TEHRAN).date()
        for years, ok in ((13, False), (14, True), (80, True), (81, False)):
            with self.subTest(age=years):
                born = today.replace(year=today.year - years) - timedelta(days=1)
                req = make_request("submitted", user=make_customer(birth_date=born))
                if ok:
                    submit(req)
                    self.assertEqual(req.status, "awaiting_payment")
                else:
                    exc = self.blocked(req)
                    self.assertTrue(any("سن" in m for m in exc.messages))

    def test_minor_ordering_supplements_is_flagged(self):
        today = datetime.now(TEHRAN).date()
        born = today.replace(year=today.year - 16) - timedelta(days=30)
        plain = make_request("submitted", user=make_customer(birth_date=born), types=("training",))
        submit(plain)
        self.assertFalse(plain.profile_snapshot["minor_with_supplement"])
        flagged = make_request("submitted", user=make_customer(birth_date=born), types=("training", "supplement"))
        submit(flagged)
        self.assertTrue(flagged.profile_snapshot["minor_with_supplement"])
        self.assertTrue(PlanStatusLog.objects.filter(request=flagged).latest("id").meta["minor_with_supplement"])

    def test_adult_ordering_supplements_is_not_flagged(self):
        req = make_request("submitted", types=("supplement",))
        submit(req)
        self.assertFalse(req.profile_snapshot["minor_with_supplement"])

    def test_inactive_plan_type_blocks(self):
        req = make_request("submitted", types=("training", "nutrition"))
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=False)
        exc = self.blocked(req)
        self.assertTrue(any("برنامه غذایی" in m for m in exc.messages))

    def test_zero_price_blocks(self):
        req = make_request("submitted")
        PlanPrice.objects.filter(plan_type="training").update(base_price=0)
        self.blocked(req)

    def test_payment_details_must_be_configured(self):
        req = make_request("submitted")
        PlanSettings.objects.update(payment_card_number="")
        exc = self.blocked(req)
        self.assertTrue(any("پرداخت" in m for m in exc.messages))
        PlanSettings.objects.update(payment_card_number="6037991111112222", payment_card_holder="")
        self.blocked(req)

    def test_all_problems_are_reported_together(self):
        req = make_request("submitted", user=make_customer(complete=False))
        exc = self.blocked(req, accept_terms=False)
        self.assertGreaterEqual(len(exc.messages), 3)

    def test_blocked_request_never_touches_capacity_lock_state(self):
        req = make_request("submitted")
        self.blocked(req, accept_terms=False)
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).payment_deadline, None)


class PriceAndTermsFreezeTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_selection_time_prices_are_replaced_by_prices_at_t1(self):
        req = make_request("submitted")  # created at 1,000,000
        PlanPrice.objects.filter(plan_type="training").update(base_price=1_200_000)
        submit(req)
        self.assertEqual(req.total_price, Decimal("1200000"))
        self.assertEqual(req.items.get().unit_price, Decimal("1200000"))

    def test_price_change_after_t1_has_no_effect(self):
        req = make_request("submitted", types=("training", "nutrition"))
        submit(req)
        PlanPrice.objects.filter(plan_type="training").update(base_price=9_000_000)
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=False)
        req.refresh_from_db()
        self.assertEqual(req.total_price, Decimal("1700000"))
        self.assertEqual(sorted(i.unit_price for i in req.items.all()), [Decimal("700000"), Decimal("1000000")])
        # ... and the customer can still pay the original amount.
        receipt = payments.submit_receipt(req, user=req.user, image=image_upload("r.jpg", "JPEG"))
        self.assertEqual(receipt.expected_amount, Decimal("1700000"))
        self.assertEqual(req.status, "awaiting_verification")

    def test_settings_change_after_t1_does_not_change_the_terms(self):
        req = make_request("submitted")
        submit(req)
        PlanSettings.objects.update(validity_weeks=8, free_revisions=5, sla_business_days=1)
        req.refresh_from_db()
        self.assertEqual((req.validity_weeks, req.free_revisions_allowed, req.sla_business_days), (4, 1, 3))
        # drive it to delivery: the frozen 4 weeks apply, not the new 8
        payments.submit_receipt(req, user=req.user, image=image_upload("r.jpg", "JPEG"))
        payments.approve(req, actor=make_staff("verify_payment"))
        from plans.tests.factories import fill_content

        fill_content(versions.current_draft(req), ["training"])
        now = timezone.now()
        transition(req, "delivered", actor=make_staff("change_planversion"), actor_role=A, now=now)
        self.assertEqual(req.valid_until, now + timedelta(weeks=4))

    def test_t6_does_not_refreeze_price_or_terms(self):
        req = make_request("submitted")
        submit(req)
        payments.submit_receipt(req, user=req.user, image=image_upload("r.jpg", "JPEG"))
        PlanPrice.objects.filter(plan_type="training").update(base_price=5_000_000)
        payments.reject(req, actor=make_staff("verify_payment"), reason="رسید ناخوانا")
        self.assertEqual(req.total_price, Decimal("1000000"))


class T3ToT6PaymentTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.verifier = make_staff("verify_payment")

    def test_t3_after_deadline_is_blocked(self):
        req = make_request("awaiting_payment")
        PaymentReceipt.objects.create(request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price)
        late = req.payment_deadline + timedelta(seconds=1)
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "awaiting_verification", actor=req.user, actor_role=C, now=late)
        self.assertEqual(ctx.exception.code, "payment_expired")

    def test_t3_exactly_at_deadline_is_still_accepted(self):
        req = make_request("awaiting_payment")
        PaymentReceipt.objects.create(request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price)
        transition(req, "awaiting_verification", actor=req.user, actor_role=C, now=req.payment_deadline)

    def test_t3_without_receipt_is_blocked(self):
        req = make_request("awaiting_payment")
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "awaiting_verification", actor=req.user, actor_role=C)
        self.assertEqual(ctx.exception.code, "receipt_missing")

    def test_t3_amount_must_match(self):
        req = make_request("awaiting_payment")
        PaymentReceipt.objects.create(request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=1)
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "awaiting_verification", actor=req.user, actor_role=C)
        self.assertEqual(ctx.exception.code, "amount_mismatch")

    def test_t4_by_system_only_after_expiry(self):
        req = make_request("awaiting_payment")
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "cancelled", actor_role=SYS, now=req.payment_deadline)
        self.assertEqual(ctx.exception.code, "not_expired")
        transition(req, "cancelled", actor_role=SYS, now=req.payment_deadline + timedelta(seconds=1))
        self.assertEqual((req.status, req.refund_state), ("cancelled", "none"))

    def test_t4_customer_can_cancel_before_paying(self):
        req = make_request("awaiting_payment")
        transition(req, "cancelled", actor=req.user, actor_role=C, note="منصرف شدم")
        self.assertEqual((req.status, req.refund_state, req.cancel_reason), ("cancelled", "none", "منصرف شدم"))

    def test_t5_requires_a_pending_receipt(self):
        req = make_request("awaiting_verification")
        PaymentReceipt.objects.update(status="rejected")
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "in_progress", actor=self.verifier, actor_role=A)
        self.assertEqual(ctx.exception.code, "receipt_missing")

    def test_t5_effects(self):
        req = make_request("awaiting_verification", types=("training", "nutrition", "supplement"))
        now = timezone.now()
        transition(req, "in_progress", actor=self.verifier, actor_role=A, now=now)
        receipt = req.receipts.get()
        self.assertEqual((receipt.status, receipt.reviewed_by, receipt.reviewed_at), ("approved", self.verifier, now))
        self.assertEqual(req.payment_verified_at, now)
        self.assertIsNotNone(req.due_at)
        draft = req.versions.get()
        self.assertEqual((draft.number, draft.status), (1, "draft"))
        self.assertTrue(hasattr(draft, "training_plan"))
        self.assertTrue(hasattr(draft, "nutrition_plan"))
        self.assertTrue(hasattr(draft, "supplement_plan"))

    def test_t5_only_creates_shells_for_ordered_types(self):
        req = make_request("awaiting_verification", types=("nutrition",))
        transition(req, "in_progress", actor=self.verifier, actor_role=A)
        draft = req.versions.get()
        self.assertTrue(hasattr(draft, "nutrition_plan"))
        self.assertFalse(hasattr(draft, "training_plan"))

    def test_due_at_saturday_verification_is_tuesday(self):
        req = make_request("awaiting_verification")
        saturday = datetime(2026, 12, 12, 9, 0, tzinfo=TEHRAN)
        transition(req, "in_progress", actor=self.verifier, actor_role=A, now=saturday)
        self.assertEqual(req.due_at, datetime(2026, 12, 15, 23, 59, 59, tzinfo=TEHRAN))

    def test_due_at_tuesday_verification_is_sunday(self):
        req = make_request("awaiting_verification")
        tuesday = datetime(2026, 12, 8, 15, 0, tzinfo=TEHRAN)
        transition(req, "in_progress", actor=self.verifier, actor_role=A, now=tuesday)
        self.assertEqual(req.due_at, datetime(2026, 12, 13, 23, 59, 59, tzinfo=TEHRAN))

    def test_due_at_skips_holidays_from_the_table(self):
        PlanHoliday.objects.create(date=datetime(2026, 12, 12).date(), title="تعطیلی آزمایشی")
        req = make_request("awaiting_verification")
        tuesday = datetime(2026, 12, 8, 15, 0, tzinfo=TEHRAN)
        transition(req, "in_progress", actor=self.verifier, actor_role=A, now=tuesday)
        # Wed 9, (Sat 12 is a holiday) Sun 13, Mon 14
        self.assertEqual(req.due_at, datetime(2026, 12, 14, 23, 59, 59, tzinfo=TEHRAN))

    def test_due_at_uses_the_frozen_sla_and_configured_weekdays(self):
        PlanSettings.objects.update(working_weekdays="0,1,2,3,4")
        req = make_request("awaiting_verification")
        PlanRequest.objects.filter(pk=req.pk).update(sla_business_days=2)
        monday = datetime(2026, 12, 7, 10, 0, tzinfo=TEHRAN)
        transition(req, "in_progress", actor=self.verifier, actor_role=A, now=monday)
        self.assertEqual(req.due_at, datetime(2026, 12, 9, 23, 59, 59, tzinfo=TEHRAN))

    def test_t6_requires_a_reason(self):
        req = make_request("awaiting_verification")
        for note in ("", "   "):
            with self.assertRaises(TransitionBlocked) as ctx:
                transition(req, "awaiting_payment", actor=self.verifier, actor_role=A, note=note)
            self.assertEqual(ctx.exception.code, "note_required")
        self.assertEqual(req.receipts.get().status, "pending")

    def test_t6_effects_and_customer_can_pay_again(self):
        req = make_request("awaiting_verification")
        now = timezone.now()
        transition(req, "awaiting_payment", actor=self.verifier, actor_role=A, note="مبلغ اشتباه", now=now)
        receipt = req.receipts.get()
        self.assertEqual((receipt.status, receipt.reject_reason, receipt.reviewed_by), ("rejected", "مبلغ اشتباه", self.verifier))
        self.assertEqual(req.payment_deadline, now + timedelta(hours=24))
        self.assertIsNone(req.payment_verified_at)
        payments.submit_receipt(req, user=req.user, image=image_upload("r2.jpg", "JPEG"))
        self.assertEqual(req.status, "awaiting_verification")
        self.assertEqual(req.receipts.count(), 2)


class DeliveryTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.coach = make_staff("change_planversion")

    def test_incomplete_draft_blocks_delivery_with_reasons(self):
        req = make_request("awaiting_verification", types=("training", "nutrition", "supplement"))
        transition(req, "in_progress", actor=make_staff("verify_payment"), actor_role=A)
        with self.assertRaises(TransitionBlocked) as ctx:
            transition(req, "delivered", actor=self.coach, actor_role=A)
        self.assertEqual(ctx.exception.code, "incomplete")
        self.assertGreaterEqual(len(ctx.exception.messages), 3)
        self.assertEqual(req.status, "in_progress")

    def test_delivery_effects(self):
        req = make_request("in_progress", types=("training", "nutrition"))
        now = timezone.now()
        transition(req, "delivered", actor=self.coach, actor_role=A, now=now)
        v = req.versions.get()
        self.assertEqual((v.status, v.published_at, v.published_by), ("published", now, self.coach))
        self.assertEqual(req.delivered_at, now)
        self.assertEqual(req.valid_until, now + timedelta(weeks=4))
        self.assertFalse(req.delivered_late)

    def test_delivered_on_time_vs_late(self):
        on_time = make_request("in_progress")
        now = timezone.now()
        transition(on_time, "delivered", actor=self.coach, actor_role=A, now=on_time.due_at)  # exactly at due: on time
        self.assertFalse(on_time.delivered_late)
        late = make_request("in_progress")
        transition(late, "delivered", actor=self.coach, actor_role=A, now=late.due_at + timedelta(seconds=1))
        self.assertTrue(late.delivered_late)
        self.assertTrue(PlanStatusLog.objects.filter(request=late).latest("id").meta["late"])

    def test_published_version_is_immutable_afterwards(self):
        from plans.models import PublishedVersionImmutable

        req = make_request("in_progress")
        transition(req, "delivered", actor=self.coach, actor_role=A)
        v = req.versions.get()
        day = v.training_plan.days.first()
        with self.assertRaises(PublishedVersionImmutable):
            day.save()


class RevisionTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.coach = make_staff("change_planversion")

    def request_revision(self, req, message="لطفاً روز دوم را سبک‌تر کنید", **kw):
        return transition(req, "revision_requested", actor=req.user, actor_role=C, message=message, **kw)

    def test_t8_effects(self):
        req = make_request("delivered", types=("training", "nutrition"))
        valid_until = req.valid_until
        now = timezone.now()
        self.request_revision(req, now=now)
        self.assertEqual(req.status, "revision_requested")
        self.assertEqual(req.free_revisions_used, 1)
        self.assertEqual(req.valid_until, valid_until)  # not extended
        self.assertGreater(req.due_at, now)
        v2 = versions.current_draft(req)
        self.assertEqual((v2.number, v2.revision_note), (2, "لطفاً روز دوم را سبک‌تر کنید"))
        self.assertEqual(v2.training_plan.days.count(), 3)
        self.assertEqual(v2.nutrition_plan.days.count(), 1)
        self.assertEqual(PlanStatusLog.objects.filter(request=req).latest("id").note, "لطفاً روز دوم را سبک‌تر کنید")

    def test_message_is_required(self):
        req = make_request("delivered")
        for message in ("", "   "):
            with self.assertRaises(TransitionBlocked) as ctx:
                self.request_revision(req, message=message)
            self.assertEqual(ctx.exception.code, "message_required")
        with self.assertRaises(TransitionBlocked):
            transition(req, "revision_requested", actor=req.user, actor_role=C)

    def test_after_validity_it_is_refused(self):
        req = make_request("delivered")
        with self.assertRaises(TransitionBlocked) as ctx:
            self.request_revision(req, now=req.valid_until + timedelta(seconds=1))
        self.assertEqual(ctx.exception.code, "validity_expired")
        self.request_revision(req, now=req.valid_until)  # exactly at the end is still fine

    def test_one_free_revision_then_rejection(self):
        req = make_request("delivered")
        self.request_revision(req)
        transition(req, "delivered", actor=self.coach, actor_role=A)
        self.assertEqual(req.free_revisions_used, 1)
        with self.assertRaises(TransitionBlocked) as ctx:
            self.request_revision(req, message="یک اصلاح دیگر")
        self.assertEqual(ctx.exception.code, "no_free_revision")
        req.refresh_from_db()
        self.assertEqual((req.status, req.free_revisions_used), ("delivered", 1))
        self.assertEqual(req.versions.count(), 2)

    def test_allowance_follows_the_frozen_snapshot(self):
        req = make_request("delivered")
        PlanSettings.objects.update(free_revisions=3)
        self.request_revision(req)
        transition(req, "delivered", actor=self.coach, actor_role=A)
        with self.assertRaises(TransitionBlocked):
            self.request_revision(req)

    def test_zero_free_revisions_snapshot_means_none(self):
        req = make_request("delivered")
        PlanRequest.objects.filter(pk=req.pk).update(free_revisions_allowed=0)
        with self.assertRaises(TransitionBlocked) as ctx:
            self.request_revision(req)
        self.assertEqual(ctx.exception.code, "no_free_revision")

    def test_t9_republishes_without_extending_validity(self):
        req = make_request("delivered")
        valid_until = req.valid_until
        self.request_revision(req)
        now = timezone.now() + timedelta(days=1)
        transition(req, "delivered", actor=self.coach, actor_role=A, now=now)
        self.assertEqual(req.valid_until, valid_until)
        self.assertEqual(req.delivered_at, now)
        v1, v2 = req.versions.order_by("number")
        self.assertEqual((v1.status, v2.status), ("published", "published"))
        self.assertEqual(versions.latest_published(req), v2)

    def test_older_version_stays_untouched(self):
        req = make_request("delivered")
        v1 = req.versions.get()
        before = v1.training_plan.days.first().exercises.first().exercise_name
        self.request_revision(req)
        draft = versions.current_draft(req)
        ex = draft.training_plan.days.first().exercises.first()
        ex.exercise_name = "تغییر در نسخه ۲"
        ex.save()
        transition(req, "delivered", actor=self.coach, actor_role=A)
        v1.refresh_from_db()
        self.assertEqual(v1.training_plan.days.first().exercises.first().exercise_name, before)

    def test_revision_delivery_needs_a_complete_draft(self):
        req = make_request("delivered")
        self.request_revision(req)
        draft = versions.current_draft(req)
        draft.training_plan.days.first().exercises.all().delete()
        with self.assertRaises(TransitionBlocked):
            transition(req, "delivered", actor=self.coach, actor_role=A)
        self.assertEqual(req.status, "revision_requested")

    def test_late_flag_reflects_the_latest_delivery(self):
        req = make_request("delivered")
        self.request_revision(req)
        transition(req, "delivered", actor=self.coach, actor_role=A, now=req.due_at + timedelta(days=1))
        self.assertTrue(req.delivered_late)


class CloseTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_system_close_only_after_validity(self):
        req = make_request("delivered")
        with self.assertRaises(TransitionBlocked):
            transition(req, "closed", actor_role=SYS, now=req.valid_until)
        transition(req, "closed", actor_role=SYS, now=req.valid_until + timedelta(seconds=1))
        self.assertEqual(req.status, "closed")

    def test_admin_may_close_any_time(self):
        req = make_request("delivered")
        transition(req, "closed", actor=make_staff("change_planrequest"), actor_role=A)
        self.assertEqual(req.status, "closed")

    def test_never_closed_during_a_revision(self):
        req = make_request("revision_requested")
        PlanRequest.objects.filter(pk=req.pk).update(valid_until=timezone.now() - timedelta(days=5))
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "closed", actor_role=SYS)
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "closed", actor=make_staff(superuser=True), actor_role=A)


class CancellationAndRefundTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.support = make_staff("cancel_request", "refund_request")

    def cancel(self, req, **kw):
        return transition(req, "cancelled", actor=self.support, actor_role=A,
                          **{"note": "عدم امکان ارائه", **kw})

    def test_cancel_after_payment_marks_refund_pending(self):
        for status in ("awaiting_verification", "in_progress", "revision_requested"):
            with self.subTest(status=status):
                req = make_request(status)
                self.cancel(req)
                self.assertEqual((req.status, req.refund_state), ("cancelled", "pending"))
                self.assertEqual(req.cancel_reason, "عدم امکان ارائه")
                log = PlanStatusLog.objects.filter(request=req).latest("id")
                self.assertEqual(log.meta["refund"], "pending")
                self.assertEqual(log.meta["amount"], str(req.total_price))

    def test_cancel_needs_a_reason(self):
        for status in ("awaiting_verification", "in_progress", "revision_requested"):
            req = make_request(status)
            with self.assertRaises(TransitionBlocked) as ctx:
                self.cancel(req, note="  ")
            self.assertEqual(ctx.exception.code, "note_required")
            self.assertEqual(PlanRequest.objects.get(pk=req.pk).refund_state, "none")

    def test_t12_superuser_cancels_a_delivered_request_with_refund(self):
        req = make_request("delivered")
        transition(req, "cancelled", actor=make_staff(superuser=True), actor_role=A, note="شکایت مشتری")
        self.assertEqual((req.status, req.refund_state), ("cancelled", "pending"))

    def test_t12_needs_a_reason(self):
        req = make_request("delivered")
        with self.assertRaises(TransitionBlocked):
            transition(req, "cancelled", actor=make_staff(superuser=True), actor_role=A)

    def test_unpaid_cancellations_have_no_refund(self):
        for status, actor, role in (("submitted", None, SYS), ("awaiting_payment", None, SYS)):
            req = make_request(status)
            if status == "awaiting_payment":
                PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() - timedelta(minutes=1))
            transition(req, "cancelled", actor=actor, actor_role=role)
            self.assertEqual((req.status, req.refund_state), ("cancelled", "none"))

    def test_mark_refunded_completes_the_refund(self):
        req = make_request("in_progress")
        self.cancel(req)
        now = timezone.now()
        payments.mark_refunded(req, actor=self.support, refund_reference="  TRK-777 ", now=now)
        self.assertEqual((req.refund_state, req.refund_reference, req.refunded_at), ("completed", "TRK-777", now))
        self.assertEqual(req.status, "cancelled")
        log = PlanStatusLog.objects.filter(request=req).latest("id")
        self.assertEqual((log.from_status, log.to_status, log.actor), ("cancelled", "cancelled", self.support))
        self.assertEqual(log.meta, {"event": "refund_completed", "amount": str(req.total_price)})

    def test_mark_refunded_requires_a_reference_and_the_permission(self):
        from django.core.exceptions import PermissionDenied

        from plans.services.exceptions import InvalidRequest

        req = make_request("in_progress")
        self.cancel(req)
        with self.assertRaises(InvalidRequest):
            payments.mark_refunded(req, actor=self.support, refund_reference="  ")
        with self.assertRaises(PermissionDenied):
            payments.mark_refunded(req, actor=make_staff("cancel_request"), refund_reference="X")
        with self.assertRaises(PermissionDenied):
            payments.mark_refunded(req, actor=None, refund_reference="X")
        req.refresh_from_db()
        self.assertEqual(req.refund_state, "pending")

    def test_mark_refunded_only_when_pending_and_only_once(self):
        paid = make_request("in_progress")
        with self.assertRaises(TransitionNotAllowed):
            payments.mark_refunded(paid, actor=self.support, refund_reference="X")
        unpaid = make_request("submitted")
        transition(unpaid, "cancelled", actor=unpaid.user, actor_role=C)
        with self.assertRaises(TransitionNotAllowed):
            payments.mark_refunded(unpaid, actor=self.support, refund_reference="X")
        self.cancel(paid)
        payments.mark_refunded(paid, actor=self.support, refund_reference="A")
        with self.assertRaises(TransitionNotAllowed):
            payments.mark_refunded(paid, actor=self.support, refund_reference="B")
        paid.refresh_from_db()
        self.assertEqual(paid.refund_reference, "A")

    def test_refund_is_always_the_full_amount(self):
        req = make_request("in_progress", types=("training", "nutrition"))
        self.cancel(req)
        self.assertEqual(req.total_price, Decimal("1700000"))
        payments.mark_refunded(req, actor=self.support, refund_reference="A")
        self.assertEqual(PlanStatusLog.objects.filter(request=req).latest("id").meta["amount"], "1700000")
