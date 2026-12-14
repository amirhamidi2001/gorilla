from datetime import timedelta

from admin_panel.models import AuditLog
from django.urls import reverse
from django.utils import timezone

from plans.models import PlanNotification, PlanRequest, PlanRequestAttachment, PlanStatusLog
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase, image_upload, pdf_upload

R = reverse


def msgs(response):
    return [str(m) for m in response.context["messages"]]


class ActionBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(notify_emails="coach@example.invalid")
        self.support = make_staff("view_planrequest", "cancel_request", "refund_request")
        self.root = make_staff(superuser=True)
        self.client.force_login(self.support)

    def cancel(self, req, reason="عدم امکان ارائه"):
        return self.client.post(R("admin_panel:plan_request_cancel", args=[req.pk]), {"reason": reason}, follow=True)

    def refund(self, req, reference="TRK-9"):
        return self.client.post(R("admin_panel:plan_request_refund", args=[req.pk]), {"refund_reference": reference}, follow=True)


class CancelTests(ActionBase):
    def test_cancel_paid_request_marks_a_full_refund_pending(self):
        for status in ("awaiting_verification", "in_progress", "revision_requested"):
            with self.subTest(status=status):
                req = make_request(status)
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.cancel(req)
                req.refresh_from_db()
                self.assertEqual((req.status, req.refund_state, req.cancel_reason), ("cancelled", "pending", "عدم امکان ارائه"))
                self.assertTrue(any("تمام مبلغ پرداخت‌شده" in m for m in msgs(response)))
                self.assertEqual(
                    list(PlanNotification.objects.filter(request=req).values_list("event", "to_email")),
                    [("cancelled", req.user.email)],
                )
                entry = AuditLog.objects.filter(action="plan_request_cancelled").latest("id")
                self.assertIn(req.request_number, entry.description)
                self.assertIn("عدم امکان ارائه", entry.description)

    def test_reason_is_mandatory(self):
        req = make_request("in_progress")
        for reason in ("", "   "):
            response = self.cancel(req, reason)
            self.assertTrue(any("دلیل لغو الزامی است" in m for m in msgs(response)))
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "in_progress")
        self.assertFalse(AuditLog.objects.filter(action="plan_request_cancelled").exists())

    def test_requests_that_are_not_cancellable_by_staff_are_refused(self):
        for status in ("submitted", "awaiting_payment", "closed", "cancelled"):
            with self.subTest(status=status):
                req = make_request(status)
                response = self.cancel(req)
                self.assertTrue(any("مجاز نیست" in m for m in msgs(response)))
                self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, status)
        self.assertFalse(AuditLog.objects.filter(action="plan_request_cancelled").exists())

    def test_delivered_requests_need_a_superuser(self):
        req = make_request("delivered")
        response = self.cancel(req)  # support has cancel_request but is not a superuser
        self.assertTrue(any("ابرکاربر" in m for m in msgs(response)))
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "delivered")
        self.client.force_login(self.root)
        self.cancel(req, "شکایت مشتری")
        req.refresh_from_db()
        self.assertEqual((req.status, req.refund_state), ("cancelled", "pending"))

    def test_cancel_twice_is_harmless(self):
        req = make_request("in_progress")
        self.cancel(req)
        response = self.cancel(req)
        self.assertTrue(any("مجاز نیست" in m for m in msgs(response)))
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="cancelled").count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="plan_request_cancelled").count(), 1)

    def test_unknown_request_is_404(self):
        self.assertEqual(self.client.post(R("admin_panel:plan_request_cancel", args=[999999]), {"reason": "x"}).status_code, 404)


class RefundTests(ActionBase):
    def cancelled_paid(self, **kw):
        req = make_request("in_progress", **kw)
        self.cancel(req)
        return PlanRequest.objects.get(pk=req.pk)

    def test_mark_refunded_completes_the_refund_for_the_full_amount(self):
        req = self.cancelled_paid(types=("training", "nutrition"))
        response = self.refund(req, "  TRK-777 ")
        req.refresh_from_db()
        self.assertEqual((req.refund_state, req.refund_reference), ("completed", "TRK-777"))
        self.assertIsNotNone(req.refunded_at)
        self.assertEqual(req.status, "cancelled")
        self.assertTrue(any("بازپرداخت ثبت شد" in m for m in msgs(response)))
        log = PlanStatusLog.objects.filter(request=req).latest("id")
        self.assertEqual(log.meta, {"event": "refund_completed", "amount": "1700000"})
        entry = AuditLog.objects.get(action="plan_refund_completed")
        self.assertIn("TRK-777", entry.description)

    def test_reference_is_mandatory(self):
        req = self.cancelled_paid()
        for ref in ("", "  "):
            response = self.refund(req, ref)
            self.assertTrue(any("کد پیگیری بازپرداخت الزامی است" in m for m in msgs(response)))
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).refund_state, "pending")
        self.assertFalse(AuditLog.objects.filter(action="plan_refund_completed").exists())

    def test_refund_only_when_pending_and_only_once(self):
        paid = make_request("in_progress")
        response = self.refund(paid)
        self.assertTrue(any("در انتظار بازپرداخت نیست" in m for m in msgs(response)))
        unpaid = make_request("submitted")
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        transition(unpaid, "cancelled", actor=unpaid.user, actor_role=ActorRole.CUSTOMER)
        self.assertTrue(any("در انتظار بازپرداخت نیست" in m for m in msgs(self.refund(unpaid))))
        req = self.cancelled_paid()
        self.refund(req, "A")
        self.assertTrue(any("در انتظار بازپرداخت نیست" in m for m in msgs(self.refund(req, "B"))))
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).refund_reference, "A")
        self.assertEqual(AuditLog.objects.filter(action="plan_refund_completed").count(), 1)

    def test_cancel_permission_alone_cannot_record_a_refund(self):
        req = self.cancelled_paid()
        self.client.force_login(make_staff("view_planrequest", "cancel_request"))
        self.assertEqual(self.client.post(R("admin_panel:plan_request_refund", args=[req.pk]), {"refund_reference": "X"}).status_code, 403)
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).refund_state, "pending")


class DetailPanelTests(ActionBase):
    def detail(self, req, user=None):
        if user is not None:
            self.client.force_login(user)
        return self.client.get(R("admin_panel:plan_request_detail", args=[req.pk]))

    def test_cancel_panel_visibility(self):
        cancel_url = lambda r: R("admin_panel:plan_request_cancel", args=[r.pk])  # noqa: E731
        for status, shown in (("awaiting_verification", True), ("in_progress", True), ("revision_requested", True),
                              ("submitted", False), ("awaiting_payment", False), ("delivered", False),
                              ("closed", False), ("cancelled", False)):
            req = make_request(status)
            self.assertEqual(cancel_url(req) in self.detail(req).content.decode(), shown, status)
        delivered = make_request("delivered")
        self.assertContains(self.detail(delivered, self.root), R("admin_panel:plan_request_cancel", args=[delivered.pk]))

    def test_cancel_panel_hidden_without_the_permission(self):
        req = make_request("in_progress")
        response = self.detail(req, make_staff("view_planrequest"))
        self.assertNotContains(response, R("admin_panel:plan_request_cancel", args=[req.pk]))
        self.assertFalse(response.context["can_cancel"])

    def test_refund_panel_shows_amount_and_only_to_those_allowed(self):
        req = make_request("in_progress", types=("training", "nutrition"))
        self.cancel(req)
        response = self.detail(req)
        self.assertContains(response, R("admin_panel:plan_request_refund", args=[req.pk]))
        self.assertContains(response, "۱,۷۰۰,۰۰۰")
        self.assertContains(response, "در انتظار بازپرداخت")
        self.assertNotContains(self.detail(req, make_staff("view_planrequest", "cancel_request")), R("admin_panel:plan_request_refund", args=[req.pk]))

    def test_completed_refund_is_displayed_not_editable(self):
        req = make_request("in_progress")
        self.cancel(req)
        self.refund(req, "TRK-5")
        response = self.detail(req)
        self.assertContains(response, "بازپرداخت‌شده")
        self.assertContains(response, "TRK-5")
        self.assertNotContains(response, R("admin_panel:plan_request_refund", args=[req.pk]))

    def test_overdue_marker(self):
        req = make_request("in_progress")
        PlanRequest.objects.filter(pk=req.pk).update(due_at=timezone.now() - timedelta(hours=3))
        self.assertContains(self.detail(req), "از موعد گذشته")
        PlanRequest.objects.filter(pk=req.pk).update(due_at=timezone.now() + timedelta(hours=3))
        self.assertNotContains(self.detail(req), "از موعد گذشته")

    def test_late_delivery_is_flagged(self):
        req = make_request("delivered")
        PlanRequest.objects.filter(pk=req.pk).update(delivered_late=True)
        self.assertContains(self.detail(req), "تحویل با تأخیر")


class AttachmentViewingTests(ActionBase):
    def setUp(self):
        super().setUp()
        self.req = make_request("in_progress")
        self.photo = PlanRequestAttachment.objects.create(request=self.req, kind="body_photo", file=image_upload())
        self.lab = PlanRequestAttachment.objects.create(request=self.req, kind="blood_test", file=pdf_upload())

    def test_previews_and_pdf_links_for_staff_who_may_see_health_data(self):
        staff = make_staff("view_planrequest", "view_clientprofile", "view_planrequestattachment")
        self.client.force_login(staff)
        response = self.client.get(R("admin_panel:plan_request_detail", args=[self.req.pk]))
        photo_url = R("plans:attachment_file", args=[self.req.pk, self.photo.pk])
        lab_url = R("plans:attachment_file", args=[self.req.pk, self.lab.pk])
        self.assertContains(response, f'<img src="{photo_url}"')
        self.assertContains(response, lab_url)
        self.assertNotContains(response, f'<img src="{lab_url}"')  # the PDF is a link, not an <img>
        self.assertEqual(self.client.get(photo_url).status_code, 200)
        self.assertEqual(self.client.get(lab_url)["Content-Type"], "application/pdf")

    def test_not_shown_without_the_attachment_permission(self):
        self.client.force_login(make_staff("view_planrequest", "view_clientprofile"))
        response = self.client.get(R("admin_panel:plan_request_detail", args=[self.req.pk]))
        self.assertNotContains(response, R("plans:attachment_file", args=[self.req.pk, self.photo.pk]))
        self.assertEqual(self.client.get(R("plans:attachment_file", args=[self.req.pk, self.photo.pk])).status_code, 404)

    def test_purged_files_are_not_listed(self):
        PlanRequestAttachment.objects.filter(pk=self.photo.pk).update(purged_at=timezone.now())
        self.client.force_login(make_staff("view_planrequest", "view_clientprofile", "view_planrequestattachment"))
        response = self.client.get(R("admin_panel:plan_request_detail", args=[self.req.pk]))
        self.assertNotContains(response, R("plans:attachment_file", args=[self.req.pk, self.photo.pk]))


class ListFilterTests(ActionBase):
    def ids(self, **params):
        response = self.client.get(R("admin_panel:plan_request_list"), params)
        return {r.pk for r in response.context["plan_requests"]}

    def test_status_filter_and_search_by_number_email_name_and_phone(self):
        a = make_request("in_progress")
        b = make_request("delivered")
        self.assertEqual(self.ids(status="in_progress"), {a.pk})
        self.assertEqual(self.ids(q=b.request_number), {b.pk})
        self.assertEqual(self.ids(q=a.user.email), {a.pk})
        self.assertEqual(self.ids(q="رضایی"), {a.pk, b.pk})  # full name from the snapshot
        self.assertEqual(self.ids(q="09123456789"), {a.pk, b.pk})
        self.assertEqual(self.ids(q="nobody"), set())
        self.assertEqual(self.ids(status="in_progress", q=b.request_number), set())

    def test_overdue_filter_only_counts_requests_owed_work(self):
        late = make_request("in_progress")
        late_rev = make_request("revision_requested")
        on_time = make_request("in_progress")
        delivered = make_request("delivered")
        past, future = timezone.now() - timedelta(hours=2), timezone.now() + timedelta(days=1)
        PlanRequest.objects.filter(pk__in=[late.pk, late_rev.pk, delivered.pk]).update(due_at=past)
        PlanRequest.objects.filter(pk=on_time.pk).update(due_at=future)
        self.assertEqual(self.ids(overdue="1"), {late.pk, late_rev.pk})

    def test_pending_refund_filter(self):
        paid = make_request("in_progress")
        self.cancel(paid)
        other = make_request("in_progress")
        self.assertEqual(self.ids(refund="pending"), {paid.pk})
        self.refund(paid)
        self.assertEqual(self.ids(refund="pending"), set())
        self.assertIn(other.pk, self.ids())

    def test_list_shows_refund_and_overdue_markers(self):
        req = make_request("in_progress")
        PlanRequest.objects.filter(pk=req.pk).update(due_at=timezone.now() - timedelta(hours=1))
        self.assertContains(self.client.get(R("admin_panel:plan_request_list")), "گذشته")
        self.cancel(req)
        self.assertContains(self.client.get(R("admin_panel:plan_request_list")), "بازپرداخت")

    def test_pagination(self):
        user = make_customer()
        for _ in range(27):
            PlanRequest.objects.create(user=user)
        response = self.client.get(R("admin_panel:plan_request_list"))
        self.assertEqual(len(response.context["plan_requests"]), 25)
        self.assertEqual(len(self.client.get(R("admin_panel:plan_request_list"), {"page": 2}).context["plan_requests"]), 2)


class SidebarAndBadgeTests(ActionBase):
    def links(self, user):
        self.client.force_login(user)
        return self.client.get(R("admin_panel:dashboard")).content.decode()

    def test_sidebar_links_follow_each_permission(self):
        cases = {
            "view_planrequest": "plan_request_list",
            "verify_payment": "plan_receipt_queue",
            "manage_library": "plan_exercise_list",
            "change_planprice": "plan_price_edit",
            "change_plansettings": "plan_settings_edit",
            "view_planholiday": "plan_holiday_list",
        }
        every_url = {name: R(f"admin_panel:{name}") for name in cases.values()}
        every_url["plan_category_list"] = R("admin_panel:plan_category_list")
        for perm, name in cases.items():
            html = self.links(make_staff(perm))
            for other_name, url in every_url.items():
                expected = other_name == name or (perm == "manage_library" and other_name == "plan_category_list")
                self.assertEqual(url in html, expected, f"{perm} -> {other_name}")
        html = self.links(make_staff("order.view_order"))
        for url in every_url.values():
            self.assertNotIn(url, html)

    def test_overdue_badge_needs_the_view_permission(self):
        req = make_request("in_progress")
        PlanRequest.objects.filter(pk=req.pk).update(due_at=timezone.now() - timedelta(hours=1))
        self.client.force_login(make_staff("view_planrequest"))
        texts = [n["text"] for n in self.client.get(R("admin_panel:dashboard")).context["admin_notifications"]]
        self.assertIn("1 درخواست برنامه از موعد تحویل گذشته است", texts)
        self.client.force_login(make_staff("verify_payment"))
        texts = [n["text"] for n in self.client.get(R("admin_panel:dashboard")).context["admin_notifications"]]
        self.assertFalse([t for t in texts if "موعد تحویل" in t])

    def test_no_badge_when_nothing_is_overdue(self):
        make_request("in_progress")  # due tomorrow
        self.client.force_login(self.support)
        texts = [n["text"] for n in self.client.get(R("admin_panel:dashboard")).context["admin_notifications"]]
        self.assertFalse([t for t in texts if "موعد تحویل" in t])
