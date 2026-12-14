"""Admin panel: exercise library (categories and exercises). Needs ``plans.manage_library``."""

from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView
from plans.admin_forms import ExerciseAdminForm, ExerciseCategoryAdminForm
from plans.models import Exercise, ExerciseCategory

MANAGE_LIBRARY = "plans.manage_library"


class _LibraryMixin(AdminPermissionRequiredMixin):
    permission_required = MANAGE_LIBRARY
    form_template = "admin_panel/plans/form.html"
    # Subclasses: title (Persian), list_url_name.

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = self.page_title
        context["back_url"] = reverse_lazy(self.back_url_name)
        return context


# -- categories ----------------------------------------------------------------------------


class ExerciseCategoryListView(AdminPermissionRequiredMixin, ListView):
    permission_required = MANAGE_LIBRARY
    template_name = "admin_panel/plans/category_list.html"
    context_object_name = "categories"
    paginate_by = 30

    def get_queryset(self):
        return ExerciseCategory.objects.select_related("parent").annotate(
            exercise_count=Count("exercises")
        ).order_by("name")


class ExerciseCategoryCreateView(_LibraryMixin, CreateView):
    model = ExerciseCategory
    form_class = ExerciseCategoryAdminForm
    template_name = _LibraryMixin.form_template
    success_url = reverse_lazy("admin_panel:plan_category_list")
    page_title = "افزودن دسته‌ی حرکات"
    back_url_name = "admin_panel:plan_category_list"

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(self.request, action="create", obj=self.object, description="دسته‌ی حرکات ایجاد شد.")
        messages.success(self.request, "دسته‌ی حرکات با موفقیت ایجاد شد.")
        return response


class ExerciseCategoryUpdateView(_LibraryMixin, UpdateView):
    model = ExerciseCategory
    form_class = ExerciseCategoryAdminForm
    template_name = _LibraryMixin.form_template
    success_url = reverse_lazy("admin_panel:plan_category_list")
    page_title = "ویرایش دسته‌ی حرکات"
    back_url_name = "admin_panel:plan_category_list"

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(self.request, action="update", obj=self.object, description="دسته‌ی حرکات ویرایش شد.")
        messages.success(self.request, "دسته‌ی حرکات با موفقیت به‌روزرسانی شد.")
        return response


class ExerciseCategoryDeleteView(AdminPermissionRequiredMixin, DeleteView):
    permission_required = MANAGE_LIBRARY
    model = ExerciseCategory
    success_url = reverse_lazy("admin_panel:plan_category_list")
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        # Deleting a category would silently delete every exercise inside it.
        if self.object.exercises.exists():
            messages.error(
                request,
                "این دسته هنوز حرکت دارد. ابتدا حرکت‌ها را حذف یا به دسته‌ی دیگری منتقل کنید، یا دسته را غیرفعال کنید.",
            )
            return redirect(self.success_url)
        log_admin_action(request, action="delete", obj=self.object, description="دسته‌ی حرکات حذف شد.")
        messages.success(request, "دسته‌ی حرکات حذف شد.")
        return super().post(request, *args, **kwargs)


# -- exercises ----------------------------------------------------------------------------------


class ExerciseListView(AdminPermissionRequiredMixin, ListView):
    permission_required = MANAGE_LIBRARY
    template_name = "admin_panel/plans/exercise_list.html"
    context_object_name = "exercises"
    paginate_by = 30

    def get_queryset(self):
        qs = Exercise.objects.select_related("category")
        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(instructions__icontains=search))
        category = self.request.GET.get("category", "")
        if category.isdigit():
            qs = qs.filter(category_id=int(category))
        active = self.request.GET.get("active")
        if active in ("0", "1"):
            qs = qs.filter(is_active=active == "1")
        return qs.order_by("category__name", "sort_order", "name")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["categories"] = ExerciseCategory.objects.order_by("name")
        context["query_params"] = self.request.GET.urlencode()
        return context


class ExerciseCreateView(_LibraryMixin, CreateView):
    model = Exercise
    form_class = ExerciseAdminForm
    template_name = _LibraryMixin.form_template
    success_url = reverse_lazy("admin_panel:plan_exercise_list")
    page_title = "افزودن حرکت"
    back_url_name = "admin_panel:plan_exercise_list"

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(self.request, action="create", obj=self.object, description="حرکت جدید ایجاد شد.")
        messages.success(self.request, "حرکت با موفقیت ایجاد شد.")
        return response


class ExerciseUpdateView(_LibraryMixin, UpdateView):
    model = Exercise
    form_class = ExerciseAdminForm
    template_name = _LibraryMixin.form_template
    success_url = reverse_lazy("admin_panel:plan_exercise_list")
    page_title = "ویرایش حرکت"
    back_url_name = "admin_panel:plan_exercise_list"

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(self.request, action="update", obj=self.object, description="حرکت ویرایش شد.")
        messages.success(self.request, "حرکت با موفقیت به‌روزرسانی شد.")
        return response


class ExerciseDeleteView(AdminPermissionRequiredMixin, DeleteView):
    """Plans already written keep the exercise name (the link is set to NULL)."""

    permission_required = MANAGE_LIBRARY
    model = Exercise
    success_url = reverse_lazy("admin_panel:plan_exercise_list")
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_admin_action(request, action="delete", obj=self.object, description="حرکت حذف شد.")
        messages.success(request, "حرکت حذف شد.")
        return super().post(request, *args, **kwargs)
