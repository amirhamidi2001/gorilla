from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .choices import Goal, Sex, TrainingExperience


class ClientProfile(models.Model):
    """Structured health/fitness data used by the coach (kept apart from accounts)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="fitness_profile",
        verbose_name="کاربر",
    )
    height_cm = models.PositiveSmallIntegerField(
        "قد (سانتی‌متر)",
        validators=[MinValueValidator(100), MaxValueValidator(250)],
    )
    weight_kg = models.DecimalField(
        "وزن (کیلوگرم)",
        max_digits=5,
        decimal_places=1,
        validators=[MinValueValidator(Decimal("30")), MaxValueValidator(Decimal("300"))],
    )
    birth_date = models.DateField("تاریخ تولد")
    sex = models.CharField("جنسیت", max_length=10, choices=Sex.choices)
    training_experience = models.CharField(
        "سابقه تمرین", max_length=20, choices=TrainingExperience.choices
    )
    goal = models.CharField("هدف", max_length=20, choices=Goal.choices)
    medical_conditions = models.TextField(
        "بیماری‌ها و محدودیت‌های پزشکی",
        help_text="اجباری است. اگر مورد خاصی ندارید بنویسید «ندارم».",
    )
    notes = models.TextField("توضیحات تکمیلی", blank=True)
    created_at = models.DateTimeField("تاریخ ایجاد", auto_now_add=True)
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    class Meta:
        verbose_name = "پروفایل ورزشی"
        verbose_name_plural = "پروفایل‌های ورزشی"

    def __str__(self):
        return f"پروفایل ورزشی {self.user}"

    def clean(self):
        if self.birth_date and self.birth_date > date.today():
            raise ValidationError({"birth_date": "تاریخ تولد نمی‌تواند در آینده باشد."})
        if self.medical_conditions is not None and not self.medical_conditions.strip():
            raise ValidationError(
                {"medical_conditions": "این فیلد اجباری است. اگر مورد خاصی ندارید بنویسید «ندارم»."}
            )

    def age_on(self, day=None):
        day = day or date.today()
        born = self.birth_date
        return day.year - born.year - ((day.month, day.day) < (born.month, born.day))

    @property
    def age(self):
        return self.age_on()

    def to_snapshot(self):
        """JSON-serialisable copy stored on a request when it is submitted."""
        return {
            "height_cm": self.height_cm,
            "weight_kg": str(self.weight_kg),
            "birth_date": self.birth_date.isoformat(),
            "age": self.age,
            "sex": self.sex,
            "training_experience": self.training_experience,
            "goal": self.goal,
            "medical_conditions": self.medical_conditions,
            "notes": self.notes,
        }
