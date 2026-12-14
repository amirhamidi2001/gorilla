from io import StringIO

from admin_panel.permissions import (
    PLAN_PERMS,
    PLAN_VIEWER_PERMS,
    ROLE_ADMIN,
    ROLE_PERMISSIONS,
    ROLE_VIEWER,
    VIEW_ONLY_PERMS,
)
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase

from plans.tests.helpers import make_user


def perm_strings(model_label_to_codenames):
    return {f"plans.{c}" for c in model_label_to_codenames}


class PlanPermissionTests(TestCase):
    def test_custom_permissions_exist(self):
        wanted = {
            "planrequest": {"verify_payment", "cancel_request", "refund_request", "force_status"},
            "exercise": {"manage_library"},
        }
        for model, codenames in wanted.items():
            for codename in codenames:
                with self.subTest(codename=codename):
                    self.assertTrue(
                        Permission.objects.filter(
                            content_type__app_label="plans",
                            content_type__model=model,
                            codename=codename,
                        ).exists()
                    )

    def test_default_view_and_change_permissions_exist(self):
        for codename in ("view_clientprofile", "view_planrequest", "change_planrequest"):
            self.assertTrue(
                Permission.objects.filter(
                    content_type__app_label="plans", codename=codename
                ).exists(),
                codename,
            )

    def test_every_listed_permission_resolves(self):
        for role, perms in ROLE_PERMISSIONS.items():
            for perm in perms:
                app_label, codename = perm.split(".")
                with self.subTest(role=role, perm=perm):
                    self.assertTrue(
                        Permission.objects.filter(
                            content_type__app_label=app_label, codename=codename
                        ).exists()
                    )

    def test_setup_admin_roles_reports_nothing_missing(self):
        out = StringIO()
        call_command("setup_admin_roles", stdout=out)
        self.assertNotIn("یافت‌نشده", out.getvalue())

    def test_admin_role_gets_plan_permissions(self):
        self.assertTrue(set(PLAN_PERMS) <= set(ROLE_PERMISSIONS[ROLE_ADMIN]))
        call_command("setup_admin_roles", stdout=StringIO())
        staff = make_user(is_staff=True)
        staff.groups.add(Group.objects.get(name=ROLE_ADMIN))
        for codename in ("verify_payment", "cancel_request", "refund_request",
                         "manage_library", "view_clientprofile", "change_planrequest"):
            self.assertTrue(staff.has_perm(f"plans.{codename}"), codename)

    def test_force_status_is_superuser_only(self):
        self.assertNotIn("plans.force_status", PLAN_PERMS)
        for perms in ROLE_PERMISSIONS.values():
            self.assertNotIn("plans.force_status", perms)
        call_command("setup_admin_roles", stdout=StringIO())
        staff = make_user(is_staff=True)
        staff.groups.add(Group.objects.get(name=ROLE_ADMIN))
        self.assertFalse(staff.has_perm("plans.force_status"))
        root = make_user(is_staff=True, is_superuser=True)
        self.assertTrue(root.has_perm("plans.force_status"))

    def test_viewer_gets_view_only_and_no_health_data(self):
        viewer_perms = set(ROLE_PERMISSIONS[ROLE_VIEWER])
        plan_viewer = {p for p in viewer_perms if p.startswith("plans.")}
        self.assertTrue(plan_viewer)
        self.assertTrue(all(p.split(".")[1].startswith("view_") for p in plan_viewer))
        self.assertEqual(plan_viewer, {p for p in VIEW_ONLY_PERMS if p.startswith("plans.")})
        self.assertEqual(
            plan_viewer, {p for p in PLAN_VIEWER_PERMS if p.split(".")[1].startswith("view_")}
        )
        for sensitive in ("plans.view_clientprofile", "plans.view_planrequestattachment",
                          "plans.view_paymentreceipt", "plans.view_plannotification"):
            self.assertNotIn(sensitive, viewer_perms)
        self.assertIn("plans.view_planrequest", viewer_perms)

    def test_other_roles_do_not_receive_plan_permissions(self):
        for role, perms in ROLE_PERMISSIONS.items():
            if role in (ROLE_ADMIN, ROLE_VIEWER):
                continue
            self.assertFalse([p for p in perms if p.startswith("plans.")], role)

    def test_existing_roles_are_unchanged_apart_from_plans(self):
        # Guards against accidentally dropping a pre-existing permission.
        admin_perms = set(ROLE_PERMISSIONS[ROLE_ADMIN])
        for perm in ("shop.view_product", "order.change_order_status", "blog.publish_article",
                     "accounts.view_user", "website.view_contact"):
            self.assertIn(perm, admin_perms)
