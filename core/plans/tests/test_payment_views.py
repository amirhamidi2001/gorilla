import os
from datetime import timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from plans.models import PaymentReceipt, PlanNotification, PlanRequest, PlanStatusLog
from plans.services import payments
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import MINIMAL_PDF, PlansTestCase, image_upload, pdf_upload

CARD = "۶۰۳۷ ۹۹۱۱ ۱۱۱۱ ۲۲۲۲"


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


class PaymentBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.user = make_customer()
        self.client.force_login(self.user)

    def awaiting_payment(self):
        return make_request("awaiting_payment", user=self.user)

    def detail(self, req, **kw):
        return self.client.get(reverse("plans:request_detail", args=[req.pk]), **kw)

    def upload(self, req, file=None, follow=True, **data):
        file = file if file is not None else image_upload("slip.png")
        payload = {**data}
        if file is not False:
            payload["image"] = file
        return self.client.post(reverse("plans:receipt_upload", args=[req.pk]), payload, follow=follow)

    def stored_files(self):
        return [os.path.join(d, f) for d, _s, fs in os.walk(self.private_root) for f in fs]


class PaymentPanelTests(PaymentBase):
    def test_panel_shows_locked_amount_card_holder_time_left_and_upload_form(self):
        req = self.awaiting_payment()
        response = self.detail(req)
        self.assertTrue(response.context["payment_open"])
        for text in ("پرداخت کارت‌به‌کارت", "۱,۰۰۰,۰۰۰", CARD, "صاحب کارت آزمایشی",
                     "باقی‌مانده", "ساعت", "بارگذاری رسید پرداخت", 'name="image"', 'name="tracking_code"'):
            self.assertContains(response, text)
        self.assertContains(response, reverse("plans:receipt_upload", args=[req.pk]))
        self.assertContains(response, 'enctype="multipart/form-data"')

    def test_remaining_time_is_computed_from_the_deadline(self):
        req = self.awaiting_payment()
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() + timedelta(hours=5, minutes=30, seconds=20))
        self.assertContains(self.detail(req), "۵ ساعت و ۳۰ دقیقه")
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() + timedelta(minutes=12, seconds=20))
        self.assertContains(self.detail(req), "۱۲ دقیقه")

    def test_amount_shown_is_the_locked_one(self):
        req = self.awaiting_payment()
        from plans.models import PlanPrice

        PlanPrice.objects.filter(plan_type="training").update(base_price=7_000_000)
        response = self.detail(req)
        self.assertContains(response, "۱,۰۰۰,۰۰۰")
        self.assertNotContains(response, "۷,۰۰۰,۰۰۰")

    def test_panel_is_visible_only_in_awaiting_payment(self):
        for status in ("submitted", "awaiting_verification", "in_progress", "delivered",
                       "revision_requested", "closed", "cancelled"):
            with self.subTest(status=status):
                req = make_request(status, user=self.user)
                response = self.detail(req)
                self.assertFalse(response.context["payment_open"])
                self.assertNotContains(response, "payment-panel")
                self.assertNotContains(response, CARD)
                self.assertNotContains(response, 'name="image"')
                self.assertNotContains(response, reverse("plans:receipt_upload", args=[req.pk]))

    def test_expired_window_hides_card_and_form(self):
        req = self.awaiting_payment()
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() - timedelta(minutes=1))
        response = self.detail(req)
        self.assertTrue(response.context["payment_expired"])
        self.assertContains(response, "مهلت پرداخت این درخواست به پایان رسیده است")
        self.assertNotContains(response, CARD)
        self.assertNotContains(response, 'name="image"')

    def test_unconfigured_payment_details_hide_the_panel(self):
        req = self.awaiting_payment()
        configure_plans(payment_card_holder="")
        self.assertNotContains(self.detail(req), CARD)

    def test_awaiting_verification_page(self):
        req = make_request("awaiting_verification", user=self.user)
        receipt = req.receipts.get()
        response = self.detail(req)
        self.assertContains(response, "در انتظار بررسی است")
        self.assertContains(response, reverse("plans:receipt_file", args=[req.pk, receipt.pk]))
        self.assertNotContains(response, CARD)

    def test_in_progress_page_shows_the_due_date(self):
        req = make_request("in_progress", user=self.user)
        response = self.detail(req)
        self.assertContains(response, "پرداخت شما تأیید شد")
        self.assertContains(response, "موعد تحویل")

    def test_cancel_button_only_before_payment(self):
        for status, shown in (("awaiting_payment", True), ("awaiting_verification", False), ("in_progress", False)):
            req = make_request(status, user=self.user)
            self.assertEqual("لغو درخواست" in self.detail(req).content.decode(), shown, status)


class ReceiptUploadTests(PaymentBase):
    def test_success(self):
        configure_plans(notify_emails="coach@example.invalid")
        req = self.awaiting_payment()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.upload(req, tracking_code=" ۱۲۳۴۵۶ ")
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_verification")
        receipt = req.receipts.get()
        self.assertEqual((receipt.status, receipt.tracking_code, receipt.expected_amount), ("pending", "123456", Decimal("1000000")))
        self.assertTrue(receipt.image.name.endswith(".webp"))
        self.assertTrue(receipt.image.path.startswith(os.path.abspath(self.private_root)))
        self.assertEqual(os.listdir(self.media_root), [])
        self.assertTrue(any("رسید پرداخت ثبت شد" in m for m in messages_of(response)))
        self.assertContains(response, "در انتظار بررسی است")
        self.assertNotContains(response, CARD)  # panel closes once paid
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="awaiting_verification", actor=self.user).count(), 1)
        self.assertEqual(list(PlanNotification.objects.filter(request=req).values_list("event", flat=True)), ["receipt_received_admin"])

    def test_tracking_code_is_optional(self):
        req = self.awaiting_payment()
        self.upload(req)
        self.assertEqual(req.receipts.get().tracking_code, "")

    def test_missing_file(self):
        req = self.awaiting_payment()
        response = self.upload(req, file=False)
        self.assertTrue(any("تصویر رسید" in m for m in messages_of(response)))
        self.assert_unchanged(req)

    def test_invalid_files_are_rejected_without_side_effects(self):
        req = self.awaiting_payment()
        cases = {
            "pdf": pdf_upload("receipt.pdf"),
            "disguised pdf": SimpleUploadedFile("receipt.jpg", MINIMAL_PDF),
            "exe": SimpleUploadedFile("x.exe", b"MZ"),
            "corrupt": SimpleUploadedFile("broken.png", b"\x89PNG not an image"),
            "text": SimpleUploadedFile("note.txt", b"hello"),
            "oversize": SimpleUploadedFile("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024 + 10)),
        }
        for name, upload in cases.items():
            with self.subTest(name=name):
                response = self.upload(req, file=upload)
                self.assertTrue(messages_of(response))
                self.assert_unchanged(req)

    def assert_unchanged(self, req):
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")
        self.assertEqual(PaymentReceipt.objects.count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_expired_window_is_refused(self):
        req = self.awaiting_payment()
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() - timedelta(seconds=5))
        response = self.upload(req)
        self.assertTrue(any("مهلت پرداخت" in m for m in messages_of(response)))
        self.assert_unchanged(req)

    def test_expired_upload_is_refused_before_the_image_is_even_processed(self):
        from unittest import mock

        req = self.awaiting_payment()
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() - timedelta(seconds=5))
        with mock.patch.object(PaymentReceipt, "save") as save, mock.patch.object(PaymentReceipt, "full_clean") as clean:
            self.upload(req)
        save.assert_not_called()
        clean.assert_not_called()

    def test_wrong_status_is_refused(self):
        for status in ("submitted", "awaiting_verification", "in_progress", "cancelled"):
            req = make_request(status, user=self.user)
            before = PaymentReceipt.objects.count()
            response = self.upload(req)
            self.assertTrue(any("پرداختی انتظار نمی‌رود" in m for m in messages_of(response)), status)
            self.assertEqual(PaymentReceipt.objects.count(), before)
            self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, status)

    def test_double_upload_creates_one_receipt(self):
        req = self.awaiting_payment()
        self.upload(req)
        response = self.upload(req)
        self.assertTrue(any("پرداختی انتظار نمی‌رود" in m for m in messages_of(response)))
        self.assertEqual(req.receipts.count(), 1)
        self.assertEqual(len(self.stored_files()), 1)

    def test_other_users_request_is_404_and_untouched(self):
        other = make_request("awaiting_payment", user=make_customer())
        response = self.upload(other, follow=False)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(PaymentReceipt.objects.count(), 0)
        self.assertEqual(PlanRequest.objects.get(pk=other.pk).status, "awaiting_payment")

    def test_anonymous_is_redirected(self):
        req = self.awaiting_payment()
        self.client.logout()
        response = self.upload(req, follow=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])
        self.assertEqual(PaymentReceipt.objects.count(), 0)

    def test_get_is_not_allowed(self):
        req = self.awaiting_payment()
        self.assertEqual(self.client.get(reverse("plans:receipt_upload", args=[req.pk])).status_code, 405)


class RejectAndReuploadTests(PaymentBase):
    def test_customer_sees_the_reason_and_can_upload_again(self):
        req = self.awaiting_payment()
        self.upload(req, tracking_code="111")
        old_deadline = PlanRequest.objects.get(pk=req.pk).payment_deadline
        payments.reject(req, actor=make_staff("verify_payment"), reason="مبلغ رسید اشتباه است")
        response = self.detail(req)
        self.assertContains(response, "پرداخت شما تأیید نشد")
        self.assertContains(response, "مبلغ رسید اشتباه است")
        self.assertContains(response, 'name="image"')
        self.assertContains(response, CARD)
        req.refresh_from_db()
        self.assertGreater(req.payment_deadline, old_deadline)  # window reopened

        self.upload(req, file=image_upload("slip2.png"), tracking_code="222")
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_verification")
        self.assertEqual(sorted(req.receipts.values_list("status", "tracking_code")), [("pending", "222"), ("rejected", "111")])
        # the old rejection message is gone once the customer has re-submitted
        self.assertNotContains(self.detail(req), "مبلغ رسید اشتباه است")

    def test_reupload_after_the_new_deadline_is_refused(self):
        req = self.awaiting_payment()
        self.upload(req)
        payments.reject(req, actor=make_staff("verify_payment"), reason="x")
        PlanRequest.objects.filter(pk=req.pk).update(payment_deadline=timezone.now() - timedelta(seconds=1))
        response = self.upload(req)
        self.assertTrue(any("مهلت پرداخت" in m for m in messages_of(response)))
        self.assertEqual(req.receipts.count(), 1)


class ReceiptFileViewTests(PaymentBase):
    def setUp(self):
        super().setUp()
        self.req = make_request("awaiting_verification", user=self.user)
        self.receipt = self.req.receipts.get()
        self.url = reverse("plans:receipt_file", args=[self.req.pk, self.receipt.pk])

    def test_owner_can_view_with_safe_headers(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/webp")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn(f"receipt-{self.receipt.pk}.webp", response["Content-Disposition"])

    def test_stranger_gets_404(self):
        self.client.force_login(make_customer())
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_anonymous_is_redirected(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_staff_need_a_receipt_permission(self):
        self.client.force_login(make_staff("view_planrequest"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        for perm in ("view_paymentreceipt", "verify_payment"):
            self.client.force_login(make_staff(perm))
            self.assertEqual(self.client.get(self.url).status_code, 200, perm)

    def test_receipt_of_another_request_id_is_404(self):
        other = make_request("submitted", user=self.user)
        self.assertEqual(self.client.get(reverse("plans:receipt_file", args=[other.pk, self.receipt.pk])).status_code, 404)

    def test_no_public_url_for_receipts(self):
        with self.assertRaises(ValueError):
            self.receipt.image.url
