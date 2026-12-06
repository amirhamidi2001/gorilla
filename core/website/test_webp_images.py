"""Tests for automatic WebP conversion of uploaded images."""

import os
import shutil
import tempfile
from io import BytesIO, StringIO

from dashboard.forms import PersonalInfoForm
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image
from shop.models import Brand, Category, Product, ProductImage

from core.imaging import ImageConversionError, convert_to_webp, validate_image_extension

User = get_user_model()


def make_image_bytes(fmt, size=(40, 30), mode="RGB", color=None, **save_kwargs):
    im = Image.new(mode, size, color if color is not None else "red")
    buf = BytesIO()
    im.save(buf, fmt, **save_kwargs)
    return buf.getvalue()


def noisy_png_bytes(size=(200, 200)):
    """Incompressible image, so cutting the file in half really truncates pixel data."""
    im = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    buf = BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def upload(name, data, content_type="application/octet-stream"):
    return SimpleUploadedFile(name, data, content_type=content_type)


def open_result(content_file):
    im = Image.open(BytesIO(content_file.read()))
    im.load()
    return im


class ConverterTests(SimpleTestCase):
    FORMATS = [
        ("photo.png", "PNG"),
        ("photo.jpg", "JPEG"),
        ("photo.jpeg", "JPEG"),
        ("photo.bmp", "BMP"),
        ("photo.tiff", "TIFF"),
        ("photo.tif", "TIFF"),
        ("photo.gif", "GIF"),
        ("photo.heic", "HEIF"),
        ("PHOTO.HEIC", "HEIF"),
        ("Photo.PNG", "PNG"),
        ("Photo.JPG", "JPEG"),
    ]

    def test_every_allowed_input_format_becomes_webp(self):
        for filename, fmt in self.FORMATS:
            with self.subTest(filename=filename):
                data = make_image_bytes(fmt)
                result = convert_to_webp(upload(filename, data), name=filename)
                self.assertTrue(result.name.endswith(".webp"), result.name)
                self.assertEqual(result.name, os.path.splitext(filename)[0] + ".webp")
                im = open_result(result)
                self.assertEqual(im.format, "WEBP")
                self.assertEqual(im.size, (40, 30))

    def test_uppercase_extension_is_normalised(self):
        result = convert_to_webp(
            upload("IMG_0001.HEIC", make_image_bytes("HEIF")), name="IMG_0001.HEIC"
        )
        self.assertEqual(result.name, "IMG_0001.webp")

    def test_rgba_transparency_is_preserved(self):
        data = make_image_bytes("PNG", mode="RGBA", color=(255, 0, 0, 0))
        im = open_result(convert_to_webp(upload("a.png", data)))
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.getchannel("A").getextrema(), (0, 0))

    def test_la_mode_keeps_alpha(self):
        data = make_image_bytes("PNG", mode="LA", color=(100, 0))
        im = open_result(convert_to_webp(upload("a.png", data)))
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.getchannel("A").getextrema(), (0, 0))

    def test_palette_with_transparency_keeps_alpha(self):
        src = Image.new("P", (20, 20), 0)
        src.putpalette([255, 0, 0] * 256)
        buf = BytesIO()
        src.save(buf, "PNG", transparency=0)
        im = open_result(convert_to_webp(upload("a.png", buf.getvalue())))
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.getchannel("A").getextrema(), (0, 0))

    def test_palette_without_transparency_becomes_rgb(self):
        src = Image.new("P", (20, 20), 1)
        src.putpalette([0, 0, 0, 10, 200, 30] + [0, 0, 0] * 254)
        buf = BytesIO()
        src.save(buf, "PNG")
        im = open_result(convert_to_webp(upload("a.png", buf.getvalue())))
        self.assertEqual(im.mode, "RGB")

    def test_cmyk_jpeg(self):
        data = make_image_bytes("JPEG", mode="CMYK", color=(0, 0, 0, 0))
        im = open_result(convert_to_webp(upload("a.jpg", data)))
        self.assertEqual(im.mode, "RGB")

    def test_grayscale_and_one_bit(self):
        for mode in ("L", "1"):
            with self.subTest(mode=mode):
                data = make_image_bytes("PNG", mode=mode, color=0)
                im = open_result(convert_to_webp(upload("a.png", data)))
                self.assertEqual(im.format, "WEBP")

    def test_16bit_tiff(self):
        im16 = Image.new("I;16", (16, 16), 40000)
        buf = BytesIO()
        im16.save(buf, "TIFF")
        im = open_result(convert_to_webp(upload("scan.tiff", buf.getvalue())))
        self.assertEqual(im.format, "WEBP")
        # 40000/256 ~= 156, i.e. mid-bright, not clipped to white or black
        self.assertTrue(100 < im.convert("L").getpixel((1, 1)) < 200)

    def test_exif_orientation_is_applied(self):
        src = Image.new("RGB", (40, 20), "blue")
        exif = Image.Exif()
        exif[0x0112] = 6  # rotate 90 degrees clockwise to display
        buf = BytesIO()
        src.save(buf, "JPEG", exif=exif)
        im = open_result(convert_to_webp(upload("rot.jpg", buf.getvalue())))
        self.assertEqual(im.size, (20, 40))
        self.assertNotIn("exif", im.info)  # EXIF (e.g. GPS) is not copied over

    def test_existing_webp_is_passed_through_untouched(self):
        data = make_image_bytes("WEBP", quality=77)
        result = convert_to_webp(upload("already.webp", data))
        self.assertEqual(result.read(), data)
        self.assertEqual(result.name, "already.webp")

    def test_webp_with_uppercase_extension_is_renamed_not_reencoded(self):
        data = make_image_bytes("WEBP")
        result = convert_to_webp(upload("Already.WEBP", data))
        self.assertEqual(result.name, "Already.webp")
        self.assertEqual(result.read(), data)

    def test_png_disguised_as_webp_is_really_converted(self):
        data = make_image_bytes("PNG")
        result = convert_to_webp(upload("fake.webp", data))
        self.assertEqual(open_result(result).format, "WEBP")

    def test_animated_gif_stays_animated_with_timings(self):
        # Frames must differ, otherwise Pillow merges identical GIF frames into one.
        frames = [
            Image.new("RGB", (20, 20), c).convert("P", palette=Image.ADAPTIVE)
            for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))
        ]
        buf = BytesIO()
        frames[0].save(
            buf,
            "GIF",
            save_all=True,
            append_images=frames[1:],
            duration=[50, 80, 120],
            loop=0,
        )
        im = Image.open(
            BytesIO(convert_to_webp(upload("anim.gif", buf.getvalue())).read())
        )
        self.assertEqual(im.format, "WEBP")
        self.assertTrue(getattr(im, "is_animated", False))
        self.assertEqual(im.n_frames, 3)
        durations = []
        for i in range(im.n_frames):
            im.seek(i)
            im.load()
            durations.append(im.info["duration"])
        self.assertEqual(durations, [50, 80, 120])

    def test_static_single_frame_gif(self):
        im = open_result(convert_to_webp(upload("s.gif", make_image_bytes("GIF"))))
        self.assertEqual(im.format, "WEBP")
        self.assertFalse(getattr(im, "is_animated", False))

    def test_fit_crops_to_exact_size(self):
        data = make_image_bytes("PNG", size=(300, 100))
        im = open_result(convert_to_webp(upload("a.png", data), fit=(80, 80)))
        self.assertEqual(im.size, (80, 80))

    def test_max_dimension_cap(self):
        data = make_image_bytes("PNG", size=(500, 200))
        im = open_result(convert_to_webp(upload("a.png", data), max_dimension=100))
        self.assertEqual(max(im.size), 100)

    def test_corrupt_data_is_rejected(self):
        with self.assertRaises(ImageConversionError):
            convert_to_webp(upload("a.png", b"this is not an image"))

    def test_truncated_image_is_rejected(self):
        data = noisy_png_bytes()
        with self.assertRaises(ImageConversionError):
            convert_to_webp(upload("a.png", data[: len(data) // 2]))

    def test_global_truncated_flag_is_overridden_and_restored(self):
        # WeasyPrint sets ImageFile.LOAD_TRUNCATED_IMAGES = True process-wide.
        # A half-uploaded photo must still be rejected, and the flag put back.
        from PIL import ImageFile

        data = noisy_png_bytes()
        previous = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        try:
            with self.assertRaises(ImageConversionError):
                convert_to_webp(upload("a.png", data[: len(data) // 2]))
            self.assertTrue(ImageFile.LOAD_TRUNCATED_IMAGES)
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous

    def test_extension_validator(self):
        for ok in (
            "a.png",
            "a.JPG",
            "a.jpeg",
            "a.BMP",
            "a.tiff",
            "a.gif",
            "a.HEIC",
            "a.webp",
        ):
            validate_image_extension(ContentFile(b"x", name=ok))
        for bad in ("a.pdf", "a.svg", "a.exe", "a.php", "a"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                validate_image_extension(ContentFile(b"x", name=bad))


class TempMediaMixin:
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix="gorilla-media-")
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()
        # FileSystemStorage caches MEDIA_ROOT lazily; reset via settings change signal.
        self.addCleanup(self.override.disable)
        self.addCleanup(shutil.rmtree, self.media, True)

    def files_under(self, sub):
        root = os.path.join(self.media, sub)
        found = []
        for base, _dirs, names in os.walk(root):
            found += [os.path.join(base, n) for n in names]
        return found


class ModelFieldTests(TempMediaMixin, TestCase):
    def test_upload_is_stored_as_webp_and_original_is_not_kept(self):
        brand = Brand.objects.create(
            name="B1", logo=upload("logo.PNG", make_image_bytes("PNG"))
        )
        brand.refresh_from_db()
        self.assertTrue(brand.logo.name.endswith(".webp"), brand.logo.name)
        self.assertTrue(default_storage.exists(brand.logo.name))
        self.assertTrue(brand.logo.url.endswith(".webp"))
        names = [os.path.basename(p) for p in self.files_under("brands")]
        self.assertEqual(names, [os.path.basename(brand.logo.name)])
        self.assertFalse(any(n.lower().endswith(".png") for n in names))

    def test_heic_upload_on_model(self):
        brand = Brand.objects.create(
            name="B2", logo=upload("IMG_1.HEIC", make_image_bytes("HEIF"))
        )
        self.assertTrue(brand.logo.name.endswith(".webp"))
        self.assertEqual(Image.open(brand.logo.path).format, "WEBP")

    def test_gallery_image_keeps_800x800_geometry(self):
        cat = Category.objects.create(name="C")
        prod = Product.objects.create(
            name="P", category=cat, price=1, stock=1, weight=1
        )
        gi = ProductImage.objects.create(
            product=prod,
            image=upload("g.jpg", make_image_bytes("JPEG", size=(1000, 400))),
        )
        self.assertTrue(gi.image.name.endswith(".webp"))
        self.assertEqual(Image.open(gi.image.path).size, (800, 800))

    def test_hologram_and_product_image(self):
        cat = Category.objects.create(name="C2")
        prod = Product.objects.create(
            name="P2",
            category=cat,
            price=1,
            stock=1,
            weight=1,
            image=upload("p.jpeg", make_image_bytes("JPEG")),
            hologram=upload("h.png", make_image_bytes("PNG")),
        )
        self.assertTrue(prod.image.name.endswith(".webp"))
        self.assertTrue(prod.hologram.name.endswith(".webp"))
        self.assertTrue(prod.medium.url.endswith(".webp"))  # imagekit spec still works

    def test_replaced_file_is_deleted_after_commit(self):
        brand = Brand.objects.create(
            name="B3", logo=upload("a.png", make_image_bytes("PNG"))
        )
        old = brand.logo.name
        brand.logo = upload("b.jpg", make_image_bytes("JPEG"))
        with self.captureOnCommitCallbacks(execute=True):
            brand.save()
        self.assertNotEqual(brand.logo.name, old)
        self.assertFalse(default_storage.exists(old))
        self.assertTrue(default_storage.exists(brand.logo.name))

    def test_replaced_file_kept_if_rolled_back(self):
        brand = Brand.objects.create(
            name="B3b", logo=upload("a.png", make_image_bytes("PNG"))
        )
        old = brand.logo.name
        brand.logo = upload("b.png", make_image_bytes("PNG"))
        brand.save()  # on_commit callbacks are NOT run inside TestCase's transaction
        self.assertTrue(default_storage.exists(old))

    def test_shared_file_is_not_deleted(self):
        a = Brand.objects.create(
            name="B4", logo=upload("a.png", make_image_bytes("PNG"))
        )
        b = Brand.objects.create(name="B5", logo=a.logo.name)  # same file, 2 rows
        a.logo = upload("c.png", make_image_bytes("PNG"))
        with self.captureOnCommitCallbacks(execute=True):
            a.save()
        self.assertTrue(default_storage.exists(b.logo.name))

    def test_default_image_is_never_deleted(self):
        cat = Category.objects.create(name="C3")
        default = Product._meta.get_field("image").default
        os.makedirs(os.path.dirname(os.path.join(self.media, default)), exist_ok=True)
        Image.new("RGB", (5, 5)).save(os.path.join(self.media, default), "WEBP")
        prod = Product.objects.create(
            name="P3", category=cat, price=1, stock=1, weight=1
        )
        self.assertEqual(prod.image.name, default)
        prod.image = upload("n.png", make_image_bytes("PNG"))
        with self.captureOnCommitCallbacks(execute=True):
            prod.save()
        self.assertTrue(default_storage.exists(default))

    def test_saving_without_new_upload_does_not_touch_files(self):
        brand = Brand.objects.create(
            name="B6", logo=upload("a.png", make_image_bytes("PNG"))
        )
        name = brand.logo.name
        brand.description = "changed"
        with self.captureOnCommitCallbacks(execute=True):
            brand.save()
        self.assertEqual(brand.logo.name, name)
        self.assertTrue(default_storage.exists(name))

    def test_payment_receipt_converted_and_old_receipt_kept(self):
        from order.models import Order

        user = User.objects.create_user(email="r@example.com", password="x")
        order = Order.objects.create(
            user=user,
            shipping_full_name="t",
            shipping_phone="09120000000",
            shipping_address_line1="x",
            shipping_city="c",
            shipping_state="s",
            shipping_postal_code="1",
            payment_receipt=upload("rec.HEIC", make_image_bytes("HEIF")),
            subtotal=1,
            total=1,
        )
        self.assertTrue(order.payment_receipt.name.endswith(".webp"))
        old = order.payment_receipt.name
        order.payment_receipt = upload("rec2.png", make_image_bytes("PNG"))
        with self.captureOnCommitCallbacks(execute=True):
            order.save()
        self.assertTrue(default_storage.exists(old))  # evidence is never auto-deleted

    def test_invalid_data_cannot_be_saved(self):
        with self.assertRaises(ImageConversionError):
            Brand.objects.create(name="B7", logo=upload("x.png", b"not an image"))


class FormTests(TempMediaMixin, TestCase):
    def make_form(self, filename, data):
        user = User.objects.create_user(email=f"{filename}@example.com", password="x")
        profile = user.user_profile
        form = PersonalInfoForm(
            {"first_name": "A", "last_name": "B", "phone_number": "09123456789"},
            {"image": upload(filename, data)},
            instance=profile,
        )
        return form, profile

    def test_user_avatar_heic_upload(self):
        form, profile = self.make_form("me.HEIC", make_image_bytes("HEIF"))
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        profile.refresh_from_db()
        self.assertTrue(profile.image.name.endswith(".webp"))
        self.assertTrue(profile.avatar.url.endswith(".webp"))

    def test_user_avatar_png_upload(self):
        form, profile = self.make_form("me.png", make_image_bytes("PNG"))
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        profile.refresh_from_db()
        self.assertTrue(profile.image.name.endswith(".webp"))

    def test_disallowed_extension_rejected_by_form(self):
        form, _ = self.make_form("me.svg", b"<svg/>")
        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_not_an_image_rejected_by_form(self):
        form, _ = self.make_form("me.png", b"definitely not a png")
        self.assertFalse(form.is_valid())

    def test_truncated_image_rejected_by_form_not_500(self):
        data = noisy_png_bytes((300, 300))
        form, _ = self.make_form("me.png", data[: len(data) // 2])
        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_widget_accept_attribute(self):
        form, _ = self.make_form("me.png", make_image_bytes("PNG"))
        self.assertIn("accept", form.fields["image"].widget.attrs)


class BackfillCommandTests(TempMediaMixin, TestCase):
    def legacy_brand(self, name, filename, fmt="JPEG"):
        path = os.path.join(self.media, "brands", filename)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(make_image_bytes(fmt))
        # A plain string = an already-stored file, so no conversion happens on create.
        return Brand.objects.create(name=name, logo=f"brands/{filename}")

    def run_cmd(self, *args):
        out = StringIO()
        call_command("convert_images_to_webp", *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_dry_run_changes_nothing(self):
        b = self.legacy_brand("L1", "old.jpg")
        output = self.run_cmd("--dry-run")
        self.assertIn("WOULD CONVERT", output)
        b.refresh_from_db()
        self.assertEqual(b.logo.name, "brands/old.jpg")
        self.assertEqual(len(self.files_under("brands")), 1)

    def test_backfill_keeps_original_by_default(self):
        b = self.legacy_brand("L2", "old.JPG")
        self.run_cmd()
        b.refresh_from_db()
        self.assertEqual(b.logo.name, "brands/old.webp")
        self.assertEqual(Image.open(b.logo.path).format, "WEBP")
        self.assertTrue(os.path.exists(os.path.join(self.media, "brands", "old.JPG")))

    def test_backfill_delete_originals(self):
        b = self.legacy_brand("L3", "old.png", "PNG")
        self.run_cmd("--delete-originals")
        b.refresh_from_db()
        self.assertTrue(b.logo.name.endswith(".webp"))
        self.assertFalse(os.path.exists(os.path.join(self.media, "brands", "old.png")))

    def test_shared_original_converted_once_and_deleted_last(self):
        a = self.legacy_brand("L4", "shared.jpg")
        b = Brand.objects.create(name="L5", logo="brands/shared.jpg")
        self.run_cmd("--delete-originals")
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.logo.name, b.logo.name)
        self.assertEqual(
            len([n for n in os.listdir(os.path.join(self.media, "brands"))]), 1
        )

    def test_idempotent_and_skips_webp(self):
        self.legacy_brand("L6", "old.jpg")
        self.run_cmd()
        output = self.run_cmd()
        self.assertIn("converted=0", output)

    def test_missing_file_reported_and_left_alone(self):
        b = Brand.objects.create(name="L7", logo="brands/ghost.jpg")
        output = self.run_cmd()
        self.assertIn("MISSING", output)
        b.refresh_from_db()
        self.assertEqual(b.logo.name, "brands/ghost.jpg")

    def test_updated_at_not_touched(self):
        b = self.legacy_brand("L8", "old.jpg")
        before = Brand.objects.get(pk=b.pk).updated_at
        self.run_cmd()
        self.assertEqual(Brand.objects.get(pk=b.pk).updated_at, before)


class MissingSourceTests(TempMediaMixin, TestCase):
    def test_missing_source_file_does_not_crash_thumbnail_url(self):
        brand = Brand.objects.create(name="Ghost", logo="brands/ghost.webp")
        cat = Category.objects.create(name="CG")
        prod = Product.objects.create(
            name="Ghosty",
            category=cat,
            price=1,
            stock=1,
            weight=1,
            image="products/gone.webp",
        )
        with self.assertLogs("core.imagekit_backends", level="WARNING"):
            url = prod.thumb.url  # used to raise FileNotFoundError -> HTTP 500
        self.assertTrue(url.endswith(".webp"))
        self.assertEqual(brand.logo.name, "brands/ghost.webp")
