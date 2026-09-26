from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """
    Read-only by design: no admin panel view or Django-admin action should
    ever be able to alter or remove an audit trail entry.
    """

    list_display = (
        "created_at",
        "user",
        "action",
        "model_name",
        "object_repr",
        "ip_address",
    )
    list_filter = ("action", "model_name")
    search_fields = ("object_repr", "description", "user__email", "ip_address")
    readonly_fields = [f.name for f in AuditLog._meta.fields]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
