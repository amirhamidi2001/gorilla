from admin_panel.models import AuditLog
from django.db import connection
from django.test.utils import CaptureQueriesContext
from shop.models import Category, Product

from plans.models import (
    Exercise,
    ExerciseCategory,
    NutritionDay,
    NutritionMeal,
    SupplementLine,
    TrainingDay,
    TrainingDayExercise,
)
from plans.services import versions
from plans.tests.editor_helpers import (
    ALL_TYPES,
    R,
    coach,
    content_snapshot,
    editor_url,
    fresh_draft_request,
    nutrition_day_post,
    supplement_post,
    training_day_post,
)
from plans.tests.factories import configure_plans, make_request, make_staff
from plans.tests.helpers import PlansTestCase


def msgs(response):
    return [str(m) for m in response.context["messages"]]


class EditorBase(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.client.force_login(coach())
        self.req = fresh_draft_request(("training", "nutrition", "supplement"))
        self.draft = versions.current_draft(self.req)

    def post(self, name, data, *args, follow=True):
        return self.client.post(R(f"admin_panel:{name}", args=[self.req.pk, *args]), data, follow=follow)

    def save_training(self, days=3, **extra):
        return self.post("plan_editor_training", {"days_count": str(days), **extra})


class TrainingEditorTests(EditorBase):
    def test_page_shows_one_tab_per_ordered_plan_type(self):
        only_training = fresh_draft_request(("training",))
        html = self.client.get(editor_url(only_training)).content.decode()
        self.assertIn("tab=training", html)
        self.assertNotIn("tab=nutrition", html)
        self.assertNotIn("tab=supplement", html)
        self.assertIn("tab=nutrition", self.client.get(editor_url(self.req)).content.decode())

    def test_plan_form_saves_notes_and_creates_the_days(self):
        response = self.save_training(5, general_notes="گرم کردن ۱۰ دقیقه", progression_notes="هر هفته ۲٫۵ کیلو")
        plan = self.draft.training_plan
        plan.refresh_from_db()
        self.assertEqual((plan.days_count, plan.general_notes), (5, "گرم کردن ۱۰ دقیقه"))
        self.assertEqual(list(plan.days.values_list("day_number", flat=True)), [1, 2, 3, 4, 5])
        self.assertTrue(any("ذخیره شد" in m for m in msgs(response)))
        entry = AuditLog.objects.get(action="plan_content_saved")
        self.assertIn(self.req.request_number, entry.description)

    def test_opening_the_editor_creates_the_missing_empty_days(self):
        self.assertEqual(self.draft.training_plan.days.count(), 0)
        self.client.get(editor_url(self.req, "training"))
        self.assertEqual(self.draft.training_plan.days.count(), 3)

    def test_days_count_must_be_3_to_7(self):
        for bad in ("2", "8", "0", "x", ""):
            with self.subTest(days=bad):
                response = self.save_training(bad)
                self.assertEqual(response.status_code, 200)
                self.assertIn("days_count", response.context["plan_form"].errors)
        self.assertEqual(self.draft.training_plan.__class__.objects.get(pk=self.draft.training_plan.pk).days_count, 3)

    def test_persian_digits_are_accepted(self):
        self.save_training("۴")
        self.assertEqual(self.draft.training_plan.__class__.objects.get(pk=self.draft.training_plan.pk).days_count, 4)

    def test_lowering_days_count_removes_empty_days_only(self):
        self.save_training(6)
        self.save_training(4)
        self.assertEqual(self.draft.training_plan.days.count(), 4)
        day4 = self.draft.training_plan.days.get(day_number=4)
        TrainingDayExercise.objects.create(day=day4, exercise_name="شنا")
        response = self.save_training(3)
        self.assertTrue(any("ابتدا حرکت‌های روز 4" in e for e in response.context["plan_form"].errors["days_count"]))
        plan = self.draft.training_plan.__class__.objects.get(pk=self.draft.training_plan.pk)
        self.assertEqual(plan.days_count, 4)  # the failed save rolled back completely
        self.assertEqual(plan.days.count(), 4)

    def test_save_day_with_library_and_free_text_exercises(self):
        self.save_training(3)
        lib = Exercise.objects.create(category=ExerciseCategory.objects.create(name="سینه"), name="پرس سینه")
        rows = [
            {"order": "1", "exercise": str(lib.pk), "exercise_name": "", "sets": "۴", "reps": "8-12", "rest_seconds": "90", "notes": "کنترل‌شده"},
            {"order": "2", "exercise": "", "exercise_name": "کراس‌اور کابل", "sets": "3", "reps": "15", "rest_seconds": ""},
        ]
        response = self.post("plan_editor_training_day", training_day_post(rows, title="سینه و پشت بازو", notes="دقت در فرم"), 1)
        day = TrainingDay.objects.get(plan=self.draft.training_plan, day_number=1)
        self.assertEqual((day.title, day.notes), ("سینه و پشت بازو", "دقت در فرم"))
        first, second = day.exercises.all()
        self.assertEqual((first.exercise, first.exercise_name, first.sets, first.reps, first.rest_seconds), (lib, "پرس سینه", 4, "8-12", 90))
        self.assertEqual((second.exercise, second.exercise_name, second.sets, second.rest_seconds), (None, "کراس‌اور کابل", 3, None))
        self.assertTrue(any("روز 1" in m and "ذخیره شد" in m for m in msgs(response)))

    def test_library_choice_may_be_renamed_by_the_coach(self):
        self.save_training(3)
        lib = Exercise.objects.create(category=ExerciseCategory.objects.create(name="پا"), name="اسکوات")
        rows = [{"order": "1", "exercise": str(lib.pk), "exercise_name": "اسکوات با مکث", "sets": "3", "reps": "8"}]
        self.post("plan_editor_training_day", training_day_post(rows), 1)
        ex = TrainingDayExercise.objects.get()
        self.assertEqual((ex.exercise, ex.exercise_name), (lib, "اسکوات با مکث"))

    def test_invalid_rows_save_nothing_not_even_the_day_fields(self):
        self.save_training(3)
        before = content_snapshot(self.req)
        bad_rows = {
            "neither library nor name": {"order": "1", "exercise": "", "exercise_name": "", "sets": "3"},
            "zero sets": {"order": "1", "exercise_name": "x", "sets": "0"},
            "too many sets": {"order": "1", "exercise_name": "x", "sets": "51"},
            "rest too long": {"order": "1", "exercise_name": "x", "rest_seconds": "3601"},
            "non numeric": {"order": "1", "exercise_name": "x", "sets": "abc"},
            "long name": {"order": "1", "exercise_name": "ا" * 201},
            "long reps": {"order": "1", "exercise_name": "x", "reps": "1" * 31},
        }
        for label, row in bad_rows.items():
            with self.subTest(case=label):
                response = self.post("plan_editor_training_day", training_day_post([row], title="نباید ذخیره شود"), 1)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["formset"].errors[0])
                self.assertEqual(content_snapshot(self.req), before)

    def test_edit_and_delete_existing_exercises(self):
        self.save_training(3)
        day = TrainingDay.objects.get(plan=self.draft.training_plan, day_number=2)
        a = TrainingDayExercise.objects.create(day=day, order=1, exercise_name="الف", sets=3, reps="10")
        b = TrainingDayExercise.objects.create(day=day, order=2, exercise_name="ب", sets=3, reps="10")
        rows = [
            {"id": str(a.pk), "day": str(day.pk), "order": "1", "exercise_name": "الف اصلاح‌شده", "sets": "4", "reps": "10"},
            {"id": str(b.pk), "day": str(day.pk), "order": "2", "exercise_name": "ب", "sets": "3", "reps": "10", "DELETE": "on"},
        ]
        self.post("plan_editor_training_day", training_day_post(rows, initial=2), 2)
        a.refresh_from_db()
        self.assertEqual((a.exercise_name, a.sets), ("الف اصلاح‌شده", 4))
        self.assertFalse(TrainingDayExercise.objects.filter(pk=b.pk).exists())

    def test_exercises_follow_the_order_field(self):
        self.save_training(3)
        rows = [{"order": "2", "exercise_name": "دوم", "sets": "3"}, {"order": "1", "exercise_name": "اول", "sets": "3"}]
        self.post("plan_editor_training_day", training_day_post(rows), 1)
        day = TrainingDay.objects.get(plan=self.draft.training_plan, day_number=1)
        self.assertEqual([e.exercise_name for e in day.exercises.all()], ["اول", "دوم"])

    def test_at_most_30_exercises_per_day(self):
        self.save_training(3)
        rows = [{"order": str(i), "exercise_name": f"حرکت {i}", "sets": "3"} for i in range(31)]
        response = self.post("plan_editor_training_day", training_day_post(rows), 1)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(TrainingDayExercise.objects.exists())

    def test_saving_one_day_never_touches_another(self):
        self.save_training(3)
        other = TrainingDay.objects.get(plan=self.draft.training_plan, day_number=2)
        TrainingDayExercise.objects.create(day=other, exercise_name="روز دوم", sets=3)
        other.title = "عنوان دوم"
        other.save()
        before = content_snapshot(self.req)
        # keys of another day / tab smuggled into the request are ignored
        data = training_day_post([{"order": "1", "exercise_name": "فقط روز اول", "sets": "3"}], title="روز اول")
        data.update({"day-title": "روز اول", "exercises-1-exercise_name": "قاچاق", "title": "هک"})
        self.post("plan_editor_training_day", data, 1)
        after = content_snapshot(self.req)
        self.assertEqual(after["TrainingDay"][1], before["TrainingDay"][1])  # day 2 row identical
        self.assertEqual([r for r in after["TrainingDayExercise"] if ("exercise_name", "روز دوم") in r],
                         [r for r in before["TrainingDayExercise"] if ("exercise_name", "روز دوم") in r])
        self.assertEqual(after["NutritionDay"], before["NutritionDay"])
        self.assertEqual(after["SupplementLine"], before["SupplementLine"])

    def test_unknown_day_number_is_404(self):
        self.save_training(3)
        self.assertEqual(self.post("plan_editor_training_day", training_day_post([]), 7, follow=False).status_code, 404)


class ExercisePickerTests(EditorBase):
    def setUp(self):
        super().setUp()
        self.save_training(3)
        chest = ExerciseCategory.objects.create(name="سینه")
        legs = ExerciseCategory.objects.create(name="پا")
        hidden = ExerciseCategory.objects.create(name="بایگانی", is_active=False)
        self.bench = Exercise.objects.create(category=chest, name="پرس سینه")
        self.squat = Exercise.objects.create(category=legs, name="اسکوات", sort_order=1)
        self.lunge = Exercise.objects.create(category=legs, name="لانج", sort_order=2)
        self.old = Exercise.objects.create(category=chest, name="حرکت منسوخ", is_active=False)
        self.archived = Exercise.objects.create(category=hidden, name="حرکت بایگانی")

    def html(self):
        return self.client.get(editor_url(self.req, "training", 1)).content.decode()

    def test_categories_are_optgroups_with_their_active_exercises(self):
        html = self.html()
        self.assertIn('<optgroup label="سینه">', html)
        self.assertIn('<optgroup label="پا">', html)
        names = list(ExerciseCategory.objects.filter(is_active=True).order_by("name").values_list("name", flat=True))
        positions = [html.index(f'label="{n}"') for n in names]
        self.assertEqual(positions, sorted(positions))  # groups follow the category-name ordering
        for ex in (self.bench, self.squat, self.lunge):
            self.assertIn(f'value="{ex.pk}"', html)
        self.assertLess(html.index("اسکوات"), html.index("لانج"))  # sort_order inside a group
        self.assertNotIn("حرکت منسوخ", html)
        self.assertNotIn("حرکت بایگانی", html)
        self.assertNotIn('label="بایگانی"', html)

    def test_free_text_fallback_field_is_present(self):
        html = self.html()
        self.assertIn('name="exercises-0-exercise_name"', html)
        self.assertIn("یا نام حرکت را بنویسید", html)

    def test_an_exercise_deactivated_after_use_is_still_offered_where_chosen(self):
        day = TrainingDay.objects.get(plan=self.draft.training_plan, day_number=1)
        TrainingDayExercise.objects.create(day=day, exercise=self.old, exercise_name="حرکت منسوخ")
        html = self.html()
        self.assertIn(f'value="{self.old.pk}" selected', html)
        # saving the row unchanged keeps working even though the exercise is now inactive
        saved = self.post("plan_editor_training_day", training_day_post(
            [{"id": str(day.exercises.get().pk), "day": str(day.pk), "order": "1", "exercise": str(self.old.pk), "exercise_name": "حرکت منسوخ", "sets": "3"}], initial=1), 1)
        self.assertEqual(saved.status_code, 200)

    def test_an_inactive_exercise_cannot_be_newly_picked(self):
        rows = [{"order": "1", "exercise": str(self.old.pk), "exercise_name": "", "sets": "3"}]
        response = self.post("plan_editor_training_day", training_day_post(rows), 1)
        self.assertEqual(response.status_code, 200)
        self.assertIn("exercise", response.context["formset"].errors[0])
        self.assertFalse(TrainingDayExercise.objects.exists())


class NutritionEditorTests(EditorBase):
    def add_day(self, label="روز تمرین", order="1"):
        self.post("plan_editor_nutrition_day_add", {"newday-label": label, "newday-order": order})
        return NutritionDay.objects.filter(label=label).first()

    def test_plan_level_notes(self):
        self.post("plan_editor_nutrition", {"target_note": "حجم‌گیری تمیز", "hydration_note": "۳ لیتر", "general_notes": "پرهیز از فست‌فود"})
        plan = self.draft.nutrition_plan.__class__.objects.get(pk=self.draft.nutrition_plan.pk)
        self.assertEqual((plan.target_note, plan.hydration_note), ("حجم‌گیری تمیز", "۳ لیتر"))

    def test_add_days_with_templates_like_training_and_rest(self):
        a = self.add_day("روز تمرین", "1")
        b = self.add_day("روز استراحت", "2")
        self.assertEqual([d.label for d in self.draft.nutrition_plan.days.all()], ["روز تمرین", "روز استراحت"])
        self.assertTrue(a.pk and b.pk)
        self.assertEqual(AuditLog.objects.filter(action="plan_content_saved").count(), 2)

    def test_day_label_is_required_and_the_number_of_days_is_capped(self):
        response = self.post("plan_editor_nutrition_day_add", {"newday-label": "", "newday-order": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "عنوان روز را بنویسید")
        for i in range(6):
            self.add_day(f"روز {i}", str(i))
        response = self.post("plan_editor_nutrition_day_add", {"newday-label": "هفتم", "newday-order": "7"})
        self.assertContains(response, "حداکثر 6 روز")
        self.assertEqual(self.draft.nutrition_plan.days.count(), 6)

    def test_save_meals_in_order(self):
        day = self.add_day()
        rows = [
            {"order": "2", "title": "ناهار", "time_note": "۱۳:۰۰", "content": "۲۰۰ گرم مرغ و برنج"},
            {"order": "1", "title": "صبحانه", "time_note": "۸:۰۰", "content": "۳ تخم‌مرغ و نان سنگک"},
        ]
        response = self.post("plan_editor_nutrition_day", nutrition_day_post(rows, label="روز تمرین"), day.pk)
        self.assertEqual([m.title for m in day.meals.all()], ["صبحانه", "ناهار"])
        self.assertTrue(any("ذخیره شد" in m for m in msgs(response)))

    def test_meal_needs_title_and_content(self):
        day = self.add_day()
        before = content_snapshot(self.req)
        for row in ({"order": "1", "title": "", "content": "x"}, {"order": "1", "title": "ناهار", "content": ""}):
            response = self.post("plan_editor_nutrition_day", nutrition_day_post([row]), day.pk)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["formset"].errors[0])
        self.assertEqual(content_snapshot(self.req), before)

    def test_at_most_12_meals_per_day(self):
        day = self.add_day()
        rows = [{"order": str(i), "title": f"وعده {i}", "content": "x"} for i in range(13)]
        self.assertEqual(self.post("plan_editor_nutrition_day", nutrition_day_post(rows), day.pk).status_code, 200)
        self.assertEqual(NutritionMeal.objects.count(), 0)

    def test_delete_day_removes_its_meals_only(self):
        keep, drop = self.add_day("نگه‌دار", "1"), self.add_day("حذف", "2")
        NutritionMeal.objects.create(day=keep, title="الف", content="x")
        NutritionMeal.objects.create(day=drop, title="ب", content="y")
        self.post("plan_editor_nutrition_day_delete", {}, drop.pk)
        self.assertFalse(NutritionDay.objects.filter(pk=drop.pk).exists())
        self.assertEqual(list(NutritionMeal.objects.values_list("title", flat=True)), ["الف"])

    def test_days_of_other_requests_are_unreachable(self):
        other = make_request("in_progress", types=("nutrition",))
        foreign = other.versions.get().nutrition_plan.days.first()
        before = content_snapshot(self.req)
        for name, data in (("plan_editor_nutrition_day", nutrition_day_post([], label="هک")), ("plan_editor_nutrition_day_delete", {})):
            response = self.post(name, data, foreign.pk, follow=False)
            self.assertEqual(response.status_code, 404)
        self.assertEqual(content_snapshot(self.req), before)


class SupplementEditorTests(EditorBase):
    def setUp(self):
        super().setUp()
        self.product = Product.objects.create(name="کراتین مونوهیدرات", category=Category.objects.create(name="Supp"), price=1, stock=1, weight=1)

    def line(self, **kw):
        row = {"order": "1", "kind": "supplement", "name": "کراتین", "product": "", "dose": "۵ گرم", "timing": "post_workout",
               "timing_note": "", "duration": "۸ هفته", "warning": "", "notes": ""}
        row.update(kw)
        return row

    def save(self, rows, initial=0, warnings=""):
        return self.post("plan_editor_supplement", supplement_post(rows, initial, warnings))

    def test_supplement_and_drug_lines_are_saved(self):
        rows = [
            self.line(product=str(self.product.pk), warning="با مایعات کافی"),
            self.line(order="2", kind="drug", name="آنتی‌هیستامین", dose="۱ قرص", timing="before_bed", warning="خواب‌آلودگی"),
        ]
        self.save(rows, warnings="مصرف با نظر پزشک")
        plan = self.draft.supplement_plan.__class__.objects.get(pk=self.draft.supplement_plan.pk)
        self.assertEqual(plan.general_warnings, "مصرف با نظر پزشک")
        supplement, drug = plan.lines.all()
        self.assertEqual((supplement.kind, supplement.product, supplement.product_name_snapshot), ("supplement", self.product, "کراتین مونوهیدرات"))
        self.assertEqual((drug.kind, drug.product, drug.warning, drug.timing), ("drug", None, "خواب‌آلودگی", "before_bed"))

    def test_a_drug_can_never_be_linked_to_a_shop_product(self):
        response = self.save([self.line(kind="drug", product=str(self.product.pk))])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "دارو نمی‌تواند به محصول فروشگاه متصل شود")
        self.assertEqual(SupplementLine.objects.count(), 0)

    def test_name_may_come_from_the_product_but_one_of_them_is_needed(self):
        self.save([self.line(name="", product=str(self.product.pk))])
        self.assertEqual(SupplementLine.objects.get().name, "کراتین مونوهیدرات")
        response = self.save([self.line(name="", product="")], initial=0)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "نام را بنویسید")

    def test_a_drug_without_a_name_is_not_named_after_a_product(self):
        response = self.save([self.line(kind="drug", name="", product="")])
        self.assertContains(response, "نام را بنویسید")

    def test_dose_is_required(self):
        response = self.save([self.line(dose="")])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "دوز را بنویسید")

    def test_edit_and_delete_lines(self):
        self.save([self.line(), self.line(order="2", name="کافئین", dose="۲۰۰ میلی‌گرم")])
        a, b = SupplementLine.objects.order_by("order")
        rows = [
            {**self.line(name="کراتین اصلاح‌شده"), "id": str(a.pk), "plan": str(a.plan_id)},
            {**self.line(order="2", name="کافئین"), "id": str(b.pk), "plan": str(b.plan_id), "DELETE": "on"},
        ]
        self.save(rows, initial=2)
        a.refresh_from_db()
        self.assertEqual(a.name, "کراتین اصلاح‌شده")
        self.assertFalse(SupplementLine.objects.filter(pk=b.pk).exists())

    def test_unknown_kind_or_timing_is_rejected(self):
        for bad in ({"kind": "poison"}, {"timing": "whenever"}):
            self.assertEqual(self.save([self.line(**bad)]).status_code, 200)
        self.assertEqual(SupplementLine.objects.count(), 0)


class DraftOnlyEnforcementTests(PlansTestCase):
    """Published versions are read-only and the server rejects every attempt to change them."""

    def setUp(self):
        super().setUp()
        configure_plans()
        self.client.force_login(coach())

    def post_endpoints(self, req):
        day = req.versions.order_by("number").first().nutrition_plan.days.first()
        return [
            ("plan_editor_training", [req.pk], {"days_count": "4", "general_notes": "هک"}),
            ("plan_editor_training_day", [req.pk, 1], training_day_post([{"order": "1", "exercise_name": "هک", "sets": "3"}], title="هک")),
            ("plan_editor_nutrition", [req.pk], {"target_note": "هک"}),
            ("plan_editor_nutrition_day_add", [req.pk], {"newday-label": "هک", "newday-order": "9"}),
            ("plan_editor_nutrition_day", [req.pk, day.pk], nutrition_day_post([{"order": "1", "title": "هک", "content": "هک"}], label="هک")),
            ("plan_editor_nutrition_day_delete", [req.pk, day.pk], {}),
            ("plan_editor_supplement", [req.pk], supplement_post([], warnings="هک")),
            ("plan_editor_deliver", [req.pk], {}),
        ]

    def test_delivered_request_rejects_every_edit(self):
        req = make_request("delivered", types=ALL_TYPES)
        before = content_snapshot(req)
        for name, args, data in self.post_endpoints(req):
            with self.subTest(endpoint=name):
                response = self.client.post(R(f"admin_panel:{name}", args=args), data, follow=True)
                self.assertTrue(any("فقط‌خواندنی" in m or "قابل ویرایش" in m for m in msgs(response)), msgs(response))
                self.assertEqual(content_snapshot(req), before)
        req.refresh_from_db()
        self.assertEqual((req.status, req.versions.count()), ("delivered", 1))

    def test_editor_page_redirects_away_from_published_content(self):
        req = make_request("delivered", types=ALL_TYPES)
        response = self.client.get(editor_url(req), follow=True)
        self.assertRedirects(response, R("admin_panel:plan_request_detail", args=[req.pk]))
        self.assertTrue(any("فقط‌خواندنی" in m for m in msgs(response)))

    def test_requests_in_other_statuses_are_not_editable(self):
        for status in ("submitted", "awaiting_payment", "awaiting_verification", "closed", "cancelled"):
            with self.subTest(status=status):
                req = make_request(status, types=ALL_TYPES)
                response = self.client.get(editor_url(req), follow=True)
                self.assertTrue(msgs(response))
                response = self.client.post(R("admin_panel:plan_editor_training", args=[req.pk]), {"days_count": "4"}, follow=True)
                self.assertTrue(msgs(response))

    def test_a_cancelled_request_keeps_its_draft_but_it_is_not_editable(self):
        req = make_request("in_progress", types=ALL_TYPES)
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        transition(req, "cancelled", actor=make_staff(superuser=True), actor_role=ActorRole.ADMIN, note="x")
        self.assertIsNotNone(versions.current_draft(req))
        before = content_snapshot(req)
        response = self.client.post(R("admin_panel:plan_editor_nutrition", args=[req.pk]), {"target_note": "هک"}, follow=True)
        self.assertTrue(any("نیست که بتوان" in m for m in msgs(response)))
        self.assertEqual(content_snapshot(req), before)

    def test_stale_form_after_delivery_is_rejected(self):
        req = make_request("in_progress", types=ALL_TYPES)
        self.client.get(editor_url(req, "training", 1))  # coach opens the form...
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        transition(req, "delivered", actor=make_staff(superuser=True), actor_role=ActorRole.ADMIN)  # ...it is delivered meanwhile
        before = content_snapshot(req)
        response = self.client.post(
            R("admin_panel:plan_editor_training_day", args=[req.pk, 1]),
            training_day_post([{"order": "9", "exercise_name": "دیرهنگام", "sets": "3"}], title="دیرهنگام"), follow=True,
        )
        self.assertTrue(any("فقط‌خواندنی" in m for m in msgs(response)))
        self.assertEqual(content_snapshot(req), before)

    def test_revision_draft_is_editable_while_the_published_version_is_not(self):
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        req = make_request("delivered", types=("nutrition",))
        v1 = req.versions.get()
        v1_day = v1.nutrition_plan.days.first()
        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="تغییر لازم است")
        v2 = versions.current_draft(req)
        v2_day = v2.nutrition_plan.days.first()
        before_v1 = content_snapshot(req)["NutritionDay"][0]
        # v2's own day is editable ...
        response = self.client.post(R("admin_panel:plan_editor_nutrition_day", args=[req.pk, v2_day.pk]),
                                    nutrition_day_post([{"order": "1", "title": "جدید", "content": "ویرایش نسخه ۲"}], label="روز جدید"), follow=True)
        self.assertTrue(any("ذخیره شد" in m for m in msgs(response)))
        v2_day.refresh_from_db()
        self.assertEqual(v2_day.label, "روز جدید")
        # ... while v1's day cannot even be addressed through the editor
        for name, data in (("plan_editor_nutrition_day", nutrition_day_post([], label="هک")), ("plan_editor_nutrition_day_delete", {})):
            self.assertEqual(self.client.post(R(f"admin_panel:{name}", args=[req.pk, v1_day.pk]), data).status_code, 404)
        self.assertEqual(content_snapshot(req)["NutritionDay"][0], before_v1)

    def test_tampered_row_ids_from_a_published_version_change_nothing(self):
        """Django skips ids outside the formset's own queryset; the published row stays intact."""
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        req = make_request("delivered", types=("training",))
        v1_exercise = TrainingDayExercise.objects.filter(day__plan__version=req.versions.get(), day__day_number=1).get()
        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="اصلاح")
        v2_day = versions.current_draft(req).training_plan.days.get(day_number=1)
        before = content_snapshot(req)
        rows = [{"id": str(v1_exercise.pk), "day": str(v2_day.pk), "order": "1", "exercise_name": "دست‌کاری", "sets": "9"}]
        self.client.post(R("admin_panel:plan_editor_training_day", args=[req.pk, 1]),
                         training_day_post(rows, initial=1, title=v2_day.title, notes=v2_day.notes), follow=True)
        v1_exercise.refresh_from_db()
        self.assertNotEqual(v1_exercise.exercise_name, "دست‌کاری")
        self.assertFalse(TrainingDayExercise.objects.filter(exercise_name="دست‌کاری").exists())
        self.assertEqual(content_snapshot(req), before)  # not a single row changed or appeared

    def test_the_model_guard_is_reported_as_a_message_not_a_500(self):
        from unittest import mock

        req = make_request("in_progress", types=("nutrition",))
        with mock.patch("plans.models.content.VersionContentMixin.is_locked", return_value=True):
            response = self.client.post(R("admin_panel:plan_editor_nutrition", args=[req.pk]), {"target_note": "x"}, follow=True)
        self.assertTrue(any("قابل ویرایش نیست" in m for m in msgs(response)))

    def test_every_editor_post_locks_the_request_row_first(self):
        req = make_request("in_progress", types=ALL_TYPES)
        with CaptureQueriesContext(connection) as queries:
            self.client.post(R("admin_panel:plan_editor_nutrition", args=[req.pk]), {"target_note": "x"})
        self.assertTrue(any("FOR UPDATE" in q["sql"] and "plans_planrequest" in q["sql"] for q in queries.captured_queries))
