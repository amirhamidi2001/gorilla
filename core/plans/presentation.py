"""Read-only view data for a published plan version (web page and PDF share it)."""

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Prefetch

from plans.models import (
    LineKind,
    NutritionDay,
    NutritionMeal,
    PlanVersion,
    SupplementLine,
    TrainingDay,
    VersionStatus,
)


def can_buy_line(line):
    """True when a supplement line may show an "add to cart" button.

    Drug lines never qualify (safety rule: drugs are not sold in the shop), and a
    supplement qualifies only while its linked product exists, is available and in
    stock.
    """
    if line.kind != LineKind.SUPPLEMENT or not line.product_id:
        return False
    product = line.product
    return bool(product is not None and product.available and product.stock > 0)


def _one(version, attr):
    try:
        return getattr(version, attr)
    except ObjectDoesNotExist:
        return None


def published_versions(req):
    """Published versions of ``req``, newest first. Drafts are never customer-visible."""
    return list(req.versions.filter(status=VersionStatus.PUBLISHED).order_by("-number"))


def version_context(version, *, allow_cart=False):
    """Plans of ``version`` with everything prefetched.

    ``allow_cart`` is only True for the latest published version; older versions
    are shown read-only, without purchase buttons.
    """
    version = PlanVersion.objects.get(pk=version.pk)
    training = _one(version, "training_plan")
    if training is not None:
        training.day_list = list(
            TrainingDay.objects.filter(plan=training)
            .prefetch_related("exercises")
            .order_by("day_number")
        )
    nutrition = _one(version, "nutrition_plan")
    if nutrition is not None:
        nutrition.day_list = list(
            NutritionDay.objects.filter(plan=nutrition)
            .prefetch_related(Prefetch("meals", queryset=NutritionMeal.objects.order_by("order", "id")))
            .order_by("order", "id")
        )
    supplement = _one(version, "supplement_plan")
    buyable = []
    if supplement is not None:
        supplement.line_list = list(
            SupplementLine.objects.filter(plan=supplement)
            .select_related("product")
            .order_by("order", "id")
        )
        for line in supplement.line_list:
            line.can_buy = allow_cart and can_buy_line(line)
            if line.can_buy:
                buyable.append(line)
    return {
        "version": version,
        "training": training,
        "nutrition": nutrition,
        "supplement": supplement,
        "buyable_lines": buyable,
        "allow_cart": allow_cart,
    }
