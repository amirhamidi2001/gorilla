import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from plans.utils.jalali import to_ascii_digits

MAX_RECEIPT_BYTES = 5 * 1024 * 1024


def validate_receipt_size(image):
    if getattr(image, "_committed", False):
        return
    if image.size > MAX_RECEIPT_BYTES:
        raise ValidationError("حجم تصویر رسید نباید بیشتر از ۵ مگابایت باشد.")


def normalize_card_number(value):
    """Keep digits only (Persian digits, spaces and dashes are accepted)."""
    return re.sub(r"\D", "", to_ascii_digits(value or ""))


def validate_card_number(value):
    digits = normalize_card_number(value)
    if value and len(digits) != 16:
        raise ValidationError("شماره کارت باید ۱۶ رقم باشد.")


def split_emails(value):
    return [p for p in re.split(r"[,\s;]+", value or "") if p]


def validate_email_list(value):
    for address in split_emails(value):
        try:
            validate_email(address)
        except ValidationError:
            raise ValidationError(f"نشانی ایمیل «{address}» معتبر نیست.") from None


def validate_weekdays(value):
    parts = [p for p in re.split(r"\s*,\s*", (value or "").strip()) if p != ""]
    try:
        days = [int(p) for p in parts]
    except ValueError:
        days = []
    if not days or any(d < 0 or d > 6 for d in days) or len(set(days)) != len(days):
        raise ValidationError(
            "روزهای کاری باید شماره‌های ۰ تا ۶ (دوشنبه=۰ تا یکشنبه=۶) و با ویرگول جدا شده باشند."
        )
