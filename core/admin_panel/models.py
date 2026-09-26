from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """
    Immutable record of sensitive actions performed inside the admin panel.

    Rows are only ever created by ``admin_panel.services.log_admin_action`` -
    there is intentionally no update/delete path exposed anywhere in the
    admin UI, and normal staff permissions do not grant access to change
    or delete existing rows (see admin_panel.permissions).
    """

    ACTION_CHOICES = (
        ("create", "ایجاد"),
        ("update", "ویرایش"),
        ("delete", "حذف"),
        ("status_change", "تغییر وضعیت"),
        ("role_change", "تغییر نقش"),
        ("activate", "فعال‌سازی"),
        ("deactivate", "غیرفعال‌سازی"),
        ("login_success", "ورود موفق"),
        ("login_failure", "ورود ناموفق"),
        ("logout", "خروج"),
        ("permission_denied", "عدم دسترسی"),
        ("password_change", "تغییر رمز عبور"),
        ("settings_change", "تغییر تنظیمات"),
        ("other", "سایر"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admin_audit_logs",
        verbose_name="کاربر",
    )
    action = models.CharField(
        max_length=32, choices=ACTION_CHOICES, verbose_name="عملیات"
    )
    model_name = models.CharField(max_length=100, blank=True, verbose_name="مدل")
    object_id = models.CharField(max_length=100, blank=True, verbose_name="شناسه رکورد")
    object_repr = models.CharField(
        max_length=255, blank=True, verbose_name="عنوان رکورد"
    )
    description = models.TextField(blank=True, verbose_name="توضیحات")
    ip_address = models.GenericIPAddressField(
        null=True, blank=True, verbose_name="آدرس IP"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="زمان")

    class Meta:
        verbose_name = "لاگ فعالیت"
        verbose_name_plural = "لاگ فعالیت‌ها"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"]),
            models.Index(fields=["model_name", "object_id"]),
        ]

    def __str__(self):
        who = self.user.email if self.user else "ناشناس"
        return f"{who} - {self.get_action_display()} - {self.object_repr}"
