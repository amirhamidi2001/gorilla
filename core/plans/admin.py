from django.contrib import admin

from .models import (
    ClientProfile,
    Exercise,
    ExerciseCategory,
    NutritionDay,
    NutritionMeal,
    NutritionPlan,
    PaymentReceipt,
    PlanHoliday,
    PlanNotification,
    PlanPrice,
    PlanRequest,
    PlanRequestAttachment,
    PlanRequestItem,
    PlanSettings,
    PlanStatusLog,
    PlanVersion,
    SupplementLine,
    SupplementPlan,
    TrainingDay,
    TrainingDayExercise,
    TrainingPlan,
)

# NOTE: private files (attachments, receipts, PDFs) have no URL, and Django's admin
# renders FileFields as links/widgets that need one. Those fields are therefore
# excluded here and only the stored file name is shown.


class ReadOnlyAdmin(admin.ModelAdmin):
    """View-only admin: no add / change / delete."""

    list_per_page = 25

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlanSettings)
class PlanSettingsAdmin(admin.ModelAdmin):
    readonly_fields = ["updated_at"]

    def has_add_permission(self, request):
        return not PlanSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlanPrice)
class PlanPriceAdmin(admin.ModelAdmin):
    list_display = ["title", "plan_type", "base_price", "is_active"]
    list_editable = ["base_price", "is_active"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlanHoliday)
class PlanHolidayAdmin(admin.ModelAdmin):
    list_display = ["date", "title"]
    search_fields = ["title"]
    date_hierarchy = "date"


@admin.register(ClientProfile)
class ClientProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "sex", "height_cm", "weight_kg", "goal", "updated_at"]
    list_filter = ["sex", "goal", "training_experience"]
    search_fields = ["user__email", "user__username"]
    readonly_fields = ["created_at", "updated_at"]
    list_per_page = 25

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user")


class PlanRequestItemInline(admin.TabularInline):
    model = PlanRequestItem
    extra = 0
    can_delete = False
    readonly_fields = ["plan_type", "unit_price"]

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(PlanRequest)
class PlanRequestAdmin(ReadOnlyAdmin):
    """Requests change only through the state machine, never in this admin."""

    list_display = [
        "request_number",
        "user",
        "status",
        "total_price",
        "refund_state",
        "created_at",
    ]
    list_filter = ["status", "origin", "refund_state", "delivered_late"]
    search_fields = ["request_number", "user__email", "user__username"]
    date_hierarchy = "created_at"
    inlines = [PlanRequestItemInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user")


@admin.register(PlanRequestItem)
class PlanRequestItemAdmin(ReadOnlyAdmin):
    list_display = ["request", "plan_type", "unit_price"]
    list_filter = ["plan_type"]


@admin.register(PlanRequestAttachment)
class PlanRequestAttachmentAdmin(ReadOnlyAdmin):
    list_display = ["request", "kind", "original_name", "size", "uploaded_at", "purged_at"]
    list_filter = ["kind"]
    exclude = ["file"]
    readonly_fields = ["stored_name"]

    @admin.display(description="نام ذخیره‌شده")
    def stored_name(self, obj):
        return obj.file.name or "—"


@admin.register(PaymentReceipt)
class PaymentReceiptAdmin(ReadOnlyAdmin):
    list_display = ["request", "expected_amount", "status", "tracking_code", "created_at"]
    list_filter = ["status"]
    search_fields = ["request__request_number", "tracking_code"]
    exclude = ["image"]
    readonly_fields = ["stored_name"]

    @admin.display(description="نام ذخیره‌شده")
    def stored_name(self, obj):
        return obj.image.name or "—"


@admin.register(PlanStatusLog)
class PlanStatusLogAdmin(ReadOnlyAdmin):
    list_display = [
        "request",
        "from_status",
        "to_status",
        "actor_role",
        "actor",
        "is_forced",
        "created_at",
    ]
    list_filter = ["to_status", "actor_role", "is_forced"]
    search_fields = ["request__request_number", "note"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("request", "actor")


@admin.register(PlanNotification)
class PlanNotificationAdmin(ReadOnlyAdmin):
    list_display = ["request", "event", "to_email", "status", "attempts", "created_at"]
    list_filter = ["status", "event"]
    search_fields = ["request__request_number", "to_email", "subject"]


@admin.register(PlanVersion)
class PlanVersionAdmin(admin.ModelAdmin):
    list_display = ["request", "number", "status", "published_at"]
    list_filter = ["status"]
    exclude = ["pdf_file"]
    readonly_fields = ["request", "number", "created_at", "published_at", "published_by", "stored_pdf"]
    list_per_page = 25

    @admin.display(description="فایل PDF")
    def stored_pdf(self, obj):
        return obj.pdf_file.name or "—"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False if obj is not None and obj.is_published else super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


class LockedContentAdmin(admin.ModelAdmin):
    """Content of a published version is shown but cannot be edited or deleted."""

    list_per_page = 25

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_locked():
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_locked():
            return False
        return super().has_delete_permission(request, obj)


@admin.register(TrainingPlan)
class TrainingPlanAdmin(LockedContentAdmin):
    list_display = ["version", "days_count"]


@admin.register(TrainingDay)
class TrainingDayAdmin(LockedContentAdmin):
    list_display = ["plan", "day_number", "title"]


@admin.register(TrainingDayExercise)
class TrainingDayExerciseAdmin(LockedContentAdmin):
    list_display = ["day", "order", "exercise_name", "sets", "reps"]


@admin.register(NutritionPlan)
class NutritionPlanAdmin(LockedContentAdmin):
    list_display = ["version"]


@admin.register(NutritionDay)
class NutritionDayAdmin(LockedContentAdmin):
    list_display = ["plan", "order", "label"]


@admin.register(NutritionMeal)
class NutritionMealAdmin(LockedContentAdmin):
    list_display = ["day", "order", "title", "time_note"]


@admin.register(SupplementPlan)
class SupplementPlanAdmin(LockedContentAdmin):
    list_display = ["version"]


@admin.register(SupplementLine)
class SupplementLineAdmin(LockedContentAdmin):
    list_display = ["plan", "order", "kind", "name", "dose"]
    list_filter = ["kind"]
    search_fields = ["name"]
    raw_id_fields = ["product"]


@admin.register(ExerciseCategory)
class ExerciseCategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "parent", "is_active", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["name"]
    readonly_fields = ["created_at", "updated_at"]
    list_per_page = 25


@admin.register(Exercise)
class ExerciseAdmin(admin.ModelAdmin):
    list_display = ["name", "category", "is_active", "sort_order"]
    list_filter = ["is_active", "category"]
    search_fields = ["name"]
    readonly_fields = ["created_at", "updated_at"]
    list_per_page = 25

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("category")
