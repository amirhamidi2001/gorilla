"""Helpers for the content-editor tests: POST payload builders and fixtures."""

from django.urls import reverse

from plans.models import ActorRole
from plans.services import payments, versions
from plans.tests.factories import make_request, make_staff

ALL_TYPES = ("training", "nutrition", "supplement")
R = reverse


def fresh_draft_request(types=ALL_TYPES):
    """An ``in_progress`` request whose draft has only empty shells (like right after T5)."""
    req = make_request("awaiting_verification", types=types)
    payments.approve(req, actor=make_staff(superuser=True))
    return req


def coach(*extra):
    return make_staff("change_planversion", "view_planversion", "view_planrequest", *extra)


def management(prefix, total, initial=0):
    return {
        f"{prefix}-TOTAL_FORMS": str(total),
        f"{prefix}-INITIAL_FORMS": str(initial),
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
    }


def formset_data(prefix, rows, initial=0):
    """``rows`` is a list of dicts; the first ``initial`` rows are existing objects (with ``id``)."""
    data = management(prefix, len(rows), initial)
    for index, row in enumerate(rows):
        for key, value in row.items():
            if value is None:
                continue
            data[f"{prefix}-{index}-{key}"] = value
    return data


def training_day_post(rows, initial=0, title="روز سینه", notes=""):
    data = {"day-title": title, "day-notes": notes}
    data.update(formset_data("exercises", rows, initial))
    return data


def nutrition_day_post(rows, initial=0, label="روز تمرین", order="1"):
    data = {"day-label": label, "day-order": order}
    data.update(formset_data("meals", rows, initial))
    return data


def supplement_post(rows, initial=0, warnings=""):
    data = {"plan-general_warnings": warnings}
    data.update(formset_data("lines", rows, initial))
    return data


def editor_url(req, tab=None, day=None):
    url = R("admin_panel:plan_editor", args=[req.pk])
    params = []
    if tab:
        params.append(f"tab={tab}")
    if day is not None:
        params.append(f"day={day}")
    return url + ("?" + "&".join(params) if params else "")


def content_snapshot(req):
    """Everything the editor can change on a request, for 'nothing changed' assertions."""
    from plans.models import (
        NutritionDay, NutritionMeal, NutritionPlan, SupplementLine, SupplementPlan,
        TrainingDay, TrainingDayExercise, TrainingPlan,
    )

    models = [TrainingPlan, TrainingDay, TrainingDayExercise, NutritionPlan, NutritionDay,
              NutritionMeal, SupplementPlan, SupplementLine]
    out = {}
    for model in models:
        rows = []
        for obj in model.objects.all().order_by("pk"):
            rows.append(tuple(
                (f.name, getattr(obj, f.attname)) for f in model._meta.concrete_fields
            ))
        out[model.__name__] = rows
    return out


ADMIN = ActorRole.ADMIN
