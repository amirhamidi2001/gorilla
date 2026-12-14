"""Copying plan content between versions.

Two uses:

* **Revision clone** (``copy_content`` with ``include_notes=True``): the new draft
  v+1 is an exact copy of v for the same customer, free-text notes included.
* **Copy tool** (``replace_plan_content`` with ``include_notes=False``): the coach
  reuses content from an earlier version of the same customer or from any request
  by number. Only *content* is copied - never the notes written for a specific
  customer (see ``PERSONAL_NOTE_FIELDS``).
"""

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction

from plans.models import (
    NutritionDay,
    NutritionMeal,
    NutritionPlan,
    PlanRequest,
    PlanType,
    PlanVersion,
    SupplementLine,
    SupplementPlan,
    TrainingDay,
    TrainingDayExercise,
    TrainingPlan,
    VersionStatus,
)

from .exceptions import InvalidRequest

PLAN_ATTRS = {
    PlanType.TRAINING: "training_plan",
    PlanType.NUTRITION: "nutrition_plan",
    PlanType.SUPPLEMENT: "supplement_plan",
}

# Free-text fields written for one particular customer; never copied by the copy tool.
# (Warnings - SupplementPlan.general_warnings, SupplementLine.warning - are part of
# the prescription itself and are kept.)
PERSONAL_NOTE_FIELDS = {
    "TrainingPlan": ("general_notes", "progression_notes"),
    "TrainingDay": ("notes",),
    "TrainingDayExercise": ("notes",),
    "NutritionPlan": ("target_note", "hydration_note", "general_notes"),
    "SupplementLine": ("notes",),
}


def _get(version, attr):
    try:
        return getattr(version, attr)
    except ObjectDoesNotExist:
        return None


def _note(model_name, field, value, include_notes):
    if not include_notes and field in PERSONAL_NOTE_FIELDS.get(model_name, ()):
        return ""
    return value


def plan_types_in(version):
    """Plan types that have content (an existing plan row) in ``version``."""
    return [t for t, attr in PLAN_ATTRS.items() if _get(version, attr) is not None]


def copy_training(source, target, include_notes=True):
    plan = _get(source, "training_plan")
    if plan is None:
        return None
    n = lambda field: _note("TrainingPlan", field, getattr(plan, field), include_notes)  # noqa: E731
    new_plan = TrainingPlan.objects.create(
        version=target,
        days_count=plan.days_count,
        general_notes=n("general_notes"),
        progression_notes=n("progression_notes"),
    )
    for day in plan.days.all():
        new_day = TrainingDay.objects.create(
            plan=new_plan,
            day_number=day.day_number,
            title=day.title,
            notes=_note("TrainingDay", "notes", day.notes, include_notes),
        )
        for ex in day.exercises.all():
            TrainingDayExercise.objects.create(
                day=new_day,
                order=ex.order,
                exercise_id=ex.exercise_id,
                exercise_name=ex.exercise_name,
                sets=ex.sets,
                reps=ex.reps,
                rest_seconds=ex.rest_seconds,
                notes=_note("TrainingDayExercise", "notes", ex.notes, include_notes),
            )
    return new_plan


def copy_nutrition(source, target, include_notes=True):
    plan = _get(source, "nutrition_plan")
    if plan is None:
        return None
    n = lambda field: _note("NutritionPlan", field, getattr(plan, field), include_notes)  # noqa: E731
    new_plan = NutritionPlan.objects.create(
        version=target,
        target_note=n("target_note"),
        hydration_note=n("hydration_note"),
        general_notes=n("general_notes"),
    )
    for day in plan.days.all():
        new_day = NutritionDay.objects.create(plan=new_plan, order=day.order, label=day.label)
        for meal in day.meals.all():
            NutritionMeal.objects.create(
                day=new_day,
                order=meal.order,
                title=meal.title,
                time_note=meal.time_note,
                content=meal.content,
            )
    return new_plan


def copy_supplement(source, target, include_notes=True):
    plan = _get(source, "supplement_plan")
    if plan is None:
        return None
    new_plan = SupplementPlan.objects.create(version=target, general_warnings=plan.general_warnings)
    for line in plan.lines.all():
        SupplementLine.objects.create(
            plan=new_plan,
            order=line.order,
            kind=line.kind,
            name=line.name,
            product_id=line.product_id,
            product_name_snapshot=line.product_name_snapshot,
            dose=line.dose,
            timing=line.timing,
            timing_note=line.timing_note,
            duration=line.duration,
            warning=line.warning,
            notes=_note("SupplementLine", "notes", line.notes, include_notes),
        )
    return new_plan


COPIERS = {
    PlanType.TRAINING: copy_training,
    PlanType.NUTRITION: copy_nutrition,
    PlanType.SUPPLEMENT: copy_supplement,
}


def copy_content(source, target, *, include_notes=True, plan_types=None):
    """Copy plan content of ``source`` into the (draft) version ``target``.

    Plans that already exist in ``target`` are not touched here; use
    ``replace_plan_content`` to replace them.
    """
    for plan_type in plan_types or list(COPIERS):
        COPIERS[PlanType(plan_type)](source, target, include_notes)


# -- the copy tool -------------------------------------------------------------------------


def content_counts(version, plan_type):
    """Small summary of a plan's size, for the confirmation page."""
    plan = _get(version, PLAN_ATTRS[PlanType(plan_type)])
    if plan is None:
        return {}
    if plan_type == PlanType.TRAINING:
        days = list(plan.days.all())
        return {"days": len(days), "items": sum(d.exercises.count() for d in days)}
    if plan_type == PlanType.NUTRITION:
        days = list(plan.days.all())
        return {"days": len(days), "items": sum(d.meals.count() for d in days)}
    return {"items": plan.lines.count()}


def copy_candidates(req):
    """Published versions of the same customer's requests (including this request)."""
    return (
        PlanVersion.objects.filter(request__user_id=req.user_id, status=VersionStatus.PUBLISHED)
        .select_related("request")
        .order_by("-published_at", "-id")
    )


def find_source_by_number(request_number):
    """Latest published version of the request with this number (any customer)."""
    number = (request_number or "").strip()
    if not number:
        return None
    source_request = PlanRequest.objects.filter(request_number__iexact=number).first()
    if source_request is None:
        return None
    return (
        source_request.versions.filter(status=VersionStatus.PUBLISHED).order_by("-number").first()
    )


def common_plan_types(source, target_request):
    """Plan types ordered by the target request that the source also contains."""
    ordered = list(target_request.items.values_list("plan_type", flat=True))
    available = set(plan_types_in(source))
    return [t for t in ordered if t in available]


def check_copy_allowed(target, source):
    """Raise ``InvalidRequest`` unless ``source`` may be copied into draft ``target``."""
    if target.status != VersionStatus.DRAFT:
        raise InvalidRequest("فقط پیش‌نویس قابل ویرایش است.", code="not_draft")
    if source.status != VersionStatus.PUBLISHED:
        raise InvalidRequest("فقط از نسخه‌ی منتشرشده می‌توان کپی کرد.", code="source_not_published")
    if source.pk == target.pk:
        raise InvalidRequest("نسخه را نمی‌توان در خودش کپی کرد.", code="same_version")


@transaction.atomic
def replace_plan_content(target, source, plan_types, *, include_notes=False):
    """Replace the content of ``plan_types`` in draft ``target`` with a copy of ``source``.

    All or nothing. ``target`` must be a draft; every type must exist in ``source``
    and be ordered by the target's request. Returns the list of copied types.
    """
    check_copy_allowed(target, source)
    allowed = set(common_plan_types(source, target.request))
    types = [PlanType(t) for t in plan_types]
    if not types or any(t not in allowed for t in types):
        raise InvalidRequest("نوع برنامه‌ی انتخاب‌شده قابل کپی نیست.", code="no_common_type")
    fresh = PlanVersion.objects.get(pk=target.pk)  # no stale reverse one-to-one caches
    for plan_type in types:
        existing = _get(fresh, PLAN_ATTRS[plan_type])
        if existing is not None:
            existing.delete()
    fresh = PlanVersion.objects.get(pk=target.pk)
    copy_content(source, fresh, include_notes=include_notes, plan_types=types)
    return types
