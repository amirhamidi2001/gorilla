from decimal import Decimal
from io import StringIO

from django.core.management import call_command

from plans.models import Exercise, ExerciseCategory, PlanPrice, PlanSettings
from plans.tests.helpers import PlansTestCase


def run(*args):
    out = StringIO()
    call_command("seed_plans", *args, stdout=out)
    return out.getvalue()


class SeedPlansTests(PlansTestCase):
    def test_creates_settings_and_sample_library(self):
        run()
        settings_row = PlanSettings.objects.get()
        self.assertEqual(settings_row.pk, 1)
        self.assertEqual(settings_row.payment_card_number, "")
        self.assertEqual(PlanPrice.objects.count(), 3)
        self.assertGreaterEqual(ExerciseCategory.objects.count(), 5)
        self.assertGreaterEqual(Exercise.objects.count(), 10)
        for ex in Exercise.objects.all():
            self.assertTrue(ex.name and ex.instructions)

    def test_is_idempotent(self):
        run()
        counts = (ExerciseCategory.objects.count(), Exercise.objects.count(), PlanPrice.objects.count())
        run()
        self.assertEqual(
            counts,
            (ExerciseCategory.objects.count(), Exercise.objects.count(), PlanPrice.objects.count()),
        )

    def test_never_overwrites_admin_edits(self):
        run()
        price = PlanPrice.objects.get(plan_type="training")
        price.base_price, price.is_active = Decimal("1200000"), True
        price.save()
        ex = Exercise.objects.get(name="پلانک")
        ex.instructions = "ویرایش‌شده"
        ex.save()
        run()
        price.refresh_from_db()
        ex.refresh_from_db()
        self.assertEqual((price.base_price, price.is_active), (Decimal("1200000"), True))
        self.assertEqual(ex.instructions, "ویرایش‌شده")

    def test_prices_are_recreated_inactive_if_missing(self):
        PlanPrice.objects.filter(plan_type="nutrition").delete()
        run("--skip-library")
        price = PlanPrice.objects.get(plan_type="nutrition")
        self.assertEqual((price.base_price, price.is_active), (Decimal("0"), False))

    def test_skip_library(self):
        run("--skip-library")
        self.assertEqual(Exercise.objects.count(), 0)
        self.assertEqual(ExerciseCategory.objects.count(), 0)
        self.assertTrue(PlanSettings.objects.exists())
