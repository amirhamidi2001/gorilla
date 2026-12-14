from contextlib import contextmanager
from decimal import Decimal

from core.fields import WebPImageField
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q

from plans.fields import PrivateUploadField
from plans.storage import get_private_storage, private_upload_to
from plans.utils.business_days import tehran_date

from .choices import (
    TERMINAL_STATUSES,
    ActorRole,
    AttachmentKind,
    NotificationStatus,
    PlanType,
    ReceiptStatus,
    RefundState,
    RequestOrigin,
    RequestStatus,
)
from .validators import validate_receipt_size

MAX_BODY_PHOTOS = 4
MAX_BLOOD_TESTS = 3
ATTACHMENT_LIMITS = {
    AttachmentKind.BODY_PHOTO: MAX_BODY_PHOTOS,
    AttachmentKind.BLOOD_TEST: MAX_BLOOD_TESTS,
}

User_ = settings.AUTH_USER_MODEL


class StatusChangeNotAllowed(RuntimeError):
    """Raised when ``PlanRequest.status`` is changed outside the state machine."""


class PlanRequest(models.Model):
    """A customer's request for one or more plans; long-lived, content is in versions."""

    user = models.ForeignKey(
        User_,
        on_delete=models.CASCADE,
        related_name="plan_requests",
        verbose_name="کاربر",
    )
    request_number = models.CharField(
        "شماره درخواست",
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    status = models.CharField(
        "وضعیت",
        max_length=25,
        choices=RequestStatus.choices,
        default=RequestStatus.SUBMITTED,
        db_index=True,
    )
    origin = models.CharField(
        "منشأ", max_length=10, choices=RequestOrigin.choices, default=RequestOrigin.NEW
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="renewals",
        verbose_name="درخواست قبلی",
    )
    profile_snapshot = models.JSONField("نسخه‌ی ثبت‌شده‌ی پروفایل", default=dict, blank=True)

    total_price = models.DecimalField(
        "مبلغ کل (تومان)",
        max_digits=10,
        decimal_places=0,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    # Commercial terms: NULL until frozen at submitted -> awaiting_payment.
    validity_weeks = models.PositiveSmallIntegerField(
        "مدت اعتبار (هفته)", null=True, blank=True
    )
    free_revisions_allowed = models.PositiveSmallIntegerField(
        "اصلاح رایگان مجاز", null=True, blank=True
    )
    sla_business_days = models.PositiveSmallIntegerField(
        "مهلت تحویل (روز کاری)", null=True, blank=True
    )
    free_revisions_used = models.PositiveSmallIntegerField("اصلاح رایگان استفاده‌شده", default=0)

    payment_deadline = models.DateTimeField("مهلت پرداخت", null=True, blank=True)
    payment_verified_at = models.DateTimeField("زمان تأیید پرداخت", null=True, blank=True)
    due_at = models.DateTimeField("موعد تحویل", null=True, blank=True)
    delivered_at = models.DateTimeField("زمان تحویل", null=True, blank=True)
    valid_until = models.DateTimeField("اعتبار تا", null=True, blank=True)
    delivered_late = models.BooleanField("تحویل با تأخیر", default=False)

    refund_state = models.CharField(
        "وضعیت بازپرداخت",
        max_length=10,
        choices=RefundState.choices,
        default=RefundState.NONE,
    )
    refund_reference = models.CharField("کد پیگیری بازپرداخت", max_length=100, blank=True)
    refunded_at = models.DateTimeField("زمان بازپرداخت", null=True, blank=True)
    cancel_reason = models.TextField("دلیل لغو", blank=True)
    terms_accepted_at = models.DateTimeField("زمان پذیرش قوانین", null=True, blank=True)

    created_at = models.DateTimeField("تاریخ ثبت", auto_now_add=True)
    updated_at = models.DateTimeField("آخرین ویرایش", auto_now=True)

    _status_change_allowed = False

    class Meta:
        verbose_name = "درخواست برنامه"
        verbose_name_plural = "درخواست‌های برنامه"
        ordering = ["-created_at"]
        permissions = [
            ("verify_payment", "می‌تواند پرداخت درخواست برنامه را تأیید یا رد کند"),
            ("cancel_request", "می‌تواند درخواست برنامه را لغو کند"),
            ("refund_request", "می‌تواند بازپرداخت درخواست برنامه را ثبت کند"),
            ("force_status", "می‌تواند وضعیت درخواست برنامه را اجباری تغییر دهد"),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="plans_req_user_created_idx"),
            models.Index(fields=["status", "payment_deadline"], name="plans_req_status_deadline_idx"),
        ]
        constraints = [
            # A refund state only makes sense on a cancelled request.
            models.CheckConstraint(
                condition=Q(status=RequestStatus.CANCELLED) | Q(refund_state=RefundState.NONE),
                name="plans_req_refund_only_if_cancelled",
            ),
            models.CheckConstraint(
                condition=~Q(refund_state=RefundState.COMPLETED)
                | (Q(refunded_at__isnull=False) & ~Q(refund_reference="")),
                name="plans_req_refund_completed_has_ref",
            ),
            models.CheckConstraint(
                condition=Q(free_revisions_allowed__isnull=True)
                | Q(free_revisions_used__lte=F("free_revisions_allowed")),
                name="plans_req_revisions_within_allowance",
            ),
            models.CheckConstraint(
                condition=Q(total_price__gte=0), name="plans_req_total_price_gte_0"
            ),
        ]

    def __str__(self):
        return f"درخواست {self.request_number or self.pk}"

    # -- status guard (safety rule 5) ------------------------------------------

    @classmethod
    def from_db(cls, db, field_names, values):
        obj = super().from_db(db, field_names, values)
        obj._loaded_status = obj.__dict__.get("status")
        return obj

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._loaded_status = self.__dict__.get("status")

    @contextmanager
    def status_change_allowed(self):
        """Opened ONLY by ``plans.services.state_machine`` around a transition."""
        previous = self._status_change_allowed
        self._status_change_allowed = True
        try:
            yield self
        finally:
            self._status_change_allowed = previous

    def save(self, *args, **kwargs):
        adding = self._state.adding
        update_fields = kwargs.get("update_fields")
        if not adding and (update_fields is None or "status" in update_fields):
            loaded = getattr(self, "_loaded_status", None)
            if (
                loaded is not None
                and self.status != loaded
                and not self._status_change_allowed
            ):
                raise StatusChangeNotAllowed(
                    "Status may only change through plans.services.state_machine.transition()."
                )
        super().save(*args, **kwargs)
        self._loaded_status = self.status
        if adding and not self.request_number:
            # The number embeds the pk, so it can only be built after the insert.
            day = tehran_date(self.created_at)
            self.request_number = f"PLN{day:%y%m%d}{self.pk:05d}"
            type(self).objects.filter(pk=self.pk).update(
                request_number=self.request_number
            )

    # -- helpers ------------------------------------------------------------------

    @property
    def is_terminal(self):
        return self.status in TERMINAL_STATUSES

    @property
    def terms_frozen(self):
        return self.validity_weeks is not None

    @property
    def is_paid(self):
        return self.payment_verified_at is not None

    def payment_expired(self, now):
        return (
            self.status == RequestStatus.AWAITING_PAYMENT
            and self.payment_deadline is not None
            and now > self.payment_deadline
        )


class PlanRequestItem(models.Model):
    request = models.ForeignKey(
        PlanRequest,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="درخواست",
    )
    plan_type = models.CharField("نوع برنامه", max_length=20, choices=PlanType.choices)
    unit_price = models.DecimalField(
        "قیمت (تومان)",
        max_digits=10,
        decimal_places=0,
        validators=[MinValueValidator(Decimal("0"))],
    )

    class Meta:
        verbose_name = "آیتم درخواست"
        verbose_name_plural = "آیتم‌های درخواست"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "plan_type"], name="plans_item_unique_type_per_request"
            ),
        ]

    def __str__(self):
        return f"{self.request_id} - {self.get_plan_type_display()}"


class PlanRequestAttachment(models.Model):
    """Body photo or blood test, kept per request in private storage."""

    request = models.ForeignKey(
        PlanRequest,
        on_delete=models.CASCADE,
        related_name="attachments",
        verbose_name="درخواست",
    )
    kind = models.CharField("نوع", max_length=20, choices=AttachmentKind.choices)
    file = PrivateUploadField(
        "فایل", pdf_allowed_attr="allows_pdf", blank=True
    )
    original_name = models.CharField("نام اصلی فایل", max_length=255, blank=True)
    size = models.PositiveIntegerField("حجم (بایت)", default=0)
    uploaded_at = models.DateTimeField("زمان بارگذاری", auto_now_add=True)
    purged_at = models.DateTimeField("زمان حذف خودکار", null=True, blank=True)

    class Meta:
        verbose_name = "پیوست درخواست"
        verbose_name_plural = "پیوست‌های درخواست"
        ordering = ["uploaded_at", "id"]
        indexes = [models.Index(fields=["request", "kind"], name="plans_att_req_kind_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} - {self.request_id}"

    @property
    def allows_pdf(self):
        return self.kind == AttachmentKind.BLOOD_TEST

    def clean(self):
        super().clean()
        limit = ATTACHMENT_LIMITS.get(self.kind)
        if limit is not None and self.request_id and self.purged_at is None:
            others = (
                PlanRequestAttachment.objects.filter(
                    request_id=self.request_id, kind=self.kind, purged_at__isnull=True
                )
                .exclude(pk=self.pk)
                .count()
            )
            if others >= limit:
                raise ValidationError(
                    f"حداکثر {limit} فایل از نوع «{self.get_kind_display()}» مجاز است."
                )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # The file is converted/stored during save(), so its final size is only
        # known now (not the size of the original upload).
        if self.file and not self.purged_at:
            try:
                stored_size = self.file.size
            except (OSError, ValueError):
                return
            if stored_size != self.size:
                self.size = stored_size
                type(self).objects.filter(pk=self.pk).update(size=stored_size)


class PaymentReceipt(models.Model):
    request = models.ForeignKey(
        PlanRequest,
        on_delete=models.CASCADE,
        related_name="receipts",
        verbose_name="درخواست",
    )
    image = WebPImageField(
        "تصویر رسید",
        storage=get_private_storage,
        upload_to=private_upload_to,
        max_length=255,
        quality=90,
        delete_replaced=False,
        validators=[validate_receipt_size],
    )
    tracking_code = models.CharField("کد پیگیری", max_length=50, blank=True)
    paid_at = models.DateTimeField("زمان پرداخت", null=True, blank=True)
    expected_amount = models.DecimalField(
        "مبلغ مورد انتظار (تومان)", max_digits=10, decimal_places=0
    )
    status = models.CharField(
        "وضعیت",
        max_length=10,
        choices=ReceiptStatus.choices,
        default=ReceiptStatus.PENDING,
    )
    reviewed_by = models.ForeignKey(
        User_,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="بررسی‌شده توسط",
    )
    reviewed_at = models.DateTimeField("زمان بررسی", null=True, blank=True)
    reject_reason = models.TextField("دلیل رد", blank=True)
    created_at = models.DateTimeField("زمان ثبت", auto_now_add=True)

    class Meta:
        verbose_name = "رسید پرداخت"
        verbose_name_plural = "رسیدهای پرداخت"
        ordering = ["-created_at", "-id"]
        constraints = [
            # At most one receipt waiting for review, and at most one approved.
            models.UniqueConstraint(
                fields=["request"],
                condition=Q(status=ReceiptStatus.PENDING),
                name="plans_receipt_one_pending_per_request",
            ),
            models.UniqueConstraint(
                fields=["request"],
                condition=Q(status=ReceiptStatus.APPROVED),
                name="plans_receipt_one_approved_per_request",
            ),
        ]

    def __str__(self):
        return f"رسید {self.request_id} ({self.get_status_display()})"


class PlanStatusLog(models.Model):
    """Append-only audit trail of status changes."""

    request = models.ForeignKey(
        PlanRequest,
        on_delete=models.CASCADE,
        related_name="status_logs",
        verbose_name="درخواست",
    )
    from_status = models.CharField("از وضعیت", max_length=25, blank=True)
    to_status = models.CharField("به وضعیت", max_length=25)
    actor = models.ForeignKey(
        User_,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="عامل",
    )
    actor_role = models.CharField("نقش عامل", max_length=10, choices=ActorRole.choices)
    note = models.TextField("توضیح", blank=True)
    is_forced = models.BooleanField("اجباری", default=False)
    meta = models.JSONField("جزئیات", default=dict, blank=True)
    created_at = models.DateTimeField("زمان", auto_now_add=True)

    class Meta:
        verbose_name = "سابقه‌ی وضعیت"
        verbose_name_plural = "سابقه‌ی وضعیت‌ها"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["request", "created_at"], name="plans_log_req_created_idx")]

    def __str__(self):
        return f"{self.request_id}: {self.from_status or '—'} → {self.to_status}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("PlanStatusLog rows are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("PlanStatusLog rows are immutable.")


class PlanNotification(models.Model):
    """E-mail outbox row."""

    request = models.ForeignKey(
        PlanRequest,
        on_delete=models.CASCADE,
        related_name="notifications",
        verbose_name="درخواست",
    )
    event = models.CharField("رویداد", max_length=50)
    to_email = models.EmailField("گیرنده")
    subject = models.CharField("موضوع", max_length=255)
    body_html = models.TextField("متن HTML", blank=True)
    body_text = models.TextField("متن ساده", blank=True)
    status = models.CharField(
        "وضعیت",
        max_length=10,
        choices=NotificationStatus.choices,
        default=NotificationStatus.PENDING,
    )
    attempts = models.PositiveSmallIntegerField("تعداد تلاش", default=0)
    last_error = models.TextField("آخرین خطا", blank=True)
    created_at = models.DateTimeField("زمان ایجاد", auto_now_add=True)
    sent_at = models.DateTimeField("زمان ارسال", null=True, blank=True)

    class Meta:
        verbose_name = "اطلاع‌رسانی ایمیلی"
        verbose_name_plural = "اطلاع‌رسانی‌های ایمیلی"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "created_at"], name="plans_notif_status_idx")]

    def __str__(self):
        return f"{self.event} → {self.to_email} ({self.get_status_display()})"
