from accounts.models import User
from admin_panel import services
from admin_panel.forms import UserRoleForm
from admin_panel.mixins import AdminPermissionRequiredMixin, SuperuserRequiredMixin
from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import DetailView, ListView, View
from order.models import Order


class UserListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "accounts.view_user"
    model = User
    template_name = "admin_panel/accounts/user_list.html"
    context_object_name = "users"
    paginate_by = 25

    def get_queryset(self):
        qs = User.objects.select_related("user_profile").order_by("-created_date")

        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(
                Q(email__icontains=search)
                | Q(user_profile__first_name__icontains=search)
                | Q(user_profile__last_name__icontains=search)
                | Q(user_profile__phone_number__icontains=search)
            )

        status = self.request.GET.get("status")
        if status == "active":
            qs = qs.filter(is_active=True)
        elif status == "inactive":
            qs = qs.filter(is_active=False)

        role = self.request.GET.get("role")
        if role == "staff":
            qs = qs.filter(is_staff=True)
        elif role == "superuser":
            qs = qs.filter(is_superuser=True)
        elif role == "customer":
            qs = qs.filter(is_staff=False)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["query_params"] = self.request.GET.urlencode()
        context["search"] = self.request.GET.get("q", "")
        return context


class UserDetailView(AdminPermissionRequiredMixin, DetailView):
    permission_required = "accounts.view_user"
    model = User
    template_name = "admin_panel/accounts/user_detail.html"
    context_object_name = "target_user"

    def get_queryset(self):
        return User.objects.select_related("user_profile")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        target = self.object
        context["orders"] = Order.objects.filter(user=target).order_by("-created_date")[
            :10
        ]
        context["role_form"] = UserRoleForm(initial={"groups": target.groups.all()})
        context["all_groups"] = Group.objects.all().order_by("name")
        return context


class UserToggleActiveView(AdminPermissionRequiredMixin, View):
    permission_required = "accounts.change_user"

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        try:
            services.set_user_active(request, target, not target.is_active)
            messages.success(request, "وضعیت کاربر با موفقیت به‌روزرسانی شد.")
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        return redirect("admin_panel:user_detail", pk=pk)


class UserUpdateRolesView(AdminPermissionRequiredMixin, View):
    permission_required = "accounts.change_user"

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        form = UserRoleForm(request.POST)
        if form.is_valid():
            try:
                services.set_user_groups(
                    request, target, [g.pk for g in form.cleaned_data["groups"]]
                )
                messages.success(request, "نقش‌های کاربر با موفقیت به‌روزرسانی شد.")
            except PermissionDenied as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, "اطلاعات ارسال‌شده نامعتبر است.")
        return redirect("admin_panel:user_detail", pk=pk)


class UserToggleSuperuserView(SuperuserRequiredMixin, View):
    """Superuser-only: grant/revoke superuser status. See services.set_user_superuser."""

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        try:
            services.set_user_superuser(request, target, not target.is_superuser)
            messages.success(request, "دسترسی مدیر ارشد با موفقیت به‌روزرسانی شد.")
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        return redirect("admin_panel:user_detail", pk=pk)


class UserDeleteView(AdminPermissionRequiredMixin, View):
    permission_required = "accounts.delete_user"

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        try:
            services.delete_user_account(request, target)
            messages.success(request, "کاربر با موفقیت حذف شد.")
            return redirect("admin_panel:user_list")
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, str(exc))
            return redirect("admin_panel:user_detail", pk=pk)
