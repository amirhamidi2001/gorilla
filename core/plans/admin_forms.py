"""Forms used by the admin panel (library, prices, settings, holidays, cancel, refund)."""

import re
from django import forms
from django.core.exceptions import ValidationError

from plans.forms import _normalise_digits
from plans.models import (
    Exercise,
    ExerciseCategory,
    PlanHoliday,
    PlanPrice,
    PlanSettings,
)
from plans.models.validators import normalize_card_number, validate_email_list
from plans.utils.business_days import WEEKDAY_LABELS, format_weekdays, parse_weekdays
from plans.utils.jalali import parse_jalali_date, to_ascii_digits

INPUT = {"class": "form-input"}
SELECT = {"class": "form-select"}
LTR = {"class": "form-input", "dir": "ltr"}


# -- exercise library ----------------------------------------------------------------------


class ExerciseCategoryAdminForm(forms.ModelForm):
    class Meta:
        model = ExerciseCategory
        fields = ["name", "description", "parent", "is_active"]
        widgets = {
            "name": forms.TextInput(attrs=INPUT),
            "description": forms.Textarea(attrs={**INPUT, "rows": 3}),
            "parent": forms.Select(attrs=SELECT),
        }
        error_messages = {"name": {"unique": "دسته‌ای با این نام از قبل وجود دارد."}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        parents = ExerciseCategory.objects.order_by("name")
        if self.instance.pk:
            parents = parents.exclude(pk=self.instance.pk)
        self.fields["parent"].queryset = parents
        self.fields["parent"].required = False


class ExerciseAdminForm(forms.ModelForm):
    class Meta:
        model = Exercise
        fields = ["category", "name", "instructions", "sort_order", "is_active"]
        widgets = {
            "category": forms.Select(attrs=SELECT),
            "name": forms.TextInput(attrs=INPUT),
            "instructions": forms.Textarea(attrs={**INPUT, "rows": 5}),
            "sort_order": forms.NumberInput(attrs=INPUT),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = ExerciseCategory.objects.order_by("name")

    def clean(self):
        cleaned = super().clean()
        category, name = cleaned.get("category"), (cleaned.get("name") or "").strip()
        if category and name:
            clash = Exercise.objects.filter(category=category, name=name)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                # Reported on "name" so Django skips its own (English) constraint message.
                self.add_error("name", "حرکتی با این نام در این دسته از قبل وجود دارد.")
        return cleaned


# -- prices -------------------------------------------------------------------------------------


def _normalise_money(data, names):
    if data is None:
        return data
    data = data.copy()
    for name in names:
        if name in data:
            data[name] = re.sub(r"[,٬،\s]", "", to_ascii_digits(data[name]))
    return data


class PlanPriceForm(forms.ModelForm):
    class Meta:
        model = PlanPrice
        fields = ["title", "base_price", "is_active", "description"]
        widgets = {
            "title": forms.TextInput(attrs=INPUT),
            "base_price": forms.TextInput(attrs={**LTR, "inputmode": "numeric"}),
            "description": forms.Textarea(attrs={**INPUT, "rows": 2}),
        }
        labels = {"base_price": "قیمت (تومان)"}

    def __init__(self, data=None, *args, **kwargs):
        prefix = kwargs.get("prefix")
        name = f"{prefix}-base_price" if prefix else "base_price"
        super().__init__(_normalise_money(data, [name]), *args, **kwargs)
        self.fields["base_price"].error_messages["invalid"] = "قیمت را به‌صورت عدد وارد کنید."

    def clean_base_price(self):
        price = self.cleaned_data["base_price"]
        if price < 0:
            raise ValidationError("قیمت نمی‌تواند منفی باشد.")
        if price != price.to_integral_value():
            raise ValidationError("قیمت باید عدد صحیح (تومان) باشد.")
        return price

    def clean(self):
        cleaned = super().clean()
        price = cleaned.get("base_price")
        if cleaned.get("is_active") and price is not None and price <= 0:
            self.add_error("base_price", "برای فعال‌سازی، قیمت باید بیشتر از صفر باشد.")
        return cleaned


PlanPriceFormSet = forms.modelformset_factory(PlanPrice, form=PlanPriceForm, extra=0, can_delete=False)


# -- settings --------------------------------------------------------------------------------------


def _int_field(label, minimum, maximum, help_text=""):
    return forms.IntegerField(
        label=label,
        min_value=minimum,
        max_value=maximum,
        help_text=help_text,
        widget=forms.TextInput(attrs={**LTR, "inputmode": "numeric"}),
        error_messages={
            "required": "این فیلد اجباری است.",
            "invalid": "یک عدد صحیح وارد کنید.",
            "min_value": f"مقدار باید دست‌کم {minimum} باشد.",
            "max_value": f"مقدار نمی‌تواند بیشتر از {maximum} باشد.",
        },
    )


# Saturday first, as the Persian week is read.
WEEKDAY_CHOICES = [(str(d), WEEKDAY_LABELS[d]) for d in (5, 6, 0, 1, 2, 3, 4)]
NUMERIC_FIELDS = [
    "validity_weeks", "free_revisions", "sla_business_days",
    "revision_sla_business_days", "max_concurrent", "payment_window_hours",
]


class CardNumberField(forms.CharField):
    """Same card number typed with other spaces/dashes/digits is not a change."""

    def has_changed(self, initial, data):
        return normalize_card_number(initial or "") != normalize_card_number(data or "")


class PlanSettingsForm(forms.ModelForm):
    validity_weeks = _int_field("مدت اعتبار برنامه (هفته)", 1, 52, "مدت اعتبار پس از تحویل.")
    free_revisions = _int_field("تعداد اصلاح رایگان", 0, 10)
    sla_business_days = _int_field("مهلت تحویل (روز کاری)", 1, 30)
    revision_sla_business_days = _int_field("مهلت تحویل اصلاحیه (روز کاری)", 1, 30)
    max_concurrent = _int_field("حداکثر درخواست‌های هم‌زمان", 1, 1000)
    payment_window_hours = _int_field("مهلت پرداخت (ساعت)", 1, 720)
    payment_card_number = CardNumberField(
        label="شماره کارت",
        required=False,
        max_length=40,
        widget=forms.TextInput(attrs={**LTR, "inputmode": "numeric", "placeholder": "۶۰۳۷ ۹۹۹۹ ۹۹۹۹ ۹۹۹۹"}),
        help_text="۱۶ رقم. تا زمانی که خالی باشد، پرداخت و ثبت نهایی درخواست ممکن نیست.",
    )
    working_weekdays = forms.MultipleChoiceField(
        label="روزهای کاری",
        choices=WEEKDAY_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "دست‌کم یک روز کاری را انتخاب کنید."},
        help_text="برای محاسبه‌ی موعد تحویل (به‌همراه جدول تعطیلی‌ها).",
    )

    class Meta:
        model = PlanSettings
        fields = NUMERIC_FIELDS + [
            "payment_card_number", "payment_card_holder", "notify_emails", "working_weekdays",
        ]
        widgets = {
            "payment_card_holder": forms.TextInput(attrs=INPUT),
            "notify_emails": forms.Textarea(attrs={**LTR, "rows": 3}),
        }

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(_normalise_digits(data, NUMERIC_FIELDS), *args, **kwargs)
        # Also for bound forms: Django compares posted data against ``initial``.
        instance = kwargs.get("instance")
        if instance is not None:
            self.initial["working_weekdays"] = [str(d) for d in parse_weekdays(instance.working_weekdays)]
            self.initial["payment_card_number"] = instance.card_number_display

    def clean_payment_card_number(self):
        raw = self.cleaned_data.get("payment_card_number", "")
        digits = normalize_card_number(raw)
        if raw.strip() and len(digits) != 16:
            raise ValidationError("شماره کارت باید دقیقاً ۱۶ رقم باشد.")
        return digits

    def clean_notify_emails(self):
        value = self.cleaned_data.get("notify_emails", "")
        validate_email_list(value)
        return value

    def clean_working_weekdays(self):
        # Stored as "5,6,0,1,2" (Python weekday numbers), Saturday first.
        order = [5, 6, 0, 1, 2, 3, 4]
        chosen = {int(d) for d in self.cleaned_data["working_weekdays"]}
        return format_weekdays([d for d in order if d in chosen])


# -- holidays ----------------------------------------------------------------------------------------------


class PlanHolidayForm(forms.ModelForm):
    date = forms.CharField(
        label="تاریخ (شمسی)",
        widget=forms.TextInput(attrs={**LTR, "placeholder": "مثلاً ۱۴۰۵/۰۱/۰۱", "inputmode": "numeric"}),
        help_text="به شکل سال/ماه/روز.",
    )

    class Meta:
        model = PlanHoliday
        fields = ["date", "title"]
        widgets = {"title": forms.TextInput(attrs=INPUT)}

    def clean_date(self):
        try:
            day = parse_jalali_date(self.cleaned_data["date"])
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if PlanHoliday.objects.filter(date=day).exclude(pk=self.instance.pk).exists():
            raise ValidationError("این تاریخ از قبل در جدول تعطیلی‌ها ثبت شده است.")
        return day


# -- request actions ----------------------------------------------------------------------------------------------


class CancelRequestAdminForm(forms.Form):
    reason = forms.CharField(
        label="دلیل لغو",
        max_length=500,
        widget=forms.Textarea(attrs={**INPUT, "rows": 3}),
        error_messages={"required": "دلیل لغو الزامی است."},
    )

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise ValidationError("دلیل لغو الزامی است.")
        return reason


class RefundForm(forms.Form):
    refund_reference = forms.CharField(
        label="کد پیگیری بازپرداخت",
        max_length=100,
        widget=forms.TextInput(attrs={**LTR}),
        error_messages={"required": "ثبت کد پیگیری بازپرداخت الزامی است."},
    )

    def clean_refund_reference(self):
        value = self.cleaned_data["refund_reference"].strip()
        if not value:
            raise ValidationError("ثبت کد پیگیری بازپرداخت الزامی است.")
        return value
