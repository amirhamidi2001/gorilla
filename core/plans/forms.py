"""Customer-side forms: fitness profile, new request, continue to payment."""

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from plans.fields import MAX_UPLOAD_BYTES, validate_upload
from plans.models import (
    MAX_BLOOD_TESTS,
    MAX_BODY_PHOTOS,
    ClientProfile,
)
from plans.services.requests import sellable_prices
from plans.utils.business_days import tehran_date
from plans.utils.jalali import (
    format_jalali,
    parse_jalali_date,
    to_ascii_digits,
)

MIN_AGE = 14
MAX_AGE = 80

TEXT = {"class": "form-control"}
SELECT = {"class": "form-select"}


def _normalise_digits(data, names, decimal_fields=()):
    """Copy ``data`` with Persian/Arabic digits (and decimal commas) made ASCII."""
    if data is None:
        return data
    data = data.copy()
    for name in names:
        if name in data:
            value = to_ascii_digits(data[name]).strip()
            if name in decimal_fields:
                value = value.replace("٫", ".").replace(",", ".").replace("،", ".")
            data[name] = value
    return data


class ClientProfileForm(forms.ModelForm):
    birth_date = forms.CharField(
        label="تاریخ تولد (شمسی)",
        widget=forms.TextInput(
            attrs={**TEXT, "placeholder": "مثلاً ۱۳۷۵/۰۳/۲۵", "dir": "ltr", "inputmode": "numeric"}
        ),
        help_text="به شکل سال/ماه/روز وارد کنید.",
    )

    class Meta:
        model = ClientProfile
        fields = [
            "height_cm",
            "weight_kg",
            "birth_date",
            "sex",
            "training_experience",
            "goal",
            "medical_conditions",
            "notes",
        ]
        widgets = {
            "height_cm": forms.TextInput(attrs={**TEXT, "dir": "ltr", "inputmode": "numeric", "placeholder": "۱۸۰"}),
            "weight_kg": forms.TextInput(attrs={**TEXT, "dir": "ltr", "inputmode": "decimal", "placeholder": "۸۰٫۵"}),
            "sex": forms.Select(attrs=SELECT),
            "training_experience": forms.Select(attrs=SELECT),
            "goal": forms.Select(attrs=SELECT),
            "medical_conditions": forms.Textarea(
                attrs={**TEXT, "rows": 3, "placeholder": "بیماری، جراحی، آسیب‌دیدگی، داروی مصرفی، حساسیت‌ها... اگر موردی ندارید بنویسید «ندارم»."}
            ),
            "notes": forms.Textarea(attrs={**TEXT, "rows": 3, "placeholder": "هر نکته‌ای که مربی باید بداند (اختیاری)"}),
        }
        labels = {
            "height_cm": "قد (سانتی‌متر)",
            "weight_kg": "وزن (کیلوگرم)",
            "sex": "جنسیت",
            "training_experience": "سابقه تمرین",
            "goal": "هدف",
            "medical_conditions": "بیماری‌ها و محدودیت‌های پزشکی",
            "notes": "توضیحات تکمیلی",
        }

    def __init__(self, data=None, *args, **kwargs):
        data = _normalise_digits(
            data, ["height_cm", "weight_kg", "birth_date"], decimal_fields=("weight_kg",)
        )
        super().__init__(data, *args, **kwargs)
        instance = kwargs.get("instance")
        if instance is not None and instance.pk and instance.birth_date and not self.is_bound:
            self.initial["birth_date"] = format_jalali(instance.birth_date, persian_digits=True)
        self.fields["medical_conditions"].required = True
        self.fields["medical_conditions"].error_messages["required"] = (
            "این فیلد اجباری است. اگر مورد خاصی ندارید بنویسید «ندارم»."
        )
        for name in ("height_cm", "weight_kg"):
            self.fields[name].error_messages["invalid"] = "یک عدد معتبر وارد کنید."

    def clean_birth_date(self):
        raw = self.cleaned_data["birth_date"]
        try:
            born = parse_jalali_date(raw)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        today = tehran_date(timezone.now())
        if born > today:
            raise ValidationError("تاریخ تولد نمی‌تواند در آینده باشد.")
        age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        if not MIN_AGE <= age <= MAX_AGE:
            raise ValidationError(f"سن باید بین {MIN_AGE} تا {MAX_AGE} سال باشد.")
        return born

    def clean_medical_conditions(self):
        value = (self.cleaned_data.get("medical_conditions") or "").strip()
        if not value:
            raise ValidationError("این فیلد اجباری است. اگر مورد خاصی ندارید بنویسید «ندارم».")
        return value


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """A file field that returns a list of uploaded files (possibly empty)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_clean = super().clean
        if not data:
            return []
        files = data if isinstance(data, (list, tuple)) else [data]
        return [single_clean(f, initial) for f in files if f]


def _check_files(files, *, label, limit, allow_pdf):
    if len(files) > limit:
        raise ValidationError(f"حداکثر {limit} فایل برای «{label}» مجاز است.")
    errors = []
    for f in files:
        try:
            validate_upload(f, name=f.name, allow_pdf=allow_pdf, max_bytes=MAX_UPLOAD_BYTES)
        except ValidationError as exc:
            errors.extend(f"«{f.name}»: {m}" for m in exc.messages)
    if errors:
        raise ValidationError(errors)
    return files


class RequestForm(forms.Form):
    plan_types = forms.MultipleChoiceField(
        label="نوع برنامه",
        widget=forms.CheckboxSelectMultiple,
        error_messages={
            "required": "دست‌کم یک نوع برنامه را انتخاب کنید.",
            "invalid_choice": "برنامه‌ی انتخاب‌شده در حال حاضر قابل سفارش نیست.",
        },
    )
    body_photos = MultipleFileField(
        label="عکس‌های بدن (اختیاری)",
        required=False,
        help_text=f"حداکثر {MAX_BODY_PHOTOS} تصویر، هر کدام تا ۵ مگابایت.",
    )
    blood_tests = MultipleFileField(
        label="آزمایش خون (اختیاری)",
        required=False,
        help_text=f"حداکثر {MAX_BLOOD_TESTS} فایل (تصویر یا PDF)، هر کدام تا ۵ مگابایت.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        prices = sellable_prices()
        self.price_options = [
            {
                "value": plan_type,
                "title": price.title,
                "description": price.description,
                "price": price.base_price,
            }
            for plan_type, price in prices.items()
        ]
        self.fields["plan_types"].choices = [
            (o["value"], o["title"]) for o in self.price_options
        ]
        self.fields["body_photos"].widget.attrs.update({"class": "form-control", "accept": "image/*,.heic,.heif"})
        self.fields["blood_tests"].widget.attrs.update(
            {"class": "form-control", "accept": "image/*,.heic,.heif,application/pdf,.pdf"}
        )

    @property
    def selected_types(self):
        value = self["plan_types"].value() or []
        return set(value)

    def clean_body_photos(self):
        return _check_files(
            self.cleaned_data["body_photos"], label="عکس‌های بدن", limit=MAX_BODY_PHOTOS, allow_pdf=False
        )

    def clean_blood_tests(self):
        return _check_files(
            self.cleaned_data["blood_tests"], label="آزمایش خون", limit=MAX_BLOOD_TESTS, allow_pdf=True
        )


class ContinueToPaymentForm(forms.Form):
    accept_terms = forms.BooleanField(
        label="قوانین و شرایط خرید برنامه را خوانده‌ام و می‌پذیرم.",
        error_messages={"required": "برای ادامه باید قوانین و شرایط را بپذیرید."},
    )


class RevisionRequestForm(forms.Form):
    message = forms.CharField(
        label="توضیح اصلاحات مورد نظر",
        max_length=2000,
        widget=forms.Textarea(
            attrs={**TEXT, "rows": 4, "placeholder": "چه بخشی از برنامه باید اصلاح شود و چرا؟"}
        ),
        error_messages={"required": "متن درخواست اصلاح را بنویسید."},
    )

    def clean_message(self):
        message = self.cleaned_data["message"].strip()
        if not message:
            raise ValidationError("متن درخواست اصلاح را بنویسید.")
        return message


class ReceiptForm(forms.Form):
    """Card-to-card payment receipt: one image and an optional tracking code."""

    image = forms.FileField(
        label="تصویر رسید پرداخت",
        error_messages={"required": "تصویر رسید پرداخت را انتخاب کنید."},
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*,.heic,.heif"}),
        help_text="عکس یا اسکرین‌شات رسید (حداکثر ۵ مگابایت).",
    )
    tracking_code = forms.CharField(
        label="کد پیگیری (اختیاری)",
        required=False,
        max_length=50,
        widget=forms.TextInput(attrs={"class": "form-control", "dir": "ltr", "inputmode": "numeric"}),
    )

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(_normalise_digits(data, ["tracking_code"]), *args, **kwargs)

    def clean_image(self):
        image = self.cleaned_data["image"]
        # Receipts are images only (no PDF), at most 5 MB.
        validate_upload(image, name=image.name, allow_pdf=False, max_bytes=MAX_UPLOAD_BYTES)
        return image


class PaymentRejectForm(forms.Form):
    """Admin: reject a receipt (T6). The reason is mandatory and shown to the customer."""

    reason = forms.CharField(
        label="دلیل رد پرداخت",
        max_length=500,
        widget=forms.Textarea(
            attrs={"class": "form-input", "rows": 3, "placeholder": "مثلاً: مبلغ با مبلغ درخواست مطابقت ندارد."}
        ),
        error_messages={"required": "دلیل رد پرداخت الزامی است."},
    )

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise ValidationError("دلیل رد پرداخت الزامی است.")
        return reason
