from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from plans.utils.business_days import (
    DEFAULT_WORKING_WEEKDAYS,
    format_weekdays,
    parse_weekdays,
)

from .choices import PlanType
from .validators import (
    normalize_card_number,
    split_emails,
    validate_card_number,
    validate_email_list,
    validate_weekdays,
)


class PlanSettings(models.Model):
    """Singleton (pk=1) with the commercial terms and payment details."""

    validity_weeks = models.PositiveSmallIntegerField(
        "مدت اعتبار (هفته)",
        default=4,
        validators=[MinValueValidator(1), MaxValueValidator(52)],
        help_text="مدت اعتبار برنامه پس از تحویل.",
    )
    free_revisions = models.PositiveSmallIntegerField(
        "تعداد اصلاح رایگان",
        default=1,
        validators=[MaxValueValidator(10)],
    )
    sla_business_days = models.PositiveSmallIntegerField(
        "مهلت تحویل (روز کاری)",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
    )
    revision_sla_business_days = models.PositiveSmallIntegerField(
        "مهلت تحویل اصلاحیه (روز کاری)",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
    )
    max_concurrent = models.PositiveSmallIntegerField(
        "حداکثر درخواست‌های هم‌زمان",
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(1000)],
    )
    payment_window_hours = models.PositiveSmallIntegerField(
        "مهلت پرداخت (ساعت)",
        default=24,
        validators=[MinValueValidator(1), MaxValueValidator(720)],
    )
    payment_card_number = models.CharField(
        "شماره کارت",
        max_length=19,
        blank=True,
        validators=[validate_card_number],
        help_text="برای پرداخت کارت‌به‌کارت. تا زمانی که خالی باشد، ثبت درخواست ممکن نیست.",
    )
    payment_card_holder = models.CharField(
        "نام صاحب کارت", max_length=100, blank=True
    )
    notify_emails = models.TextField(
        "ایمیل‌های اطلاع‌رسانی",
        blank=True,
        validators=[validate_email_list],
        help_text="با ویرگول یا خط جدید جدا کنید. اگر خالی باشد، به ابرکاربران ارسال می‌شود.",
    )
    working_weekdays = models.CharField(
        "روزهای کاری",
        max_length=20,
        default=format_weekdays(DEFAULT_WORKING_WEEKDAYS),
        validators=[validate_weekdays],
        help_text="شماره روز هفته (دوشنبه=۰ ... یکشنبه=۶). پیش‌فرض: شنبه تا چهارشنبه.",
    )
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    class Meta:
        verbose_name = "تنظیمات برنامه‌ها"
        verbose_name_plural = "تنظیمات برنامه‌ها"

    def __str__(self):
        return "تنظیمات برنامه‌ها"

    def save(self, *args, **kwargs):
        # Singleton: always row 1; `objects.create()` on an existing row updates it.
        self.pk = 1
        self.payment_card_number = normalize_card_number(self.payment_card_number)
        kwargs.pop("force_insert", None)
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def working_weekdays_tuple(self):
        return parse_weekdays(self.working_weekdays)

    @property
    def notify_email_list(self):
        return split_emails(self.notify_emails)

    @property
    def payment_configured(self):
        return bool(self.payment_card_number and self.payment_card_holder.strip())

    @property
    def card_number_display(self):
        digits = self.payment_card_number
        return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))


class PlanPrice(models.Model):
    """Base price of one plan type, editable by the admin."""

    plan_type = models.CharField(
        "نوع برنامه", max_length=20, choices=PlanType.choices, unique=True
    )
    title = models.CharField("عنوان", max_length=100)
    base_price = models.DecimalField(
        "قیمت پایه (تومان)",
        max_digits=10,
        decimal_places=0,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    is_active = models.BooleanField("فعال", default=False)
    description = models.TextField("توضیحات", blank=True)

    class Meta:
        verbose_name = "قیمت برنامه"
        verbose_name_plural = "قیمت برنامه‌ها"
        ordering = ["id"]

    def __str__(self):
        return self.title or self.get_plan_type_display()


class PlanHoliday(models.Model):
    """A non-working day (public holiday) used for business-day calculations."""

    date = models.DateField("تاریخ", unique=True)
    title = models.CharField("عنوان", max_length=100, blank=True)

    class Meta:
        verbose_name = "تعطیلی"
        verbose_name_plural = "تعطیلی‌ها"
        ordering = ["date"]

    def __str__(self):
        return f"{self.date} {self.title}".strip()
