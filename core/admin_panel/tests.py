from accounts.models import User
from admin_panel.models import AuditLog
from admin_panel.services import (
    change_order_status,
    delete_user_account,
    set_user_superuser,
)
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from order.models import Order
from shop.models import Category, Product


def make_order(user, status="pending"):
    return Order.objects.create(
        user=user,
        shipping_full_name="تست",
        shipping_phone="09120000000",
        shipping_address_line1="خیابان تست",
        shipping_city="تهران",
        shipping_state="تهران",
        shipping_postal_code="1234567890",
        payment_receipt="payment_receipts/test.jpg",
        subtotal=100000,
        shipping_cost=0,
        total=100000,
        status=status,
    )


class AdminPanelAccessTests(TestCase):
    """Section 14 of the spec: anonymous/normal/staff/staff+perm/superuser matrix."""

    def setUp(self):
        self.anonymous_url = reverse("admin_panel:dashboard")
        self.user_list_url = reverse("admin_panel:user_list")

        self.normal_user = User.objects.create_user(
            email="customer@example.com", password="pass12345"
        )

        self.staff_no_perm = User.objects.create_user(
            email="staff-noperm@example.com", password="pass12345", is_staff=True
        )

        self.staff_with_perm = User.objects.create_user(
            email="staff-perm@example.com", password="pass12345", is_staff=True
        )
        perm = Permission.objects.get(
            content_type__app_label="accounts", codename="view_user"
        )
        self.staff_with_perm.user_permissions.add(perm)

        self.superuser = User.objects.create_superuser(
            email="root@example.com", password="pass12345"
        )

    def test_anonymous_redirected_to_admin_login(self):
        response = self.client.get(self.user_list_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin_panel:login"), response.url)

    def test_normal_user_gets_403(self):
        self.client.login(email="customer@example.com", password="pass12345")
        response = self.client.get(self.user_list_url)
        self.assertEqual(response.status_code, 403)

    def test_staff_without_permission_gets_403(self):
        self.client.login(email="staff-noperm@example.com", password="pass12345")
        response = self.client.get(self.user_list_url)
        self.assertEqual(response.status_code, 403)

    def test_staff_with_permission_is_allowed(self):
        self.client.login(email="staff-perm@example.com", password="pass12345")
        response = self.client.get(self.user_list_url)
        self.assertEqual(response.status_code, 200)

    def test_superuser_is_always_allowed(self):
        self.client.login(email="root@example.com", password="pass12345")
        response = self.client.get(self.user_list_url)
        self.assertEqual(response.status_code, 200)

    def test_public_site_login_cannot_reach_admin_login_form(self):
        """A non-staff account must not be able to authenticate through the admin login."""
        response = self.client.post(
            reverse("admin_panel:login"),
            {"email": "customer@example.com", "password": "pass12345"},
        )
        self.assertEqual(response.status_code, 200)  # re-renders the form with an error
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_permission_denial_is_audit_logged(self):
        self.client.login(email="customer@example.com", password="pass12345")
        self.client.get(self.user_list_url)
        self.assertTrue(AuditLog.objects.filter(action="permission_denied").exists())


class OrderWorkflowTests(TestCase):
    """Section 19: order status transitions must follow the allowed workflow."""

    def setUp(self):
        self.manager = User.objects.create_user(
            email="order-manager@example.com", password="pass12345", is_staff=True
        )
        perm = Permission.objects.get(
            content_type__app_label="order", codename="change_order_status"
        )
        self.manager.user_permissions.add(perm)
        self.customer = User.objects.create_user(
            email="buyer@example.com", password="pass12345"
        )
        self.superuser = User.objects.create_superuser(
            email="root2@example.com", password="pass12345"
        )

    def test_valid_transition_succeeds(self):
        order = make_order(self.customer, status="pending")
        request = _FakeRequest(self.manager)
        change_order_status(request, order, "payment_verified")
        order.refresh_from_db()
        self.assertEqual(order.status, "payment_verified")

    def test_invalid_transition_is_rejected_for_regular_staff(self):
        order = make_order(self.customer, status="pending")
        request = _FakeRequest(self.manager)
        with self.assertRaises(ValidationError):
            change_order_status(request, order, "delivered")
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_superuser_can_force_any_transition(self):
        order = make_order(self.customer, status="pending")
        request = _FakeRequest(self.superuser)
        change_order_status(request, order, "delivered")
        order.refresh_from_db()
        self.assertEqual(order.status, "delivered")

    def test_missing_permission_is_denied(self):
        order = make_order(self.customer, status="pending")
        request = _FakeRequest(self.customer)
        with self.assertRaises(PermissionDenied):
            change_order_status(request, order, "payment_verified")


class SuperuserProtectionTests(TestCase):
    """Section 54: superuser cannot be self-demoted, and the last superuser is protected."""

    def setUp(self):
        self.root = User.objects.create_superuser(
            email="root3@example.com", password="pass12345"
        )
        self.other_super = User.objects.create_superuser(
            email="root4@example.com", password="pass12345"
        )
        self.staff = User.objects.create_user(
            email="staff2@example.com", password="pass12345", is_staff=True
        )

    def test_superuser_cannot_demote_self(self):
        request = _FakeRequest(self.root)
        with self.assertRaises(PermissionDenied):
            set_user_superuser(request, self.root, False)

    def test_superuser_can_promote_a_staff_member(self):
        request = _FakeRequest(self.root)
        set_user_superuser(request, self.staff, True)
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.is_superuser)

    def test_non_superuser_cannot_grant_superuser(self):
        request = _FakeRequest(self.staff)
        with self.assertRaises(PermissionDenied):
            set_user_superuser(request, self.staff, True)

    def test_cannot_delete_last_superuser(self):
        User.objects.filter(pk=self.other_super.pk).delete()
        request = _FakeRequest(self.root)
        # root is now the only superuser; nobody (not even root) can delete themselves,
        # and there is no other superuser to delete root on their behalf.
        with self.assertRaises(PermissionDenied):
            delete_user_account(request, self.root)


class _FakeRequest:
    """Minimal request stand-in for calling service functions directly in tests."""

    class _Meta(dict):
        pass

    def __init__(self, user):
        self.user = user
        self.META = {"REMOTE_ADDR": "127.0.0.1"}
