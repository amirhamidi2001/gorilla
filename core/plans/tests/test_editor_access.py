"""Permission matrix for every content-editor, copy, delivery and version-history URL."""

from django.urls import reverse

from plans.models import PlanRequest, PlanVersion
from plans.tests.editor_helpers import (
    ALL_TYPES,
    R,
    content_snapshot,
    formset_data,
    management,
    nutrition_day_post,
    supplement_post,
    training_day_post,
)
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase


class Ep:
    def __init__(self, label, perm, method, build, success):
        self.label, self.perm, self.method, self.build, self.success = label, perm, method, build, success


def _req():
    return make_request("in_progress", types=ALL_TYPES)


def _day(req):
    return req.versions.get().nutrition_plan.days.first()


def make_endpoints():
    def e(label, perm, method, build, success=None):
        return Ep(label, perm, method, build, success or (200 if method == "get" else 302))

    return [
        e("editor", "change_planversion", "get", lambda: (R("admin_panel:plan_editor", args=[_req().pk]), {})),
        e("editor training tab", "change_planversion", "get", lambda: (R("admin_panel:plan_editor", args=[_req().pk]) + "?tab=training&day=2", {})),
        e("editor nutrition tab", "change_planversion", "get", lambda: (R("admin_panel:plan_editor", args=[_req().pk]) + "?tab=nutrition", {})),
        e("editor supplement tab", "change_planversion", "get", lambda: (R("admin_panel:plan_editor", args=[_req().pk]) + "?tab=supplement", {})),
        e("save training plan", "change_planversion", "post",
          lambda: (R("admin_panel:plan_editor_training", args=[_req().pk]), {"days_count": "3"})),
        e("save training day", "change_planversion", "post",
          lambda: (R("admin_panel:plan_editor_training_day", args=[_req().pk, 1]), training_day_post([]))),
        e("save nutrition plan", "change_planversion", "post",
          lambda: (R("admin_panel:plan_editor_nutrition", args=[_req().pk]), {"target_note": "x"})),
        e("add nutrition day", "change_planversion", "post",
          lambda: (R("admin_panel:plan_editor_nutrition_day_add", args=[_req().pk]), {"newday-label": "استراحت", "newday-order": "2"})),
        e("save nutrition day", "change_planversion", "post",
          lambda: (lambda r: (R("admin_panel:plan_editor_nutrition_day", args=[r.pk, _day(r).pk]), nutrition_day_post([])))(_req())),
        e("delete nutrition day", "change_planversion", "post",
          lambda: (lambda r: (R("admin_panel:plan_editor_nutrition_day_delete", args=[r.pk, _day(r).pk]), {}))(_req())),
        e("save supplements", "change_planversion", "post",
          lambda: (R("admin_panel:plan_editor_supplement", args=[_req().pk]), supplement_post([]))),
        e("copy form", "change_planversion", "get", lambda: (R("admin_panel:plan_editor_copy", args=[_req().pk]), {})),
        e("copy preview", "change_planversion", "post",
          lambda: (R("admin_panel:plan_editor_copy", args=[_req().pk]), {"stage": "preview"}), 200),
        e("deliver", "change_planversion", "post", lambda: (R("admin_panel:plan_editor_deliver", args=[_req().pk]), {})),
        e("version list", "view_planversion", "get", lambda: (R("admin_panel:plan_version_list", args=[_req().pk]), {})),
        e("version detail", "view_planversion", "get", lambda: (R("admin_panel:plan_version_detail", args=[_req().pk, 1]), {})),
    ]


class EditorMatrixTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.customer = make_customer()
        self.staff_none = make_staff()
        self.staff_other = make_staff("view_planrequest", "verify_payment", "manage_library", "cancel_request")
        self.superuser = make_staff(superuser=True)
        self.endpoints = make_endpoints()

    def attempt(self, ep, user):
        url, data = ep.build()
        if user is None:
            self.client.logout()
        else:
            self.client.force_login(user)
        before = content_snapshot(None), tuple(PlanRequest.objects.values_list("pk", "status")), PlanVersion.objects.count()
        response = getattr(self.client, ep.method)(url, data)
        return response, before

    def after(self):
        return content_snapshot(None), tuple(PlanRequest.objects.values_list("pk", "status")), PlanVersion.objects.count()

    def test_anonymous_is_redirected_to_the_admin_login(self):
        for ep in self.endpoints:
            with self.subTest(endpoint=ep.label):
                response, before = self.attempt(ep, None)
                self.assertEqual(response.status_code, 302)
                self.assertIn(R("admin_panel:login"), response.url)
                self.assertEqual(self.after(), before)

    def test_customer_staff_without_permission_and_unrelated_permissions_are_denied(self):
        for who, user in (("customer", self.customer), ("staff_none", self.staff_none), ("staff_other", self.staff_other)):
            for ep in self.endpoints:
                with self.subTest(user=who, endpoint=ep.label):
                    response, before = self.attempt(ep, user)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(self.after(), before)

    def test_editing_needs_change_planversion_not_just_view(self):
        viewer = make_staff("view_planversion", "view_planrequest")
        for ep in self.endpoints:
            with self.subTest(endpoint=ep.label):
                response, before = self.attempt(ep, viewer)
                if ep.perm == "view_planversion":
                    self.assertEqual(response.status_code, ep.success)
                else:
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(self.after(), before)

    def test_change_permission_alone_cannot_open_the_read_only_history(self):
        editor_only = make_staff("change_planversion")
        for ep in self.endpoints:
            if ep.perm != "view_planversion":
                continue
            with self.subTest(endpoint=ep.label):
                response, _ = self.attempt(ep, editor_only)
                self.assertEqual(response.status_code, 403)

    def test_exact_permission_and_superuser_are_allowed(self):
        for ep in self.endpoints:
            with self.subTest(endpoint=ep.label, user="exact"):
                response, _ = self.attempt(ep, make_staff(ep.perm))
                self.assertEqual(response.status_code, ep.success)
            with self.subTest(endpoint=ep.label, user="superuser"):
                response, _ = self.attempt(ep, self.superuser)
                self.assertEqual(response.status_code, ep.success)

    def test_every_editor_and_version_url_is_covered(self):
        from django.urls import resolve

        from admin_panel import urls as admin_urls

        wanted = {p.name for p in admin_urls.urlpatterns
                  if (p.name or "").startswith(("plan_editor", "plan_version"))}
        covered = {resolve(ep.build()[0].split("?")[0]).url_name for ep in self.endpoints}
        self.assertEqual(wanted, covered)
