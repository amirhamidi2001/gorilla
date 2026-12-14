from unittest import mock

from admin_panel.models import AuditLog
from shop.models import Category, Product

from plans.models import (
    NutritionDay,
    NutritionMeal,
    NutritionPlan,
    SupplementLine,
    SupplementPlan,
    TrainingDay,
    TrainingDayExercise,
    TrainingPlan,
    PlanVersion,
)
from plans.models import Exercise, ExerciseCategory
from plans.services import copying, versions
from plans.services.exceptions import InvalidRequest
from plans.tests.editor_helpers import (
    ALL_TYPES,
    R,
    coach,
    content_snapshot,
    editor_url,
    fresh_draft_request,
)
from plans.tests.factories import configure_plans, make_customer, make_request, make_staff
from plans.tests.helpers import PlansTestCase


def msgs(response):
    return [str(m) for m in response.context["messages"]]


NOTE_MARK = "یادداشت شخصی"


def add_personal_notes(version):
    """Write notes on a PUBLISHED version (queryset updates bypass the immutability guard: test setup)."""
    TrainingPlan.objects.filter(version=version).update(general_notes=NOTE_MARK, progression_notes=NOTE_MARK)
    TrainingDay.objects.filter(plan__version=version).update(notes=NOTE_MARK)
    TrainingDayExercise.objects.filter(day__plan__version=version).update(notes=NOTE_MARK)
    NutritionPlan.objects.filter(version=version).update(target_note=NOTE_MARK, hydration_note=NOTE_MARK, general_notes=NOTE_MARK)
    SupplementLine.objects.filter(plan__version=version).update(notes=NOTE_MARK, warning="هشدار مصرف")
    SupplementPlan.objects.filter(version=version).update(general_warnings="هشدار کلی")


def rows(model, version_filter):
    """Content of a model for one version as comparable tuples (ids/FKs to parents excluded)."""
    skip = {"id", "version_id", "plan_id", "day_id"}
    out = []
    for obj in model.objects.filter(**version_filter).order_by("pk"):
        out.append(tuple((f.name, getattr(obj, f.attname)) for f in model._meta.concrete_fields if f.attname not in skip))
    return out


def all_content(version):
    return {
        "plan_t": rows(TrainingPlan, {"version": version}),
        "day_t": rows(TrainingDay, {"plan__version": version}),
        "ex_t": rows(TrainingDayExercise, {"day__plan__version": version}),
        "plan_n": rows(NutritionPlan, {"version": version}),
        "day_n": rows(NutritionDay, {"plan__version": version}),
        "meal_n": rows(NutritionMeal, {"day__plan__version": version}),
        "plan_s": rows(SupplementPlan, {"version": version}),
        "line_s": rows(SupplementLine, {"plan__version": version}),
    }


def ids(version):
    return {
        "TrainingPlan": set(TrainingPlan.objects.filter(version=version).values_list("pk", flat=True)),
        "TrainingDay": set(TrainingDay.objects.filter(plan__version=version).values_list("pk", flat=True)),
        "TrainingDayExercise": set(TrainingDayExercise.objects.filter(day__plan__version=version).values_list("pk", flat=True)),
        "NutritionPlan": set(NutritionPlan.objects.filter(version=version).values_list("pk", flat=True)),
        "NutritionDay": set(NutritionDay.objects.filter(plan__version=version).values_list("pk", flat=True)),
        "NutritionMeal": set(NutritionMeal.objects.filter(day__plan__version=version).values_list("pk", flat=True)),
        "SupplementPlan": set(SupplementPlan.objects.filter(version=version).values_list("pk", flat=True)),
        "SupplementLine": set(SupplementLine.objects.filter(plan__version=version).values_list("pk", flat=True)),
    }


class CopyServiceTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.source_req = make_request("delivered", types=ALL_TYPES)
        self.source = self.source_req.versions.get()
        product = Product.objects.create(name="وی پروتئین", category=Category.objects.create(name="S"), price=1, stock=1, weight=1)
        lib = Exercise.objects.create(category=ExerciseCategory.objects.create(name="پا"), name="اسکوات")
        line = SupplementLine.objects.filter(plan__version=self.source).get()
        SupplementLine.objects.filter(pk=line.pk).update(product=product, product_name_snapshot="وی پروتئین", duration="۸ هفته", timing="morning")
        ex = TrainingDayExercise.objects.filter(day__plan__version=self.source).first()
        TrainingDayExercise.objects.filter(pk=ex.pk).update(exercise=lib, rest_seconds=75)
        add_personal_notes(self.source)
        self.target_req = fresh_draft_request(ALL_TYPES)
        self.target = versions.current_draft(self.target_req)

    def replace(self, types=ALL_TYPES, **kw):
        return copying.replace_plan_content(self.target, self.source, types, **kw)

    def test_content_is_identical_with_new_identities_and_without_personal_notes(self):
        self.replace()
        src, dst = all_content(self.source), all_content(self.target)
        self.assertTrue(all(len(v) for v in src.values()))
        # same structure and values ...
        notes = {"notes", "general_notes", "progression_notes", "target_note", "hydration_note"}
        for key in src:
            clean_src = [tuple((k, v) for k, v in row if k not in notes) for row in src[key]]
            clean_dst = [tuple((k, v) for k, v in row if k not in notes) for row in dst[key]]
            self.assertEqual(clean_src, clean_dst, key)
        # ... but never the personal notes
        for key in ("plan_t", "day_t", "ex_t", "plan_n", "line_s"):
            for row in dst[key]:
                for name, value in row:
                    if name in notes:
                        self.assertEqual(value, "", f"{key}.{name} leaked")
        # new identities: not a single primary key is shared
        source_ids, target_ids = ids(self.source), ids(self.target)
        for model, pks in target_ids.items():
            self.assertTrue(pks)
            self.assertFalse(pks & source_ids[model], model)

    def test_prescription_details_survive_the_copy(self):
        self.replace()
        ex = TrainingDayExercise.objects.filter(day__plan__version=self.target).first()
        self.assertEqual((ex.exercise.name, ex.rest_seconds, ex.sets), ("اسکوات", 75, 3))
        line = SupplementLine.objects.get(plan__version=self.target)
        self.assertEqual((line.product.name, line.product_name_snapshot, line.duration, line.timing, line.warning),
                         ("وی پروتئین", "وی پروتئین", "۸ هفته", "morning", "هشدار مصرف"))
        self.assertEqual(SupplementPlan.objects.get(version=self.target).general_warnings, "هشدار کلی")

    def test_source_is_left_untouched(self):
        before = all_content(self.source)
        self.replace()
        self.assertEqual(all_content(self.source), before)

    def test_existing_target_content_is_replaced_not_merged(self):
        self.replace()
        first = ids(self.target)
        self.replace()
        second = ids(self.target)
        for model in first:
            self.assertEqual(len(second[model]), len(first[model]), model)  # no duplication
            self.assertFalse(first[model] & second[model], model)          # all rows replaced
        self.assertEqual(TrainingPlan.objects.filter(version=self.target).count(), 1)

    def test_only_the_chosen_types_are_replaced(self):
        # give the target some nutrition content that must survive a training-only copy
        nplan = self.target.nutrition_plan
        nday = NutritionDay.objects.create(plan=nplan, label="باقی می‌ماند")
        NutritionMeal.objects.create(day=nday, title="وعده", content="x")
        self.replace(["training"])
        self.assertEqual(TrainingDay.objects.filter(plan__version=self.target).count(), 3)
        self.assertEqual(NutritionDay.objects.get(plan__version=self.target).label, "باقی می‌ماند")
        self.assertFalse(SupplementLine.objects.filter(plan__version=self.target).exists())

    def test_include_notes_true_keeps_notes_like_a_revision_clone(self):
        self.replace(include_notes=True)
        self.assertEqual(TrainingPlan.objects.get(version=self.target).general_notes, NOTE_MARK)
        self.assertEqual(NutritionPlan.objects.get(version=self.target).target_note, NOTE_MARK)

    def test_revision_clone_still_copies_everything(self):
        req = make_request("delivered", types=ALL_TYPES)
        v1 = req.versions.get()
        add_personal_notes(v1)
        draft = versions.clone_for_revision(req, "اصلاح")
        self.assertEqual(TrainingPlan.objects.get(version=draft).general_notes, NOTE_MARK)
        self.assertEqual(TrainingDayExercise.objects.filter(day__plan__version=draft).first().notes, NOTE_MARK)
        self.assertEqual(SupplementLine.objects.get(plan__version=draft).notes, NOTE_MARK)

    def test_types_must_be_ordered_by_the_target_and_present_in_the_source(self):
        only_training = fresh_draft_request(("training",))
        draft = versions.current_draft(only_training)
        self.assertEqual(copying.common_plan_types(self.source, only_training), ["training"])
        with self.assertRaises(InvalidRequest) as ctx:
            copying.replace_plan_content(draft, self.source, ["nutrition"])
        self.assertEqual(ctx.exception.code, "no_common_type")
        with self.assertRaises(InvalidRequest):
            copying.replace_plan_content(draft, self.source, [])
        training_only_source = make_request("delivered", types=("training",)).versions.get()
        self.assertEqual(copying.common_plan_types(training_only_source, self.target_req), ["training"])

    def test_source_must_be_published_and_different_from_the_target(self):
        with self.assertRaises(InvalidRequest) as ctx:
            copying.replace_plan_content(self.target, versions.current_draft(make_request("in_progress")), ["training"])
        self.assertEqual(ctx.exception.code, "source_not_published")
        with self.assertRaises(InvalidRequest):
            copying.check_copy_allowed(self.source, self.source)  # a published target is not a draft
        self.target.status = "published"  # in-memory only
        with self.assertRaises(InvalidRequest):
            copying.check_copy_allowed(self.target, self.source)

    def test_a_published_target_is_never_modified(self):
        with self.assertRaises(InvalidRequest) as ctx:
            copying.replace_plan_content(self.source, self.source, ["training"])
        self.assertEqual(ctx.exception.code, "not_draft")

    def test_all_or_nothing_when_the_copy_fails_half_way(self):
        before = content_snapshot(self.target_req)
        original = copying.COPIERS["nutrition"]

        def boom(*args, **kwargs):
            raise RuntimeError("disk full")

        with mock.patch.dict(copying.COPIERS, {"nutrition": boom}):
            with self.assertRaises(RuntimeError):
                self.replace(["training", "nutrition"])
        self.assertEqual(content_snapshot(self.target_req), before)  # training was not replaced either
        self.assertIs(copying.COPIERS["nutrition"], original)

    def test_candidates_are_the_customers_published_versions_only(self):
        mine_1 = make_request("delivered", user=self.target_req.user, types=("training",)).versions.get()
        make_request("in_progress", user=self.target_req.user, types=("training",))      # draft only
        make_request("delivered", types=("training",))                                    # another customer
        ids_ = list(copying.copy_candidates(self.target_req).values_list("pk", flat=True))
        self.assertEqual(ids_, [mine_1.pk])

    def test_earlier_published_versions_of_the_same_request_are_candidates(self):
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        req = make_request("delivered", types=("training",))
        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="x")
        v1 = req.versions.get(number=1)
        self.assertEqual(list(copying.copy_candidates(req)), [v1])  # v2 is a draft, v1 is offered

    def test_lookup_by_request_number(self):
        number = self.source_req.request_number
        self.assertEqual(copying.find_source_by_number(number), self.source)
        self.assertEqual(copying.find_source_by_number(f"  {number.lower()} "), self.source)
        self.assertIsNone(copying.find_source_by_number("PLN000000000"))
        self.assertIsNone(copying.find_source_by_number(""))
        draft_only = make_request("in_progress")
        self.assertIsNone(copying.find_source_by_number(draft_only.request_number))

    def test_by_number_returns_the_latest_published_version(self):
        from plans.models import ActorRole
        from plans.services.state_machine import transition

        req = make_request("delivered", types=("training",))
        transition(req, "revision_requested", actor=req.user, actor_role=ActorRole.CUSTOMER, message="x")
        transition(req, "delivered", actor=make_staff(superuser=True), actor_role=ActorRole.ADMIN)
        self.assertEqual(copying.find_source_by_number(req.request_number).number, 2)


class CopyViewTests(PlansTestCase):
    def setUp(self):
        super().setUp()
        configure_plans()
        self.client.force_login(coach())
        self.target_req = fresh_draft_request(("training", "nutrition"))
        self.target = versions.current_draft(self.target_req)
        # an earlier delivered request of the same customer, and a stranger's
        self.mine = make_request("delivered", user=self.target_req.user, types=("training", "nutrition"))
        self.stranger = make_request("delivered", types=("training", "nutrition", "supplement"))
        for req in (self.mine, self.stranger):
            add_personal_notes(req.versions.get())
        self.url = R("admin_panel:plan_editor_copy", args=[self.target_req.pk])

    def preview(self, **data):
        return self.client.post(self.url, {"stage": "preview", **data})

    def confirm(self, source, types=("training",), **extra):
        return self.client.post(self.url, {"stage": "confirm", "source_version": source.pk, "plan_types": list(types), **extra}, follow=True)

    # -- step 1 ----------------------------------------------------------------------------

    def test_choose_page_lists_only_this_customers_published_versions(self):
        make_request("in_progress", user=self.target_req.user, types=("training",))  # unpublished: not offered
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        queryset = response.context["form"].fields["source_version"].queryset
        self.assertEqual(list(queryset), [self.mine.versions.get()])
        self.assertContains(response, self.mine.request_number)
        self.assertNotContains(response, self.stranger.request_number)
        self.assertContains(response, "یادداشت‌های شخصی")  # the page says personal notes are not copied

    def test_nothing_is_changed_by_the_preview_step(self):
        before = content_snapshot(self.target_req)
        response = self.preview(source_version=self.mine.versions.get().pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["stage"], "confirm")
        self.assertEqual(content_snapshot(self.target_req), before)
        self.assertFalse(AuditLog.objects.filter(action="plan_content_copied").exists())

    def test_confirmation_page_states_what_will_be_replaced(self):
        # give the training tab some content so that replacing it is a real loss
        day = TrainingDay.objects.create(plan=self.target.training_plan, day_number=1)
        TrainingDayExercise.objects.create(day=day, exercise_name="حرکت فعلی")
        response = self.preview(source_version=self.mine.versions.get().pk)
        rows = {r["key"]: r for r in response.context["rows"]}
        self.assertTrue(rows["training"]["replaces"])
        self.assertFalse(rows["nutrition"]["replaces"])
        self.assertContains(response, "جایگزین می‌شود")
        self.assertContains(response, "تأیید و جایگزینی")
        from plans.utils.jalali import to_persian_digits

        self.assertContains(response, to_persian_digits(self.mine.request_number))  # shown with Persian digits

    def test_any_request_can_be_used_by_number(self):
        response = self.preview(request_number=self.stranger.request_number.lower())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["source"], self.stranger.versions.get())
        # only the types the target ordered are offered (the stranger also has supplements)
        self.assertEqual([r["key"] for r in response.context["rows"]], ["training", "nutrition"])
        self.assertNotContains(response, self.stranger.user.email)  # no personal data about the source customer

    def test_invalid_sources_are_refused(self):
        draft_only = make_request("in_progress", types=("training",))
        supp_only = make_request("delivered", types=("supplement",))
        cases = {
            "nothing": ({}, "یک منبع برای کپی انتخاب کنید"),
            "unknown number": ({"request_number": "PLN000000000"}, "پیدا نشد"),
            "unpublished request": ({"request_number": draft_only.request_number}, "پیدا نشد"),
            "no common type": ({"request_number": supp_only.request_number}, "هیچ نوع برنامه‌ی مشترکی"),
            "both given": ({"source_version": self.mine.versions.get().pk, "request_number": self.stranger.request_number}, "نه هر دو"),
            "not a candidate": ({"source_version": self.stranger.versions.get().pk}, "معتبر نیست"),
        }
        for label, (data, expected) in cases.items():
            with self.subTest(case=label):
                response = self.preview(**data)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["stage"], "choose")
                self.assertContains(response, expected)

    # -- step 2 -----------------------------------------------------------------------------

    def test_confirming_replaces_the_chosen_tabs_and_logs_it(self):
        source = self.mine.versions.get()
        response = self.confirm(source, ("training", "nutrition"))
        self.assertRedirects(response, editor_url(self.target_req, "training"))
        self.assertTrue(any("کپی شد" in m for m in msgs(response)))
        dst = all_content(self.target)
        notes = {"notes", "general_notes", "progression_notes", "target_note", "hydration_note"}
        for key in ("day_t", "ex_t", "day_n", "meal_n"):
            self.assertEqual([tuple((k, v) for k, v in r if k not in notes) for r in all_content(source)[key]],
                             [tuple((k, v) for k, v in r if k not in notes) for r in dst[key]], key)
        self.assertNotIn(NOTE_MARK, str(dst))  # personal notes never travel
        entry = AuditLog.objects.get(action="plan_content_copied")
        self.assertIn(self.mine.request_number, entry.description)
        self.assertIn(self.target_req.request_number, entry.description)

    def test_only_the_selected_types_change(self):
        nday = NutritionDay.objects.create(plan=self.target.nutrition_plan, label="باقی می‌ماند")
        NutritionMeal.objects.create(day=nday, title="وعده", content="x")
        self.confirm(self.mine.versions.get(), ("training",))
        self.assertTrue(TrainingDay.objects.filter(plan__version=self.target).exists())
        self.assertEqual(NutritionDay.objects.get(plan__version=self.target).label, "باقی می‌ماند")

    def test_confirmation_is_required_to_change_anything(self):
        before = content_snapshot(self.target_req)
        response = self.client.post(self.url, {"stage": "confirm", "source_version": self.mine.versions.get().pk}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(content_snapshot(self.target_req), before)
        self.assertContains(response, "دست‌کم یک برنامه را برای جایگزینی انتخاب کنید")

    def test_tampered_confirmation_is_revalidated_on_the_server(self):
        unpublished = make_request("in_progress", types=("training",)).versions.get()
        own_draft = self.target
        before = content_snapshot(self.target_req)
        cases = [
            (unpublished.pk, ("training",)),                  # a draft as the source
            (own_draft.pk, ("training",)),                    # the target itself
            (self.mine.versions.get().pk, ("supplement",)),   # a type nobody ordered / source lacks
            (999999, ("training",)),                          # unknown version
            ("abc", ("training",)),                           # garbage
        ]
        for source_pk, types in cases:
            with self.subTest(source=source_pk, types=types):
                response = self.client.post(self.url, {"stage": "confirm", "source_version": source_pk, "plan_types": list(types)}, follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(content_snapshot(self.target_req), before)
        self.assertFalse(AuditLog.objects.filter(action="plan_content_copied").exists())

    def test_copy_is_refused_when_nothing_is_editable(self):
        delivered = make_request("delivered", types=("training",))
        url = R("admin_panel:plan_editor_copy", args=[delivered.pk])
        self.assertTrue(msgs(self.client.get(url, follow=True)))
        before = content_snapshot(delivered)
        response = self.client.post(url, {"stage": "confirm", "source_version": self.mine.versions.get().pk, "plan_types": ["training"]}, follow=True)
        self.assertTrue(any("فقط‌خواندنی" in m for m in msgs(response)))
        self.assertEqual(content_snapshot(delivered), before)

    def test_a_failing_copy_leaves_the_target_untouched_and_reports_it(self):
        before = content_snapshot(self.target_req)
        with mock.patch("plans.services.copying.copy_content", side_effect=InvalidRequest("نوع برنامه‌ی انتخاب‌شده قابل کپی نیست.")):
            response = self.confirm(self.mine.versions.get(), ("training", "nutrition"))
        self.assertTrue(any("قابل کپی نیست" in m for m in msgs(response)))
        self.assertEqual(content_snapshot(self.target_req), before)

    def test_copied_content_is_editable_afterwards(self):
        self.confirm(self.mine.versions.get(), ("training",))
        copied_day = TrainingDay.objects.get(plan__version=self.target, day_number=1)
        from plans.tests.editor_helpers import training_day_post

        response = self.client.post(R("admin_panel:plan_editor_training_day", args=[self.target_req.pk, 1]),
                                    training_day_post([{"order": "9", "exercise_name": "حرکت اضافه", "sets": "3"}], title=copied_day.title), follow=True)
        self.assertTrue(any("ذخیره شد" in m for m in msgs(response)))
        self.assertTrue(TrainingDayExercise.objects.filter(day=copied_day, exercise_name="حرکت اضافه").exists())
        # ... and the source it came from did not change
        self.assertFalse(TrainingDayExercise.objects.filter(day__plan__version=self.mine.versions.get(), exercise_name="حرکت اضافه").exists())
