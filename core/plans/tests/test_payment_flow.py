"""End-to-end through the real views: customer pages and admin panel."""

import os
from datetime import datetime
from decimal import Decimal
from unittest import mock

from django.test import Client
from django.urls import reverse

from plans.models import ClientProfile, PlanRequest, PlanStatusLog
from plans.tests.factories import configure_plans, make_customer, make_staff
from plans.tests.helpers import PlansTestCase, image_upload
from plans.utils.business_days import TEHRAN
from plans.utils.jalali import format_jalali

CARD = "۶۰۳۷ ۹۹۱۱ ۱۱۱۱ ۲۲۲۲"
SATURDAY = datetime(2026, 12, 12, 9, 0, tzinfo=TEHRAN)
TUESDAY = datetime(2026, 12, 8, 15, 0, tzinfo=TEHRAN)


def freeze_state_machine(moment):
    """Pin 'now' inside the state machine only (sessions etc. keep the real clock)."""
    fake = mock.MagicMock()
    fake.now.return_value = moment
    return mock.patch("plans.services.state_machine.timezone", fake)


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


class FullFlowTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(notify_emails="coach@example.invalid")
        self.user = make_customer(complete=False)
        from accounts.models import Profile

        Profile.objects.filter(user=self.user).update(first_name="علی", last_name="رضایی", phone_number="09123456789")
        self.customer = Client()
        self.customer.force_login(self.user)
        self.admin = Client()
        self.admin.force_login(make_staff("verify_payment", "view_planrequest"))

    # -- steps -------------------------------------------------------------------------------

    def submit_request(self):
        response = self.customer.post(reverse("plans:request_new"), {
            "plan_types": ["training", "nutrition"], "height_cm": "180", "weight_kg": "80.5",
            "birth_date": format_jalali(datetime(1995, 6, 15).date()), "sex": "male",
            "training_experience": "beginner", "goal": "muscle_gain", "medical_conditions": "ندارم",
        })
        self.assertEqual(response.status_code, 302)
        return PlanRequest.objects.get(user=self.user)

    def pay(self, req, tracking="998877"):
        response = self.customer.post(
            reverse("plans:receipt_upload", args=[req.pk]),
            {"image": image_upload("slip.png"), "tracking_code": tracking}, follow=True,
        )
        return response

    def admin_post(self, name, req, moment=None, **data):
        url = reverse(name, args=[req.pk])
        if moment is None:
            return self.admin.post(url, data, follow=True)
        with freeze_state_machine(moment):
            return self.admin.post(url, data, follow=True)

    def statuses(self, req):
        return list(PlanStatusLog.objects.filter(request=req).values_list("to_status", flat=True))

    # -- tests ------------------------------------------------------------------------------------

    def test_submit_pay_receipt_approve(self):
        req = self.submit_request()
        self.assertEqual(req.status, "submitted")

        # the card number stays hidden until the customer passes the gate
        detail = self.customer.get(reverse("plans:request_detail", args=[req.pk]))
        self.assertNotContains(detail, CARD)

        response = self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"}, follow=True)
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")
        self.assertContains(response, CARD)
        self.assertEqual(req.total_price, Decimal("1700000"))

        response = self.pay(req)
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_verification")
        self.assertContains(response, "در انتظار بررسی است")

        # admin sees it in the queue, opens it and approves (Saturday -> due Tuesday)
        queue = self.admin.get(reverse("admin_panel:plan_receipt_queue"))
        self.assertEqual([r.pk for r in queue.context["plan_requests"]], [req.pk])
        detail = self.admin.get(reverse("admin_panel:plan_request_detail", args=[req.pk]))
        self.assertContains(detail, "۹۹۸۸۷۷")
        self.admin_post("admin_panel:plan_payment_approve", req, SATURDAY)
        req.refresh_from_db()
        self.assertEqual(req.status, "in_progress")
        self.assertEqual(req.payment_verified_at, SATURDAY)
        self.assertEqual(req.due_at, datetime(2026, 12, 15, 23, 59, 59, tzinfo=TEHRAN))
        self.assertEqual(req.versions.get().status, "draft")
        self.assertEqual(self.statuses(req), ["submitted", "awaiting_payment", "awaiting_verification", "in_progress"])

        # the customer sees the verified payment and the promised delivery date
        page = self.customer.get(reverse("plans:request_detail", args=[req.pk]))
        self.assertContains(page, "پرداخت شما تأیید شد")
        self.assertContains(page, "موعد تحویل")
        self.assertNotContains(page, CARD)
        self.assertEqual(os.listdir(self.media_root), [])

    def test_due_date_when_verified_on_a_tuesday_is_sunday(self):
        req = self.submit_request()
        self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        self.pay(req)
        self.admin_post("admin_panel:plan_payment_approve", req, TUESDAY)
        req.refresh_from_db()
        self.assertEqual(req.due_at, datetime(2026, 12, 13, 23, 59, 59, tzinfo=TEHRAN))

    def test_reject_then_reupload_then_approve(self):
        req = self.submit_request()
        self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        self.pay(req, tracking="111")

        self.admin_post("admin_panel:plan_payment_reject", req, reason="مبلغ واریزی با مبلغ درخواست یکی نیست")
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")

        page = self.customer.get(reverse("plans:request_detail", args=[req.pk]))
        self.assertContains(page, "مبلغ واریزی با مبلغ درخواست یکی نیست")
        self.assertContains(page, CARD)
        self.assertContains(page, 'name="image"')

        self.pay(req, tracking="222")
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_verification")
        self.assertEqual(sorted(req.receipts.values_list("status", "tracking_code")), [("pending", "222"), ("rejected", "111")])

        self.admin_post("admin_panel:plan_payment_approve", req, TUESDAY)
        req.refresh_from_db()
        self.assertEqual(req.status, "in_progress")
        self.assertEqual(sorted(req.receipts.values_list("status", flat=True)), ["approved", "rejected"])
        self.assertEqual(req.due_at, datetime(2026, 12, 13, 23, 59, 59, tzinfo=TEHRAN))
        self.assertEqual(self.statuses(req), [
            "submitted", "awaiting_payment", "awaiting_verification", "awaiting_payment",
            "awaiting_verification", "in_progress",
        ])

    def test_customer_cannot_cancel_after_payment_at_any_later_step(self):
        req = self.submit_request()
        self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        self.pay(req)
        for expected in ("awaiting_verification", "in_progress"):
            req.refresh_from_db()
            self.assertEqual(req.status, expected)
            page = self.customer.get(reverse("plans:request_detail", args=[req.pk]))
            self.assertNotContains(page, "لغو درخواست")
            response = self.customer.post(reverse("plans:request_cancel", args=[req.pk]), follow=True)
            self.assertTrue(any("قابل لغو نیست" in m for m in messages_of(response)))
            req.refresh_from_db()
            self.assertEqual(req.status, expected)
            if expected == "awaiting_verification":
                self.admin_post("admin_panel:plan_payment_approve", req)

    def test_customer_can_cancel_before_paying_and_the_slot_is_released(self):
        configure_plans(max_concurrent=1)
        req = self.submit_request()
        self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        from plans.services import capacity

        self.assertEqual(capacity.used_slots(), 1)
        self.customer.post(reverse("plans:request_cancel", args=[req.pk]))
        req.refresh_from_db()
        self.assertEqual((req.status, req.refund_state), ("cancelled", "none"))
        self.assertEqual(capacity.used_slots(), 0)

    def test_review_endpoints_reject_the_customer(self):
        req = self.submit_request()
        self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        self.pay(req)
        for name in ("admin_panel:plan_payment_approve", "admin_panel:plan_payment_reject"):
            response = self.customer.post(reverse(name, args=[req.pk]), {"reason": "x"})
            self.assertEqual(response.status_code, 403)
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_verification")

    def test_profile_snapshot_is_kept_through_the_whole_flow(self):
        req = self.submit_request()
        self.customer.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        ClientProfile.objects.filter(user=self.user).update(height_cm=150)
        self.pay(req)
        self.admin_post("admin_panel:plan_payment_approve", req)
        req.refresh_from_db()
        self.assertEqual(req.profile_snapshot["height_cm"], 180)
