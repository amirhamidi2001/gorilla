"""Phase 10: e-mail outbox + scheduled commands."""

from datetime import timedelta
from io import StringIO
from smtplib import SMTPException
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from plans import notifications as n
from plans.models import PlanNotification, PlanRequest, PlanRequestAttachment, PlanStatusLog
from plans.services import requests as request_service
from plans.services.payments import mark_refunded
from plans.services.state_machine import transition
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase, image_upload

ADMIN_MAIL = "coach@example.invalid"
ALL_EVENTS = list(n.EVENT_AUDIENCE)


def run(name, *args, **kwargs):
    out = StringIO()
    call_command(name, *args, stdout=out, **kwargs)
    return out.getvalue()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   SITE_BASE_URL="https://shop.example.invalid")
class NotifyBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(notify_emails=ADMIN_MAIL)
        self.user = make_customer()


class RenderingTests(NotifyBase):
    def test_every_event_has_html_and_text_templates_and_a_site_link(self):
        req = make_request("delivered", user=self.user)
        for event in ALL_EVENTS:
            with self.subTest(event=event):
                audience = n.EVENT_AUDIENCE[event]
                subject, text, html = n.render_message(
                    event, req, audience, {"note": "یادداشت", "due_at": timezone.now()}
                )
                self.assertIn(req.request_number, subject)
                self.assertTrue(text)
                self.assertIn('dir="rtl"', html)
                link = n.build_link(audience, req)
                self.assertTrue(link.startswith("https://shop.example.invalid/"))
                self.assertIn(link, text)
                self.assertIn(link, html)

    def test_customer_and_admin_links_differ(self):
        req = make_request("delivered", user=self.user)
        self.assertIn("/plans/my/", n.build_link("customer", req))
        self.assertNotIn("/plans/my/", n.build_link("admin", req))

    def test_payment_instructions_contain_payment_details(self):
        req = make_request("awaiting_payment", user=self.user)
        _s, text, html = n.render_message("payment_instructions", req, "customer")
        self.assertIn("صاحب کارت آزمایشی", text)
        self.assertIn("۶۰۳۷", text)  # Persian digits of the (test) card number
        self.assertIn("صاحب کارت آزمایشی", html)

    def test_html_escapes_user_text(self):
        req = make_request("delivered", user=self.user)
        _s, _t, html = n.render_message("cancelled", req, "customer", {"note": "<script>x</script>"})
        self.assertNotIn("<script>x</script>", html)

    def test_admin_recipients_fall_back_to_superusers(self):
        from plans.models import PlanSettings

        s = PlanSettings.load()
        s.notify_emails = ""
        s.save()
        root = make_staff(superuser=True)
        req = make_request("delivered", user=self.user)
        self.assertEqual(n.resolve_recipients("admin", req), [root.email])


class DeliveryTests(NotifyBase):
    def test_every_event_is_delivered_to_the_right_audience(self):
        req = make_request("delivered", user=self.user)
        for event in ALL_EVENTS:
            with self.subTest(event=event):
                mail.outbox.clear()
                with self.captureOnCommitCallbacks(execute=True):
                    n.notify(event, req, context={"note": "x", "due_at": timezone.now()})
                self.assertEqual(len(mail.outbox), 1)
                expected = self.user.email if n.EVENT_AUDIENCE[event] == "customer" else ADMIN_MAIL
                self.assertEqual(mail.outbox[0].to, [expected])
                self.assertEqual(mail.outbox[0].alternatives[0][1], "text/html")
                row = PlanNotification.objects.filter(event=event).latest("id")
                self.assertEqual((row.status, row.attempts), ("sent", 1))
                self.assertTrue(row.body_html and row.body_text and row.sent_at)

    def test_nothing_is_sent_before_commit_and_nothing_if_rolled_back(self):
        req = make_request("awaiting_payment", user=self.user)
        n.notify("delivered", req)  # TestCase wraps in a transaction: callback never runs
        self.assertEqual((len(mail.outbox), PlanNotification.objects.count()), (0, 0))

    def test_t1_sends_the_payment_instructions(self):
        req = make_request("submitted", user=self.user)
        with self.captureOnCommitCallbacks(execute=True):
            transition(req, "awaiting_payment", actor=self.user, actor_role="customer", accept_terms=True)
        self.assertEqual([m.to for m in mail.outbox], [[self.user.email]])
        self.assertIn("راهنمای پرداخت", mail.outbox[0].subject)

    def test_mark_refunded_sends_the_refund_email(self):
        req = make_request("in_progress", user=self.user)
        root = make_staff(superuser=True)
        transition(req, "cancelled", actor=root, actor_role="admin", note="عدم امکان")
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            mark_refunded(req, actor=root, refund_reference="REF-1")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("بازپرداخت", mail.outbox[0].subject)
        self.assertIn("REF-1", mail.outbox[0].body)

    def test_deliver_does_not_resend_a_sent_row(self):
        req = make_request("delivered", user=self.user)
        with self.captureOnCommitCallbacks(execute=True):
            n.notify("delivered", req)
        row = PlanNotification.objects.get()
        self.assertFalse(n.deliver(row.pk))
        self.assertEqual(len(mail.outbox), 1)


class FailureAndRetryTests(NotifyBase):
    def test_smtp_failure_keeps_the_transaction_and_leaves_a_failed_row(self):
        req = make_request("submitted", user=self.user)
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=SMTPException("down")):
            with self.captureOnCommitCallbacks(execute=True):
                transition(req, "awaiting_payment", actor=self.user, actor_role="customer", accept_terms=True)
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")  # business change survived
        self.assertEqual(len(mail.outbox), 0)
        row = PlanNotification.objects.get()
        self.assertEqual((row.status, row.attempts), ("failed", 1))
        self.assertIn("SMTPException", row.last_error)

    def test_retry_command_sends_failed_rows_then_is_idempotent(self):
        req = make_request("submitted", user=self.user)
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=SMTPException("down")):
            with self.captureOnCommitCallbacks(execute=True):
                transition(req, "awaiting_payment", actor=self.user, actor_role="customer", accept_terms=True)
        out = run("send_pending_plan_emails")
        self.assertIn("1 ایمیل ارسال شد", out)
        row = PlanNotification.objects.get()
        self.assertEqual((row.status, row.attempts, row.last_error), ("sent", 2, ""))
        self.assertEqual(len(mail.outbox), 1)
        out = run("send_pending_plan_emails")
        self.assertIn("0 ایمیل ارسال شد", out)
        self.assertEqual(len(mail.outbox), 1)

    def test_a_still_failing_retry_stays_failed_and_stops_after_max_attempts(self):
        req = make_request("delivered", user=self.user)
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=SMTPException("down")):
            with self.captureOnCommitCallbacks(execute=True):
                n.notify("delivered", req)
            for _ in range(n.MAX_ATTEMPTS + 2):
                n.send_pending()
        row = PlanNotification.objects.get()
        self.assertEqual((row.status, row.attempts), ("failed", n.MAX_ATTEMPTS))
        self.assertEqual(n.send_pending(), {"sent": 0, "failed": 0, "exhausted": 1})

    def test_a_broken_template_never_breaks_the_transaction(self):
        req = make_request("submitted", user=self.user)
        with patch("plans.notifications.render_message", side_effect=RuntimeError("boom")):
            with self.captureOnCommitCallbacks(execute=True):
                transition(req, "awaiting_payment", actor=self.user, actor_role="customer", accept_terms=True)
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")
        self.assertEqual(PlanNotification.objects.count(), 0)

    def test_email_timeout_is_configured(self):
        self.assertEqual(settings.EMAIL_TIMEOUT, 10)


class OverdueTests(NotifyBase):
    def test_overdue_notice_is_sent_once_per_due_date(self):
        late = make_request("in_progress", user=self.user)
        PlanRequest.objects.filter(pk=late.pk).update(due_at=timezone.now() - timedelta(hours=2))
        on_time = make_request("in_progress")  # due tomorrow
        delivered = make_request("delivered")
        PlanRequest.objects.filter(pk=delivered.pk).update(due_at=timezone.now() - timedelta(days=1))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(request_service.queue_overdue_notices(), 1)
        self.assertEqual([(m.to, late.request_number in m.subject) for m in mail.outbox], [([ADMIN_MAIL], True)])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(request_service.queue_overdue_notices(), 0)
        self.assertEqual(len(mail.outbox), 1)
        # a new (later) due date can be announced again
        PlanRequest.objects.filter(pk=late.pk).update(due_at=timezone.now() - timedelta(minutes=1))
        PlanNotification.objects.filter(request=late).update(created_at=timezone.now() - timedelta(days=1))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(request_service.queue_overdue_notices(), 1)

    def test_command_queues_overdue_and_sends(self):
        late = make_request("revision_requested", user=self.user)
        PlanRequest.objects.filter(pk=late.pk).update(due_at=timezone.now() - timedelta(hours=1))
        out = run("send_pending_plan_emails")
        self.assertIn("1 اعلان تأخیر ایجاد شد", out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("0 اعلان تأخیر ایجاد شد", run("send_pending_plan_emails"))


class SweeperCommandTests(NotifyBase):
    def test_expire_plan_requests_cancels_only_expired_awaiting_payment(self):
        expired = make_request("awaiting_payment", user=self.user)
        PlanRequest.objects.filter(pk=expired.pk).update(payment_deadline=timezone.now() - timedelta(minutes=1))
        fresh = make_request("awaiting_payment")
        verifying = make_request("awaiting_verification")
        PlanRequest.objects.filter(pk=verifying.pk).update(payment_deadline=timezone.now() - timedelta(hours=5))
        self.assertIn("1 درخواست", run("expire_plan_requests"))
        statuses = {r.pk: r.status for r in PlanRequest.objects.all()}
        self.assertEqual(statuses[expired.pk], "cancelled")
        self.assertEqual(statuses[fresh.pk], "awaiting_payment")
        self.assertEqual(statuses[verifying.pk], "awaiting_verification")
        self.assertIn("0 درخواست", run("expire_plan_requests"))  # idempotent
        log = PlanStatusLog.objects.get(request=expired, to_status="cancelled")
        self.assertEqual(log.actor_role, "system")

    def test_close_expired_plans_closes_only_delivered(self):
        past = timezone.now() - timedelta(days=1)
        delivered = make_request("delivered", user=self.user)
        revision = make_request("revision_requested")
        in_progress = make_request("in_progress")
        still_valid = make_request("delivered")
        PlanRequest.objects.filter(pk__in=[delivered.pk, revision.pk, in_progress.pk]).update(valid_until=past)
        self.assertIn("1 درخواست", run("close_expired_plans"))
        statuses = {r.pk: r.status for r in PlanRequest.objects.all()}
        self.assertEqual(statuses[delivered.pk], "closed")
        self.assertEqual(statuses[revision.pk], "revision_requested")
        self.assertEqual(statuses[in_progress.pk], "in_progress")
        self.assertEqual(statuses[still_valid.pk], "delivered")
        self.assertIn("0 درخواست", run("close_expired_plans"))

    def test_sweep_command_still_runs_both(self):
        self.assertIn("درخواست", run("sweep_plan_requests"))


class PurgeAttachmentTests(NotifyBase):
    def attach(self, req, kind="body_photo"):
        return PlanRequestAttachment.objects.create(request=req, kind=kind, file=image_upload())

    def age(self, req, days):
        old = timezone.now() - timedelta(days=days)
        PlanRequest.objects.filter(pk=req.pk).update(updated_at=old)

    def exists(self, att):
        att.refresh_from_db()
        return bool(att.file) and att.file.storage.exists(att.file.name)

    def test_purges_only_old_files_of_terminal_requests(self):
        old_closed = make_request("closed", user=self.user)
        old_cancelled = make_request("cancelled")
        recent_closed = make_request("closed")
        old_delivered = make_request("delivered")
        old_progress = make_request("in_progress")
        atts = {r.pk: self.attach(r) for r in (old_closed, old_cancelled, recent_closed, old_delivered, old_progress)}
        for r in (old_closed, old_cancelled, old_delivered, old_progress):
            self.age(r, 91)
        self.age(recent_closed, 10)
        names = {pk: a.file.name for pk, a in atts.items()}

        self.assertIn("2 پیوست حذف شد", run("purge_plan_attachments"))

        for req in (old_closed, old_cancelled):
            att = atts[req.pk]
            self.assertFalse(self.exists(att))
            self.assertIsNotNone(att.purged_at)
            self.assertFalse(att.file.storage.exists(names[req.pk]))
        for req in (recent_closed, old_delivered, old_progress):
            self.assertTrue(self.exists(atts[req.pk]), req.status)
            self.assertIsNone(atts[req.pk].purged_at)

    def test_idempotent_and_dry_run_and_days_option(self):
        req = make_request("closed", user=self.user)
        att = self.attach(req)
        self.age(req, 40)
        self.assertIn("0 پیوست حذف شد", run("purge_plan_attachments"))  # default 90 days
        self.assertTrue(self.exists(att))
        self.assertIn("1 پیوست قابل حذف است", run("purge_plan_attachments", "--days", "30", "--dry-run"))
        self.assertTrue(self.exists(att))
        self.assertIn("1 پیوست حذف شد", run("purge_plan_attachments", "--days", "30"))
        self.assertFalse(self.exists(att))
        self.assertIn("0 پیوست حذف شد", run("purge_plan_attachments", "--days", "30"))

    def test_terminal_date_comes_from_the_status_log(self):
        req = make_request("closed", user=self.user)
        att = self.attach(req)
        self.age(req, 200)  # touched long ago ...
        log = PlanStatusLog.objects.create(request=req, from_status="delivered", to_status="closed", actor_role="system")
        PlanStatusLog.objects.filter(pk=log.pk).update(created_at=timezone.now() - timedelta(days=5))  # ... closed 5 days ago
        self.assertIn("0 پیوست حذف شد", run("purge_plan_attachments"))
        self.assertTrue(self.exists(att))

    def test_missing_file_on_disk_does_not_break_the_purge(self):
        req = make_request("closed", user=self.user)
        att = self.attach(req)
        att.file.storage.delete(att.file.name)
        self.age(req, 120)
        self.assertIn("1 پیوست حذف شد", run("purge_plan_attachments"))
        att.refresh_from_db()
        self.assertIsNotNone(att.purged_at)

    def test_receipts_are_not_touched(self):
        req = make_request("closed", user=self.user)
        self.age(req, 400)
        before = list(req.receipts.values_list("image", flat=True))
        run("purge_plan_attachments")
        self.assertEqual(list(req.receipts.values_list("image", flat=True)), before)
