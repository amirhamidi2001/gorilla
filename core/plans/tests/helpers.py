import itertools
import shutil
import tempfile
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from PIL import Image

from plans.models import PlanRequest

User = get_user_model()

MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


_user_counter = itertools.count(1)


def make_user(email=None, password=None, **extra):
    # No password by default: skips slow hashing; tests log in with force_login().
    email = email or f"customer{next(_user_counter)}@example.invalid"
    return User.objects.create_user(email=email, password=password, **extra)


def make_request(user=None, **kwargs):
    user = user or make_user()
    return PlanRequest.objects.create(user=user, **kwargs)


def image_upload(name="photo.png", fmt="PNG", size=(40, 30), color=(30, 120, 200)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def pdf_upload(name="lab.pdf"):
    return SimpleUploadedFile(name, MINIMAL_PDF, content_type="application/pdf")


class PlansTestCase(TestCase):
    """TestCase with throw-away MEDIA_ROOT and PRIVATE_MEDIA_ROOT directories."""

    def setUp(self):
        super().setUp()
        self.media_root = tempfile.mkdtemp()
        self.private_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, True)
        self.addCleanup(shutil.rmtree, self.private_root, True)
        self.enterContext(
            override_settings(
                MEDIA_ROOT=self.media_root,
                PRIVATE_MEDIA_ROOT=self.private_root,
                # Tests run with DEBUG=False; stream files unless a test opts into X-Accel.
                PLANS_X_ACCEL_PREFIX="",
            )
        )

    def assertDBRejects(self, func, *args, **kwargs):
        """Run ``func`` expecting a database constraint violation (transaction-safe)."""
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                func(*args, **kwargs)
