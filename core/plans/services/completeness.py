"""Completeness rules a draft version must satisfy before it can be delivered."""

from django.core.exceptions import ObjectDoesNotExist

from plans.models import PlanType


def _get(version, attr):
    try:
        return getattr(version, attr)
    except ObjectDoesNotExist:
        return None


def _training_problems(version):
    plan = _get(version, "training_plan")
    if plan is None:
        return ["برنامه تمرینی ایجاد نشده است."]
    problems = []
    days = list(plan.days.prefetch_related("exercises").order_by("day_number"))
    if len(days) != plan.days_count:
        problems.append(
            f"تعداد روزهای تمرین باید دقیقاً {plan.days_count} باشد (اکنون {len(days)} روز ثبت شده است)."
        )
    numbers = sorted(d.day_number for d in days)
    if numbers != list(range(1, len(days) + 1)):
        problems.append("شماره‌ی روزهای تمرین باید از ۱ و پشت‌سرهم باشد.")
    for day in days:
        if not day.exercises.all():
            problems.append(f"روز {day.day_number} تمرین هیچ حرکتی ندارد.")
        elif any(not e.exercise_name.strip() for e in day.exercises.all()):
            problems.append(f"در روز {day.day_number} حرکتی بدون نام وجود دارد.")
    return problems


def _nutrition_problems(version):
    plan = _get(version, "nutrition_plan")
    if plan is None:
        return ["برنامه غذایی ایجاد نشده است."]
    has_meal = any(day.meals.exists() for day in plan.days.all())
    if not has_meal:
        return ["برنامه غذایی باید دست‌کم یک روز با یک وعده داشته باشد."]
    return []


def _supplement_problems(version):
    plan = _get(version, "supplement_plan")
    if plan is None:
        return ["برنامه مکمل و دارو ایجاد نشده است."]
    lines = list(plan.lines.all())
    if not lines:
        return ["برنامه مکمل و دارو باید دست‌کم یک ردیف داشته باشد."]
    problems = []
    for index, line in enumerate(lines, start=1):
        if not line.name.strip() or not line.dose.strip():
            problems.append(f"ردیف {index} مکمل/دارو باید نام و دوز داشته باشد.")
    return problems


CHECKERS = {
    PlanType.TRAINING: _training_problems,
    PlanType.NUTRITION: _nutrition_problems,
    PlanType.SUPPLEMENT: _supplement_problems,
}


def check_version(version, plan_types=None):
    """Return a list of Persian problems; an empty list means the version is complete.

    ``plan_types`` defaults to the plan types ordered in the version's request.
    """
    if plan_types is None:
        plan_types = list(version.request.items.values_list("plan_type", flat=True))
    if not plan_types:
        return ["هیچ نوع برنامه‌ای برای این درخواست ثبت نشده است."]
    problems = []
    for plan_type in plan_types:
        problems.extend(CHECKERS[PlanType(plan_type)](version))
    return problems
