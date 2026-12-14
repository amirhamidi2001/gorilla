from datetime import date, datetime
from decimal import Decimal

from admin_panel.models import AuditLog
from django.urls import reverse

from plans.models import (
    Exercise,
    ExerciseCategory,
    PlanHoliday,
    PlanPrice,
    PlanRequest,
    PlanSettings,
    TrainingDay,
    TrainingDayExercise,
)
from plans.services import payments
from plans.services import requests as request_service
from plans.services.state_machine import transition
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase
from plans.tests.test_admin_phase6_matrix import price_post, settings_post
from plans.utils.business_days import TEHRAN

R = reverse


def msgs(response):
    return [str(m) for m in response.context["messages"]]


class AdminLoggedIn(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.client.force_login(make_staff(superuser=True))


class LibraryTests(AdminLoggedIn):
    def test_category_crud_and_audit(self):
        response = self.client.post(R("admin_panel:plan_category_create"),
                                    {"name": "سینه", "description": "حرکات سینه", "is_active": "on"}, follow=True)
        cat = ExerciseCategory.objects.get(name="سینه")
        self.assertRedirects(response, R("admin_panel:plan_category_list"))
        self.assertContains(response, "سینه")
        self.client.post(R("admin_panel:plan_category_update", args=[cat.pk]), {"name": "سینه و شانه", "is_active": "on"})
        cat.refresh_from_db()
        self.assertEqual(cat.name, "سینه و شانه")
        self.client.post(R("admin_panel:plan_category_delete", args=[cat.pk]))
        self.assertFalse(ExerciseCategory.objects.filter(pk=cat.pk).exists())
        self.assertEqual(
            list(AuditLog.objects.filter(model_name="ExerciseCategory").order_by("id").values_list("action", flat=True)),
            ["create", "update", "delete"],
        )

    def test_category_name_must_be_unique_with_a_persian_message(self):
        ExerciseCategory.objects.create(name="پا")
        response = self.client.post(R("admin_panel:plan_category_create"), {"name": "پا"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "دسته‌ای با این نام از قبل وجود دارد")

    def test_category_cannot_be_its_own_parent_or_cycle(self):
        parent = ExerciseCategory.objects.create(name="والد")
        child = ExerciseCategory.objects.create(name="فرزند", parent=parent)
        response = self.client.post(R("admin_panel:plan_category_update", args=[parent.pk]),
                                    {"name": "والد", "parent": child.pk, "is_active": "on"})
        self.assertEqual(response.status_code, 200)
        parent.refresh_from_db()
        self.assertIsNone(parent.parent)
        form = self.client.get(R("admin_panel:plan_category_update", args=[parent.pk])).context["form"]
        self.assertNotIn(parent, form.fields["parent"].queryset)  # not offered as its own parent

    def test_category_with_exercises_cannot_be_deleted(self):
        cat = ExerciseCategory.objects.create(name="پشت")
        Exercise.objects.create(category=cat, name="بارفیکس")
        response = self.client.post(R("admin_panel:plan_category_delete", args=[cat.pk]), follow=True)
        self.assertTrue(any("هنوز حرکت دارد" in m for m in msgs(response)))
        self.assertTrue(ExerciseCategory.objects.filter(pk=cat.pk).exists())
        self.assertTrue(Exercise.objects.filter(category=cat).exists())
        self.assertFalse(AuditLog.objects.filter(action="delete", model_name="ExerciseCategory").exists())

    def test_empty_category_with_subcategories_can_be_deleted_and_children_survive(self):
        parent = ExerciseCategory.objects.create(name="والد")
        child = ExerciseCategory.objects.create(name="فرزند", parent=parent)
        self.client.post(R("admin_panel:plan_category_delete", args=[parent.pk]))
        child.refresh_from_db()
        self.assertIsNone(child.parent)

    def test_exercise_crud_and_audit(self):
        cat = ExerciseCategory.objects.create(name="پا")
        self.client.post(R("admin_panel:plan_exercise_create"),
                         {"category": cat.pk, "name": "اسکوات", "instructions": "با کنترل پایین بروید.", "sort_order": "2", "is_active": "on"})
        ex = Exercise.objects.get(name="اسکوات")
        self.assertEqual((ex.category, ex.sort_order, ex.is_active), (cat, 2, True))
        self.client.post(R("admin_panel:plan_exercise_update", args=[ex.pk]),
                         {"category": cat.pk, "name": "اسکوات هالتر", "instructions": "", "sort_order": "1"})
        ex.refresh_from_db()
        self.assertEqual((ex.name, ex.is_active), ("اسکوات هالتر", False))
        self.client.post(R("admin_panel:plan_exercise_delete", args=[ex.pk]))
        self.assertFalse(Exercise.objects.filter(pk=ex.pk).exists())
        self.assertEqual(
            list(AuditLog.objects.filter(model_name="Exercise").order_by("id").values_list("action", flat=True)),
            ["create", "update", "delete"],
        )

    def test_duplicate_exercise_name_in_a_category_is_rejected_in_persian(self):
        cat = ExerciseCategory.objects.create(name="پا")
        other = ExerciseCategory.objects.create(name="شانه")
        Exercise.objects.create(category=cat, name="پرس")
        response = self.client.post(R("admin_panel:plan_exercise_create"), {"category": cat.pk, "name": "پرس", "sort_order": "0"})
        self.assertContains(response, "حرکتی با این نام در این دسته از قبل وجود دارد")
        self.assertEqual(Exercise.objects.filter(name="پرس").count(), 1)
        # the same name is fine in another category, and editing an exercise to its own name is fine
        self.client.post(R("admin_panel:plan_exercise_create"), {"category": other.pk, "name": "پرس", "sort_order": "0"})
        self.assertEqual(Exercise.objects.filter(name="پرس").count(), 2)
        mine = Exercise.objects.get(category=cat, name="پرس")
        response = self.client.post(R("admin_panel:plan_exercise_update", args=[mine.pk]),
                                    {"category": cat.pk, "name": "پرس", "sort_order": "5", "is_active": "on"})
        self.assertRedirects(response, R("admin_panel:plan_exercise_list"))

    def test_deleting_an_exercise_keeps_the_name_in_written_plans(self):
        req = make_request("in_progress")
        lib = Exercise.objects.create(category=ExerciseCategory.objects.create(name="پا"), name="لانگ")
        day = req.versions.get().training_plan.days.first()
        line = TrainingDayExercise.objects.create(day=day, exercise=lib, exercise_name="")
        self.assertEqual(line.exercise_name, "لانگ")
        self.client.post(R("admin_panel:plan_exercise_delete", args=[lib.pk]))
        line.refresh_from_db()
        self.assertIsNone(line.exercise)
        self.assertEqual(line.exercise_name, "لانگ")

    def test_exercise_list_filters(self):
        a = ExerciseCategory.objects.create(name="الف")
        b = ExerciseCategory.objects.create(name="ب")
        e1 = Exercise.objects.create(category=a, name="دراز و نشست")
        e2 = Exercise.objects.create(category=b, name="پلانک", is_active=False)
        e3 = Exercise.objects.create(category=b, name="کرانچ", instructions="شکم را منقبض کنید")
        url = R("admin_panel:plan_exercise_list")
        names = lambda **q: [e.name for e in self.client.get(url, q).context["exercises"]]  # noqa: E731
        self.assertEqual(set(names()), {"دراز و نشست", "پلانک", "کرانچ"})
        self.assertEqual(names(category=a.pk), ["دراز و نشست"])
        self.assertEqual(names(active="0"), ["پلانک"])
        self.assertEqual(names(q="منقبض"), ["کرانچ"])
        self.assertEqual(names(q="پلانک", active="1"), [])


class PriceTests(AdminLoggedIn):
    def post_prices(self, **per_type):
        data = price_post()
        rows = list(PlanPrice.objects.order_by("id"))
        for i, row in enumerate(rows):
            for key, value in per_type.get(row.plan_type, {}).items():
                if key == "is_active":
                    data.pop(f"form-{i}-is_active", None)
                    if value:
                        data[f"form-{i}-is_active"] = "on"
                else:
                    data[f"form-{i}-{key}"] = value
        return self.client.post(R("admin_panel:plan_price_edit"), data, follow=True)

    def test_prices_are_saved_and_logged(self):
        response = self.post_prices(training={"base_price": "1,250,000"}, nutrition={"base_price": "۹۰۰۰۰۰"})
        self.assertTrue(any("قیمت‌ها ذخیره شد" in m for m in msgs(response)))
        self.assertEqual(PlanPrice.objects.get(plan_type="training").base_price, Decimal("1250000"))
        self.assertEqual(PlanPrice.objects.get(plan_type="nutrition").base_price, Decimal("900000"))
        entry = AuditLog.objects.get(action="plan_prices_updated")
        self.assertIn("1,000,000 ← 1,250,000", entry.description)

    def test_activating_requires_a_positive_price(self):
        response = self.post_prices(supplement={"base_price": "0", "is_active": True})
        self.assertContains(response, "برای فعال‌سازی، قیمت باید بیشتر از صفر باشد")
        self.assertTrue(PlanPrice.objects.get(plan_type="supplement").base_price > 0)  # nothing saved

    def test_invalid_prices_are_rejected(self):
        for bad in ("-5", "abc", "", "1500.5"):
            with self.subTest(price=bad):
                response = self.post_prices(training={"base_price": bad})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(PlanPrice.objects.get(plan_type="training").base_price, Decimal("1000000"))
        self.assertFalse(AuditLog.objects.filter(action="plan_prices_updated").exists())

    def test_a_zero_price_is_allowed_while_inactive(self):
        self.post_prices(supplement={"base_price": "0", "is_active": False})
        row = PlanPrice.objects.get(plan_type="supplement")
        self.assertEqual((row.base_price, row.is_active), (Decimal("0"), False))

    def test_unchanged_form_saves_nothing_and_logs_nothing(self):
        response = self.post_prices()
        self.assertTrue(any("تغییری" in m for m in msgs(response)))
        self.assertFalse(AuditLog.objects.filter(action="plan_prices_updated").exists())

    def test_deactivated_plan_is_no_longer_sellable(self):
        self.post_prices(nutrition={"is_active": False})
        self.assertEqual(list(request_service.sellable_prices()), ["training", "supplement"])

    # -- "affects only later requests" -----------------------------------------------------

    def test_requests_past_the_payment_gate_keep_their_locked_price(self):
        paying = make_request("submitted", types=("training",))
        transition(paying, "awaiting_payment", actor=paying.user, actor_role="customer", accept_terms=True)
        paid = make_request("awaiting_verification")
        self.post_prices(training={"base_price": "2,000,000"})
        for req in (paying, paid):
            req.refresh_from_db()
            self.assertEqual(req.total_price, Decimal("1000000"))
            self.assertEqual(req.items.get().unit_price, Decimal("1000000"))

    def test_a_locked_request_can_still_be_paid_at_the_old_amount(self):
        from plans.tests.helpers import image_upload

        req = make_request("submitted", types=("training",))
        transition(req, "awaiting_payment", actor=req.user, actor_role="customer", accept_terms=True)
        self.post_prices(training={"base_price": "2,000,000"})
        receipt = payments.submit_receipt(req, user=req.user, image=image_upload("r.jpg", "JPEG"))
        self.assertEqual(receipt.expected_amount, Decimal("1000000"))
        self.assertEqual(req.status, "awaiting_verification")

    def test_new_requests_use_the_new_price(self):
        self.post_prices(training={"base_price": "2,000,000"})
        later = request_service.create_request(make_customer(), ["training"])
        self.assertEqual(later.total_price, Decimal("2000000"))

    def test_unlocked_requests_are_repriced_when_they_reach_the_gate(self):
        waiting = make_request("submitted", types=("training",))
        self.assertEqual(waiting.total_price, Decimal("1000000"))
        self.post_prices(training={"base_price": "1,100,000"})
        transition(waiting, "awaiting_payment", actor=waiting.user, actor_role="customer", accept_terms=True)
        self.assertEqual(waiting.total_price, Decimal("1100000"))


class PlanSettingsFormTests(AdminLoggedIn):
    url = R("admin_panel:plan_settings_edit")

    def post(self, **over):
        return self.client.post(self.url, settings_post(**over), follow=True)

    def test_page_prefills_current_values(self):
        configure_plans(payment_card_holder="دارنده‌ی کارت", working_weekdays="6,0,1")
        response = self.client.get(self.url)
        self.assertContains(response, "دارنده‌ی کارت")
        self.assertContains(response, "6037 9911 1111 2222")
        form = response.context["form"]
        self.assertEqual(sorted(form.initial["working_weekdays"]), ["0", "1", "6"])

    def test_valid_save_updates_the_singleton_and_logs(self):
        response = self.post(validity_weeks="6", free_revisions="2", max_concurrent="15",
                             payment_card_number="۶۰۳۷-۹۹۹۹-۸۸۸۸-۷۷۷۷")
        self.assertTrue(any("تنظیمات ذخیره شد" in m for m in msgs(response)))
        s = PlanSettings.load()
        self.assertEqual((s.validity_weeks, s.free_revisions, s.max_concurrent), (6, 2, 15))
        self.assertEqual(s.payment_card_number, "6037999988887777")
        self.assertEqual(PlanSettings.objects.count(), 1)
        entry = AuditLog.objects.get(action="plan_settings_updated")
        self.assertIn("7777", entry.description)
        self.assertNotIn("6037999988887777", entry.description)  # the full number is never logged

    def test_card_number_must_be_exactly_16_digits(self):
        for bad in ("1234", "603799991111222", "60379999111122223", "abcd efgh ijkl mnop"):
            with self.subTest(card=bad):
                response = self.post(payment_card_number=bad)
                self.assertContains(response, "شماره کارت باید دقیقاً ۱۶ رقم باشد")
                self.assertEqual(PlanSettings.load().payment_card_number, "6037991111112222")

    def test_retyping_the_same_card_number_differently_is_not_a_change(self):
        configure_plans(notify_emails="coach@example.invalid")
        for typed in ("6037991111112222", "۶۰۳۷-۹۹۱۱-۱۱۱۱-۲۲۲۲", "6037 9911 1111 2222"):
            response = self.post(payment_card_number=typed)
            self.assertTrue(any("تغییری" in m for m in msgs(response)), typed)
        self.assertFalse(AuditLog.objects.filter(action="plan_settings_updated").exists())

    def test_card_number_may_be_cleared(self):
        self.post(payment_card_number="")
        self.assertEqual(PlanSettings.load().payment_card_number, "")
        self.assertFalse(PlanSettings.load().payment_configured)

    def test_numbers_must_be_positive_and_in_range(self):
        cases = {
            "validity_weeks": ["0", "-1", "53", "x", ""],
            "sla_business_days": ["0", "31"],
            "revision_sla_business_days": ["0"],
            "max_concurrent": ["0", "-3", "1001"],
            "payment_window_hours": ["0", "721"],
            "free_revisions": ["-1", "11"],
        }
        for field, values in cases.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.post(**{field: value})
                    self.assertEqual(response.status_code, 200)
                    errors = response.context["form"].errors
                    self.assertIn(field, errors)
                    for message in errors[field]:  # messages are Persian, never Django's English defaults
                        self.assertRegex(message, r"[\u0600-\u06FF]", message)
        self.assertEqual(PlanSettings.load().max_concurrent, 10)
        self.assertFalse(AuditLog.objects.filter(action="plan_settings_updated").exists())

    def test_error_messages_state_the_real_limits(self):
        cases = {("max_concurrent", "0"): "دست‌کم 1", ("validity_weeks", "53"): "بیشتر از 52",
                 ("sla_business_days", "0"): "دست‌کم 1", ("free_revisions", "-1"): "دست‌کم 0"}
        for (field, value), expected in cases.items():
            with self.subTest(field=field, value=value):
                errors = self.post(**{field: value}).context["form"].errors[field]
                self.assertTrue(any(expected in e for e in errors), errors)

    def test_zero_free_revisions_is_allowed(self):
        self.post(free_revisions="0")
        self.assertEqual(PlanSettings.load().free_revisions, 0)

    def test_persian_digits_are_accepted_in_numbers(self):
        self.post(validity_weeks="۵", max_concurrent="۱۲")
        s = PlanSettings.load()
        self.assertEqual((s.validity_weeks, s.max_concurrent), (5, 12))

    def test_notification_emails_are_validated(self):
        response = self.post(notify_emails="ok@example.invalid, not-an-email")
        self.assertContains(response, "نشانی ایمیل")
        self.post(notify_emails="a@example.invalid\nb@example.invalid")
        self.assertEqual(PlanSettings.load().notify_email_list, ["a@example.invalid", "b@example.invalid"])
        self.post(notify_emails="")
        self.assertEqual(PlanSettings.load().notify_email_list, [])

    def test_working_weekdays(self):
        self.post(working_weekdays=["0", "1", "2", "3", "4"])
        self.assertEqual(PlanSettings.load().working_weekdays_tuple, (0, 1, 2, 3, 4))
        self.post(working_weekdays=["2", "6", "5"])
        self.assertEqual(PlanSettings.load().working_weekdays, "5,6,2")  # Saturday-first order
        response = self.post(working_weekdays=[])
        self.assertContains(response, "دست‌کم یک روز کاری را انتخاب کنید")
        self.assertEqual(PlanSettings.load().working_weekdays, "5,6,2")

    def test_changes_only_affect_requests_that_have_not_reached_the_gate(self):
        locked = make_request("submitted")
        transition(locked, "awaiting_payment", actor=locked.user, actor_role="customer", accept_terms=True)
        fresh = make_request("submitted")
        self.post(validity_weeks="8", free_revisions="3", sla_business_days="5")
        locked.refresh_from_db()
        self.assertEqual((locked.validity_weeks, locked.free_revisions_allowed, locked.sla_business_days), (4, 1, 3))
        transition(fresh, "awaiting_payment", actor=fresh.user, actor_role="customer", accept_terms=True)
        self.assertEqual((fresh.validity_weeks, fresh.free_revisions_allowed, fresh.sla_business_days), (8, 3, 5))

    def test_payment_window_change_applies_to_the_next_gate_pass(self):
        self.post(payment_window_hours="2")
        req = make_request("submitted")
        transition(req, "awaiting_payment", actor=req.user, actor_role="customer", accept_terms=True)
        hours = (req.payment_deadline - req.terms_accepted_at).total_seconds() / 3600
        self.assertAlmostEqual(hours, 2, places=1)

    def test_unchanged_form_logs_nothing(self):
        configure_plans(notify_emails="coach@example.invalid")  # same values the form posts
        response = self.post()
        self.assertTrue(any("تغییری" in m for m in msgs(response)))
        self.assertFalse(AuditLog.objects.filter(action="plan_settings_updated").exists())


class HolidayTests(AdminLoggedIn):
    def test_create_with_a_jalali_date_and_delete(self):
        response = self.client.post(R("admin_panel:plan_holiday_create"), {"date": "۱۴۰۵/۰۱/۰۱", "title": "نوروز"}, follow=True)
        holiday = PlanHoliday.objects.get()
        self.assertEqual((holiday.date, holiday.title), (date(2026, 3, 21), "نوروز"))
        self.assertContains(response, "۱۴۰۵/۰۱/۰۱")
        self.client.post(R("admin_panel:plan_holiday_delete", args=[holiday.pk]))
        self.assertEqual(PlanHoliday.objects.count(), 0)
        self.assertEqual(list(AuditLog.objects.filter(model_name="PlanHoliday").order_by("id").values_list("action", flat=True)), ["create", "delete"])

    def test_invalid_and_duplicate_dates_are_rejected(self):
        PlanHoliday.objects.create(date=date(2026, 3, 21))
        for value in ("", "abc", "1405/13/01", "1404/12/30", "1405/01/01"):
            with self.subTest(value=value):
                response = self.client.post(R("admin_panel:plan_holiday_create"), {"date": value, "title": ""})
                self.assertEqual(response.status_code, 200)
                self.assertIn("date", response.context["form"].errors)
        self.assertEqual(PlanHoliday.objects.count(), 1)

    def test_a_holiday_moves_the_delivery_deadline(self):
        # Verified Tuesday 8 Dec 2026: Wed, Sat, Sun -> due Sunday 13th ... unless Saturday 12th is a holiday.
        tuesday = datetime(2026, 12, 8, 15, 0, tzinfo=TEHRAN)
        before = request_service.compute_due_at(tuesday, 3)
        self.assertEqual(before.date(), date(2026, 12, 13))
        self.client.post(R("admin_panel:plan_holiday_create"), {"date": "۱۴۰۵/۰۹/۲۱", "title": "تعطیلی آزمایشی"})
        self.assertTrue(PlanHoliday.objects.filter(date=date(2026, 12, 12)).exists())
        after = request_service.compute_due_at(tuesday, 3)
        self.assertEqual(after.date(), date(2026, 12, 14))

    def test_list_is_newest_first(self):
        PlanHoliday.objects.create(date=date(2026, 3, 21))
        PlanHoliday.objects.create(date=date(2026, 12, 12))
        holidays = self.client.get(R("admin_panel:plan_holiday_list")).context["holidays"]
        self.assertEqual([h.date for h in holidays], [date(2026, 12, 12), date(2026, 3, 21)])

    def test_delete_only_via_post(self):
        h = PlanHoliday.objects.create(date=date(2026, 3, 21))
        self.assertEqual(self.client.get(R("admin_panel:plan_holiday_delete", args=[h.pk])).status_code, 405)
        self.assertTrue(PlanHoliday.objects.filter(pk=h.pk).exists())
