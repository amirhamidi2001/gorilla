"""PlanVersion lifecycle: create draft, clone for a revision, publish."""

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from plans.models import (
    NutritionPlan,
    PlanType,
    PlanVersion,
    SupplementPlan,
    TrainingPlan,
    VersionStatus,
)

from . import completeness
from .copying import copy_content
from .exceptions import InvalidRequest

# A draft training plan starts with the minimum allowed length; the author sets
# the real number of days while writing the plan.
DEFAULT_TRAINING_DAYS = 3


def current_draft(req):
    return req.versions.filter(status=VersionStatus.DRAFT).order_by("-number").first()


def latest_published(req):
    return req.versions.filter(status=VersionStatus.PUBLISHED).order_by("-number").first()


def _next_number(req):
    return (req.versions.aggregate(m=Max("number"))["m"] or 0) + 1


def create_draft(req):
    """Create the next draft with empty plan shells for every ordered plan type.

    Idempotent: returns the existing draft when there is one.
    """
    existing = current_draft(req)
    if existing is not None:
        return existing
    with transaction.atomic():
        version = PlanVersion.objects.create(request=req, number=_next_number(req))
        types = set(req.items.values_list("plan_type", flat=True))
        if PlanType.TRAINING in types:
            TrainingPlan.objects.create(version=version, days_count=DEFAULT_TRAINING_DAYS)
        if PlanType.NUTRITION in types:
            NutritionPlan.objects.create(version=version)
        if PlanType.SUPPLEMENT in types:
            SupplementPlan.objects.create(version=version)
    return version


def clone_for_revision(req, message):
    """Clone the latest published version into a new draft (v+1) for a revision."""
    if current_draft(req) is not None:
        raise InvalidRequest("یک پیش‌نویس باز برای این درخواست وجود دارد.")
    source = latest_published(req)
    if source is None:
        raise InvalidRequest("نسخه‌ی منتشرشده‌ای برای اصلاح وجود ندارد.")
    with transaction.atomic():
        draft = PlanVersion.objects.create(
            request=req, number=source.number + 1, revision_note=message
        )
        copy_content(source, draft)
    return draft


def publish(version, *, actor=None, now=None):
    """Publish a complete draft. After this the version is immutable."""
    now = now or timezone.now()
    if version.status != VersionStatus.DRAFT:
        raise InvalidRequest("فقط پیش‌نویس قابل انتشار است.")
    problems = completeness.check_version(version)
    if problems:
        raise InvalidRequest(reasons=problems, code="incomplete")
    version.status = VersionStatus.PUBLISHED
    version.published_at = now
    version.published_by = actor if actor is not None and actor.pk else None
    version.save()
    return version


def ensure_training_days(plan):
    """Make ``plan`` have exactly one (possibly empty) day per number 1..days_count.

    Missing days are created. Days beyond ``days_count`` are deleted only when they
    are empty; otherwise ``InvalidRequest`` explains which day still has exercises.
    """
    from plans.models import TrainingDay

    with transaction.atomic():
        existing = {d.day_number: d for d in plan.days.all()}
        extra = sorted(n for n in existing if n > plan.days_count)
        blocked = [n for n in extra if existing[n].exercises.exists()]
        if blocked:
            raise InvalidRequest(
                "ابتدا حرکت‌های روز " + "، ".join(str(n) for n in blocked) + " را حذف کنید.",
                code="days_have_exercises",
            )
        for number in extra:
            existing[number].delete()
        for number in range(1, plan.days_count + 1):
            if number not in existing:
                TrainingDay.objects.create(plan=plan, day_number=number)
