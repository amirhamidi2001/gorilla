import os
import shutil
import tempfile
from io import BytesIO

from core.imaging import HEIF_AVAILABLE
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models
from django.test import SimpleTestCase, override_settings
from django.test.utils import isolate_apps
from PIL import Image

from plans.fields import MAX_UPLOAD_BYTES, PrivateUploadField, process_upload
from plans.storage import PrivateStorage, get_private_storage

MINIMAL_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 10 10]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def image_bytes(fmt="PNG", size=(40, 30), color=(200, 30, 30), **save_kwargs):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def upload(name, data, content_type="application/octet-stream"):
    return SimpleUploadedFile(name, data, content_type=content_type)


class PrivateUploadBase(SimpleTestCase):
    def setUp(self):
        self.private_root = tempfile.mkdtemp()
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.private_root, True)
        self.addCleanup(shutil.rmtree, self.media_root, True)
        self.enterContext(
            override_settings(
                PRIVATE_MEDIA_ROOT=self.private_root, MEDIA_ROOT=self.media_root
            )
        )


class PrivateStorageTests(PrivateUploadBase):
    def test_root_follows_setting_and_is_outside_media(self):
        storage = get_private_storage()
        self.assertEqual(storage.location, os.path.abspath(self.private_root))
        self.assertNotEqual(
            os.path.commonpath([storage.location, os.path.abspath(settings.MEDIA_ROOT)]),
            os.path.abspath(settings.MEDIA_ROOT),
        )

    def test_has_no_public_url(self):
        with self.assertRaises(ValueError):
            PrivateStorage().url("plans/x.webp")

    def test_real_settings_keep_private_root_outside_media(self):
        from core import settings as project_settings

        private = os.path.abspath(project_settings.PRIVATE_MEDIA_ROOT)
        media = os.path.abspath(project_settings.MEDIA_ROOT)
        self.assertNotEqual(os.path.commonpath([private, media]), media)
        self.assertNotEqual(private, media)


@isolate_apps("plans")
class PrivateUploadFieldTests(PrivateUploadBase):
    _counter = 0

    def make_model(self, **field_kwargs):
        type(self)._counter += 1

        def allows_pdf(instance):
            return instance.kind == "blood_test"

        Meta = type("Meta", (), {"app_label": "plans"})
        return type(
            f"Doc{type(self)._counter}",
            (models.Model,),
            {
                "__module__": __name__,
                "kind": models.CharField(max_length=20, default="body_photo"),
                "file": PrivateUploadField(**field_kwargs),
                "allows_pdf": allows_pdf,
                "Meta": Meta,
            },
        )

    def assert_private(self, doc):
        path = doc.file.path
        self.assertTrue(os.path.exists(path))
        self.assertTrue(path.startswith(os.path.abspath(self.private_root)))
        self.assertFalse(os.listdir(self.media_root), "nothing may land in MEDIA_ROOT")
        with self.assertRaises(ValueError):
            doc.file.url

    # --- images -> webp ---------------------------------------------------

    def test_png_becomes_webp_in_private_storage(self):
        Doc = self.make_model()
        doc = Doc()
        doc.file.save("My Photo.PNG", upload("My Photo.PNG", image_bytes("PNG")), save=False)
        self.assertTrue(doc.file.name.endswith(".webp"))
        self.assertRegex(doc.file.name, r"^plans/doc\d+/\d{4}/\d{2}/[0-9a-f]{32}\.webp$")
        self.assertNotIn("My Photo", doc.file.name)  # original name never in the path
        self.assert_private(doc)
        with Image.open(doc.file.path) as im:
            self.assertEqual(im.format, "WEBP")

    def test_jpeg_exif_is_stripped(self):
        exif = Image.Exif()
        exif[0x010F] = "SecretCam"  # Make
        exif[0x0110] = "Model-X"
        data = image_bytes("JPEG", exif=exif.tobytes())
        with Image.open(BytesIO(data)) as probe:
            self.assertIn("SecretCam", str(probe.getexif().get(0x010F)))
        Doc = self.make_model()
        doc = Doc()
        doc.file.save("p.jpg", upload("p.jpg", data), save=False)
        with Image.open(doc.file.path) as im:
            self.assertEqual(im.format, "WEBP")
            self.assertNotIn("SecretCam", str(dict(im.getexif())))
        with open(doc.file.path, "rb") as fh:
            self.assertNotIn(b"SecretCam", fh.read())

    def test_already_webp_is_accepted(self):
        Doc = self.make_model()
        doc = Doc()
        doc.file.save("a.webp", upload("a.webp", image_bytes("WEBP")), save=False)
        self.assert_private(doc)

    def test_heic_becomes_webp(self):
        if not HEIF_AVAILABLE:
            self.skipTest("pillow-heif is not installed")
        Doc = self.make_model()
        doc = Doc()
        doc.file.save("iphone.HEIC", upload("iphone.HEIC", image_bytes("HEIF")), save=False)
        self.assertTrue(doc.file.name.endswith(".webp"))
        self.assert_private(doc)
        with Image.open(doc.file.path) as im:
            self.assertEqual(im.format, "WEBP")

    # --- rejections -------------------------------------------------------

    def test_rejects_disallowed_types(self):
        Doc = self.make_model(allow_pdf=True)
        cases = {
            "script.exe": b"MZ\x90\x00 not an image",
            "page.html": b"<html><script>alert(1)</script></html>",
            "note.txt": b"hello",
            "vector.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
            "archive.zip": b"PK\x03\x04 zipdata",
            "noext": b"whatever",
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                doc = Doc()
                with self.assertRaises(ValidationError):
                    doc.file.save(name, upload(name, data), save=False)
        self.assertEqual(os.listdir(self.private_root), [])

    def test_rejects_corrupt_and_truncated_images(self):
        Doc = self.make_model()
        good = image_bytes("PNG", size=(200, 200))
        for name, data in {
            "bad.png": b"\x89PNG\r\n\x1a\n" + b"garbage",
            "cut.png": good[: len(good) // 2],
            "fake.jpg": b"this is text pretending to be a jpeg",
        }.items():
            with self.subTest(name=name):
                with self.assertRaises(ValidationError):
                    Doc().file.save(name, upload(name, data), save=False)

    def test_image_with_wrong_extension_is_rejected(self):
        Doc = self.make_model()
        with self.assertRaises(ValidationError):
            Doc().file.save("photo.exe", upload("photo.exe", image_bytes("PNG")), save=False)

    def test_rejects_oversize(self):
        Doc = self.make_model(allow_pdf=True)
        too_big = MINIMAL_PDF + b"0" * (MAX_UPLOAD_BYTES + 1 - len(MINIMAL_PDF))
        self.assertGreater(len(too_big), MAX_UPLOAD_BYTES)
        with self.assertRaises(ValidationError) as ctx:
            Doc().file.save("big.pdf", upload("big.pdf", too_big), save=False)
        self.assertEqual(ctx.exception.code, "file_too_large")

    def test_exactly_at_limit_is_accepted(self):
        Doc = self.make_model(allow_pdf=True)
        data = MINIMAL_PDF + b"0" * (MAX_UPLOAD_BYTES - len(MINIMAL_PDF))
        self.assertEqual(len(data), MAX_UPLOAD_BYTES)
        doc = Doc()
        doc.file.save("edge.pdf", upload("edge.pdf", data), save=False)
        self.assert_private(doc)

    # --- PDF rules --------------------------------------------------------

    def test_pdf_rejected_when_not_allowed(self):
        Doc = self.make_model()
        with self.assertRaises(ValidationError) as ctx:
            Doc().file.save("x.pdf", upload("x.pdf", MINIMAL_PDF), save=False)
        self.assertEqual(ctx.exception.code, "pdf_not_allowed")

    def test_pdf_accepted_when_allowed_and_stored_unchanged(self):
        Doc = self.make_model(allow_pdf=True)
        doc = Doc()
        doc.file.save("lab.pdf", upload("lab.pdf", MINIMAL_PDF), save=False)
        self.assertTrue(doc.file.name.endswith(".pdf"))
        self.assert_private(doc)
        with open(doc.file.path, "rb") as fh:
            self.assertEqual(fh.read(), MINIMAL_PDF)

    def test_fake_pdf_is_rejected_by_magic_bytes(self):
        Doc = self.make_model(allow_pdf=True)
        with self.assertRaises(ValidationError) as ctx:
            Doc().file.save("fake.pdf", upload("fake.pdf", b"not really a pdf"), save=False)
        self.assertEqual(ctx.exception.code, "invalid_pdf")

    def test_pdf_with_image_extension_is_still_a_pdf(self):
        # The content decides, not the file name: it must follow the PDF rules.
        Doc = self.make_model()
        with self.assertRaises(ValidationError):
            Doc().file.save("sneaky.jpg", upload("sneaky.jpg", MINIMAL_PDF), save=False)

    def test_pdf_allowed_per_instance_attribute(self):
        Doc = self.make_model(pdf_allowed_attr="allows_pdf")
        blood = Doc(kind="blood_test")
        blood.file.save("lab.pdf", upload("lab.pdf", MINIMAL_PDF), save=False)
        self.assertTrue(blood.file.name.endswith(".pdf"))
        photo = Doc(kind="body_photo")
        with self.assertRaises(ValidationError):
            photo.file.save("lab.pdf", upload("lab.pdf", MINIMAL_PDF), save=False)

    # --- model validation (forms) ----------------------------------------

    def test_clean_fields_validates_new_uploads(self):
        Doc = self.make_model(pdf_allowed_attr="allows_pdf")
        doc = Doc(kind="body_photo")
        doc.file = upload("lab.pdf", MINIMAL_PDF)
        with self.assertRaises(ValidationError) as ctx:
            doc.clean_fields()
        self.assertIn("file", ctx.exception.message_dict)

        ok = Doc(kind="blood_test")
        ok.file = upload("lab.pdf", MINIMAL_PDF)
        ok.clean_fields()  # no error

        photo = Doc(kind="body_photo")
        photo.file = upload("p.png", image_bytes("PNG"))
        photo.clean_fields()

    def test_formfield_accept_attribute(self):
        Doc = self.make_model(allow_pdf=True)
        accept = Doc._meta.get_field("file").formfield().widget.attrs["accept"]
        self.assertIn("application/pdf", accept)
        Plain = self.make_model()
        self.assertNotIn("pdf", Plain._meta.get_field("file").formfield().widget.attrs["accept"])

    def test_deconstruct_is_minimal(self):
        Doc = self.make_model(allow_pdf=True, pdf_allowed_attr="allows_pdf")
        _name, _path, _args, kwargs = Doc._meta.get_field("file").deconstruct()
        self.assertEqual(kwargs, {"allow_pdf": True, "pdf_allowed_attr": "allows_pdf"})


class ProcessUploadTests(SimpleTestCase):
    def test_returns_kind(self):
        _file, kind = process_upload(upload("a.png", image_bytes("PNG")))
        self.assertEqual(kind, "image")
        file, kind = process_upload(upload("a.pdf", MINIMAL_PDF), allow_pdf=True)
        self.assertEqual((kind, file.name), ("pdf", "a.pdf"))
