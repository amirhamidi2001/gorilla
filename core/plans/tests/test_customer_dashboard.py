"""Phase 8: customer dashboard - stepper, versions, revision, renewal, cart, PDF."""

import itertools
from datetime import timedelta
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone
from shop.models import Category, Product

from plans.models import (
    PlanPrice,
    PlanRequest,
    PlanVersion,
    SupplementLine,
)
from plans.pdf import PdfUnavailable, font_paths, make_url_fetcher, weasyprint_available
from plans.services import requests as request_service
from plans.services.state_machine import transition
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase
from plans.templatetags.plan_tags import request_stepper

DETAIL = "plans:request_detail"


def messages_of(response):
    return [str(m) for m in response.context["messages"]]


_slugs = itertools.count(1)


def make_product(name="کراتین", **kwargs):
    # Persian names slugify to "", so every product needs an explicit unique slug.
    kwargs.setdefault("slug", f"test-product-{next(_slugs)}")
    kwargs.setdefault("price", 100000)
    kwargs.setdefault("stock", 5)
    kwargs.setdefault("weight", 1)
    category, _ = Category.objects.get_or_create(name="Supp")
    return Product.objects.create(name=name, category=category, **kwargs)


class DeliveredBase(PlansTestCase):
    """A customer with a request delivered through the real T7 transition."""

    types = ("training", "nutrition", "supplement")

    def setUp(self):
        super().setUp()
        configure_plans()
        self.staff = make_staff("plans.change_planversion", "plans.change_planrequest")
        self.user = make_customer()
        self.req = make_request("in_progress", types=self.types, user=self.user)

    def deliver(self):
        transition(self.req, "delivered", actor=self.staff, actor_role="admin")
        self.req.refresh_from_db()
        self.client.force_login(self.user)
        return self.req

    def add_line(self, **kwargs):
        """Add a line to the (editable) draft, before delivery."""
        plan = self.req.versions.get().supplement_plan
        kwargs.setdefault("dose", "۵ گرم")
        return SupplementLine.objects.create(plan=plan, **kwargs)

    def url(self, name, *extra):
        return reverse(name, args=[self.req.pk, *extra])


class AccessTests(DeliveredBase):
    def test_anonymous_is_redirected_to_login(self):
        self.deliver()
        self.client.logout()
        urls = [
            self.url("plans:request_revision"),
            self.url("plans:request_renew"),
            self.url("plans:version_detail", 1),
            self.url("plans:version_pdf", 1),
        ]
        for url in urls:
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 302)
                    self.assertIn(reverse("accounts:login"), response["Location"])

    def test_other_users_get_404_everywhere(self):
        self.deliver()
        self.client.force_login(make_customer())
        for name, args, method in (
            (DETAIL, [], "get"),
            ("plans:version_detail", [1], "get"),
            ("plans:version_pdf", [1], "get"),
            ("plans:request_renew", [], "get"),
            ("plans:request_renew", [], "post"),
            ("plans:request_revision", [], "post"),
        ):
            with self.subTest(name=name, method=method):
                response = getattr(self.client, method)(self.url(name, *args), {"message": "x"})
                self.assertEqual(response.status_code, 404)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "delivered")
        self.assertEqual(PlanRequest.objects.count(), 1)

    def test_drafts_are_never_visible_to_the_customer(self):
        self.client.force_login(self.user)  # request is still in_progress (draft v1)
        response = self.client.get(self.url(DETAIL))
        self.assertFalse(response.context["has_plans"])
        self.assertNotContains(response, "delivered-plan")
        self.assertEqual(self.client.get(self.url("plans:version_detail", 1)).status_code, 404)
        self.assertEqual(self.client.get(self.url("plans:version_pdf", 1)).status_code, 404)

    def test_revision_draft_is_hidden_and_latest_delivered_version_is_shown(self):
        self.deliver()
        self.client.post(self.url("plans:request_revision"), {"message": "لطفاً اصلاح کنید"})
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "revision_requested")
        self.assertEqual(self.client.get(self.url("plans:version_detail", 2)).status_code, 404)
        response = self.client.get(self.url(DETAIL))
        self.assertEqual(response.context["latest_version"].number, 1)
        self.assertTrue(response.context["revision_in_progress"])

    def test_cancelled_request_hides_plans(self):
        self.deliver()
        transition(self.req, "cancelled", actor=make_staff(superuser=True), actor_role="admin",
                   note="تست")
        response = self.client.get(self.url(DETAIL))
        self.assertFalse(response.context["has_plans"])
        self.assertEqual(self.client.get(self.url("plans:version_detail", 1)).status_code, 404)


class StepperTests(DeliveredBase):
    def test_states_per_status(self):
        def states(status):
            return {s["key"]: s["state"] for s in request_stepper(status)}

        self.assertEqual(states("submitted")["submitted"], "current")
        self.assertEqual(states("in_progress")["awaiting_payment"], "done")
        self.assertEqual(states("in_progress")["in_progress"], "current")
        self.assertEqual(states("in_progress")["delivered"], "upcoming")
        self.assertEqual(states("delivered")["delivered"], "current")
        self.assertTrue(all(v == "done" for v in states("closed").values()))
        self.assertEqual(request_stepper("cancelled"), [])

    def test_revision_is_shown_on_the_preparing_step(self):
        steps = {s["key"]: s for s in request_stepper("revision_requested")}
        self.assertEqual(steps["in_progress"]["state"], "current")
        self.assertEqual(steps["in_progress"]["label"], "اصلاح برنامه")

    def test_detail_page_renders_the_stepper(self):
        self.deliver()
        response = self.client.get(self.url(DETAIL))
        self.assertContains(response, "plan-stepper")
        self.assertContains(response, 'aria-current="step"')


class RevisionTests(DeliveredBase):
    def post(self, message="بخش پا را تغییر دهید"):
        return self.client.post(self.url("plans:request_revision"), {"message": message}, follow=True)

    def test_revision_clones_the_latest_version_into_a_draft(self):
        self.deliver()
        valid_until = self.req.valid_until
        response = self.post()
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "revision_requested")
        self.assertEqual(self.req.free_revisions_used, 1)
        self.assertEqual(self.req.valid_until, valid_until)
        draft = self.req.versions.get(number=2)
        self.assertEqual((draft.status, draft.revision_note), ("draft", "بخش پا را تغییر دهید"))
        self.assertIn("درخواست اصلاح شما ثبت شد و پس از اعمال تغییرات، نسخه‌ی جدید برای شما نمایش داده می‌شود.", messages_of(response))
        self.assertFalse(response.context["can_revise"])

    def test_empty_message_is_rejected(self):
        self.deliver()
        self.post("   ")
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.free_revisions_used), ("delivered", 0))
        self.assertEqual(self.req.versions.count(), 1)

    def test_revision_after_valid_until_is_rejected(self):
        self.deliver()
        PlanRequest.objects.filter(pk=self.req.pk).update(valid_until=timezone.now() - timedelta(minutes=1))
        response = self.post()
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.free_revisions_used), ("delivered", 0))
        self.assertIn("مدت اعتبار برنامه به پایان رسیده است.", messages_of(response))
        self.assertFalse(response.context["can_revise"])
        self.assertNotContains(response, "revision-panel")

    def test_second_revision_is_rejected(self):
        self.deliver()
        self.post()
        transition(self.req, "delivered", actor=self.staff, actor_role="admin")  # T9
        self.client.force_login(self.user)
        response = self.post("یک بار دیگر")
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.free_revisions_used), ("delivered", 1))
        self.assertEqual(self.req.versions.count(), 2)
        self.assertIn("حق اصلاح رایگان شما استفاده شده است.", messages_of(response))
        self.assertNotContains(response, "revision-panel")
        self.assertContains(response, "حق اصلاح رایگان شما استفاده شده است.")

    def test_after_the_revision_the_customer_sees_v2_and_read_only_v1(self):
        self.deliver()
        self.post()
        transition(self.req, "delivered", actor=self.staff, actor_role="admin")
        self.client.force_login(self.user)
        response = self.client.get(self.url(DETAIL))
        self.assertEqual(response.context["latest_version"].number, 2)
        self.assertEqual([v.number for v in response.context["older_versions"]], [1])
        old = self.client.get(self.url("plans:version_detail", 1))
        self.assertEqual(old.status_code, 200)
        self.assertFalse(old.context["is_latest"])
        self.assertContains(old, "نسخه‌ی قدیمی و فقط‌خواندنی")

    def test_revision_is_not_possible_before_delivery(self):
        self.client.force_login(self.user)  # in_progress
        self.post()
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.free_revisions_used), ("in_progress", 0))

    def test_revision_form_visible_only_while_allowed(self):
        self.deliver()
        self.assertContains(self.client.get(self.url(DETAIL)), "revision-panel")


class RenewalTests(DeliveredBase):
    def set_price(self, plan_type, price):
        PlanPrice.objects.filter(plan_type=plan_type).update(base_price=Decimal(price))

    def test_renewal_page_is_prefilled_from_the_profile_and_old_types(self):
        self.deliver()
        response = self.client.get(self.url("plans:request_renew"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["request_form"].selected_types, {"training", "nutrition", "supplement"})
        self.assertEqual(response.context["profile_form"].instance.height_cm, 180)
        self.assertContains(response, 'value="180"')

    def test_renewal_creates_a_new_request_at_the_current_price(self):
        self.deliver()
        old_total = self.req.total_price
        self.set_price("training", 1_200_000)
        response = self.client.post(
            self.url("plans:request_renew"),
            {
                "plan_types": ["training"],
                "height_cm": "182", "weight_kg": "82", "birth_date": "1374/03/25", "sex": "male",
                "training_experience": "intermediate", "goal": "fat_loss", "medical_conditions": "ندارم",
            },
        )
        new = PlanRequest.objects.exclude(pk=self.req.pk).get()
        self.assertRedirects(response, reverse(DETAIL, args=[new.pk]))
        self.assertEqual((new.origin, new.parent_id, new.status, new.user_id), ("renewal", self.req.pk, "submitted", self.user.pk))
        self.assertEqual(new.total_price, Decimal("1200000"))
        self.assertEqual(new.items.get().unit_price, Decimal("1200000"))
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.total_price), ("delivered", old_total))

    def test_detail_shows_the_full_current_price(self):
        self.deliver()
        self.set_price("training", 2_000_000)
        response = self.client.get(self.url(DETAIL))
        self.assertTrue(response.context["can_renew"])
        _types, price = request_service.renewal_price(self.req)
        self.assertEqual(response.context["renewal_total"], price)
        self.assertEqual(price, Decimal("2000000") + Decimal("700000") + Decimal("500000"))

    def test_closed_requests_can_be_renewed(self):
        self.deliver()
        transition(self.req, "closed", actor=self.staff, actor_role="admin")
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url("plans:request_renew")).status_code, 200)

    def test_not_renewable_statuses_redirect_with_an_error(self):
        self.client.force_login(self.user)  # in_progress
        response = self.client.get(self.url("plans:request_renew"), follow=True)
        self.assertRedirects(response, self.url(DETAIL))
        self.assertIn("فقط برنامه‌ی تحویل‌شده یا بسته‌شده قابل تمدید است.", messages_of(response))
        self.assertEqual(self.client.post(self.url("plans:request_renew"), {}).status_code, 302)
        self.assertEqual(PlanRequest.objects.count(), 1)

    def test_only_one_open_renewal_at_a_time(self):
        self.deliver()
        request_service.renew(self.req, user=self.user)
        response = self.client.get(self.url("plans:request_renew"), follow=True)
        self.assertIn("یک درخواست تمدید در جریان دارد.", messages_of(response))
        self.assertFalse(self.client.get(self.url(DETAIL)).context["can_renew"])
        self.assertContains(self.client.get(self.url(DETAIL)), "یک درخواست تمدید در جریان دارد")


class CartButtonTests(DeliveredBase):
    types = ("supplement",)

    def page(self, *, number=1):
        return self.client.get(self.url("plans:version_detail", number))

    def test_available_in_stock_supplement_gets_a_button(self):
        product = make_product()
        self.add_line(name="کراتین", product=product)
        self.deliver()
        for response in (self.client.get(self.url(DETAIL)), self.page()):
            self.assertContains(response, f'data-product-id="{product.pk}"')
            self.assertContains(response, "plan-add-to-cart")
            self.assertContains(response, "csrfmiddlewaretoken")
            self.assertContains(response, reverse("cart:session-add-product"))

    def test_unavailable_or_out_of_stock_products_have_no_button(self):
        hidden = [
            make_product("غیرفعال", available=False),
            make_product("ناموجود", stock=0),
        ]
        for product in hidden:
            self.add_line(name=product.name, product=product)
        self.deliver()
        for response in (self.client.get(self.url(DETAIL)), self.page()):
            self.assertNotContains(response, 'class="btn btn-outline-primary btn-sm plan-add-to-cart"')
            self.assertEqual(response.context["plan_buyable_lines"], [])

    def test_deleted_product_has_no_button_but_the_line_stays_visible(self):
        product = make_product()
        self.add_line(name="کراتین قدیمی", product=product)
        self.deliver()
        product.delete()
        response = self.client.get(self.url(DETAIL))
        self.assertContains(response, "کراتین قدیمی")
        self.assertEqual(response.context["plan_buyable_lines"], [])

    def test_drug_lines_never_get_a_button_and_always_show_warnings(self):
        self.add_line(name="داروی آزمایشی", kind="drug", warning="فقط با نظر پزشک؛ عوارض جانبی دارد")
        self.add_line(name="کراتین", product=make_product())
        self.deliver()
        response = self.client.get(self.url(DETAIL))
        self.assertContains(response, "داروی آزمایشی")
        self.assertContains(response, "فقط با نظر پزشک؛ عوارض جانبی دارد")
        self.assertContains(response, "مصرف این دارو فقط با نظر و نظارت پزشک مجاز است.")
        self.assertEqual(response.content.decode().count('data-product-id="'), 1)
        self.assertEqual([l.name for l in response.context["plan_buyable_lines"]], ["کراتین"])

    def test_add_all_button_needs_two_or_more_buyable_lines(self):
        self.add_line(name="الف", product=make_product("الف"))
        self.deliver()
        self.assertNotContains(self.client.get(self.url(DETAIL)), 'id="plan-add-all"')

    def test_add_all_button_shown_for_several_buyable_lines(self):
        self.add_line(name="الف", product=make_product("الف"))
        self.add_line(name="ب", product=make_product("ب"))
        self.deliver()
        self.assertContains(self.client.get(self.url(DETAIL)), 'id="plan-add-all"')

    def test_older_versions_are_read_only(self):
        product = make_product()
        self.add_line(name="کراتین", product=product)
        self.deliver()
        self.client.post(self.url("plans:request_revision"), {"message": "اصلاح"})
        transition(self.req, "delivered", actor=self.staff, actor_role="admin")
        self.client.force_login(self.user)
        self.assertNotContains(self.page(number=1), "plan-add-to-cart")
        self.assertContains(self.page(number=2), f'data-product-id="{product.pk}"')

    def test_the_button_target_works_with_the_shop_cart(self):
        product = make_product()
        self.add_line(name="کراتین", product=product)
        self.deliver()
        response = self.client.post(reverse("cart:session-add-product"), {"product_id": product.pk})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["added"])


@skipUnless(weasyprint_available(), "WeasyPrint/pango is not available")
class PdfTests(DeliveredBase):
    def setUp(self):
        super().setUp()
        try:
            font_paths()
        except PdfUnavailable:
            self.skipTest("bundled font is not available in the static files")

    def test_owner_downloads_a_pdf_stored_in_private_storage(self):
        self.add_line(name="کراتین", product=make_product())
        self.deliver()
        response = self.client.get(self.url("plans:version_pdf", 1))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(response["Cache-Control"], "private, no-store")
        body = b"".join(response.streaming_content)
        self.assertTrue(body.startswith(b"%PDF"))
        version = PlanVersion.objects.get(request=self.req, number=1)
        self.assertTrue(version.pdf_file.name)
        self.assertTrue(version.pdf_file.path.startswith(self.private_root))
        self.assertFalse(version.pdf_file.path.startswith(self.media_root))
        with self.assertRaises(ValueError):
            version.pdf_file.url

    def test_pdf_is_generated_once_per_version(self):
        self.deliver()
        self.client.get(self.url("plans:version_pdf", 1))
        first = PlanVersion.objects.get(request=self.req, number=1).pdf_file.name
        with patch("plans.pdf.render_pdf_bytes", side_effect=AssertionError("must be cached")):
            response = self.client.get(self.url("plans:version_pdf", 1))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PlanVersion.objects.get(request=self.req, number=1).pdf_file.name, first)

    def test_url_fetcher_blocks_everything_but_bundled_fonts(self):
        fetcher = make_url_fetcher(font_paths())
        for url in ("http://example.invalid/x.css", "file:///etc/passwd", "https://example.invalid/f.ttf"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetcher(url)
        font = font_paths()["regular"]
        self.assertTrue(fetcher(font.as_uri()))


class PdfFailureTests(DeliveredBase):
    def test_pdf_failure_redirects_with_a_message(self):
        self.deliver()
        with patch("plans.views.ensure_pdf", side_effect=PdfUnavailable("boom")):
            response = self.client.get(self.url("plans:version_pdf", 1), follow=True)
        self.assertRedirects(response, self.url(DETAIL))
        self.assertIn("تهیه‌ی فایل PDF اکنون ممکن نیست. لطفاً بعداً دوباره تلاش کنید.", messages_of(response))


# -- Phase 9: PDF access, hardening, content ---------------------------------------------

import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402


@skipUnless(weasyprint_available(), "WeasyPrint/pango is not available")
class PdfPhase9Tests(DeliveredBase):
    def setUp(self):
        super().setUp()
        try:
            font_paths()
        except PdfUnavailable:
            self.skipTest("bundled font is not available in the static files")

    def pdf_bytes(self, response):
        return b"".join(response.streaming_content)

    def test_header_and_sane_size(self):
        self.deliver()
        body = self.pdf_bytes(self.client.get(self.url("plans:version_pdf", 1)))
        self.assertTrue(body.startswith(b"%PDF-"))
        self.assertTrue(body.rstrip().endswith(b"%%EOF"))
        self.assertGreater(len(body), 5_000)
        self.assertLess(len(body), 3_000_000)

    def test_authorized_staff_can_download_but_other_staff_and_users_cannot(self):
        self.deliver()
        url = self.url("plans:version_pdf", 1)
        self.client.force_login(make_staff("plans.view_planversion"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.client.force_login(make_staff("plans.view_planrequest"))  # staff without the perm
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(make_customer())
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_staff_cannot_fetch_a_draft_pdf(self):
        # still in_progress: only a draft exists
        self.client.force_login(make_staff("plans.view_planversion"))
        self.assertEqual(self.client.get(self.url("plans:version_pdf", 1)).status_code, 404)

    def test_no_base_url_is_passed_to_weasyprint(self):
        import weasyprint

        self.deliver()
        real = weasyprint.HTML
        seen = {}

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return real(*args, **kwargs)

        with patch("weasyprint.HTML", spy):
            self.client.get(self.url("plans:version_pdf", 1))
        self.assertIn("url_fetcher", seen)
        self.assertNotIn("base_url", seen)

    def test_fetcher_rejects_file_etc_passwd_and_external_urls(self):
        fetcher = make_url_fetcher(font_paths())
        for url in ("file:///etc/passwd", "http://127.0.0.1/", "https://example.invalid/a.png",
                    "ftp://example.invalid/x", "file:///" + "../" * 5 + "etc/passwd"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                fetcher(url)

    @skipUnless(shutil.which("pdftotext"), "pdftotext (poppler-utils) is not installed")
    def test_text_has_persian_digits_and_content(self):
        self.deliver()
        body = self.pdf_bytes(self.client.get(self.url("plans:version_pdf", 1)))
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(body)
            f.flush()
            text = subprocess.run(["pdftotext", f.name, "-"], capture_output=True, text=True).stdout
        self.assertIn("هشدار پزشکی", text)
        self.assertIn("برنامه تمرینی", text)
        self.assertIn("۱", text)  # Persian digits (version number / dates / page number)
