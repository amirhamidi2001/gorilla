"""Shared enumerations for the plans module."""

from django.db import models


class PlanType(models.TextChoices):
    TRAINING = "training", "برنامه تمرینی"
    NUTRITION = "nutrition", "برنامه غذایی"
    SUPPLEMENT = "supplement", "برنامه مکمل و دارو"


class RequestStatus(models.TextChoices):
    SUBMITTED = "submitted", "ثبت‌شده"
    AWAITING_PAYMENT = "awaiting_payment", "در انتظار پرداخت"
    AWAITING_VERIFICATION = "awaiting_verification", "در انتظار تأیید پرداخت"
    IN_PROGRESS = "in_progress", "در حال تهیه"
    DELIVERED = "delivered", "تحویل‌شده"
    REVISION_REQUESTED = "revision_requested", "در انتظار اصلاح"
    CLOSED = "closed", "بسته‌شده"
    CANCELLED = "cancelled", "لغوشده"


# Statuses after which nothing more happens to a request.
TERMINAL_STATUSES = (RequestStatus.CLOSED, RequestStatus.CANCELLED)

# Statuses that occupy one of the "max concurrent requests" slots. Note that
# AWAITING_PAYMENT only counts while its payment deadline has not expired.
CAPACITY_STATUSES = (
    RequestStatus.AWAITING_PAYMENT,
    RequestStatus.AWAITING_VERIFICATION,
    RequestStatus.IN_PROGRESS,
    RequestStatus.REVISION_REQUESTED,
)


class RequestOrigin(models.TextChoices):
    NEW = "new", "درخواست جدید"
    RENEWAL = "renewal", "تمدید"


class RefundState(models.TextChoices):
    NONE = "none", "بدون بازپرداخت"
    PENDING = "pending", "در انتظار بازپرداخت"
    COMPLETED = "completed", "بازپرداخت‌شده"


class ActorRole(models.TextChoices):
    CUSTOMER = "customer", "مشتری"
    ADMIN = "admin", "ادمین"
    SYSTEM = "system", "سیستم"


class AttachmentKind(models.TextChoices):
    BODY_PHOTO = "body_photo", "عکس بدن"
    BLOOD_TEST = "blood_test", "آزمایش خون"


class ReceiptStatus(models.TextChoices):
    PENDING = "pending", "در انتظار بررسی"
    APPROVED = "approved", "تأیید‌شده"
    REJECTED = "rejected", "ردشده"


class NotificationStatus(models.TextChoices):
    PENDING = "pending", "در صف ارسال"
    SENT = "sent", "ارسال‌شده"
    FAILED = "failed", "ناموفق"


class VersionStatus(models.TextChoices):
    DRAFT = "draft", "پیش‌نویس"
    PUBLISHED = "published", "منتشرشده"


class Sex(models.TextChoices):
    MALE = "male", "مرد"
    FEMALE = "female", "زن"


class TrainingExperience(models.TextChoices):
    BEGINNER = "beginner", "مبتدی (کمتر از ۶ ماه)"
    INTERMEDIATE = "intermediate", "متوسط (۶ ماه تا ۲ سال)"
    ADVANCED = "advanced", "پیشرفته (بیش از ۲ سال)"


class Goal(models.TextChoices):
    FAT_LOSS = "fat_loss", "کاهش چربی"
    MUSCLE_GAIN = "muscle_gain", "افزایش حجم عضلانی"
    RECOMP = "recomposition", "ترکیب بدنی (کاهش چربی و افزایش عضله)"
    STRENGTH = "strength", "افزایش قدرت"
    GENERAL_FITNESS = "general_fitness", "تناسب اندام و سلامت عمومی"
    OTHER = "other", "سایر"


class LineKind(models.TextChoices):
    SUPPLEMENT = "supplement", "مکمل"
    DRUG = "drug", "دارو"


class SupplementTiming(models.TextChoices):
    MORNING = "morning", "صبح (ناشتا)"
    WITH_MEAL = "with_meal", "همراه غذا"
    PRE_WORKOUT = "pre_workout", "قبل از تمرین"
    POST_WORKOUT = "post_workout", "بعد از تمرین"
    BEFORE_BED = "before_bed", "قبل از خواب"
    OTHER = "other", "سایر"
