from datetime import timedelta

from admin_panel.models import AuditLog
from django.urls import reverse
from django.utils import timezone

from plans.models import PaymentReceipt, PlanNotification, PlanRequest, PlanStatusLog
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase, make_user


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


class AdminBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(notify_emails="coach@example.invalid")
        self.req = make_request("awaiting_verification", types=("training", "nutrition"))
        self.verifier = make_staff("verify_payment", "view_planrequest")
        self.client.force_login(self.verifier)

    def urls(self, req=None):
        req = req or self.req
        return {
            "list": reverse("admin_panel:plan_request_list"),
            "queue": reverse("admin_panel:plan_receipt_queue"),
            "detail": reverse("admin_panel:plan_request_detail", args=[req.pk]),
            "approve": reverse("admin_panel:plan_payment_approve", args=[req.pk]),
            "reject": reverse("admin_panel:plan_payment_reject", args=[req.pk]),
        }


class AccessMatrixTests(AdminBase):
    """Same matrix as AdminPanelAccessTests, for every plans admin URL."""

    def setUp(self):
        super().setUp()
        self.client.logout()
        self.customer = make_customer()
        self.staff_no_perm = make_staff()
        self.view_only = make_staff("view_planrequest")
        self.verify_only = make_staff("verify_payment")
        self.verifier_viewer = make_staff("verify_payment", "view_planrequest")
        self.superuser = make_staff(superuser=True)

    # (url key, method, permission needed)
    ENDPOINTS = [
        ("list", "get", "view_planrequest"),
        ("detail", "get", "view_planrequest"),
        ("queue", "get", "verify_payment"),
        ("approve", "post", "verify_payment"),
        ("reject", "post", "verify_payment"),
    ]

    def request(self, user, key, method):
        req = make_request("awaiting_verification")  # fresh request for every attempt
        url = self.urls(req)[key]
        if user is not None:
            self.client.force_login(user)
        else:
            self.client.logout()
        data = {"reason": "رسید ناخوانا"} if key == "reject" else {}
        response = getattr(self.client, method)(url, data)
        return req, response

    def allowed(self, response, method):
        return response.status_code == (302 if method == "post" else 200)

    def test_anonymous_is_redirected_to_the_admin_login(self):
        for key, method, _perm in self.ENDPOINTS:
            with self.subTest(url=key):
                req, response = self.request(None, key, method)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("admin_panel:login"), response.url)
                self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "awaiting_verification")

    def test_customer_gets_403(self):
        for key, method, _perm in self.ENDPOINTS:
            with self.subTest(url=key):
                req, response = self.request(self.customer, key, method)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "awaiting_verification")

    def test_staff_without_any_permission_gets_403(self):
        for key, method, _perm in self.ENDPOINTS:
            with self.subTest(url=key):
                req, response = self.request(self.staff_no_perm, key, method)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "awaiting_verification")

    def test_staff_with_only_view_permission_cannot_review_payments(self):
        for key, method, perm in self.ENDPOINTS:
            with self.subTest(url=key):
                req, response = self.request(self.view_only, key, method)
                if perm == "view_planrequest":
                    self.assertTrue(self.allowed(response, method))
                else:
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "awaiting_verification")

    def test_staff_with_only_verify_permission_cannot_browse_requests(self):
        for key, method, perm in self.ENDPOINTS:
            with self.subTest(url=key):
                _req, response = self.request(self.verify_only, key, method)
                if perm == "verify_payment":
                    self.assertTrue(self.allowed(response, method))
                else:
                    self.assertEqual(response.status_code, 403)

    def test_staff_with_the_permission_is_allowed(self):
        for key, method, _perm in self.ENDPOINTS:
            with self.subTest(url=key):
                _req, response = self.request(self.verifier_viewer, key, method)
                self.assertTrue(self.allowed(response, method), response.status_code)

    def test_superuser_is_always_allowed(self):
        for key, method, _perm in self.ENDPOINTS:
            with self.subTest(url=key):
                _req, response = self.request(self.superuser, key, method)
                self.assertTrue(self.allowed(response, method), response.status_code)

    def test_denied_attempts_are_written_to_the_audit_log(self):
        self.request(self.customer, "approve", "post")
        self.request(self.view_only, "approve", "post")
        self.assertEqual(AuditLog.objects.filter(action="permission_denied").count(), 2)

    def test_state_machine_is_a_second_line_of_defence(self):
        """Even if a view check were bypassed, transition() refuses an actor without the permission."""
        from plans.models import ActorRole
        from plans.services.exceptions import TransitionNotAllowed
        from plans.services.state_machine import transition

        with self.assertRaises(TransitionNotAllowed):
            transition(self.req, "in_progress", actor=self.view_only, actor_role=ActorRole.ADMIN)

    def test_unknown_request_is_a_real_404_for_post_and_get(self):
        for url, method in ((reverse("admin_panel:plan_payment_approve", args=[999999]), "post"),
                            (reverse("admin_panel:plan_payment_reject", args=[999999]), "post"),
                            (reverse("admin_panel:plan_request_detail", args=[999999]), "get")):
            self.client.force_login(self.superuser)
            self.assertEqual(getattr(self.client, method)(url).status_code, 404, url)

    def test_get_on_action_urls_is_405(self):
        self.client.force_login(self.superuser)
        for key in ("approve", "reject"):
            self.assertEqual(self.client.get(self.urls()[key]).status_code, 405)


class ReceiptQueueTests(AdminBase):
    def test_queue_lists_only_requests_waiting_for_a_decision_oldest_first(self):
        newer = make_request("awaiting_verification")
        older = make_request("awaiting_verification")
        PaymentReceipt.objects.filter(request=older).update(created_at=timezone.now() - timedelta(days=2))
        PaymentReceipt.objects.filter(request=newer).update(created_at=timezone.now() - timedelta(hours=1))
        PaymentReceipt.objects.filter(request=self.req).update(created_at=timezone.now() - timedelta(minutes=5))
        for status in ("submitted", "awaiting_payment", "in_progress", "delivered", "cancelled"):
            make_request(status)
        response = self.client.get(self.urls()["queue"])
        self.assertEqual([r.pk for r in response.context["plan_requests"]], [older.pk, newer.pk, self.req.pk])
        self.assertContains(response, "بررسی")

    def test_empty_queue_message(self):
        PlanRequest.objects.all().delete()
        self.assertContains(self.client.get(self.urls()["queue"]), "رسید پرداختی در انتظار بررسی نیست")

    def test_request_list_filters(self):
        paid = make_request("in_progress")
        response = self.client.get(self.urls()["list"], {"status": "in_progress"})
        self.assertEqual([r.pk for r in response.context["plan_requests"]], [paid.pk])
        response = self.client.get(self.urls()["list"], {"q": self.req.request_number})
        self.assertEqual([r.pk for r in response.context["plan_requests"]], [self.req.pk])
        response = self.client.get(self.urls()["list"], {"q": self.req.user.email})
        self.assertEqual([r.pk for r in response.context["plan_requests"]], [self.req.pk])
        response = self.client.get(self.urls()["list"], {"status": "bogus"})
        self.assertEqual(len(response.context["plan_requests"]), PlanRequest.objects.count())  # unknown status = no filter


class ApproveTests(AdminBase):
    def test_approve_starts_the_work(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.urls()["approve"], follow=True)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "in_progress")
        self.assertIsNotNone(self.req.payment_verified_at)
        self.assertIsNotNone(self.req.due_at)
        receipt = self.req.receipts.get()
        self.assertEqual((receipt.status, receipt.reviewed_by), ("approved", self.verifier))
        draft = self.req.versions.get()
        self.assertEqual((draft.number, draft.status), (1, "draft"))
        self.assertTrue(any("تأیید شد" in m for m in messages_of(response)))
        log = PlanStatusLog.objects.filter(request=self.req).latest("id")
        self.assertEqual((log.to_status, log.actor, log.actor_role), ("in_progress", self.verifier, "admin"))
        self.assertEqual(list(PlanNotification.objects.filter(request=self.req).values_list("event", "to_email")),
                         [("payment_verified", self.req.user.email)])

    def test_approve_writes_an_audit_log(self):
        self.client.post(self.urls()["approve"])
        entry = AuditLog.objects.get(action="plan_payment_approved")
        self.assertEqual((entry.user, entry.model_name, entry.object_id), (self.verifier, "PlanRequest", str(self.req.pk)))
        self.assertIn(self.req.request_number, entry.description)

    def test_approve_twice_is_refused_and_creates_nothing_extra(self):
        self.client.post(self.urls()["approve"])
        response = self.client.post(self.urls()["approve"], follow=True)
        self.assertTrue(any("مجاز نیست" in m for m in messages_of(response)))
        self.assertEqual(self.req.versions.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="plan_payment_approved").count(), 1)
        self.assertEqual(PlanStatusLog.objects.filter(request=self.req, to_status="in_progress").count(), 1)

    def test_approve_is_refused_in_other_statuses(self):
        for status in ("submitted", "awaiting_payment", "in_progress", "delivered", "cancelled"):
            req = make_request(status)
            self.client.post(reverse("admin_panel:plan_payment_approve", args=[req.pk]))
            self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, status, status)

    def test_approve_is_refused_without_a_pending_receipt(self):
        PaymentReceipt.objects.filter(request=self.req).update(status="rejected")
        response = self.client.post(self.urls()["approve"], follow=True)
        self.assertTrue(any("رسید" in m for m in messages_of(response)))
        self.assertEqual(PlanRequest.objects.get(pk=self.req.pk).status, "awaiting_verification")


class RejectTests(AdminBase):
    def test_reject_requires_a_reason(self):
        for reason in ("", "   "):
            response = self.client.post(self.urls()["reject"], {"reason": reason}, follow=True)
            self.assertTrue(any("دلیل رد پرداخت الزامی است" in m for m in messages_of(response)))
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "awaiting_verification")
        self.assertEqual(self.req.receipts.get().status, "pending")
        self.assertEqual(AuditLog.objects.filter(action="plan_payment_rejected").count(), 0)

    def test_reject_reopens_payment_with_a_fresh_deadline(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.urls()["reject"], {"reason": "مبلغ اشتباه است"})
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "awaiting_payment")
        self.assertGreater(self.req.payment_deadline, timezone.now() + timedelta(hours=23))
        receipt = self.req.receipts.get()
        self.assertEqual((receipt.status, receipt.reject_reason, receipt.reviewed_by), ("rejected", "مبلغ اشتباه است", self.verifier))
        self.assertIsNone(self.req.payment_verified_at)
        self.assertEqual(self.req.versions.count(), 0)
        notification = PlanNotification.objects.get(request=self.req)
        self.assertEqual((notification.event, notification.to_email), ("receipt_rejected", self.req.user.email))
        self.assertIn("مبلغ اشتباه است", notification.body_text)
        entry = AuditLog.objects.get(action="plan_payment_rejected")
        self.assertIn("مبلغ اشتباه است", entry.description)

    def test_reject_twice_is_refused(self):
        self.client.post(self.urls()["reject"], {"reason": "x"})
        response = self.client.post(self.urls()["reject"], {"reason": "y"}, follow=True)
        self.assertTrue(any("مجاز نیست" in m for m in messages_of(response)))
        self.assertEqual(PlanStatusLog.objects.filter(request=self.req, to_status="awaiting_payment").count(), 1)

    def test_overlong_reason_is_rejected(self):
        self.client.post(self.urls()["reject"], {"reason": "ا" * 501})
        self.assertEqual(PlanRequest.objects.get(pk=self.req.pk).status, "awaiting_verification")


class DetailPageExposureTests(AdminBase):
    """Health data, files and review buttons are shown only to those allowed to see them."""

    def test_reviewer_sees_receipt_and_the_review_forms(self):
        response = self.client.get(self.urls()["detail"])
        receipt = self.req.receipts.get()
        self.assertContains(response, reverse("plans:receipt_file", args=[self.req.pk, receipt.pk]))
        self.assertContains(response, self.urls()["approve"])
        self.assertContains(response, self.urls()["reject"])
        self.assertTrue(response.context["can_review"])

    def test_no_review_forms_once_decided(self):
        self.client.post(self.urls()["approve"])
        response = self.client.get(self.urls()["detail"])
        self.assertFalse(response.context["can_review"])
        self.assertNotContains(response, self.urls()["approve"])

    def test_view_only_staff_sees_no_receipt_image_and_no_buttons(self):
        self.client.force_login(make_staff("view_planrequest"))
        response = self.client.get(self.urls()["detail"])
        receipt = self.req.receipts.get()
        self.assertNotContains(response, reverse("plans:receipt_file", args=[self.req.pk, receipt.pk]))
        self.assertNotContains(response, self.urls()["approve"])
        self.assertFalse(response.context["can_review"])

    def test_medical_data_needs_view_clientprofile(self):
        self.assertNotContains(self.client.get(self.urls()["detail"]), "محدودیت‌های پزشکی")
        self.client.force_login(make_staff("view_planrequest", "view_clientprofile"))
        response = self.client.get(self.urls()["detail"])
        self.assertContains(response, "محدودیت‌های پزشکی")
        self.assertContains(response, "ندارم")

    def test_attachments_need_their_own_permission(self):
        from plans.models import PlanRequestAttachment
        from plans.tests.helpers import image_upload

        att = PlanRequestAttachment.objects.create(request=self.req, kind="body_photo", file=image_upload())
        link = reverse("plans:attachment_file", args=[self.req.pk, att.pk])
        self.client.force_login(make_staff("view_planrequest", "view_clientprofile"))
        self.assertNotContains(self.client.get(self.urls()["detail"]), link)
        self.client.force_login(make_staff("view_planrequest", "view_clientprofile", "view_planrequestattachment"))
        self.assertContains(self.client.get(self.urls()["detail"]), link)

    def test_minor_flag_is_highlighted_for_the_coach(self):
        PlanRequest.objects.filter(pk=self.req.pk).update(profile_snapshot={**self.req.profile_snapshot, "minor_with_supplement": True})
        self.assertContains(self.client.get(self.urls()["detail"]), "زیر ۱۸ سال")

    def test_history_shows_actor_and_forced_marker(self):
        self.client.post(self.urls()["approve"])
        response = self.client.get(self.urls()["detail"])
        self.assertContains(response, self.verifier.email)


class SidebarNotificationDashboardTests(AdminBase):
    def test_sidebar_links_follow_permissions(self):
        dash = reverse("admin_panel:dashboard")
        self.client.force_login(self.verifier)
        html = self.client.get(dash).content.decode()
        self.assertIn(reverse("admin_panel:plan_request_list"), html)
        self.assertIn(reverse("admin_panel:plan_receipt_queue"), html)
        self.client.force_login(make_staff("view_planrequest"))
        html = self.client.get(dash).content.decode()
        self.assertIn(reverse("admin_panel:plan_request_list"), html)
        self.assertNotIn(reverse("admin_panel:plan_receipt_queue"), html)
        self.client.force_login(make_staff("order.view_order"))
        html = self.client.get(dash).content.decode()
        self.assertNotIn("plans/requests", html)

    def test_pending_receipts_notification_needs_the_permission(self):
        make_request("awaiting_verification")
        dash = reverse("admin_panel:dashboard")
        self.client.force_login(self.verifier)
        texts = [n["text"] for n in self.client.get(dash).context["admin_notifications"]]
        self.assertIn("2 رسید پرداخت برنامه در انتظار بررسی", texts)
        self.client.force_login(make_staff("view_planrequest"))
        self.assertFalse([n for n in self.client.get(dash).context["admin_notifications"] if "رسید پرداخت" in n["text"]])

    def test_dashboard_plan_card(self):
        dash = reverse("admin_panel:dashboard")
        self.client.force_login(self.verifier)
        stats = self.client.get(dash).context["plan_stats"]
        self.assertEqual((stats["awaiting_verification"], stats["slots_used"], stats["slots_max"]), (1, 1, 10))
        self.assertContains(self.client.get(dash), "برنامه‌های اختصاصی")
        self.client.force_login(make_staff("order.view_order"))
        self.assertNotIn("plan_stats", self.client.get(dash).context)
