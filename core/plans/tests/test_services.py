import os
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from plans.models import (
    ActorRole,
    NutritionDay,
    NutritionMeal,
    PaymentReceipt,
    PlanPrice,
    PlanRequest,
    PlanStatusLog,
    PlanVersion,
    SupplementLine,
    TrainingDay,
    TrainingDayExercise,
)
from plans.services import completeness, payments, versions
from plans.services import requests as request_service
from plans.services.exceptions import (
    InvalidRequest,
    TransitionBlocked,
    TransitionNotAllowed,
)
from plans.services.state_machine import transition
from plans.tests.factories import (
    configure_plans,
    fill_content,
    make_customer,
    make_request,
    make_staff,
)
from plans.tests.helpers import PlansTestCase, image_upload, pdf_upload

C, A = ActorRole.CUSTOMER, ActorRole.ADMIN


class CreateRequestTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.user = make_customer()

    def test_price_is_the_sum_of_items(self):
        req = request_service.create_request(self.user, ["training", "nutrition", "supplement"])
        self.assertEqual(req.total_price, Decimal("2200000"))
        self.assertEqual(sorted(i.plan_type for i in req.items.all()), ["nutrition", "supplement", "training"])
        self.assertEqual((req.status, req.origin), ("submitted", "new"))
        self.assertFalse(req.terms_frozen)

    def test_single_type_and_duplicates_are_collapsed(self):
        req = request_service.create_request(self.user, ["nutrition", "nutrition"])
        self.assertEqual(req.items.count(), 1)
        self.assertEqual(req.total_price, Decimal("700000"))

    def test_initial_log_row(self):
        req = request_service.create_request(self.user, ["training"])
        log = PlanStatusLog.objects.get(request=req)
        self.assertEqual((log.from_status, log.to_status, log.actor, log.actor_role), ("", "submitted", self.user, "customer"))

    def test_rejects_empty_unknown_and_unavailable(self):
        for types in ([], None, ["yoga"]):
            with self.subTest(types=types), self.assertRaises(InvalidRequest):
                request_service.create_request(self.user, types)
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=False)
        with self.assertRaises(InvalidRequest) as ctx:
            request_service.create_request(self.user, ["training", "nutrition"])
        self.assertEqual(ctx.exception.code, "unavailable")
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=True, base_price=0)
        with self.assertRaises(InvalidRequest):
            request_service.create_request(self.user, ["nutrition"])
        self.assertEqual(PlanRequest.objects.count(), 0)

    def test_a_failure_leaves_nothing_behind(self):
        with self.assertRaises(InvalidRequest):
            request_service.create_request(self.user, ["training", "yoga"])
        self.assertEqual(PlanRequest.objects.count(), 0)


class RenewTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_renewal_costs_the_full_current_price_again(self):
        old = make_request("delivered", types=("training", "nutrition"))
        PlanPrice.objects.filter(plan_type="training").update(base_price=1_100_000)
        new = request_service.renew(old, user=old.user)
        self.assertEqual((new.origin, new.parent, new.status), ("renewal", old, "submitted"))
        self.assertEqual(new.total_price, Decimal("1800000"))
        self.assertEqual(new.free_revisions_used, 0)
        self.assertIsNone(new.valid_until)
        self.assertEqual(new.attachments.count(), 0)
        self.assertEqual(sorted(i.plan_type for i in new.items.all()), ["nutrition", "training"])

    def test_renewal_can_change_the_plan_types(self):
        old = make_request("closed")
        new = request_service.renew(old, user=old.user, plan_types=["supplement"])
        self.assertEqual([i.plan_type for i in new.items.all()], ["supplement"])

    def test_only_delivered_or_closed_requests_can_be_renewed(self):
        for status in ("submitted", "awaiting_payment", "awaiting_verification", "in_progress", "revision_requested", "cancelled"):
            with self.subTest(status=status):
                req = make_request(status)
                with self.assertRaises(InvalidRequest) as ctx:
                    request_service.renew(req, user=req.user)
                self.assertEqual(ctx.exception.code, "not_renewable")

    def test_only_the_owner_can_renew(self):
        old = make_request("delivered")
        with self.assertRaises(PermissionDenied):
            request_service.renew(old, user=make_customer())

    def test_one_open_renewal_at_a_time(self):
        old = make_request("delivered")
        first = request_service.renew(old, user=old.user)
        with self.assertRaises(InvalidRequest) as ctx:
            request_service.renew(old, user=old.user)
        self.assertEqual(ctx.exception.code, "renewal_open")
        transition(first, "cancelled", actor=old.user, actor_role=C)
        request_service.renew(old, user=old.user)

    def test_a_renewal_goes_through_the_whole_flow_with_its_own_payment(self):
        old = make_request("closed")
        new = request_service.renew(old, user=old.user)
        transition(new, "awaiting_payment", actor=new.user, actor_role=C, accept_terms=True)
        self.assertEqual(new.total_price, Decimal("1000000"))
        self.assertIsNotNone(new.payment_deadline)


class SubmitReceiptTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.req = make_request("awaiting_payment")

    def test_success_stores_a_private_webp_and_moves_to_verification(self):
        paid_at = timezone.now() - timedelta(hours=1)
        receipt = payments.submit_receipt(
            self.req, user=self.req.user, image=image_upload("slip.PNG"),
            tracking_code=" 123456 ", paid_at=paid_at,
        )
        self.assertEqual(self.req.status, "awaiting_verification")
        self.assertEqual((receipt.status, receipt.tracking_code, receipt.paid_at), ("pending", "123456", paid_at))
        self.assertEqual(receipt.expected_amount, self.req.total_price)
        self.assertTrue(receipt.image.name.endswith(".webp"))
        self.assertTrue(receipt.image.path.startswith(os.path.abspath(self.private_root)))
        self.assertEqual(os.listdir(self.media_root), [])

    def test_someone_elses_request_is_not_found(self):
        with self.assertRaises(PlanRequest.DoesNotExist):
            payments.submit_receipt(self.req, user=make_customer(), image=image_upload())
        self.assertEqual(PaymentReceipt.objects.count(), 0)

    def test_expired_deadline_is_refused_and_leaves_no_file(self):
        late = self.req.payment_deadline + timedelta(minutes=1)
        with self.assertRaises(TransitionBlocked) as ctx:
            payments.submit_receipt(self.req, user=self.req.user, image=image_upload(), now=late)
        self.assertEqual(ctx.exception.code, "payment_expired")
        self.assertEqual(PaymentReceipt.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_wrong_status_is_refused(self):
        other = make_request("in_progress")
        with self.assertRaises(TransitionNotAllowed):
            payments.submit_receipt(other, user=other.user, image=image_upload())

    def test_invalid_files_are_rejected_without_side_effects(self):
        for upload in (
            SimpleUploadedFile("x.exe", b"MZ"),
            pdf_upload("receipt.pdf"),  # receipts are images only
            SimpleUploadedFile("broken.png", b"\x89PNG not really"),
        ):
            with self.subTest(name=upload.name):
                with self.assertRaises(InvalidRequest):
                    payments.submit_receipt(self.req, user=self.req.user, image=upload)
                self.req.refresh_from_db()
                self.assertEqual(self.req.status, "awaiting_payment")
        self.assertEqual(PaymentReceipt.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_future_paid_at_is_refused(self):
        with self.assertRaises(InvalidRequest) as ctx:
            payments.submit_receipt(
                self.req, user=self.req.user, image=image_upload(),
                paid_at=timezone.now() + timedelta(days=1),
            )
        self.assertEqual(ctx.exception.code, "paid_in_future")

    def test_double_submit_creates_only_one_receipt(self):
        payments.submit_receipt(self.req, user=self.req.user, image=image_upload())
        with self.assertRaises(TransitionNotAllowed):
            payments.submit_receipt(self.req, user=self.req.user, image=image_upload())
        self.assertEqual(PaymentReceipt.objects.count(), 1)
        self.assertEqual(len(self.stored_files()), 1)

    def test_file_is_removed_if_the_transition_fails_after_saving(self):
        from unittest import mock

        with mock.patch("plans.services.state_machine.transition", side_effect=TransitionBlocked("x")):
            with self.assertRaises(TransitionBlocked):
                payments.submit_receipt(self.req, user=self.req.user, image=image_upload())
        self.assertEqual(PaymentReceipt.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def stored_files(self):
        return [os.path.join(d, f) for d, _s, files in os.walk(self.private_root) for f in files]


class ApproveRejectWrappersTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_approve_and_reject_delegate_to_the_state_machine(self):
        verifier = make_staff("verify_payment")
        req = make_request("awaiting_verification")
        payments.approve(req, actor=verifier)
        self.assertEqual(req.status, "in_progress")
        other = make_request("awaiting_verification")
        payments.reject(other, actor=verifier, reason="رسید نامعتبر")
        self.assertEqual(other.status, "awaiting_payment")
        with self.assertRaises(TransitionBlocked):
            payments.reject(make_request("awaiting_verification"), actor=verifier, reason=" ")

    def test_actor_without_permission_is_refused(self):
        req = make_request("awaiting_verification")
        with self.assertRaises(TransitionNotAllowed):
            payments.approve(req, actor=make_staff())


class VersionTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def test_create_draft_is_idempotent_and_numbers_continue(self):
        req = make_request("in_progress", types=("training",))
        first = versions.current_draft(req)
        self.assertEqual(versions.create_draft(req).pk, first.pk)
        self.assertEqual(req.versions.count(), 1)

    def test_next_draft_after_publishing_gets_the_next_number(self):
        req = make_request("delivered")
        draft = versions.create_draft(req)
        self.assertEqual(draft.number, 2)

    def test_clone_copies_all_content_deeply(self):
        req = make_request("delivered", types=("training", "nutrition", "supplement"))
        v1 = req.versions.get()
        draft = versions.clone_for_revision(req, "تغییر لازم است")
        self.assertEqual((draft.number, draft.status, draft.revision_note), (2, "draft", "تغییر لازم است"))
        old_days = list(v1.training_plan.days.order_by("day_number"))
        new_days = list(draft.training_plan.days.order_by("day_number"))
        self.assertEqual([d.day_number for d in old_days], [d.day_number for d in new_days])
        self.assertNotEqual({d.pk for d in old_days}, {d.pk for d in new_days})  # distinct rows
        self.assertEqual(
            [e.exercise_name for d in new_days for e in d.exercises.all()],
            [e.exercise_name for d in old_days for e in d.exercises.all()],
        )
        self.assertEqual(draft.nutrition_plan.days.get().meals.get().title, "صبحانه")
        self.assertEqual(draft.supplement_plan.lines.get().name, "کراتین")

    def test_clone_keeps_library_link_and_product_link(self):
        from shop.models import Category, Product

        from plans.models import Exercise, ExerciseCategory

        req = make_request("in_progress", types=("training", "supplement"))
        draft = versions.current_draft(req)
        lib = Exercise.objects.create(category=ExerciseCategory.objects.create(name="پا"), name="اسکوات")
        ex = draft.training_plan.days.first().exercises.first()
        ex.exercise = lib
        ex.save()
        product = Product.objects.create(name="کراتین مونوهیدرات", category=Category.objects.create(name="Supp"), price=1, stock=1, weight=1)
        line = draft.supplement_plan.lines.get()
        line.product = product
        line.save()
        versions.publish(draft)
        clone = versions.clone_for_revision(req, "x")
        self.assertEqual(clone.training_plan.days.first().exercises.first().exercise, lib)
        copied = clone.supplement_plan.lines.get()
        self.assertEqual((copied.product, copied.product_name_snapshot), (product, "کراتین مونوهیدرات"))

    def test_clone_refused_without_published_version_or_with_open_draft(self):
        fresh = make_request("in_progress")
        with self.assertRaises(InvalidRequest):
            versions.clone_for_revision(fresh, "x")
        delivered = make_request("delivered")
        versions.clone_for_revision(delivered, "x")
        with self.assertRaises(InvalidRequest):
            versions.clone_for_revision(delivered, "y")

    def test_publish_refuses_incomplete_and_already_published(self):
        req = make_request("awaiting_verification", types=("nutrition",))
        transition(req, "in_progress", actor=make_staff("verify_payment"), actor_role=A)
        draft = versions.current_draft(req)
        with self.assertRaises(InvalidRequest) as ctx:
            versions.publish(draft)
        self.assertEqual(ctx.exception.code, "incomplete")
        fill_content(draft, ["nutrition"])
        versions.publish(draft)
        with self.assertRaises(InvalidRequest):
            versions.publish(draft)

    def test_latest_published_and_draft_helpers(self):
        req = make_request("revision_requested")
        self.assertEqual(versions.latest_published(req).number, 1)
        self.assertEqual(versions.current_draft(req).number, 2)


class CompletenessTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()

    def draft(self, types):
        req = make_request("awaiting_verification", types=types)
        transition(req, "in_progress", actor=make_staff("verify_payment"), actor_role=A)
        return versions.current_draft(req)

    def test_empty_shells_are_incomplete_for_every_type(self):
        draft = self.draft(("training", "nutrition", "supplement"))
        self.assertEqual(len(completeness.check_version(draft)), 3)

    def test_complete_content_passes(self):
        draft = self.draft(("training", "nutrition", "supplement"))
        fill_content(draft, ["training", "nutrition", "supplement"])
        self.assertEqual(completeness.check_version(draft), [])

    def test_training_needs_exactly_days_count_days(self):
        draft = self.draft(("training",))
        plan = draft.training_plan
        for n in (1, 2):
            day = TrainingDay.objects.create(plan=plan, day_number=n)
            TrainingDayExercise.objects.create(day=day, exercise_name="x")
        self.assertTrue(any("دقیقاً 3" in p for p in completeness.check_version(draft)))  # 2 of 3
        day3 = TrainingDay.objects.create(plan=plan, day_number=3)
        TrainingDayExercise.objects.create(day=day3, exercise_name="x")
        self.assertEqual(completeness.check_version(draft), [])
        plan.days_count = 4
        plan.save()
        self.assertTrue(completeness.check_version(draft))  # 3 of 4

    def test_every_training_day_needs_an_exercise(self):
        draft = self.draft(("training",))
        plan = draft.training_plan
        for n in (1, 2, 3):
            day = TrainingDay.objects.create(plan=plan, day_number=n)
            if n != 2:
                TrainingDayExercise.objects.create(day=day, exercise_name="x")
        problems = completeness.check_version(draft)
        self.assertEqual(len(problems), 1)
        self.assertIn("روز 2", problems[0])

    def test_training_day_numbers_must_be_consecutive(self):
        draft = self.draft(("training",))
        plan = draft.training_plan
        for n in (1, 2, 4):
            day = TrainingDay.objects.create(plan=plan, day_number=n)
            TrainingDayExercise.objects.create(day=day, exercise_name="x")
        self.assertTrue(completeness.check_version(draft))

    def test_nutrition_needs_a_day_with_a_meal(self):
        draft = self.draft(("nutrition",))
        self.assertTrue(completeness.check_version(draft))
        day = NutritionDay.objects.create(plan=draft.nutrition_plan, label="روز تمرین")
        self.assertTrue(completeness.check_version(draft))  # a day without meals is not enough
        NutritionMeal.objects.create(day=day, title="ناهار", content="برنج")
        self.assertEqual(completeness.check_version(draft), [])

    def test_supplement_needs_a_line_with_name_and_dose(self):
        draft = self.draft(("supplement",))
        self.assertTrue(completeness.check_version(draft))
        line = SupplementLine.objects.create(plan=draft.supplement_plan, name="کراتین", dose="")
        self.assertTrue(completeness.check_version(draft))
        line.dose = "۵ گرم"
        line.save()
        self.assertEqual(completeness.check_version(draft), [])

    def test_only_ordered_types_are_checked(self):
        draft = self.draft(("nutrition",))
        fill_content(draft, ["nutrition"])
        self.assertEqual(completeness.check_version(draft), [])
        # asking explicitly for another type reports it as missing
        self.assertTrue(completeness.check_version(draft, ["training"]))
