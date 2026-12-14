import glob
import os
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction

import plans
from plans.models import (
    ClientProfile,
    Exercise,
    ExerciseCategory,
    PlanHoliday,
    PlanPrice,
    PlanSettings,
    PlanType,
)
from plans.tests.helpers import PlansTestCase, make_user


class MigrationTests(PlansTestCase):
    def test_single_clean_migration(self):
        files = sorted(
            os.path.basename(p)
            for p in glob.glob(os.path.join(os.path.dirname(plans.__file__), "migrations", "0*.py"))
        )
        self.assertEqual(files, ["0001_initial.py"])

    def test_no_pending_model_changes(self):
        # Raises SystemExit if the models drifted away from the migration.
        call_command("makemigrations", "--check", "--dry-run", stdout=StringIO())

    def test_prices_are_seeded_inactive_and_zero(self):
        prices = {p.plan_type: p for p in PlanPrice.objects.all()}
        self.assertEqual(set(prices), {"training", "nutrition", "supplement"})
        for price in prices.values():
            self.assertEqual(price.base_price, Decimal("0"))
            self.assertFalse(price.is_active)
            self.assertTrue(price.title)


class PlanSettingsTests(PlansTestCase):
    def test_defaults_match_business_rules(self):
        s = PlanSettings.load()
        self.assertEqual(
            (s.validity_weeks, s.free_revisions, s.sla_business_days,
             s.revision_sla_business_days, s.max_concurrent, s.payment_window_hours),
            (4, 1, 3, 3, 10, 24),
        )
        self.assertEqual(s.working_weekdays_tuple, (5, 6, 0, 1, 2))
        self.assertEqual(s.payment_card_number, "")
        self.assertFalse(s.payment_configured)

    def test_singleton_always_pk_1(self):
        first = PlanSettings.load()
        self.assertEqual(first.pk, 1)
        extra = PlanSettings(max_concurrent=5)
        extra.save()
        self.assertEqual(extra.pk, 1)
        self.assertEqual(PlanSettings.objects.count(), 1)
        self.assertEqual(PlanSettings.load().max_concurrent, 5)

    def test_objects_create_on_existing_row_updates_it(self):
        PlanSettings.load()
        PlanSettings.objects.create(max_concurrent=7)
        self.assertEqual(PlanSettings.objects.count(), 1)
        self.assertEqual(PlanSettings.objects.get().max_concurrent, 7)

    def test_card_number_is_normalised(self):
        s = PlanSettings.load()
        s.payment_card_number = "۶۰۳۷ 9911-1111 2222"
        s.payment_card_holder = "صاحب کارت آزمایشی"
        s.save()
        s.refresh_from_db()
        self.assertEqual(s.payment_card_number, "6037991111112222")
        self.assertEqual(s.card_number_display, "6037 9911 1111 2222")
        self.assertTrue(s.payment_configured)

    def test_validation(self):
        s = PlanSettings.load()
        for field, value in {
            "payment_card_number": "1234",
            "notify_emails": "ok@example.invalid, not-an-email",
            "working_weekdays": "5,6,9",
            "max_concurrent": 0,
            "validity_weeks": 0,
        }.items():
            with self.subTest(field=field):
                s2 = PlanSettings.load()
                setattr(s2, field, value)
                with self.assertRaises(ValidationError) as ctx:
                    s2.full_clean()
                self.assertIn(field, ctx.exception.message_dict)

    def test_notify_email_list(self):
        s = PlanSettings.load()
        s.notify_emails = "a@example.invalid, b@example.invalid\nc@example.invalid"
        s.full_clean()
        self.assertEqual(
            s.notify_email_list, ["a@example.invalid", "b@example.invalid", "c@example.invalid"]
        )


class PriceAndHolidayTests(PlansTestCase):
    def test_plan_type_is_unique(self):
        self.assertDBRejects(
            PlanPrice.objects.create, plan_type=PlanType.TRAINING, title="تکراری"
        )

    def test_negative_price_rejected(self):
        price = PlanPrice.objects.get(plan_type="training")
        price.base_price = Decimal("-1")
        with self.assertRaises(ValidationError):
            price.full_clean()

    def test_holiday_date_is_unique(self):
        PlanHoliday.objects.create(date=date(2026, 3, 21), title="نوروز")
        self.assertDBRejects(PlanHoliday.objects.create, date=date(2026, 3, 21))


class ClientProfileTests(PlansTestCase):
    def profile_kwargs(self, **override):
        data = dict(
            height_cm=180,
            weight_kg=Decimal("80.5"),
            birth_date=date(1995, 6, 15),
            sex="male",
            training_experience="beginner",
            goal="muscle_gain",
            medical_conditions="ندارم",
        )
        data.update(override)
        return data

    def test_one_to_one_with_user(self):
        user = make_user()
        ClientProfile.objects.create(user=user, **self.profile_kwargs())
        self.assertEqual(user.fitness_profile.height_cm, 180)
        self.assertDBRejects(ClientProfile.objects.create, user=user, **self.profile_kwargs())

    def test_medical_conditions_is_mandatory(self):
        profile = ClientProfile(user=make_user(), **self.profile_kwargs(medical_conditions=""))
        with self.assertRaises(ValidationError) as ctx:
            profile.full_clean()
        self.assertIn("medical_conditions", ctx.exception.message_dict)
        whitespace = ClientProfile(user=make_user("b@example.invalid"), **self.profile_kwargs(medical_conditions="   "))
        with self.assertRaises(ValidationError):
            whitespace.full_clean()

    def test_none_answer_is_valid(self):
        ClientProfile(user=make_user(), **self.profile_kwargs()).full_clean()

    def test_range_validation(self):
        for override in ({"height_cm": 99}, {"height_cm": 251}, {"weight_kg": Decimal("29.9")}, {"weight_kg": Decimal("300.1")}):
            with self.subTest(override=override):
                profile = ClientProfile(user=make_user(f"{len(str(override))}{id(override)}@example.invalid"), **self.profile_kwargs(**override))
                with self.assertRaises(ValidationError):
                    profile.full_clean()

    def test_future_birth_date_rejected(self):
        profile = ClientProfile(
            user=make_user(), **self.profile_kwargs(birth_date=date.today() + timedelta(days=1))
        )
        with self.assertRaises(ValidationError):
            profile.full_clean()

    def test_age_and_snapshot(self):
        profile = ClientProfile(user=make_user(), **self.profile_kwargs(birth_date=date(2000, 6, 15)))
        self.assertEqual(profile.age_on(date(2026, 6, 14)), 25)
        self.assertEqual(profile.age_on(date(2026, 6, 15)), 26)
        snap = profile.to_snapshot()
        self.assertEqual(snap["birth_date"], "2000-06-15")
        self.assertEqual(snap["weight_kg"], "80.5")
        self.assertEqual(snap["medical_conditions"], "ندارم")


class LibraryTests(PlansTestCase):
    def test_no_slug_fields(self):
        for model in (ExerciseCategory, Exercise):
            with self.assertRaises(FieldDoesNotExist):
                model._meta.get_field("slug")

    def test_category_name_unique(self):
        ExerciseCategory.objects.create(name="سینه")
        self.assertDBRejects(ExerciseCategory.objects.create, name="سینه")

    def test_exercise_unique_per_category_but_reusable_across(self):
        a = ExerciseCategory.objects.create(name="الف")
        b = ExerciseCategory.objects.create(name="ب")
        Exercise.objects.create(category=a, name="حرکت")
        Exercise.objects.create(category=b, name="حرکت")
        self.assertDBRejects(Exercise.objects.create, category=a, name="حرکت")

    def test_category_cannot_be_its_own_ancestor(self):
        parent = ExerciseCategory.objects.create(name="والد")
        child = ExerciseCategory.objects.create(name="فرزند", parent=parent)
        parent.parent = child
        with self.assertRaises(ValidationError):
            parent.full_clean()
        parent.parent = parent
        with self.assertRaises(ValidationError):
            parent.full_clean()

    def test_ordering(self):
        cat = ExerciseCategory.objects.create(name="دسته")
        Exercise.objects.create(category=cat, name="ب", sort_order=2)
        Exercise.objects.create(category=cat, name="الف", sort_order=2)
        Exercise.objects.create(category=cat, name="ج", sort_order=1)
        self.assertEqual([e.name for e in Exercise.objects.all()], ["ج", "الف", "ب"])
