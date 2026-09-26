from accounts.forms import CustomPasswordChangeForm
from admin_panel.mixins import AdminLoginRequiredMixin, SuperuserRequiredMixin
from admin_panel.models import AuditLog
from admin_panel.services import log_admin_action
from django.conf import settings as dj_settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import FormView, ListView


class SettingsView(AdminLoginRequiredMixin, FormView):
    """
    Own-account security settings + (superuser only) a read-only snapshot of
    the non-secret parts of the deployment configuration. Reuses the site's
    existing CustomPasswordChangeForm instead of re-implementing password
    change logic.
    """

    template_name = "admin_panel/settings_app/settings.html"
    form_class = CustomPasswordChangeForm
    success_url = reverse_lazy("admin_panel:settings")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.save()
        update_session_auth_hash(self.request, form.user)
        log_admin_action(
            self.request,
            action="password_change",
            description="رمز عبور کاربر تغییر یافت.",
        )
        messages.success(self.request, "رمز عبور با موفقیت تغییر یافت.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_superuser:
            context["deployment_info"] = {
                "DEBUG": dj_settings.DEBUG,
                "ALLOWED_HOSTS": dj_settings.ALLOWED_HOSTS,
                "TIME_ZONE": dj_settings.TIME_ZONE,
                "LOW_STOCK_THRESHOLD": getattr(dj_settings, "LOW_STOCK_THRESHOLD", 5),
            }
        return context


class AuditLogListView(SuperuserRequiredMixin, ListView):
    """Read-only. There is intentionally no create/update/delete view for AuditLog."""

    model = AuditLog
    template_name = "admin_panel/settings_app/audit_log.html"
    context_object_name = "logs"
    paginate_by = 40

    def get_queryset(self):
        qs = AuditLog.objects.select_related("user").order_by("-created_at")
        action = self.request.GET.get("action")
        if action:
            qs = qs.filter(action=action)
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["action_choices"] = AuditLog.ACTION_CHOICES
        return context
