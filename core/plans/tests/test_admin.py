from django.contrib import admin
from django.urls import reverse
from django.utils import timezone

from plans.models import (
    ClientProfile,
    Exercise,
    ExerciseCategory,
    NutritionDay,
    NutritionMeal,
    NutritionPlan,
    PaymentReceipt,
    PlanHoliday,
    PlanNotification,
    PlanRequestAttachment,
    PlanRequestItem,
    PlanStatusLog,
    PlanVersion,
    SupplementLine,
    SupplementPlan,
    TrainingDay,
    TrainingDayExercise,
    TrainingPlan,
)
from plans.tests.helpers import (
    PlansTestCase,
    image_upload,
    make_request,
    make_user,
    pdf_upload,
)


class DjangoAdminTests(PlansTestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = make_user(is_staff=True, is_superuser=True)

    def setUp(self):
        super().setUp()
        self.client.force_login(self.root)
        user = make_user()
        self.req = make_request(user)
        PlanRequestItem.objects.create(request=self.req, plan_type="training", unit_price=1)
        self.att = PlanRequestAttachment.objects.create(
            request=self.req, kind="blood_test", file=pdf_upload(), original_name="lab.pdf"
        )
        self.receipt = PaymentReceipt.objects.create(
            request=self.req, image=image_upload("r.jpg", "JPEG"), expected_amount=10
        )
        self.log = PlanStatusLog.objects.create(request=self.req, to_status="submitted", actor_role="system")
        self.note = PlanNotification.objects.create(
            request=self.req, event="e", to_email="a@example.invalid", subject="s"
        )
        self.version = PlanVersion.objects.create(request=self.req, number=1)
        tp = TrainingPlan.objects.create(version=self.version, days_count=3)
        td = TrainingDay.objects.create(plan=tp, day_number=1)
        TrainingDayExercise.objects.create(day=td, exercise_name="x")
        np_ = NutritionPlan.objects.create(version=self.version)
        nd = NutritionDay.objects.create(plan=np_, label="a")
        NutritionMeal.objects.create(day=nd, title="m", content="c")
        sp = SupplementPlan.objects.create(version=self.version)
        SupplementLine.objects.create(plan=sp, name="n", dose="d")
        cat = ExerciseCategory.objects.create(name="c")
        Exercise.objects.create(category=cat, name="e")
        PlanHoliday.objects.create(date=timezone.localdate(), title="h")
        ClientProfile.objects.create(
            user=user, height_cm=170, weight_kg=70, birth_date="1990-01-01", sex="male",
            training_experience="beginner", goal="fat_loss", medical_conditions="ندارم",
        )

    def plan_models(self):
        return [m for m in admin.site._registry if m._meta.app_label == "plans"]

    def test_all_spec_models_are_registered(self):
        spec = {
            "PlanSettings", "PlanPrice", "PlanHoliday", "ClientProfile", "PlanRequest",
            "PlanRequestItem", "PlanRequestAttachment", "PaymentReceipt", "PlanStatusLog",
            "PlanNotification", "PlanVersion", "TrainingPlan", "TrainingDay",
            "TrainingDayExercise", "NutritionPlan", "NutritionDay", "NutritionMeal",
            "SupplementPlan", "SupplementLine", "ExerciseCategory", "Exercise",
        }
        self.assertEqual({m.__name__ for m in self.plan_models()}, spec)

    def test_every_changelist_renders(self):
        for model in self.plan_models():
            url = reverse(f"admin:plans_{model._meta.model_name}_changelist")
            with self.subTest(model=model.__name__):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_pages_with_private_files_render_without_exposing_urls(self):
        for obj in (self.att, self.receipt, self.version):
            url = reverse(f"admin:plans_{obj._meta.model_name}_change", args=[obj.pk])
            response = self.client.get(url)
            with self.subTest(model=obj._meta.model_name):
                self.assertEqual(response.status_code, 200)
                content = response.content.decode()
                self.assertNotIn("/media/", content)
                self.assertNotIn(self.private_root, content)

    def test_request_page_renders_and_is_read_only(self):
        url = reverse("admin:plans_planrequest_change", args=[self.req.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {"status": "closed"})
        self.assertEqual(response.status_code, 403)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "submitted")
        self.assertEqual(self.client.get(reverse("admin:plans_planrequest_add")).status_code, 403)

    def test_log_and_notification_are_read_only(self):
        for obj in (self.log, self.note):
            name = obj._meta.model_name
            with self.subTest(model=name):
                self.assertEqual(self.client.get(reverse(f"admin:plans_{name}_add")).status_code, 403)
                self.assertEqual(self.client.post(reverse(f"admin:plans_{name}_change", args=[obj.pk]), {}).status_code, 403)
                self.assertEqual(self.client.post(reverse(f"admin:plans_{name}_delete", args=[obj.pk]), {"post": "yes"}).status_code, 403)
        self.assertEqual(PlanStatusLog.objects.count(), 1)

    def test_singleton_and_prices_cannot_be_added_or_deleted(self):
        from plans.models import PlanSettings

        PlanSettings.load()
        self.assertEqual(self.client.get(reverse("admin:plans_plansettings_add")).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("admin:plans_plansettings_delete", args=[1]), {"post": "yes"}).status_code, 403
        )
        self.assertEqual(self.client.get(reverse("admin:plans_planprice_add")).status_code, 403)

    def test_published_content_cannot_be_edited_in_admin(self):
        day = TrainingDay.objects.get()
        url = reverse("admin:plans_trainingday_change", args=[day.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"day_number": 2}).status_code, 200)  # draft: form handles it
        self.version.status = "published"
        self.version.published_at = timezone.now()
        self.version.save()
        self.assertEqual(self.client.post(url, {"day_number": 2, "plan": day.plan_id}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("admin:plans_trainingday_delete", args=[day.pk]), {"post": "yes"}).status_code, 403
        )
        self.assertTrue(TrainingDay.objects.filter(pk=day.pk).exists())
