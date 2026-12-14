"""Phase 11: private file serving (access matrix, DEBUG/X-Accel switch, MEDIA_ROOT hygiene)."""

import os
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from plans.models import PaymentReceipt, PlanRequestAttachment
from plans.pdf import PdfUnavailable, font_paths, weasyprint_available
from plans.services.state_machine import transition
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase, image_upload, pdf_upload

REPO_ROOT = Path(settings.BASE_DIR).parent


def consume(response):
    """Read a streamed file so the test client closes it (never call ``close()`` here)."""
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


class PrivateFilesBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.owner = make_customer()
        self.req = make_request("in_progress", user=self.owner)
        self.photo = PlanRequestAttachment.objects.create(request=self.req, kind="body_photo", file=image_upload())
        self.lab = PlanRequestAttachment.objects.create(request=self.req, kind="blood_test", file=pdf_upload())
        self.receipt = self.req.receipts.first()
        self.assertIsNotNone(self.receipt)

    def urls(self):
        return {
            "photo": reverse("plans:attachment_file", args=[self.req.pk, self.photo.pk]),
            "lab": reverse("plans:attachment_file", args=[self.req.pk, self.lab.pk]),
            "receipt": reverse("plans:receipt_file", args=[self.req.pk, self.receipt.pk]),
        }


class RouteTests(PrivateFilesBase):
    def test_private_files_live_under_plans_files(self):
        for name, url in self.urls().items():
            with self.subTest(name=name):
                self.assertTrue(url.startswith("/plans/files/"), url)
        self.assertTrue(reverse("plans:version_pdf", args=[1, 1]).startswith("/plans/files/"))


class AccessMatrixTests(PrivateFilesBase):
    def test_anonymous_is_redirected_to_login(self):
        for name, url in self.urls().items():
            with self.subTest(name=name):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("accounts:login"), response["Location"])

    def test_other_customer_gets_404(self):
        self.client.force_login(make_customer())
        for name, url in self.urls().items():
            with self.subTest(name=name):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_owner_gets_the_file(self):
        self.client.force_login(self.owner)
        for name, url in self.urls().items():
            with self.subTest(name=name):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Cache-Control"], "private, no-store")
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                consume(response)

    def test_authorized_staff_get_the_file(self):
        allowed = {
            "photo": "plans.view_planrequestattachment",
            "lab": "plans.view_planrequestattachment",
            "receipt": "plans.view_paymentreceipt",
        }
        for name, url in self.urls().items():
            with self.subTest(name=name):
                self.client.force_login(make_staff(allowed[name]))
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                consume(response)

    def test_payment_reviewer_can_see_receipts_but_not_attachments(self):
        self.client.force_login(make_staff("plans.verify_payment"))
        urls = self.urls()
        self.assertEqual(self.client.get(urls["receipt"]).status_code, 200)
        self.assertEqual(self.client.get(urls["photo"]).status_code, 404)

    def test_staff_without_the_permission_gets_404(self):
        self.client.force_login(make_staff("plans.view_planrequest"))
        for name, url in self.urls().items():
            with self.subTest(name=name):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_mismatched_request_id_is_404_even_for_the_owner(self):
        other = make_request("in_progress", user=self.owner)
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.get(reverse("plans:attachment_file", args=[other.pk, self.photo.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.get(reverse("plans:receipt_file", args=[other.pk, self.receipt.pk])).status_code, 404
        )

    def test_purged_attachment_is_404(self):
        from django.utils import timezone

        PlanRequestAttachment.objects.filter(pk=self.photo.pk).update(purged_at=timezone.now(), file="")
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.urls()["photo"]).status_code, 404)

    def test_post_is_not_allowed(self):
        self.client.force_login(self.owner)
        for url in self.urls().values():
            self.assertEqual(self.client.post(url).status_code, 405)

    @skipUnless(weasyprint_available(), "WeasyPrint/pango is not available")
    def test_pdf_access_matrix(self):
        try:
            font_paths()
        except PdfUnavailable:
            self.skipTest("bundled font not available")
        staff = make_staff("plans.change_planversion")
        transition(self.req, "delivered", actor=staff, actor_role="admin")
        url = reverse("plans:version_pdf", args=[self.req.pk, 1])
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(make_customer())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(make_staff("plans.view_planversion"))
        self.assertEqual(self.client.get(url).status_code, 200)


class ServingModeTests(PrivateFilesBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)

    def test_debug_streams_with_fileresponse_even_if_a_prefix_is_set(self):
        with override_settings(DEBUG=True, PLANS_X_ACCEL_PREFIX="/protected"):
            response = self.client.get(self.urls()["photo"])
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("X-Accel-Redirect", response)
        self.assertTrue(response.streaming)
        self.assertTrue(b"".join(response.streaming_content).startswith(b"RIFF"))  # WebP

    def test_production_hands_the_file_to_nginx(self):
        with override_settings(DEBUG=False, PLANS_X_ACCEL_PREFIX="/protected"):
            response = self.client.get(self.urls()["photo"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Accel-Redirect"], f"/protected/{self.photo.file.name}")
        self.assertEqual(response.content, b"")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("filename=", response["Content-Disposition"])

    def test_the_default_prefix_matches_the_nginx_location(self):
        # settings default is what production gets when the env var is not set
        self.assertEqual(settings.PLANS_X_ACCEL_PREFIX or "/protected", "/protected")

    def test_access_is_checked_before_any_accel_header(self):
        self.client.force_login(make_customer())
        with override_settings(DEBUG=False, PLANS_X_ACCEL_PREFIX="/protected"):
            response = self.client.get(self.urls()["photo"])
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("X-Accel-Redirect", response)

    def test_missing_file_on_disk_is_404(self):
        self.photo.file.storage.delete(self.photo.file.name)
        with override_settings(DEBUG=False, PLANS_X_ACCEL_PREFIX="/protected"):
            self.assertEqual(self.client.get(self.urls()["photo"]).status_code, 404)


class NoPrivateFileUnderMediaRootTests(PrivateFilesBase):
    def test_roots_are_disjoint(self):
        media, private = Path(self.media_root).resolve(), Path(self.private_root).resolve()
        self.assertNotIn(media, private.parents)
        self.assertNotIn(private, media.parents)
        self.assertNotEqual(media, private)

    def test_all_sensitive_files_are_private_and_media_root_stays_empty(self):
        for fieldfile in (self.photo.file, self.lab.file, self.receipt.image):
            with self.subTest(name=fieldfile.name):
                self.assertTrue(fieldfile.path.startswith(self.private_root + os.sep))
                self.assertFalse(fieldfile.path.startswith(self.media_root))
                with self.assertRaises(ValueError):
                    fieldfile.url
        leftovers = [p for p in Path(self.media_root).rglob("*") if p.is_file()]
        self.assertEqual(leftovers, [])
        self.assertTrue(any(p.is_file() for p in Path(self.private_root).rglob("*")))

    def test_real_settings_keep_private_media_outside_media_root(self):
        # ``setUp`` overrides both roots, so read the project's own configuration.
        from importlib import import_module

        conf = import_module("core.settings")
        media, private = Path(conf.MEDIA_ROOT).resolve(), Path(conf.PRIVATE_MEDIA_ROOT).resolve()
        self.assertNotIn(media, private.parents)
        self.assertNotIn(private, media.parents)
        self.assertNotEqual(media, private)

    def test_model_fields_use_the_private_storage(self):
        from plans.models import PlanVersion
        from plans.storage import PrivateStorage

        for model, name in ((PlanRequestAttachment, "file"), (PaymentReceipt, "image"), (PlanVersion, "pdf_file")):
            with self.subTest(model=model.__name__):
                storage = model._meta.get_field(name).storage
                self.assertIsInstance(storage, PrivateStorage)


class NginxConfigTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        self.conf = (REPO_ROOT / "deploy" / "nginx.conf").read_text()

    def test_protected_location_is_internal_and_not_under_media(self):
        block = self.conf.split("location /protected/", 1)[1].split("}", 1)[0]
        self.assertIn("internal;", block)
        self.assertIn("alias /srv/gorilla/core/private_media/;", block)
        self.assertNotIn("/media/", block)

    def test_media_aliases_do_not_cover_private_media(self):
        for line in self.conf.splitlines():
            if "alias" in line and "/media/" in line:
                self.assertNotIn("private_media", line)
