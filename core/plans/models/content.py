from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from plans.storage import get_private_storage, private_upload_to

from .choices import LineKind, SupplementTiming, VersionStatus
from .requests import PlanRequest

MIN_TRAINING_DAYS = 3
MAX_TRAINING_DAYS = 7


class PublishedVersionImmutable(RuntimeError):
    """Raised when content of a published PlanVersion is modified or deleted."""


class PlanVersion(models.Model):
    """One version of the delivered content of a request. Published = immutable."""

    Status = VersionStatus

    request = models.ForeignKey(
        PlanRequest,
        on_delete=models.CASCADE,
        related_name="versions",
        verbose_name="درخواست",
    )
    number = models.PositiveIntegerField("شماره نسخه")
    status = models.CharField(
        "وضعیت",
        max_length=10,
        choices=VersionStatus.choices,
        default=VersionStatus.DRAFT,
    )
    revision_note = models.TextField("درخواست اصلاح مشتری", blank=True)
    created_at = models.DateTimeField("تاریخ ایجاد", auto_now_add=True)
    published_at = models.DateTimeField("زمان انتشار", null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="منتشرکننده",
    )
    pdf_file = models.FileField(
        "فایل PDF",
        storage=get_private_storage,
        upload_to=private_upload_to,
        max_length=255,
        blank=True,
    )

    class Meta:
        verbose_name = "نسخه‌ی برنامه"
        verbose_name_plural = "نسخه‌های برنامه"
        ordering = ["request_id", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "number"], name="plans_version_unique_number"
            ),
            # Only one draft at a time per request.
            models.UniqueConstraint(
                fields=["request"],
                condition=Q(status=VersionStatus.DRAFT),
                name="plans_version_one_draft_per_request",
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1), name="plans_version_number_gte_1"
            ),
        ]

    def __str__(self):
        return f"{self.request_id} - نسخه {self.number}"

    @property
    def is_published(self):
        return self.status == VersionStatus.PUBLISHED

    def save(self, *args, **kwargs):
        if not self._state.adding:
            stored = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("status", flat=True)
                .first()
            )
            if stored == VersionStatus.PUBLISHED:
                # The cached PDF is the only thing that may be written afterwards.
                if set(kwargs.get("update_fields") or ()) != {"pdf_file"}:
                    raise PublishedVersionImmutable(
                        "A published version cannot be modified."
                    )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.is_published or (
            self.pk
            and type(self).objects.filter(pk=self.pk, status=VersionStatus.PUBLISHED).exists()
        ):
            raise PublishedVersionImmutable("A published version cannot be deleted.")
        return super().delete(*args, **kwargs)


class VersionContentMixin:
    """Blocks save()/delete() of content rows that belong to a published version.

    Bulk ``QuerySet.update()/delete()`` bypass model methods; the services layer
    must never use them on content rows.
    """

    def _published_version_filter(self):
        """Lookup on ``PlanVersion`` reaching this row's parent, or None if unsaved."""
        raise NotImplementedError

    def is_locked(self):
        """True when this row belongs to a published (immutable) version."""
        lookup = self._published_version_filter()
        if lookup is None:
            return False
        return PlanVersion.objects.filter(
            status=VersionStatus.PUBLISHED, **lookup
        ).exists()

    def _assert_editable(self):
        if self.is_locked():
            raise PublishedVersionImmutable(
                "Content of a published version cannot be modified."
            )

    def save(self, *args, **kwargs):
        self._assert_editable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._assert_editable()
        return super().delete(*args, **kwargs)


# --- training ----------------------------------------------------------------


class TrainingPlan(VersionContentMixin, models.Model):
    version = models.OneToOneField(
        PlanVersion,
        on_delete=models.CASCADE,
        related_name="training_plan",
        verbose_name="نسخه",
    )
    days_count = models.PositiveSmallIntegerField("تعداد روزهای تمرین")
    general_notes = models.TextField("توضیحات کلی", blank=True)
    progression_notes = models.TextField("نحوه‌ی پیشرفت", blank=True)

    class Meta:
        verbose_name = "برنامه تمرینی"
        verbose_name_plural = "برنامه‌های تمرینی"
        constraints = [
            models.CheckConstraint(
                condition=Q(days_count__gte=MIN_TRAINING_DAYS)
                & Q(days_count__lte=MAX_TRAINING_DAYS),
                name="plans_training_days_count_3_7",
            ),
        ]

    def __str__(self):
        return f"برنامه تمرینی {self.version_id}"

    def _published_version_filter(self):
        return {"pk": self.version_id} if self.version_id else None

    def clean(self):
        super().clean()
        if self.days_count is not None and not (
            MIN_TRAINING_DAYS <= self.days_count <= MAX_TRAINING_DAYS
        ):
            raise ValidationError(
                {"days_count": f"تعداد روزها باید بین {MIN_TRAINING_DAYS} تا {MAX_TRAINING_DAYS} باشد."}
            )


class TrainingDay(VersionContentMixin, models.Model):
    plan = models.ForeignKey(
        TrainingPlan,
        on_delete=models.CASCADE,
        related_name="days",
        verbose_name="برنامه",
    )
    day_number = models.PositiveSmallIntegerField("شماره روز")
    title = models.CharField("عنوان", max_length=100, blank=True)
    notes = models.TextField("توضیحات", blank=True)

    class Meta:
        verbose_name = "روز تمرین"
        verbose_name_plural = "روزهای تمرین"
        ordering = ["plan_id", "day_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "day_number"], name="plans_trainingday_unique_number"
            ),
            models.CheckConstraint(
                condition=Q(day_number__gte=1) & Q(day_number__lte=MAX_TRAINING_DAYS),
                name="plans_trainingday_number_1_7",
            ),
        ]

    def __str__(self):
        return f"روز {self.day_number}"

    def _published_version_filter(self):
        return {"training_plan": self.plan_id} if self.plan_id else None

    def clean(self):
        super().clean()
        if self.plan_id and self.day_number and self.day_number > self.plan.days_count:
            raise ValidationError(
                {"day_number": "شماره روز نمی‌تواند از تعداد روزهای برنامه بیشتر باشد."}
            )


class TrainingDayExercise(VersionContentMixin, models.Model):
    day = models.ForeignKey(
        TrainingDay,
        on_delete=models.CASCADE,
        related_name="exercises",
        verbose_name="روز",
    )
    order = models.PositiveSmallIntegerField("ترتیب", default=0)
    exercise = models.ForeignKey(
        "plans.Exercise",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="حرکت کتابخانه",
    )
    exercise_name = models.CharField("نام حرکت", max_length=200)
    sets = models.PositiveSmallIntegerField("ست", null=True, blank=True)
    reps = models.CharField("تکرار", max_length=30, blank=True)
    rest_seconds = models.PositiveSmallIntegerField("استراحت (ثانیه)", null=True, blank=True)
    notes = models.TextField("توضیحات", blank=True)

    class Meta:
        verbose_name = "حرکت روز تمرین"
        verbose_name_plural = "حرکات روز تمرین"
        ordering = ["day_id", "order", "id"]

    def __str__(self):
        return self.exercise_name

    def _published_version_filter(self):
        return {"training_plan__days": self.day_id} if self.day_id else None

    def save(self, *args, **kwargs):
        if self.exercise_id and not self.exercise_name:
            self.exercise_name = self.exercise.name
        super().save(*args, **kwargs)


# --- nutrition ---------------------------------------------------------------


class NutritionPlan(VersionContentMixin, models.Model):
    version = models.OneToOneField(
        PlanVersion,
        on_delete=models.CASCADE,
        related_name="nutrition_plan",
        verbose_name="نسخه",
    )
    target_note = models.TextField("هدف و توضیح کلی", blank=True)
    hydration_note = models.TextField("آب و مایعات", blank=True)
    general_notes = models.TextField("توضیحات کلی", blank=True)

    class Meta:
        verbose_name = "برنامه غذایی"
        verbose_name_plural = "برنامه‌های غذایی"

    def __str__(self):
        return f"برنامه غذایی {self.version_id}"

    def _published_version_filter(self):
        return {"pk": self.version_id} if self.version_id else None


class NutritionDay(VersionContentMixin, models.Model):
    """A day template, e.g. «روز تمرین» / «روز استراحت»."""

    plan = models.ForeignKey(
        NutritionPlan,
        on_delete=models.CASCADE,
        related_name="days",
        verbose_name="برنامه",
    )
    order = models.PositiveSmallIntegerField("ترتیب", default=0)
    label = models.CharField("عنوان", max_length=100)

    class Meta:
        verbose_name = "روز برنامه غذایی"
        verbose_name_plural = "روزهای برنامه غذایی"
        ordering = ["plan_id", "order", "id"]

    def __str__(self):
        return self.label

    def _published_version_filter(self):
        return {"nutrition_plan": self.plan_id} if self.plan_id else None


class NutritionMeal(VersionContentMixin, models.Model):
    day = models.ForeignKey(
        NutritionDay,
        on_delete=models.CASCADE,
        related_name="meals",
        verbose_name="روز",
    )
    order = models.PositiveSmallIntegerField("ترتیب", default=0)
    title = models.CharField("عنوان وعده", max_length=100)
    time_note = models.CharField("زمان", max_length=50, blank=True)
    content = models.TextField("محتوا")

    class Meta:
        verbose_name = "وعده غذایی"
        verbose_name_plural = "وعده‌های غذایی"
        ordering = ["day_id", "order", "id"]

    def __str__(self):
        return self.title

    def _published_version_filter(self):
        return {"nutrition_plan__days": self.day_id} if self.day_id else None


# --- supplements / drugs -----------------------------------------------------


class SupplementPlan(VersionContentMixin, models.Model):
    version = models.OneToOneField(
        PlanVersion,
        on_delete=models.CASCADE,
        related_name="supplement_plan",
        verbose_name="نسخه",
    )
    general_warnings = models.TextField("هشدارهای کلی", blank=True)

    class Meta:
        verbose_name = "برنامه مکمل و دارو"
        verbose_name_plural = "برنامه‌های مکمل و دارو"

    def __str__(self):
        return f"برنامه مکمل و دارو {self.version_id}"

    def _published_version_filter(self):
        return {"pk": self.version_id} if self.version_id else None


class SupplementLine(VersionContentMixin, models.Model):
    plan = models.ForeignKey(
        SupplementPlan,
        on_delete=models.CASCADE,
        related_name="lines",
        verbose_name="برنامه",
    )
    order = models.PositiveSmallIntegerField("ترتیب", default=0)
    kind = models.CharField(
        "نوع", max_length=10, choices=LineKind.choices, default=LineKind.SUPPLEMENT
    )
    name = models.CharField("نام", max_length=200)
    # Only supplements may point at a shop product; drugs are never sold in the shop.
    product = models.ForeignKey(
        "shop.Product",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="محصول فروشگاه",
    )
    product_name_snapshot = models.CharField(
        "نام محصول (ثبت‌شده)", max_length=255, blank=True
    )
    dose = models.CharField("دوز", max_length=100)
    timing = models.CharField(
        "زمان مصرف",
        max_length=20,
        choices=SupplementTiming.choices,
        default=SupplementTiming.OTHER,
    )
    timing_note = models.CharField("توضیح زمان مصرف", max_length=200, blank=True)
    duration = models.CharField("مدت مصرف", max_length=100, blank=True)
    warning = models.TextField("هشدار", blank=True)
    notes = models.TextField("توضیحات", blank=True)

    class Meta:
        verbose_name = "ردیف مکمل/دارو"
        verbose_name_plural = "ردیف‌های مکمل/دارو"
        ordering = ["plan_id", "order", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind=LineKind.SUPPLEMENT) | Q(product__isnull=True),
                name="plans_line_only_supplement_has_product",
            ),
        ]

    def __str__(self):
        return self.name

    def _published_version_filter(self):
        return {"supplement_plan": self.plan_id} if self.plan_id else None

    def clean(self):
        super().clean()
        if self.kind == LineKind.DRUG and self.product_id:
            raise ValidationError(
                {"product": "دارو نمی‌تواند به محصول فروشگاه متصل شود؛ فقط مکمل‌ها می‌توانند."}
            )

    def save(self, *args, **kwargs):
        if self.kind == LineKind.DRUG:
            self.product = None  # defence in depth; the DB constraint backs this up
        if self.product_id and not self.product_name_snapshot:
            self.product_name_snapshot = str(self.product.name)[:255]
        super().save(*args, **kwargs)
