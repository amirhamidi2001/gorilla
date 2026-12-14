"""Builders for service-level tests.

Requests are put into a given status by writing rows directly (setup only); the
behaviour under test always goes through ``plans.services``.
"""

from datetime import timedelta
from decimal import Decimal

from accounts.models import Profile
from django.contrib.auth.models import Permission
from django.utils import timezone

from plans.models import (
    ClientProfile,
    NutritionDay,
    NutritionMeal,
    PaymentReceipt,
    PlanPrice,
    PlanRequest,
    PlanSettings,
    PlanVersion,
    SupplementLine,
    TrainingDay,
    TrainingDayExercise,
)
from plans.services import requests as request_service
from plans.services import versions
from plans.tests.helpers import image_upload, make_user

PRICES = {"training": 1_000_000, "nutrition": 700_000, "supplement": 500_000}


def configure_plans(max_concurrent=10, **settings_kwargs):
    """Active prices, payment details and (optional) custom settings."""
    for plan_type, price in PRICES.items():
        PlanPrice.objects.filter(plan_type=plan_type).update(
            base_price=Decimal(price), is_active=True
        )
    s = PlanSettings.load()
    s.payment_card_number = "6037991111112222"
    s.payment_card_holder = "صاحب کارت آزمایشی"
    s.max_concurrent = max_concurrent
    for key, value in settings_kwargs.items():
        setattr(s, key, value)
    s.save()
    return s


def make_customer(email=None, birth_date="1995-06-15", complete=True):
    user = make_user(email)
    if complete:
        # accounts creates an empty Profile for every new user (post_save signal).
        Profile.objects.filter(user=user).update(
            first_name="علی", last_name="رضایی", phone_number="09123456789"
        )
        ClientProfile.objects.create(
            user=user, height_cm=180, weight_kg=Decimal("80.5"), birth_date=birth_date,
            sex="male", training_experience="beginner", goal="muscle_gain",
            medical_conditions="ندارم",
        )
    return user


def make_staff(*codenames, superuser=False):
    user = make_user(is_staff=True, is_superuser=superuser)
    for codename in codenames:
        app_label, _, name = codename.rpartition(".")
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label=app_label or "plans", codename=name)
        )
    return user


def fill_content(version, plan_types):
    """Make the draft ``version`` complete for the given plan types."""
    if "training" in plan_types:
        plan = version.training_plan
        for n in range(1, plan.days_count + 1):
            day = TrainingDay.objects.create(plan=plan, day_number=n, title=f"روز {n}")
            TrainingDayExercise.objects.create(day=day, exercise_name="اسکوات", sets=3, reps="۸-۱۲")
    if "nutrition" in plan_types:
        day = NutritionDay.objects.create(plan=version.nutrition_plan, label="روز تمرین")
        NutritionMeal.objects.create(day=day, title="صبحانه", content="تخم‌مرغ و نان")
    if "supplement" in plan_types:
        SupplementLine.objects.create(plan=version.supplement_plan, name="کراتین", dose="۵ گرم")


def make_request(status="submitted", types=("training",), user=None, now=None, complete_user=True):
    """A request in ``status`` with consistent supporting data."""
    now = now or timezone.now()
    user = user or make_customer(complete=complete_user)
    profile = ClientProfile.objects.filter(user=user).first()
    req = request_service.create_request(user, list(types), profile=profile)
    if status == "submitted":
        return req

    sla = 3
    frozen = dict(validity_weeks=4, free_revisions_allowed=1, sla_business_days=sla,
                  terms_accepted_at=now - timedelta(hours=2))
    updates = dict(frozen)
    if status == "cancelled":
        updates.update(status="cancelled", cancel_reason="تست")
    elif status == "awaiting_payment":
        updates.update(status="awaiting_payment", payment_deadline=now + timedelta(hours=20))
    elif status == "awaiting_verification":
        updates.update(status="awaiting_verification", payment_deadline=now + timedelta(hours=20))
    elif status in ("in_progress", "delivered", "revision_requested", "closed"):
        updates.update(status=status, payment_verified_at=now - timedelta(days=2),
                       due_at=now + timedelta(days=1))
    PlanRequest.objects.filter(pk=req.pk).update(**updates)
    req.refresh_from_db()

    if status == "awaiting_verification":
        PaymentReceipt.objects.create(
            request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price,
            tracking_code="123456",
        )
    if status in ("in_progress", "delivered", "revision_requested", "closed"):
        PaymentReceipt.objects.create(
            request=req, image=image_upload("r.jpg", "JPEG"), expected_amount=req.total_price,
            status="approved",
        )
        draft = versions.create_draft(req)
        fill_content(draft, list(types))
        if status != "in_progress":
            draft.status, draft.published_at = "published", now - timedelta(days=1)
            draft.save()
            PlanRequest.objects.filter(pk=req.pk).update(
                delivered_at=now - timedelta(days=1), valid_until=now + timedelta(days=20)
            )
        if status == "revision_requested":
            PlanRequest.objects.filter(pk=req.pk).update(free_revisions_used=1)
            v2 = PlanVersion.objects.create(request=req, number=2, revision_note="اصلاح")
            from plans.services.copying import copy_content

            copy_content(draft, v2)
        req.refresh_from_db()
    return req
