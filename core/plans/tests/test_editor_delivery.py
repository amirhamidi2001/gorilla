from datetime import timedelta

from admin_panel.models import AuditLog
from django.utils import timezone

from plans.models import (
    ActorRole,
    Exercise,
    ExerciseCategory,
    PlanNotification,
    PlanRequest,
    PlanStatusLog,
    PlanVersion,
    TrainingDayExercise,
)
from plans.services import versions
from plans.services.state_machine import transition
from plans.tests.editor_helpers import (
    ALL_TYPES,
    R,
    coach,
    content_snapshot,
    editor_url,
    fresh_draft_request,
    nutrition_day_post,
    supplement_post,
    training_day_post,
)
from plans.tests.factories import configure_plans, make_request, make_staff
from plans.tests.helpers import PlansTestCase


def msgs(response):
    return [str(m) for m in response.context["messages"]]


class DeliverBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans(notify_emails="coach@example.invalid")
        self.coach = coach()
        self.client.force_login(self.coach)

    def deliver(self, req, follow=True):
        return self.client.post(R("admin_panel:plan_editor_deliver", args=[req.pk]), follow=follow)


class DeliveryTests(DeliverBase):
    def test_incomplete_draft_is_refused_with_the_problem_list(self):
        req = fresh_draft_request(ALL_TYPES)
        response = self.deliver(req)
        text = msgs(response)
        self.assertTrue(any("هنوز کامل نیست" in m for m in text))
        self.assertTrue(any("روزهای تمرین" in m for m in text))
        self.assertTrue(any("برنامه غذایی" in m for m in text))
        self.assertTrue(any("مکمل و دارو" in m for m in text))
        req.refresh_from_db()
        self.assertEqual(req.status, "in_progress")
        self.assertEqual(versions.current_draft(req).status, "draft")
        self.assertIsNone(req.delivered_at)
        self.assertFalse(AuditLog.objects.filter(action="plan_delivered").exists())
        self.assertEqual(PlanNotification.objects.count(), 0)

    def test_problems_are_listed_on_the_editor_and_the_button_is_disabled(self):
        req = fresh_draft_request(("nutrition",))
        response = self.client.get(editor_url(req))
        self.assertTrue(response.context["problems"])
        self.assertContains(response, "برنامه هنوز کامل نیست")
        self.assertRegex(response.content.decode(), r"<button[^>]*disabled[^>]*>\s*تحویل برنامه به مشتری")

    def test_a_complete_draft_enables_the_button(self):
        req = make_request("in_progress", types=("training",))
        response = self.client.get(editor_url(req))
        self.assertEqual(response.context["problems"], [])
        self.assertContains(response, "برنامه کامل است و آماده‌ی تحویل")
        self.assertNotRegex(response.content.decode(), r"<button[^>]*disabled[^>]*>\s*تحویل برنامه به مشتری")

    def test_delivering_a_complete_draft(self):
        req = make_request("in_progress", types=ALL_TYPES)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.deliver(req)
        req.refresh_from_db()
        self.assertEqual(req.status, "delivered")
        self.assertRedirects(response, R("admin_panel:plan_request_detail", args=[req.pk]))
        version = req.versions.get()
        self.assertEqual((version.status, version.published_by), ("published", self.coach))
        self.assertIsNotNone(req.valid_until)
        self.assertTrue(any("تحویل داده شد" in m for m in msgs(response)))
        self.assertEqual(list(PlanNotification.objects.filter(request=req).values_list("event", "to_email")),
                         [("delivered", req.user.email)])
        entry = AuditLog.objects.get(action="plan_delivered")
        self.assertIn(req.request_number, entry.description)
        log = PlanStatusLog.objects.filter(request=req).latest("id")
        self.assertEqual((log.to_status, log.actor, log.actor_role), ("delivered", self.coach, "admin"))

    def test_late_delivery_is_flagged(self):
        req = make_request("in_progress", types=("training",))
        PlanRequest.objects.filter(pk=req.pk).update(due_at=timezone.now() - timedelta(hours=1))
        self.deliver(req)
        req.refresh_from_db()
        self.assertTrue(req.delivered_late)

    def test_after_delivery_the_editor_is_closed_and_a_second_click_is_harmless(self):
        req = make_request("in_progress", types=("training",))
        self.deliver(req)
        response = self.deliver(req)
        self.assertTrue(any("فقط‌خواندنی" in m for m in msgs(response)))
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="delivered").count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="plan_delivered").count(), 1)

    def test_a_draft_built_entirely_through_the_editor_can_be_delivered(self):
        """End to end: empty shells -> editor POSTs -> deliver."""
        req = fresh_draft_request(ALL_TYPES)
        lib = Exercise.objects.create(category=ExerciseCategory.objects.create(name="پا"), name="اسکوات")
        self.client.post(R("admin_panel:plan_editor_training", args=[req.pk]), {"days_count": "3"})
        for day in (1, 2, 3):
            self.client.post(R("admin_panel:plan_editor_training_day", args=[req.pk, day]), training_day_post(
                [{"order": "1", "exercise": str(lib.pk), "exercise_name": "", "sets": "3", "reps": "10"}], title=f"روز {day}"))
        self.client.post(R("admin_panel:plan_editor_nutrition_day_add", args=[req.pk]), {"newday-label": "روز تمرین", "newday-order": "1"})
        nday = versions.current_draft(req).nutrition_plan.days.get()
        self.client.post(R("admin_panel:plan_editor_nutrition_day", args=[req.pk, nday.pk]),
                         nutrition_day_post([{"order": "1", "title": "صبحانه", "content": "تخم‌مرغ"}]))
        self.client.post(R("admin_panel:plan_editor_supplement", args=[req.pk]), supplement_post(
            [{"order": "1", "kind": "supplement", "name": "کراتین", "dose": "۵ گرم", "timing": "morning"}]))
        self.assertEqual(self.client.get(editor_url(req)).context["problems"], [])
        self.deliver(req)
        req.refresh_from_db()
        self.assertEqual(req.status, "delivered")
        published = req.versions.get()
        self.assertEqual(published.training_plan.days.count(), 3)
        self.assertEqual(published.nutrition_plan.days.get().meals.get().title, "صبحانه")
        self.assertEqual(published.supplement_plan.lines.get().name, "کراتین")

    def test_training_needs_exactly_days_count_days_each_with_an_exercise(self):
        req = fresh_draft_request(("training",))
        self.client.post(R("admin_panel:plan_editor_training", args=[req.pk]), {"days_count": "4"})
        for day in (1, 2, 3):  # day 4 stays empty
            self.client.post(R("admin_panel:plan_editor_training_day", args=[req.pk, day]),
                             training_day_post([{"order": "1", "exercise_name": "حرکت", "sets": "3"}]))
        response = self.deliver(req)
        self.assertTrue(any("روز 4 تمرین هیچ حرکتی ندارد" in m for m in msgs(response)))
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "in_progress")


class RevisionCycleTests(DeliverBase):
    def test_revision_clones_v1_into_an_editable_v2_and_delivery_keeps_the_validity(self):
        req = make_request("in_progress", types=ALL_TYPES)
        self.deliver(req)
        req.refresh_from_db()
        valid_until = req.valid_until
        v1 = req.versions.get()
        v1_exercises = [(e.exercise_name, e.sets, e.reps) for e in TrainingDayExercise.objects.filter(day__plan__version=v1).order_by("day__day_number", "order")]
        # general_notes written on v1 are copied by a revision clone (same customer, exact copy)
        v1.training_plan.__class__.objects.filter(pk=v1.training_plan.pk).update(general_notes="یادداشت نسخه ۱")

        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="روز دوم سنگین است")
        v2 = versions.current_draft(req)
        self.assertEqual((v2.number, v2.revision_note), (2, "روز دوم سنگین است"))
        self.assertEqual(v2.training_plan.general_notes, "یادداشت نسخه ۱")
        self.assertEqual([(e.exercise_name, e.sets, e.reps) for e in TrainingDayExercise.objects.filter(day__plan__version=v2).order_by("day__day_number", "order")], v1_exercises)
        self.assertNotEqual({d.pk for d in v1.training_plan.days.all()}, {d.pk for d in v2.training_plan.days.all()})

        page = self.client.get(editor_url(req, "training", 2))
        self.assertContains(page, "درخواست اصلاح مشتری")
        self.assertContains(page, "روز دوم سنگین است")
        self.assertEqual(page.context["draft"].pk, v2.pk)

        self.client.post(R("admin_panel:plan_editor_training_day", args=[req.pk, 2]),
                         training_day_post([{"order": "1", "exercise_name": "حرکت سبک‌تر", "sets": "2", "reps": "12"}], title="روز دوم اصلاح‌شده"))
        v1_after = [(e.exercise_name, e.sets, e.reps) for e in TrainingDayExercise.objects.filter(day__plan__version=v1).order_by("day__day_number", "order")]
        self.assertEqual(v1_after, v1_exercises)  # v1 is untouched

        response = self.deliver(req)
        req.refresh_from_db()
        self.assertEqual(req.status, "delivered")
        self.assertEqual(req.valid_until, valid_until)  # a revision never extends validity
        self.assertEqual(versions.latest_published(req).number, 2)
        self.assertTrue(any("تحویل داده شد" in m for m in msgs(response)))
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="delivered").count(), 2)

    def test_published_versions_stay_readable_but_unchangeable_after_the_revision(self):
        from plans.models import PublishedVersionImmutable

        req = make_request("in_progress", types=("training",))
        self.deliver(req)
        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="تغییر")
        self.deliver(req)
        v1, v2 = req.versions.order_by("number")
        for version in (v1, v2):
            with self.assertRaises(PublishedVersionImmutable):
                version.training_plan.days.first().save()
            with self.assertRaises(PublishedVersionImmutable):
                version.save()

    def test_a_revision_must_be_complete_too(self):
        req = make_request("delivered", types=("training",))
        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="تغییر")
        v2 = versions.current_draft(req)
        v2.training_plan.days.first().exercises.all().delete()
        response = self.deliver(req)
        self.assertTrue(any("هیچ حرکتی ندارد" in m for m in msgs(response)))
        self.assertEqual(PlanRequest.objects.get(pk=req.pk).status, "revision_requested")


class VersionHistoryTests(DeliverBase):
    def setUp(self):
        super().setUp()
        self.req = make_request("delivered", types=("training", "nutrition"))
        transition(self.req, "revision_requested", actor=self.req.user, actor_role=ActorRole.CUSTOMER, message="لطفاً اصلاح شود")
        self.v1, self.v2 = self.req.versions.order_by("number")

    def test_list_shows_every_version_newest_first(self):
        response = self.client.get(R("admin_panel:plan_version_list", args=[self.req.pk]))
        self.assertEqual([v.number for v in response.context["versions"]], [2, 1])
        self.assertContains(response, "پیش‌نویس")
        self.assertContains(response, "منتشرشده")
        self.assertContains(response, "لطفاً اصلاح شود")
        for v in (self.v1, self.v2):
            self.assertContains(response, R("admin_panel:plan_version_detail", args=[self.req.pk, v.number]))

    def test_published_and_draft_versions_open_read_only(self):
        for version, is_draft in ((self.v1, False), (self.v2, True)):
            response = self.client.get(R("admin_panel:plan_version_detail", args=[self.req.pk, version.number]))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["is_draft"], is_draft)
            html = response.content.decode()
            self.assertIn("فقط‌خواندنی", html)
            self.assertIn("اسکوات", html)       # training content is rendered
            self.assertIn("صبحانه", html)       # nutrition content is rendered
            self.assertNotIn("<textarea", html)
            self.assertNotIn('name="exercises-', html)
            self.assertNotIn("plan_editor_training", html)

    def test_edit_link_only_for_drafts_and_only_with_the_change_permission(self):
        edit = R("admin_panel:plan_editor", args=[self.req.pk])
        self.assertContains(self.client.get(R("admin_panel:plan_version_detail", args=[self.req.pk, 2])), edit)
        self.assertNotContains(self.client.get(R("admin_panel:plan_version_detail", args=[self.req.pk, 1])), edit)
        self.client.force_login(make_staff("view_planversion"))
        self.assertNotContains(self.client.get(R("admin_panel:plan_version_detail", args=[self.req.pk, 2])), edit)

    def test_unknown_version_and_request_are_404(self):
        self.assertEqual(self.client.get(R("admin_panel:plan_version_detail", args=[self.req.pk, 9])).status_code, 404)
        self.assertEqual(self.client.get(R("admin_panel:plan_version_list", args=[999999])).status_code, 404)
        other = make_request("delivered", types=("training",))
        # version number 1 exists for both requests, but each URL only shows its own request's version
        mine = self.client.get(R("admin_panel:plan_version_detail", args=[self.req.pk, 1]))
        theirs = self.client.get(R("admin_panel:plan_version_detail", args=[other.pk, 1]))
        self.assertEqual(mine.context["version"].request_id, self.req.pk)
        self.assertEqual(theirs.context["version"].request_id, other.pk)

    def test_request_detail_links_to_the_editor_and_the_history(self):
        detail = R("admin_panel:plan_request_detail", args=[self.req.pk])
        response = self.client.get(detail)
        self.assertContains(response, R("admin_panel:plan_editor", args=[self.req.pk]))
        self.assertContains(response, R("admin_panel:plan_version_list", args=[self.req.pk]))
        self.assertContains(response, "لطفاً اصلاح شود")  # the customer's revision message
        delivered = make_request("delivered")
        page = self.client.get(R("admin_panel:plan_request_detail", args=[delivered.pk]))
        self.assertNotContains(page, R("admin_panel:plan_editor", args=[delivered.pk]))  # nothing to edit
        self.assertContains(page, R("admin_panel:plan_version_list", args=[delivered.pk]))
        self.client.force_login(make_staff("view_planrequest"))
        page = self.client.get(detail)
        self.assertNotContains(page, R("admin_panel:plan_editor", args=[self.req.pk]))
        self.assertNotContains(page, R("admin_panel:plan_version_list", args=[self.req.pk]))
