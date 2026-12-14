"""Permission matrix for every Phase 6 admin view (library, prices, settings, holidays, actions)."""

from datetime import date

from django.urls import reverse

from plans.models import (
    Exercise,
    ExerciseCategory,
    PlanHoliday,
    PlanPrice,
    PlanRequest,
    PlanSettings,
)
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase

_n = [0]


def uniq():
    _n[0] += 1
    return f"مورد {_n[0]}"


def price_post():
    rows = list(PlanPrice.objects.order_by("id"))
    data = {"form-TOTAL_FORMS": str(len(rows)), "form-INITIAL_FORMS": str(len(rows)),
            "form-MIN_NUM_FORMS": "0", "form-MAX_NUM_FORMS": "1000"}
    for i, p in enumerate(rows):
        data.update({f"form-{i}-id": str(p.pk), f"form-{i}-title": p.title,
                     f"form-{i}-base_price": str(int(p.base_price)), f"form-{i}-description": p.description})
        if p.is_active:
            data[f"form-{i}-is_active"] = "on"
    return data


def settings_post(**over):
    data = {
        "validity_weeks": "4", "free_revisions": "1", "sla_business_days": "3",
        "revision_sla_business_days": "3", "max_concurrent": "10", "payment_window_hours": "24",
        "payment_card_number": "6037 9911 1111 2222", "payment_card_holder": "صاحب کارت آزمایشی",
        "notify_emails": "coach@example.invalid", "working_weekdays": ["5", "6", "0", "1", "2"],
    }
    data.update(over)
    return data


class Endpoint:
    def __init__(self, label, perm, method, url, data=None, success=None):
        self.label, self.perm, self.method, self.url_factory = label, perm, method, url
        self.data_factory = data or (lambda fx: {})
        self.success = success or (200 if method == "get" else 302)


def _cat(fx):
    return ExerciseCategory.objects.create(name=uniq())


def _ex(fx):
    return Exercise.objects.create(category=ExerciseCategory.objects.create(name=uniq()), name=uniq())


def _in_progress(fx):
    return make_request("in_progress")


def _refundable(fx):
    from plans.models import ActorRole
    from plans.services.state_machine import transition

    req = make_request("in_progress")
    transition(req, "cancelled", actor=make_staff(superuser=True), actor_role=ActorRole.ADMIN, note="x")
    return req


R = reverse
ENDPOINTS = [
    Endpoint("category list", "manage_library", "get", lambda fx: R("admin_panel:plan_category_list")),
    Endpoint("category create form", "manage_library", "get", lambda fx: R("admin_panel:plan_category_create")),
    Endpoint("category create", "manage_library", "post", lambda fx: R("admin_panel:plan_category_create"),
             lambda fx: {"name": uniq(), "is_active": "on"}),
    Endpoint("category edit form", "manage_library", "get", lambda fx: R("admin_panel:plan_category_update", args=[_cat(fx).pk])),
    Endpoint("category edit", "manage_library", "post", lambda fx: R("admin_panel:plan_category_update", args=[_cat(fx).pk]),
             lambda fx: {"name": uniq(), "is_active": "on"}),
    Endpoint("category delete", "manage_library", "post", lambda fx: R("admin_panel:plan_category_delete", args=[_cat(fx).pk])),
    Endpoint("exercise list", "manage_library", "get", lambda fx: R("admin_panel:plan_exercise_list")),
    Endpoint("exercise create form", "manage_library", "get", lambda fx: R("admin_panel:plan_exercise_create")),
    Endpoint("exercise create", "manage_library", "post", lambda fx: R("admin_panel:plan_exercise_create"),
             lambda fx: {"category": ExerciseCategory.objects.create(name=uniq()).pk, "name": uniq(), "sort_order": "0", "is_active": "on"}),
    Endpoint("exercise edit form", "manage_library", "get", lambda fx: R("admin_panel:plan_exercise_update", args=[_ex(fx).pk])),
    Endpoint("exercise edit", "manage_library", "post", lambda fx: R("admin_panel:plan_exercise_update", args=[_ex(fx).pk]),
             lambda fx: {"category": ExerciseCategory.objects.create(name=uniq()).pk, "name": uniq(), "sort_order": "1", "is_active": "on"}),
    Endpoint("exercise delete", "manage_library", "post", lambda fx: R("admin_panel:plan_exercise_delete", args=[_ex(fx).pk])),
    Endpoint("prices form", "change_planprice", "get", lambda fx: R("admin_panel:plan_price_edit")),
    Endpoint("prices save", "change_planprice", "post", lambda fx: R("admin_panel:plan_price_edit"), lambda fx: price_post()),
    Endpoint("settings form", "change_plansettings", "get", lambda fx: R("admin_panel:plan_settings_edit")),
    Endpoint("settings save", "change_plansettings", "post", lambda fx: R("admin_panel:plan_settings_edit"), lambda fx: settings_post()),
    Endpoint("holiday list", "view_planholiday", "get", lambda fx: R("admin_panel:plan_holiday_list")),
    Endpoint("holiday create form", "add_planholiday", "get", lambda fx: R("admin_panel:plan_holiday_create")),
    Endpoint("holiday create", "add_planholiday", "post", lambda fx: R("admin_panel:plan_holiday_create"),
             lambda fx: {"date": "1405/02/0%d" % (len(PlanHoliday.objects.all()) % 9 + 1), "title": "تست"}),
    Endpoint("holiday delete", "delete_planholiday", "post",
             lambda fx: R("admin_panel:plan_holiday_delete", args=[PlanHoliday.objects.create(date=date(2030, 1, 1 + (_n[0] % 27)), title=uniq()).pk])),
    Endpoint("request cancel", "cancel_request", "post", lambda fx: R("admin_panel:plan_request_cancel", args=[_in_progress(fx).pk]),
             lambda fx: {"reason": "عدم امکان ارائه"}),
    Endpoint("request refund", "refund_request", "post", lambda fx: R("admin_panel:plan_request_refund", args=[_refundable(fx).pk]),
             lambda fx: {"refund_reference": "TRK-1"}),
]


class Phase6MatrixTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.customer = make_customer()
        self.staff_none = make_staff()
        # Holds other plans permissions, never the one under test.
        self.staff_other = make_staff("view_planrequest", "verify_payment", "view_plansettings", "view_planprice")
        # Library gate is the custom permission: default model permissions alone are not enough.
        self.staff_model_perms = make_staff(
            "view_exercise", "add_exercise", "change_exercise", "delete_exercise",
            "view_exercisecategory", "add_exercisecategory", "change_exercisecategory", "delete_exercisecategory",
        )
        self.superuser = make_staff(superuser=True)

    def state(self):
        s = PlanSettings.load()
        return (
            ExerciseCategory.objects.count(), Exercise.objects.count(), PlanHoliday.objects.count(),
            tuple(PlanPrice.objects.order_by("id").values_list("base_price", "is_active")),
            s.max_concurrent, s.payment_card_number,
            tuple(PlanRequest.objects.order_by("id").values_list("status", "refund_state")),
        )

    def attempt(self, endpoint, user):
        url = endpoint.url_factory(None)
        data = endpoint.data_factory(None)
        if user is None:
            self.client.logout()
        else:
            self.client.force_login(user)
        before = self.state()
        response = getattr(self.client, endpoint.method)(url, data)
        return response, before

    def test_anonymous_is_redirected_to_the_admin_login(self):
        for ep in ENDPOINTS:
            with self.subTest(endpoint=ep.label):
                response, before = self.attempt(ep, None)
                self.assertEqual(response.status_code, 302)
                self.assertIn(R("admin_panel:login"), response.url)
                self.assertEqual(self.state(), before)

    def test_customer_and_staff_without_permission_are_denied(self):
        for who, user in (("customer", self.customer), ("staff_none", self.staff_none),
                          ("staff_other", self.staff_other), ("staff_model_perms", self.staff_model_perms)):
            for ep in ENDPOINTS:
                if who == "staff_model_perms" and ep.perm != "manage_library":
                    continue
                with self.subTest(user=who, endpoint=ep.label):
                    response, before = self.attempt(ep, user)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(self.state(), before)

    def test_staff_with_exactly_the_required_permission_is_allowed(self):
        for ep in ENDPOINTS:
            with self.subTest(endpoint=ep.label):
                user = make_staff(ep.perm)
                response, _ = self.attempt(ep, user)
                self.assertEqual(response.status_code, ep.success)

    def test_superuser_is_allowed_everywhere(self):
        for ep in ENDPOINTS:
            with self.subTest(endpoint=ep.label):
                response, _ = self.attempt(ep, self.superuser)
                self.assertEqual(response.status_code, ep.success)

    def test_every_plan_admin_url_is_covered_by_a_matrix(self):
        """No plan_* admin URL may exist without a permission-matrix test."""
        from django.urls import resolve

        from admin_panel import urls as admin_urls

        all_names = {p.name for p in admin_urls.urlpatterns if (p.name or "").startswith("plan_")}
        # covered by their own matrices: test_admin_payment_review (payment review) and
        # test_editor_access (content editor, copy, delivery and version history)
        phase5 = {"plan_request_list", "plan_receipt_queue", "plan_request_detail",
                  "plan_payment_approve", "plan_payment_reject"}
        phase5 |= {n for n in all_names if n.startswith(("plan_editor", "plan_version"))}
        covered_here = {resolve(ep.url_factory(None)).url_name for ep in ENDPOINTS}
        self.assertEqual(all_names - phase5, covered_here)

    def test_state_machine_still_guards_cancel_and_refund_actions(self):
        """The view permission is not the only line of defence for T11/T12 and refunds."""
        from django.core.exceptions import PermissionDenied

        from plans.models import ActorRole
        from plans.services import payments
        from plans.services.exceptions import TransitionNotAllowed
        from plans.services.state_machine import transition

        req = make_request("in_progress")
        with self.assertRaises(TransitionNotAllowed):
            transition(req, "cancelled", actor=self.staff_other, actor_role=ActorRole.ADMIN, note="x")
        refundable = _refundable(None)
        with self.assertRaises(PermissionDenied):
            payments.mark_refunded(refundable, actor=self.staff_other, refund_reference="X")
