import os
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from plans.models import (
    ClientProfile,
    PlanPrice,
    PlanRequest,
    PlanRequestAttachment,
    PlanStatusLog,
)
from plans.tests.factories import (
    configure_plans,
    make_customer,
    make_request,
    make_staff,
)
from plans.tests.helpers import MINIMAL_PDF, PlansTestCase, image_upload, pdf_upload
from plans.utils.business_days import TEHRAN
from plans.utils.jalali import format_jalali

NEW = "plans:request_new"


def profile_data(**override):
    data = {
        "height_cm": "180",
        "weight_kg": "80.5",
        "birth_date": format_jalali(datetime(1995, 6, 15).date()),
        "sex": "male",
        "training_experience": "beginner",
        "goal": "muscle_gain",
        "medical_conditions": "ندارم",
        "notes": "",
    }
    data.update(override)
    return data


def form_data(plan_types=("training",), **override):
    return {"plan_types": list(plan_types), **profile_data(**override)}


def born_years_ago(years, extra_days=30):
    today = datetime.now(TEHRAN).date()
    return format_jalali(today.replace(year=today.year - years) - timedelta(days=extra_days))


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


class CustomerViewBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.user = make_customer(complete=False)
        # a customer with a complete account (name/phone) but no fitness profile yet
        from accounts.models import Profile

        Profile.objects.filter(user=self.user).update(
            first_name="علی", last_name="رضایی", phone_number="09123456789"
        )
        self.client.force_login(self.user)

    def create_request(self, **kw):
        response = self.client.post(reverse(NEW), form_data(**kw), follow=False)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["request_form"].errors)
        return PlanRequest.objects.filter(user=self.user).latest("id")


class AccessTests(CustomerViewBase):
    def setUp(self):
        super().setUp()
        self.mine = make_request("submitted", user=make_customer())
        self.client.logout()

    def test_pricing_is_public(self):
        self.assertEqual(self.client.get(reverse("plans:pricing")).status_code, 200)

    def test_anonymous_is_redirected_to_login(self):
        urls = [
            reverse(NEW),
            reverse("plans:my_requests"),
            reverse("plans:request_detail", args=[self.mine.pk]),
            reverse("plans:request_continue", args=[self.mine.pk]),
            reverse("plans:request_cancel", args=[self.mine.pk]),
            reverse("plans:attachment_file", args=[self.mine.pk, 1]),
        ]
        for url in urls:
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 302)
                    self.assertIn(reverse("accounts:login"), response["Location"])
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, "submitted")

    def test_other_users_requests_are_404_everywhere(self):
        att = PlanRequestAttachment.objects.create(request=self.mine, kind="body_photo", file=image_upload())
        stranger = make_customer()
        self.client.force_login(stranger)
        for name, args, method in (
            ("plans:request_detail", [self.mine.pk], "get"),
            ("plans:request_continue", [self.mine.pk], "post"),
            ("plans:request_cancel", [self.mine.pk], "post"),
            ("plans:attachment_file", [self.mine.pk, att.pk], "get"),
        ):
            with self.subTest(name=name):
                response = getattr(self.client, method)(reverse(name, args=args), {"accept_terms": "on"})
                self.assertEqual(response.status_code, 404)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, "submitted")
        self.assertEqual(PlanStatusLog.objects.filter(request=self.mine).count(), 1)

    def test_staff_without_permission_gets_404_for_attachments_but_not_staff_with_it(self):
        att = PlanRequestAttachment.objects.create(request=self.mine, kind="body_photo", file=image_upload())
        url = reverse("plans:attachment_file", args=[self.mine.pk, att.pk])
        self.client.force_login(make_staff("view_planrequest"))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(make_staff("view_planrequestattachment"))
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_my_list_shows_only_own_requests(self):
        self.client.force_login(self.mine.user)
        make_request("submitted", user=make_customer())
        response = self.client.get(reverse("plans:my_requests"))
        self.assertEqual([r.pk for r in response.context["plan_requests"]], [self.mine.pk])

    def test_profile_is_in_the_context_of_account_pages(self):
        self.client.force_login(self.mine.user)
        for url in (reverse("plans:my_requests"), reverse(NEW),
                    reverse("plans:request_detail", args=[self.mine.pk])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["profile"], self.mine.user.user_profile)

    def test_get_is_not_allowed_on_action_urls(self):
        self.client.force_login(self.mine.user)
        for name in ("plans:request_continue", "plans:request_cancel"):
            self.assertEqual(self.client.get(reverse(name, args=[self.mine.pk])).status_code, 405)


class PricingTests(CustomerViewBase):
    def test_only_active_priced_plans_are_listed(self):
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=False)
        PlanPrice.objects.filter(plan_type="supplement").update(base_price=0)
        response = self.client.get(reverse("plans:pricing"))
        self.assertEqual([p.plan_type for p in response.context["prices"]], ["training"])
        self.assertContains(response, "۱,۰۰۰,۰۰۰")
        self.assertNotContains(response, "۷۰۰,۰۰۰")
        self.assertNotContains(response, "۵۰۰,۰۰۰")

    def test_nothing_for_sale_message(self):
        PlanPrice.objects.update(is_active=False)
        response = self.client.get(reverse("plans:pricing"))
        self.assertContains(response, "در حال حاضر سفارش برنامه امکان‌پذیر نیست")
        self.assertNotContains(response, reverse(NEW))

    def test_terms_come_from_settings(self):
        response = self.client.get(reverse("plans:pricing"))
        self.assertContains(response, "۴ هفته")
        self.assertContains(response, "۳ روز کاری")
        self.assertContains(response, "هشدار پزشکی")

    def test_capacity_banner(self):
        configure_plans(max_concurrent=1)
        self.assertNotContains(self.client.get(reverse("plans:pricing")), "ظرفیت دریافت درخواست جدید")
        make_request("in_progress")
        self.assertContains(self.client.get(reverse("plans:pricing")), "ظرفیت دریافت درخواست جدید")


class RequestFormPageTests(CustomerViewBase):
    def test_get_lists_only_active_plans_with_prices(self):
        PlanPrice.objects.filter(plan_type="supplement").update(is_active=False)
        response = self.client.get(reverse(NEW))
        self.assertEqual(response.status_code, 200)
        values = [o["value"] for o in response.context["request_form"].price_options]
        self.assertEqual(values, ["training", "nutrition"])
        self.assertContains(response, 'data-price="1000000"')
        self.assertContains(response, 'data-price="700000"')
        self.assertNotContains(response, 'value="supplement"')
        self.assertContains(response, "plan-total")

    def test_existing_profile_is_prefilled_with_persian_jalali_date(self):
        ClientProfile.objects.create(
            user=self.user, height_cm=175, weight_kg=Decimal("70.0"), birth_date=datetime(1990, 3, 21).date(),
            sex="female", training_experience="advanced", goal="strength", medical_conditions="آسم",
        )
        response = self.client.get(reverse(NEW))
        self.assertContains(response, "۱۳۶۹/۰۱/۰۱")
        self.assertContains(response, "آسم")

    def test_capacity_full_banner_does_not_block_the_form(self):
        configure_plans(max_concurrent=1)
        make_request("in_progress")
        response = self.client.get(reverse(NEW))
        self.assertContains(response, "ظرفیت دریافت درخواست جدید در حال حاضر تکمیل است")
        self.assertContains(response, "ثبت درخواست</button>")

    def test_incomplete_account_notice(self):
        from accounts.models import Profile

        Profile.objects.filter(user=self.user).update(phone_number="")
        self.assertContains(self.client.get(reverse(NEW)), "تنظیمات حساب")

    def test_nothing_for_sale_disables_submit(self):
        PlanPrice.objects.update(is_active=False)
        response = self.client.get(reverse(NEW))
        self.assertContains(response, "در حال حاضر سفارش برنامه امکان‌پذیر نیست")
        self.assertContains(response, "disabled")


class CreateRequestTests(CustomerViewBase):
    def test_valid_submission_creates_profile_and_submitted_request(self):
        response = self.client.post(reverse(NEW), form_data(("training", "nutrition")))
        req = PlanRequest.objects.get(user=self.user)
        self.assertRedirects(response, reverse("plans:request_detail", args=[req.pk]))
        self.assertEqual((req.status, req.origin, req.total_price), ("submitted", "new", Decimal("1700000")))
        self.assertEqual(sorted(i.plan_type for i in req.items.all()), ["nutrition", "training"])
        self.assertFalse(req.terms_frozen)
        profile = ClientProfile.objects.get(user=self.user)
        self.assertEqual((profile.height_cm, profile.weight_kg, profile.birth_date),
                         (180, Decimal("80.5"), datetime(1995, 6, 15).date()))
        snap = req.profile_snapshot
        self.assertEqual((snap["height_cm"], snap["weight_kg"], snap["sex"]), (180, "80.5", "male"))
        self.assertEqual((snap["full_name"], snap["phone"], snap["medical_conditions"]), ("علی رضایی", "09123456789", "ندارم"))
        self.assertFalse(snap["minor_with_supplement"])
        self.assertEqual(PlanStatusLog.objects.filter(request=req).count(), 1)

    def test_snapshot_is_independent_of_later_profile_edits(self):
        req = self.create_request()
        ClientProfile.objects.filter(user=self.user).update(height_cm=150, medical_conditions="تغییر کرد")
        req.refresh_from_db()
        self.assertEqual(req.profile_snapshot["height_cm"], 180)
        self.assertEqual(req.profile_snapshot["medical_conditions"], "ندارم")

    def test_persian_digits_and_decimal_separator_are_accepted(self):
        data = form_data(height_cm="۱۸۰", weight_kg="۸۰٫۵", birth_date="۱۳۷۴/۰۳/۲۵")
        self.assertEqual(self.client.post(reverse(NEW), data).status_code, 302)
        profile = ClientProfile.objects.get(user=self.user)
        self.assertEqual((profile.height_cm, profile.weight_kg), (180, Decimal("80.5")))

    def test_existing_profile_is_updated_not_duplicated(self):
        self.create_request()
        self.client.post(reverse(NEW), form_data(height_cm="182", medical_conditions="کمردرد"))
        self.assertEqual(ClientProfile.objects.filter(user=self.user).count(), 1)
        self.assertEqual(ClientProfile.objects.get(user=self.user).height_cm, 182)
        self.assertEqual(PlanRequest.objects.filter(user=self.user).count(), 2)

    def test_single_item_and_all_items_prices(self):
        for types, total in ((("supplement",), 500_000), (("training", "nutrition", "supplement"), 2_200_000)):
            self.client.post(reverse(NEW), form_data(types))
            self.assertEqual(PlanRequest.objects.filter(user=self.user).latest("id").total_price, Decimal(total))

    # --- H6 validations -------------------------------------------------------------

    def test_medical_conditions_are_mandatory(self):
        for value in ("", "   "):
            with self.subTest(value=value):
                response = self.client.post(reverse(NEW), form_data(medical_conditions=value))
                self.assertEqual(response.status_code, 200)
                self.assertIn("medical_conditions", response.context["profile_form"].errors)
        self.assertEqual(PlanRequest.objects.count(), 0)

    def test_none_answer_is_valid(self):
        self.assertEqual(self.client.post(reverse(NEW), form_data(medical_conditions="ندارم")).status_code, 302)

    def test_age_must_be_between_14_and_80(self):
        for years, ok in ((13, False), (14, True), (80, True), (81, False)):
            with self.subTest(age=years):
                response = self.client.post(reverse(NEW), form_data(birth_date=born_years_ago(years)))
                if ok:
                    self.assertEqual(response.status_code, 302)
                else:
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("birth_date", response.context["profile_form"].errors)
        self.assertEqual(PlanRequest.objects.count(), 2)

    def test_minor_with_supplement_is_flagged_and_warned(self):
        response = self.client.post(
            reverse(NEW), form_data(("training", "supplement"), birth_date=born_years_ago(16)), follow=True
        )
        req = PlanRequest.objects.get(user=self.user)
        self.assertTrue(req.profile_snapshot["minor_with_supplement"])
        self.assertTrue(any("کمتر از ۱۸ سال" in m for m in messages_of(response)))
        self.assertContains(response, "با حساسیت بیشتری بررسی می‌شود")

    def test_minor_without_supplement_is_not_flagged(self):
        response = self.client.post(reverse(NEW), form_data(("training",), birth_date=born_years_ago(16)), follow=True)
        req = PlanRequest.objects.get(user=self.user)
        self.assertFalse(req.profile_snapshot["minor_with_supplement"])
        self.assertFalse(any("کمتر از ۱۸ سال" in m for m in messages_of(response)))

    def test_adult_with_supplement_is_not_flagged(self):
        self.create_request(plan_types=("supplement",))
        self.assertFalse(PlanRequest.objects.get(user=self.user).profile_snapshot["minor_with_supplement"])

    def test_bad_birth_dates(self):
        future = format_jalali(datetime.now(TEHRAN).date() + timedelta(days=40))
        for value in ("", "abc", "1374/13/01", "1374/02/32", "1374-02", future):
            with self.subTest(value=value):
                response = self.client.post(reverse(NEW), form_data(birth_date=value))
                self.assertEqual(response.status_code, 200)
                self.assertIn("birth_date", response.context["profile_form"].errors)

    def test_body_measurement_ranges(self):
        for field, value in (("height_cm", "99"), ("height_cm", "251"), ("height_cm", "abc"),
                             ("weight_kg", "29.9"), ("weight_kg", "300.1"), ("weight_kg", "x")):
            with self.subTest(field=field, value=value):
                response = self.client.post(reverse(NEW), form_data(**{field: value}))
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["profile_form"].errors)

    # --- item selection ---------------------------------------------------------------------

    def test_invalid_form_creates_nothing_and_shows_errors(self):
        response = self.client.post(reverse(NEW), form_data(height_cm="", medical_conditions=""))
        self.assertEqual(response.status_code, 200)
        self.assertEqual((PlanRequest.objects.count(), ClientProfile.objects.count()), (0, 0))
        self.assertContains(response, "این فیلد اجباری است")
        self.assertContains(response, 'name="height_cm"')

    def test_no_plan_selected(self):
        response = self.client.post(reverse(NEW), form_data(()))
        self.assertEqual(response.status_code, 200)
        self.assertIn("plan_types", response.context["request_form"].errors)
        self.assertEqual(PlanRequest.objects.count(), 0)

    def test_inactive_item_is_rejected(self):
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=False)
        response = self.client.post(reverse(NEW), form_data(("training", "nutrition")))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "در حال حاضر قابل سفارش نیست")
        self.assertEqual((PlanRequest.objects.count(), ClientProfile.objects.count()), (0, 0))

    def test_unpriced_or_unknown_items_are_rejected(self):
        PlanPrice.objects.filter(plan_type="supplement").update(base_price=0)
        for types in (("supplement",), ("yoga",), ("training", "yoga")):
            with self.subTest(types=types):
                self.assertEqual(self.client.post(reverse(NEW), form_data(types)).status_code, 200)
        self.assertEqual(PlanRequest.objects.count(), 0)

    def test_price_race_between_form_and_service_is_reported_cleanly(self):
        from unittest import mock

        from plans.services.exceptions import InvalidRequest

        with mock.patch(
            "plans.services.requests.create_request",
            side_effect=InvalidRequest("برنامه‌ی «برنامه تمرینی» در حال حاضر قابل سفارش نیست."),
        ):
            response = self.client.post(reverse(NEW), form_data())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "در حال حاضر قابل سفارش نیست")
        self.assertEqual(ClientProfile.objects.count(), 0)  # profile save rolled back too

    def test_capacity_full_does_not_block_creating_a_submitted_request(self):
        configure_plans(max_concurrent=1)
        make_request("in_progress")
        self.assertEqual(self.client.post(reverse(NEW), form_data()).status_code, 302)
        self.assertEqual(PlanRequest.objects.get(user=self.user).status, "submitted")


class UploadTests(CustomerViewBase):
    def stored_files(self):
        return [os.path.join(d, f) for d, _s, fs in os.walk(self.private_root) for f in fs]

    def post_files(self, **files):
        return self.client.post(reverse(NEW), {**form_data(), **files})

    def assertNothingCreated(self):
        self.assertEqual((PlanRequest.objects.count(), PlanRequestAttachment.objects.count(),
                          ClientProfile.objects.count()), (0, 0, 0))
        self.assertEqual(self.stored_files(), [])

    def test_body_photo_is_converted_to_private_webp(self):
        exif = Image.Exif()
        exif[0x010F] = "SecretCam"
        from io import BytesIO

        buf = BytesIO()
        Image.new("RGB", (60, 40), (10, 90, 160)).save(buf, "JPEG", exif=exif.tobytes())
        photo = SimpleUploadedFile("me.JPG", buf.getvalue(), content_type="image/jpeg")
        response = self.post_files(body_photos=[photo])
        self.assertEqual(response.status_code, 302)
        att = PlanRequestAttachment.objects.get()
        self.assertEqual((att.kind, att.original_name), ("body_photo", "me.JPG"))
        self.assertTrue(att.file.name.endswith(".webp"))
        self.assertTrue(att.file.path.startswith(os.path.abspath(self.private_root)))
        self.assertEqual(os.listdir(self.media_root), [])
        self.assertEqual(att.size, os.path.getsize(att.file.path))
        with open(att.file.path, "rb") as fh:
            self.assertNotIn(b"SecretCam", fh.read())
        with Image.open(att.file.path) as im:
            self.assertEqual(im.format, "WEBP")

    def test_png_photo_and_blood_test_image(self):
        self.assertEqual(self.post_files(body_photos=[image_upload("a.png")], blood_tests=[image_upload("lab.png")]).status_code, 302)
        kinds = sorted(PlanRequestAttachment.objects.values_list("kind", flat=True))
        self.assertEqual(kinds, ["blood_test", "body_photo"])
        for att in PlanRequestAttachment.objects.all():
            self.assertTrue(att.file.name.endswith(".webp"))

    def test_blood_test_pdf_is_allowed_and_stored_unchanged(self):
        self.assertEqual(self.post_files(blood_tests=[pdf_upload("cbc.pdf")]).status_code, 302)
        att = PlanRequestAttachment.objects.get()
        self.assertTrue(att.file.name.endswith(".pdf"))
        with open(att.file.path, "rb") as fh:
            self.assertEqual(fh.read(), MINIMAL_PDF)
        self.assertTrue(att.file.path.startswith(os.path.abspath(self.private_root)))

    def test_pdf_as_body_photo_is_rejected(self):
        response = self.post_files(body_photos=[pdf_upload("photo.pdf")])
        self.assertEqual(response.status_code, 200)
        self.assertIn("body_photos", response.context["request_form"].errors)
        self.assertContains(response, "PDF")
        self.assertNothingCreated()

    def test_pdf_disguised_with_image_extension_as_body_photo_is_rejected(self):
        response = self.post_files(body_photos=[SimpleUploadedFile("photo.jpg", MINIMAL_PDF)])
        self.assertEqual(response.status_code, 200)
        self.assertNothingCreated()

    def test_oversize_files_are_rejected(self):
        padding = b"0" * (5 * 1024 * 1024 + 1 - len(MINIMAL_PDF))
        response = self.post_files(blood_tests=[SimpleUploadedFile("big.pdf", MINIMAL_PDF + padding)])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "۵ مگابایت")
        self.assertNothingCreated()

    def test_oversize_image_is_rejected(self):
        big = SimpleUploadedFile("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024 + 10))
        self.assertEqual(self.post_files(body_photos=[big]).status_code, 200)
        self.assertNothingCreated()

    def test_other_file_types_and_corrupt_files_are_rejected(self):
        for upload in (SimpleUploadedFile("x.exe", b"MZ"), SimpleUploadedFile("x.svg", b"<svg/>"),
                       SimpleUploadedFile("x.txt", b"hi"), SimpleUploadedFile("broken.png", b"\x89PNG..."),
                       SimpleUploadedFile("fake.pdf", b"not a pdf")):
            with self.subTest(name=upload.name):
                self.assertEqual(self.post_files(blood_tests=[upload]).status_code, 200)
        self.assertNothingCreated()

    def test_count_limits(self):
        photos = lambda n: [image_upload(f"p{i}.png") for i in range(n)]  # noqa: E731
        labs = lambda n: [pdf_upload(f"l{i}.pdf") for i in range(n)]  # noqa: E731
        self.assertEqual(self.post_files(body_photos=photos(5)).status_code, 200)
        self.assertEqual(self.post_files(blood_tests=labs(4)).status_code, 200)
        self.assertNothingCreated()
        self.assertEqual(self.post_files(body_photos=photos(4), blood_tests=labs(3)).status_code, 302)
        req = PlanRequest.objects.get()
        self.assertEqual((req.attachments.filter(kind="body_photo").count(), req.attachments.filter(kind="blood_test").count()), (4, 3))

    def test_one_bad_file_cancels_the_whole_submission_and_cleans_up(self):
        response = self.post_files(body_photos=[image_upload("ok.png"), SimpleUploadedFile("bad.exe", b"MZ")])
        self.assertEqual(response.status_code, 200)
        self.assertNothingCreated()

    def test_failure_after_some_files_were_stored_removes_them(self):
        from unittest import mock

        from plans.services import requests as svc

        real = svc.add_attachment
        calls = {"n": 0}

        def flaky(req, **kw):
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("disk full")
            return real(req, **kw)

        with mock.patch("plans.services.requests.add_attachment", side_effect=flaky):
            with self.assertRaises(RuntimeError):
                self.post_files(body_photos=[image_upload(f"p{i}.png") for i in range(3)])
        self.assertNothingCreated()

    def test_uploads_are_optional(self):
        self.assertEqual(self.post_files().status_code, 302)
        self.assertEqual(PlanRequestAttachment.objects.count(), 0)


class DetailPageTests(CustomerViewBase):
    CARD = "۶۰۳۷ ۹۹۱۱ ۱۱۱۱ ۲۲۲۲"

    def detail(self, req):
        return self.client.get(reverse("plans:request_detail", args=[req.pk]))

    def test_submitted_request_shows_summary_but_never_the_card(self):
        req = self.create_request(plan_types=("training", "nutrition"))
        response = self.detail(req)
        self.assertContains(response, req.request_number)
        self.assertContains(response, "برنامه تمرینی")
        self.assertContains(response, "۱,۷۰۰,۰۰۰")
        self.assertContains(response, "ادامه به پرداخت")
        self.assertContains(response, "لغو درخواست")
        self.assertNotContains(response, self.CARD)
        self.assertNotContains(response, "6037")
        self.assertNotContains(response, "صاحب کارت آزمایشی")
        self.assertFalse(response.context["show_payment_info"])

    def test_snapshot_values_are_displayed(self):
        req = self.create_request()
        response = self.detail(req)
        for text in ("علی رضایی", "۱۸۰ سانتی‌متر", "مرد", "مبتدی", "افزایش حجم عضلانی", "ندارم"):
            self.assertContains(response, text)

    def test_card_is_revealed_only_after_the_gate(self):
        req = self.create_request()
        self.client.post(reverse("plans:request_continue", args=[req.pk]), {"accept_terms": "on"})
        response = self.detail(req)
        self.assertTrue(response.context["show_payment_info"])
        self.assertContains(response, self.CARD)
        self.assertContains(response, "صاحب کارت آزمایشی")
        self.assertContains(response, "مهلت پرداخت")
        self.assertNotContains(response, "ادامه به پرداخت</button>")

    def test_card_hidden_in_every_other_status(self):
        for status in ("awaiting_verification", "in_progress", "delivered", "cancelled", "closed"):
            with self.subTest(status=status):
                req = make_request(status, user=self.user)
                self.assertNotContains(self.detail(req), self.CARD)

    def test_attachment_links_use_the_protected_view_only(self):
        self.client.post(reverse(NEW), {**form_data(), "body_photos": [image_upload()]})
        req = PlanRequest.objects.get(user=self.user)
        att = req.attachments.get()
        response = self.detail(req)
        self.assertContains(response, reverse("plans:attachment_file", args=[req.pk, att.pk]))
        # (the profile avatar legitimately lives under /media/; private files never do)
        self.assertNotContains(response, "/media/plans")
        self.assertNotContains(response, att.file.name)

    def test_purged_attachments_are_hidden(self):
        req = self.create_request()
        att = PlanRequestAttachment.objects.create(request=req, kind="body_photo", file=image_upload())
        PlanRequestAttachment.objects.filter(pk=att.pk).update(purged_at=timezone.now())
        self.assertEqual(list(self.detail(req).context["attachments"]), [])

    def test_cancelled_request_shows_reason_and_refund_note(self):
        req = make_request("cancelled", user=self.user)
        PlanRequest.objects.filter(pk=req.pk).update(cancel_reason="عدم امکان ارائه", refund_state="pending")
        response = self.detail(req)
        self.assertContains(response, "این درخواست لغو شده است")
        self.assertContains(response, "عدم امکان ارائه")
        self.assertContains(response, "به‌طور کامل به شما بازگردانده می‌شود")

    def test_disclaimer_is_always_shown(self):
        self.assertContains(self.detail(self.create_request()), "هشدار پزشکی")

    def test_minor_warning_is_shown(self):
        self.client.post(reverse(NEW), form_data(("training", "supplement"), birth_date=born_years_ago(16)))
        req = PlanRequest.objects.get(user=self.user)
        self.assertContains(self.detail(req), "کمتر از ۱۸ سال")


class ContinueToPaymentTests(CustomerViewBase):
    def go(self, req, **data):
        return self.client.post(reverse("plans:request_continue", args=[req.pk]), data, follow=True)

    def test_success_moves_to_awaiting_payment(self):
        req = self.create_request()
        response = self.go(req, accept_terms="on")
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")
        self.assertIsNotNone(req.payment_deadline)
        self.assertIsNotNone(req.terms_accepted_at)
        self.assertEqual((req.validity_weeks, req.free_revisions_allowed, req.sla_business_days), (4, 1, 3))
        self.assertTrue(any("اطلاعات پرداخت" in m for m in messages_of(response)))
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="awaiting_payment", actor=self.user).count(), 1)

    def test_terms_must_be_accepted(self):
        req = self.create_request()
        response = self.go(req)
        req.refresh_from_db()
        self.assertEqual(req.status, "submitted")
        self.assertTrue(any("قوانین و شرایط" in m for m in messages_of(response)))

    def test_incomplete_account_is_blocked_with_a_clear_message(self):
        from accounts.models import Profile

        req = self.create_request()
        Profile.objects.filter(user=self.user).update(phone_number="")
        response = self.go(req, accept_terms="on")
        req.refresh_from_db()
        self.assertEqual(req.status, "submitted")
        self.assertTrue(any("شماره موبایل" in m for m in messages_of(response)))
        self.assertContains(response, reverse("dashboard:settings"))

    def test_item_that_became_inactive_blocks_payment(self):
        req = self.create_request(plan_types=("training", "nutrition"))
        PlanPrice.objects.filter(plan_type="nutrition").update(is_active=False)
        response = self.go(req, accept_terms="on")
        req.refresh_from_db()
        self.assertEqual(req.status, "submitted")
        self.assertTrue(any("قابل سفارش نیست" in m for m in messages_of(response)))

    def test_capacity_full_shows_the_message_and_keeps_the_request_submitted(self):
        configure_plans(max_concurrent=2)
        for _ in range(2):
            make_request("in_progress")
        req = self.create_request()
        response = self.go(req, accept_terms="on")
        req.refresh_from_db()
        self.assertEqual(req.status, "submitted")
        self.assertIsNone(req.payment_deadline)
        self.assertTrue(any("ظرفیت دریافت درخواست جدید" in m for m in messages_of(response)))
        self.assertNotContains(response, "۶۰۳۷ ۹۹۱۱")

    def test_capacity_frees_up_and_the_same_request_can_continue(self):
        configure_plans(max_concurrent=1)
        busy = make_request("in_progress")
        req = self.create_request()
        self.go(req, accept_terms="on")
        PlanRequest.objects.filter(pk=busy.pk).update(status="closed")
        self.go(req, accept_terms="on")
        req.refresh_from_db()
        self.assertEqual(req.status, "awaiting_payment")

    def test_double_post_is_harmless(self):
        req = self.create_request()
        self.go(req, accept_terms="on")
        response = self.go(req, accept_terms="on")
        self.assertTrue(any("دیگر قابل ادامه نیست" in m for m in messages_of(response)))
        self.assertEqual(PlanStatusLog.objects.filter(request=req, to_status="awaiting_payment").count(), 1)

    def test_prices_are_frozen_at_continue(self):
        req = self.create_request()
        PlanPrice.objects.filter(plan_type="training").update(base_price=1_300_000)
        self.go(req, accept_terms="on")
        req.refresh_from_db()
        self.assertEqual(req.total_price, Decimal("1300000"))
        PlanPrice.objects.filter(plan_type="training").update(base_price=9_000_000)
        req.refresh_from_db()
        self.assertEqual(req.total_price, Decimal("1300000"))


class CancelTests(CustomerViewBase):
    def cancel(self, req):
        return self.client.post(reverse("plans:request_cancel", args=[req.pk]), follow=True)

    def test_cancel_before_paying(self):
        for prepare in (lambda r: None, lambda r: self.client.post(reverse("plans:request_continue", args=[r.pk]), {"accept_terms": "on"})):
            req = self.create_request()
            prepare(req)
            response = self.cancel(req)
            req.refresh_from_db()
            self.assertEqual((req.status, req.refund_state), ("cancelled", "none"))
            self.assertTrue(any("لغو شد" in m for m in messages_of(response)))

    def test_customers_cannot_cancel_after_payment_or_delivery(self):
        for status in ("awaiting_verification", "in_progress", "delivered", "revision_requested", "closed", "cancelled"):
            with self.subTest(status=status):
                req = make_request(status, user=self.user)
                response = self.cancel(req)
                req.refresh_from_db()
                self.assertEqual(req.status, status)
                if status != "cancelled":
                    self.assertTrue(any("قابل لغو نیست" in m for m in messages_of(response)))

    def test_cancel_button_only_when_cancellable(self):
        for status, expected in (("submitted", True), ("awaiting_payment", True), ("awaiting_verification", False), ("in_progress", False)):
            req = make_request(status, user=self.user)
            response = self.client.get(reverse("plans:request_detail", args=[req.pk]))
            self.assertEqual("لغو درخواست" in response.content.decode(), expected, status)


class ProtectedFileTests(CustomerViewBase):
    def setUp(self):
        super().setUp()
        self.req = self.create_request()
        PlanRequestAttachment.objects.create(request=self.req, kind="body_photo", file=image_upload("secret-name.png"), original_name="secret-name.png")
        self.att = self.req.attachments.get()
        self.url = reverse("plans:attachment_file", args=[self.req.pk, self.att.pk])

    def test_owner_gets_the_file_with_safe_headers(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/webp")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn(f"attachment-{self.att.pk}.webp", response["Content-Disposition"])
        self.assertNotIn("secret-name", response["Content-Disposition"])
        with open(self.att.file.path, "rb") as fh:
            self.assertEqual(b"".join(response.streaming_content), fh.read())

    def test_pdf_content_type(self):
        att = PlanRequestAttachment.objects.create(request=self.req, kind="blood_test", file=pdf_upload())
        response = self.client.get(reverse("plans:attachment_file", args=[self.req.pk, att.pk]))
        self.assertEqual(response["Content-Type"], "application/pdf")

    @override_settings(PLANS_X_ACCEL_PREFIX="/_private/")
    def test_x_accel_redirect_in_production_mode(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Accel-Redirect"], f"/_private/{self.att.file.name}")
        self.assertEqual(response.content, b"")
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_attachment_of_another_request_id_is_404(self):
        other = make_request("submitted", user=self.user)
        self.assertEqual(self.client.get(reverse("plans:attachment_file", args=[other.pk, self.att.pk])).status_code, 404)

    def test_purged_or_missing_files_are_404(self):
        os.remove(self.att.file.path)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        PlanRequestAttachment.objects.filter(pk=self.att.pk).update(purged_at=timezone.now())
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_no_url_attribute_exists_for_private_files(self):
        with self.assertRaises(ValueError):
            self.att.file.url
