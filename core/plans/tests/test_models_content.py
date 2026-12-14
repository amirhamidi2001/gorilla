from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils import timezone
from shop.models import Category, Product

from plans.models import (
    Exercise,
    ExerciseCategory,
    NutritionDay,
    NutritionMeal,
    NutritionPlan,
    PlanVersion,
    PublishedVersionImmutable,
    SupplementLine,
    SupplementPlan,
    TrainingDay,
    TrainingDayExercise,
    TrainingPlan,
)
from plans.tests.helpers import MINIMAL_PDF, PlansTestCase, make_request, make_user


def make_version(request=None, number=1, **kw):
    return PlanVersion.objects.create(request=request or make_request(), number=number, **kw)


def publish(version):
    version.status = "published"
    version.published_at = timezone.now()
    version.save()


class PlanVersionTests(PlansTestCase):
    def test_unique_number_per_request(self):
        r = make_request()
        make_version(r, 1)
        self.assertDBRejects(make_version, r, 1)

    def test_one_draft_at_a_time(self):
        r = make_request()
        make_version(r, 1)
        self.assertDBRejects(make_version, r, 2)

    def test_new_draft_allowed_once_previous_is_published(self):
        r = make_request()
        v1 = make_version(r, 1)
        publish(v1)
        make_version(r, 2)
        self.assertEqual(r.versions.count(), 2)

    def test_version_number_must_be_positive(self):
        self.assertDBRejects(make_version, make_request(), 0)

    def test_publishing_a_draft_is_allowed(self):
        v = make_version()
        publish(v)
        v.refresh_from_db()
        self.assertTrue(v.is_published)

    def test_published_version_is_immutable(self):
        v = make_version()
        publish(v)
        v.revision_note = "changed"
        with self.assertRaises(PublishedVersionImmutable):
            v.save()
        v.status = "draft"
        with self.assertRaises(PublishedVersionImmutable):
            v.save()
        self.assertTrue(PlanVersion.objects.get(pk=v.pk).is_published)

    def test_published_version_cannot_be_deleted(self):
        v = make_version()
        publish(v)
        with self.assertRaises(PublishedVersionImmutable):
            v.delete()
        stale = PlanVersion.objects.get(pk=v.pk)
        stale.status = "draft"  # in-memory only
        with self.assertRaises(PublishedVersionImmutable):
            stale.delete()

    def test_draft_can_be_edited_and_deleted(self):
        v = make_version()
        v.revision_note = "x"
        v.save()
        v.delete()
        self.assertEqual(PlanVersion.objects.count(), 0)

    def test_pdf_can_be_cached_on_a_published_version(self):
        v = make_version()
        publish(v)
        v.pdf_file.save("plan.pdf", ContentFile(MINIMAL_PDF), save=False)
        v.save(update_fields=["pdf_file"])
        v.refresh_from_db()
        self.assertTrue(v.pdf_file.name.endswith(".pdf"))
        self.assertTrue(v.pdf_file.path.startswith(self.private_root))
        with self.assertRaises(ValueError):
            v.pdf_file.url

    def test_pdf_save_without_update_fields_is_still_blocked(self):
        v = make_version()
        publish(v)
        v.pdf_file.save("plan.pdf", ContentFile(MINIMAL_PDF), save=False)
        with self.assertRaises(PublishedVersionImmutable):
            v.save()


class TrainingContentTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        self.version = make_version()

    def plan(self, days=4, version=None):
        return TrainingPlan.objects.create(version=version or self.version, days_count=days)

    def test_days_count_must_be_between_3_and_7(self):
        for bad in (0, 1, 2, 8, 9):
            with self.subTest(days=bad):
                self.assertDBRejects(
                    TrainingPlan.objects.create,
                    version=make_version(), days_count=bad,
                )
        for good in (3, 4, 5, 6, 7):
            with self.subTest(days=good):
                self.plan(good, version=make_version())

    def test_clean_also_rejects_bad_days_count(self):
        for bad in (2, 8):
            with self.assertRaises(ValidationError):
                TrainingPlan(version=self.version, days_count=bad).full_clean(exclude=["version"])

    def test_one_training_plan_per_version(self):
        self.plan()
        self.assertDBRejects(self.plan)

    def test_day_numbers_unique_and_in_range(self):
        plan = self.plan(4)
        TrainingDay.objects.create(plan=plan, day_number=1)
        self.assertDBRejects(TrainingDay.objects.create, plan=plan, day_number=1)
        for bad in (0, 8):
            self.assertDBRejects(TrainingDay.objects.create, plan=plan, day_number=bad)

    def test_day_number_cannot_exceed_days_count(self):
        plan = self.plan(3)
        with self.assertRaises(ValidationError):
            TrainingDay(plan=plan, day_number=4).full_clean()
        TrainingDay(plan=plan, day_number=3).full_clean()

    def test_exercise_name_snapshot_and_set_null(self):
        category = ExerciseCategory.objects.create(name="پا")
        lib = Exercise.objects.create(category=category, name="اسکوات")
        day = TrainingDay.objects.create(plan=self.plan(), day_number=1)
        line = TrainingDayExercise.objects.create(day=day, exercise=lib, sets=3, reps="۸-۱۲")
        self.assertEqual(line.exercise_name, "اسکوات")
        lib.delete()
        line.refresh_from_db()
        self.assertIsNone(line.exercise)
        self.assertEqual(line.exercise_name, "اسکوات")

    def test_free_text_exercise_without_library_link(self):
        day = TrainingDay.objects.create(plan=self.plan(), day_number=1)
        line = TrainingDayExercise.objects.create(day=day, exercise_name="حرکت دلخواه", rest_seconds=90)
        self.assertIsNone(line.exercise)

    def test_exercises_are_ordered(self):
        day = TrainingDay.objects.create(plan=self.plan(), day_number=1)
        for order, name in ((2, "c"), (0, "a"), (1, "b")):
            TrainingDayExercise.objects.create(day=day, order=order, exercise_name=name)
        self.assertEqual([e.exercise_name for e in day.exercises.all()], ["a", "b", "c"])

    def test_published_content_is_locked_at_every_level(self):
        plan = self.plan(3)
        day = TrainingDay.objects.create(plan=plan, day_number=1)
        ex = TrainingDayExercise.objects.create(day=day, exercise_name="x")
        self.assertFalse(plan.is_locked() or day.is_locked() or ex.is_locked())
        publish(self.version)
        for obj in (plan, day, ex):
            self.assertTrue(obj.is_locked())
            with self.assertRaises(PublishedVersionImmutable):
                obj.save()
            with self.assertRaises(PublishedVersionImmutable):
                obj.delete()
        with self.assertRaises(PublishedVersionImmutable):
            TrainingDay.objects.create(plan=plan, day_number=2)
        with self.assertRaises(PublishedVersionImmutable):
            TrainingDayExercise.objects.create(day=day, exercise_name="new")
        self.assertEqual(TrainingDayExercise.objects.count(), 1)

    def test_draft_of_another_request_stays_editable(self):
        publish(self.version)
        other = make_version()
        day = TrainingDay.objects.create(plan=self.plan(version=other), day_number=1)
        day.title = "ok"
        day.save()

    def test_new_draft_of_same_request_stays_editable(self):
        publish(self.version)
        v2 = make_version(self.version.request, 2)
        day = TrainingDay.objects.create(plan=self.plan(version=v2), day_number=1)
        day.title = "revised"
        day.save()


class NutritionContentTests(PlansTestCase):
    def test_hybrid_structure_and_ordering(self):
        plan = NutritionPlan.objects.create(version=make_version(), target_note="حجم")
        rest = NutritionDay.objects.create(plan=plan, order=2, label="روز استراحت")
        train = NutritionDay.objects.create(plan=plan, order=1, label="روز تمرین")
        NutritionMeal.objects.create(day=train, order=2, title="شام", content="مرغ و برنج")
        NutritionMeal.objects.create(day=train, order=1, title="صبحانه", time_note="۸:۰۰", content="تخم‌مرغ")
        self.assertEqual([d.label for d in plan.days.all()], ["روز تمرین", "روز استراحت"])
        self.assertEqual([m.title for m in train.meals.all()], ["صبحانه", "شام"])
        self.assertEqual(rest.meals.count(), 0)

    def test_published_nutrition_is_locked(self):
        version = make_version()
        plan = NutritionPlan.objects.create(version=version)
        day = NutritionDay.objects.create(plan=plan, label="الف")
        meal = NutritionMeal.objects.create(day=day, title="ناهار", content="x")
        publish(version)
        for obj in (plan, day, meal):
            with self.assertRaises(PublishedVersionImmutable):
                obj.save()
        with self.assertRaises(PublishedVersionImmutable):
            NutritionMeal.objects.create(day=day, title="شام", content="y")

    def test_one_nutrition_plan_per_version(self):
        v = make_version()
        NutritionPlan.objects.create(version=v)
        self.assertDBRejects(NutritionPlan.objects.create, version=v)


class SupplementContentTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        self.version = make_version()
        self.plan = SupplementPlan.objects.create(version=self.version, general_warnings="هشدار")
        category = Category.objects.create(name="Supplements")
        self.product = Product.objects.create(
            name="پروتئین وی", category=category, price=1000, stock=5, weight=1
        )

    def line(self, **kw):
        data = dict(plan=self.plan, name="کراتین", dose="۵ گرم")
        data.update(kw)
        return SupplementLine.objects.create(**data)

    def test_supplement_can_link_to_product_with_snapshot(self):
        line = self.line(kind="supplement", product=self.product)
        self.assertEqual(line.product, self.product)
        self.assertEqual(line.product_name_snapshot, "پروتئین وی")
        self.product.delete()
        line.refresh_from_db()
        self.assertIsNone(line.product)
        self.assertEqual(line.product_name_snapshot, "پروتئین وی")

    def test_drug_with_product_fails_validation(self):
        line = SupplementLine(plan=self.plan, kind="drug", name="دارو", dose="x", product=self.product)
        with self.assertRaises(ValidationError) as ctx:
            line.full_clean()
        self.assertIn("product", ctx.exception.message_dict)

    def test_drug_without_product_is_valid(self):
        SupplementLine(plan=self.plan, kind="drug", name="دارو", dose="x").full_clean()

    def test_save_never_keeps_a_product_on_a_drug(self):
        line = self.line(kind="drug", product=self.product)
        line.refresh_from_db()
        self.assertIsNone(line.product)
        self.assertEqual(line.product_name_snapshot, "")

    def test_database_constraint_backs_up_the_rule(self):
        bad = SupplementLine(plan=self.plan, kind="drug", name="دارو", dose="x", product=self.product)
        self.assertDBRejects(SupplementLine.objects.bulk_create, [bad])

    def test_published_lines_are_locked(self):
        line = self.line()
        publish(self.version)
        with self.assertRaises(PublishedVersionImmutable):
            line.save()
        with self.assertRaises(PublishedVersionImmutable):
            self.line(name="جدید")
        with self.assertRaises(PublishedVersionImmutable):
            self.plan.save()
