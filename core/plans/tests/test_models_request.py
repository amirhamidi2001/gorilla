import os
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from plans.models import (
    ATTACHMENT_LIMITS,
    PaymentReceipt,
    PlanNotification,
    PlanRequest,
    PlanRequestAttachment,
    PlanRequestItem,
    PlanStatusLog,
    StatusChangeNotAllowed,
)
from plans.models.validators import validate_receipt_size
from plans.tests.helpers import (
    PlansTestCase,
    image_upload,
    make_request,
    make_user,
    pdf_upload,
)
from plans.utils.business_days import tehran_date


class RequestNumberTests(PlansTestCase):
    def test_number_is_built_from_pk_after_insert(self):
        r = make_request()
        day = tehran_date(r.created_at)
        self.assertEqual(r.request_number, f"PLN{day:%y%m%d}{r.pk:05d}")
        r.refresh_from_db()
        self.assertEqual(r.request_number, f"PLN{day:%y%m%d}{r.pk:05d}")
        self.assertRegex(r.request_number, r"^PLN\d{6}\d{5,}$")

    def test_numbers_are_unique(self):
        user = make_user()
        numbers = {make_request(user).request_number for _ in range(3)}
        self.assertEqual(len(numbers), 3)

    def test_saving_again_keeps_number(self):
        r = make_request()
        number = r.request_number
        r.total_price = Decimal("100")
        r.save()
        r.refresh_from_db()
        self.assertEqual(r.request_number, number)


class StatusGuardTests(PlansTestCase):
    def test_new_request_defaults(self):
        r = make_request()
        self.assertEqual(r.status, "submitted")
        self.assertEqual(r.origin, "new")
        self.assertEqual(r.refund_state, "none")
        self.assertFalse(r.terms_frozen)

    def test_direct_status_change_is_refused(self):
        r = make_request()
        r.status = "awaiting_payment"
        with self.assertRaises(StatusChangeNotAllowed):
            r.save()
        self.assertEqual(PlanRequest.objects.get(pk=r.pk).status, "submitted")

    def test_refused_for_instances_loaded_from_db(self):
        make_request()
        r = PlanRequest.objects.get()
        r.status = "closed"
        with self.assertRaises(StatusChangeNotAllowed):
            r.save()

    def test_allowed_inside_state_machine_context(self):
        r = make_request()
        with r.status_change_allowed():
            r.status = "awaiting_payment"
            r.save()
        self.assertEqual(PlanRequest.objects.get(pk=r.pk).status, "awaiting_payment")
        # The window closes again afterwards.
        r.status = "closed"
        with self.assertRaises(StatusChangeNotAllowed):
            r.save()

    def test_refresh_from_db_resyncs_the_guard(self):
        r = make_request()
        PlanRequest.objects.filter(pk=r.pk).update(status="in_progress")
        r.refresh_from_db()
        r.total_price = Decimal("5")
        r.save()  # status unchanged relative to what was loaded: fine

    def test_update_fields_without_status_is_not_blocked(self):
        r = make_request()
        r.status = "closed"
        r.total_price = Decimal("9")
        r.save(update_fields=["total_price"])
        self.assertEqual(PlanRequest.objects.get(pk=r.pk).status, "submitted")


class RequestConstraintTests(PlansTestCase):
    def test_refund_state_requires_cancelled(self):
        self.assertDBRejects(make_request, refund_state="pending")
        make_request(status="cancelled", refund_state="pending")

    def test_completed_refund_needs_reference_and_date(self):
        user = make_user()
        self.assertDBRejects(
            make_request, user, status="cancelled", refund_state="completed"
        )
        self.assertDBRejects(
            make_request, user, status="cancelled", refund_state="completed",
            refund_reference="123456",
        )
        make_request(
            user, status="cancelled", refund_state="completed",
            refund_reference="123456", refunded_at=timezone.now(),
        )

    def test_revisions_used_cannot_exceed_allowance(self):
        user = make_user()
        self.assertDBRejects(make_request, user, free_revisions_allowed=1, free_revisions_used=2)
        make_request(user, free_revisions_allowed=1, free_revisions_used=1)

    def test_total_price_not_negative(self):
        self.assertDBRejects(make_request, total_price=Decimal("-1"))

    def test_parent_survives_deletion_of_original(self):
        user = make_user()
        old = make_request(user)
        new = make_request(user, origin="renewal", parent=old)
        old.delete()
        new.refresh_from_db()
        self.assertIsNone(new.parent)


class ItemTests(PlansTestCase):
    def test_unique_plan_type_per_request(self):
        r = make_request()
        PlanRequestItem.objects.create(request=r, plan_type="training", unit_price=100)
        self.assertDBRejects(
            PlanRequestItem.objects.create, request=r, plan_type="training", unit_price=100
        )

    def test_same_type_allowed_on_other_request(self):
        user = make_user()
        for _ in range(2):
            PlanRequestItem.objects.create(
                request=make_request(user), plan_type="training", unit_price=100
            )

    def test_all_three_types_on_one_request(self):
        r = make_request()
        for t in ("training", "nutrition", "supplement"):
            PlanRequestItem.objects.create(request=r, plan_type=t, unit_price=10)
        self.assertEqual(r.items.count(), 3)


class AttachmentTests(PlansTestCase):
    def make(self, r, kind, upload=None):
        att = PlanRequestAttachment(
            request=r, kind=kind, file=upload or image_upload(), original_name="x"
        )
        att.full_clean()
        att.save()
        return att

    def test_photo_is_stored_privately_as_webp(self):
        r = make_request()
        att = self.make(r, "body_photo", image_upload("me.PNG"))
        self.assertTrue(att.file.name.endswith(".webp"))
        self.assertTrue(att.file.path.startswith(os.path.abspath(self.private_root)))
        self.assertEqual(os.listdir(self.media_root), [])
        self.assertEqual(att.size, os.path.getsize(att.file.path))
        with Image.open(att.file.path) as im:
            self.assertEqual(im.format, "WEBP")
        with self.assertRaises(ValueError):
            att.file.url

    def test_pdf_allowed_only_for_blood_tests(self):
        r = make_request()
        blood = self.make(r, "blood_test", pdf_upload())
        self.assertTrue(blood.file.name.endswith(".pdf"))
        photo = PlanRequestAttachment(request=r, kind="body_photo", file=pdf_upload("x.pdf"))
        with self.assertRaises(ValidationError) as ctx:
            photo.full_clean()
        self.assertIn("file", ctx.exception.message_dict)

    def test_blood_test_accepts_images_too(self):
        self.make(make_request(), "blood_test", image_upload("scan.jpg", "JPEG"))

    def test_rejects_other_file_types(self):
        att = PlanRequestAttachment(
            request=make_request(), kind="blood_test",
            file=SimpleUploadedFile("evil.exe", b"MZ..."),
        )
        with self.assertRaises(ValidationError):
            att.full_clean()

    def test_limits_are_4_photos_and_3_blood_tests(self):
        self.assertEqual(ATTACHMENT_LIMITS["body_photo"], 4)
        self.assertEqual(ATTACHMENT_LIMITS["blood_test"], 3)
        r = make_request()
        for _ in range(4):
            self.make(r, "body_photo")
        with self.assertRaises(ValidationError):
            PlanRequestAttachment(request=r, kind="body_photo", file=image_upload()).full_clean()
        for _ in range(3):
            self.make(r, "blood_test", pdf_upload())
        with self.assertRaises(ValidationError):
            PlanRequestAttachment(request=r, kind="blood_test", file=pdf_upload()).full_clean()

    def test_limits_are_per_request(self):
        user = make_user()
        for _ in range(2):
            r = make_request(user)
            for _ in range(4):
                self.make(r, "body_photo")

    def test_purged_files_do_not_count(self):
        r = make_request()
        atts = [self.make(r, "body_photo") for _ in range(4)]
        atts[0].purged_at = timezone.now()
        atts[0].save()
        self.make(r, "body_photo")

    def test_blank_after_purge_is_valid(self):
        r = make_request()
        att = self.make(r, "body_photo")
        att.file.delete(save=False)
        att.purged_at = timezone.now()
        att.save()
        att.full_clean()


class ReceiptTests(PlansTestCase):
    def make(self, r, **kw):
        return PaymentReceipt.objects.create(
            request=r, image=image_upload("r.jpg", "JPEG"),
            expected_amount=Decimal("1500000"), **kw
        )

    def test_receipt_is_private_webp(self):
        rc = self.make(make_request())
        self.assertTrue(rc.image.name.endswith(".webp"))
        self.assertTrue(rc.image.path.startswith(os.path.abspath(self.private_root)))
        self.assertEqual(os.listdir(self.media_root), [])
        self.assertEqual(rc.status, "pending")
        with self.assertRaises(ValueError):
            rc.image.url

    def test_field_settings(self):
        field = PaymentReceipt._meta.get_field("image")
        self.assertEqual(field.quality, 90)
        self.assertFalse(field.delete_replaced)

    def test_replaced_receipt_file_is_kept(self):
        rc = self.make(make_request())
        old_path = rc.image.path
        rc.image = image_upload("second.png")
        rc.save()
        self.assertTrue(os.path.exists(old_path))

    def test_size_limit(self):
        big = SimpleUploadedFile("a.png", b"x" * (5 * 1024 * 1024 + 1))
        with self.assertRaises(ValidationError):
            validate_receipt_size(big)

    def test_only_one_pending_receipt(self):
        r = make_request()
        self.make(r)
        self.assertDBRejects(self.make, r)

    def test_new_pending_allowed_after_rejection(self):
        r = make_request()
        first = self.make(r)
        first.status = "rejected"
        first.save()
        self.make(r)

    def test_only_one_approved_receipt(self):
        r = make_request()
        first = self.make(r)
        first.status = "approved"
        first.save()
        second = self.make(r)
        second.status = "approved"
        self.assertDBRejects(second.save)


class StatusLogAndNotificationTests(PlansTestCase):
    def test_log_rows_are_immutable(self):
        r = make_request()
        log = PlanStatusLog.objects.create(
            request=r, from_status="", to_status="submitted", actor_role="system"
        )
        log.note = "tamper"
        with self.assertRaises(PermissionError):
            log.save()
        with self.assertRaises(PermissionError):
            log.delete()
        self.assertEqual(PlanStatusLog.objects.get(pk=log.pk).note, "")

    def test_logs_go_away_with_their_request(self):
        r = make_request()
        PlanStatusLog.objects.create(request=r, to_status="submitted", actor_role="system")
        r.delete()
        self.assertEqual(PlanStatusLog.objects.count(), 0)

    def test_log_ordering_and_defaults(self):
        r = make_request()
        a = PlanStatusLog.objects.create(request=r, to_status="a", actor_role="system")
        b = PlanStatusLog.objects.create(request=r, to_status="b", actor_role="admin")
        self.assertEqual(list(r.status_logs.all()), [a, b])
        self.assertFalse(a.is_forced)
        self.assertEqual(a.meta, {})

    def test_notification_defaults(self):
        n = PlanNotification.objects.create(
            request=make_request(), event="payment_instructions",
            to_email="c@example.invalid", subject="s",
        )
        self.assertEqual((n.status, n.attempts), ("pending", 0))
        self.assertIsNone(n.sent_at)
