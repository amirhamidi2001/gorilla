from django.core.exceptions import ValidationError
from django.db import models


class ExerciseCategory(models.Model):
    """Exercise library category (no slug: Persian names do not slugify)."""

    name = models.CharField("نام", max_length=100, unique=True)
    description = models.TextField("توضیحات", blank=True)
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="subcategories",
        verbose_name="دسته‌ی والد",
    )
    is_active = models.BooleanField("فعال", default=True)
    created_at = models.DateTimeField("تاریخ ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    class Meta:
        verbose_name = "دسته‌ی حرکات"
        verbose_name_plural = "دسته‌های حرکات"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        node = self.parent
        seen = set()
        while node is not None and node.pk not in seen:
            if self.pk and node.pk == self.pk:
                raise ValidationError({"parent": "یک دسته نمی‌تواند زیرمجموعه‌ی خودش باشد."})
            seen.add(node.pk)
            node = node.parent


class Exercise(models.Model):
    category = models.ForeignKey(
        ExerciseCategory,
        on_delete=models.CASCADE,
        related_name="exercises",
        verbose_name="دسته",
    )
    name = models.CharField("نام حرکت", max_length=200)
    instructions = models.TextField("توضیح اجرا", blank=True)
    is_active = models.BooleanField("فعال", default=True)
    sort_order = models.PositiveIntegerField("ترتیب نمایش", default=0)
    created_at = models.DateTimeField("تاریخ ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    class Meta:
        verbose_name = "حرکت"
        verbose_name_plural = "حرکات"
        ordering = ["sort_order", "name"]
        permissions = [
            ("manage_library", "می‌تواند کتابخانه‌ی حرکات را مدیریت کند"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "name"], name="plans_exercise_unique_name_per_category"
            ),
        ]

    def __str__(self):
        return self.name
