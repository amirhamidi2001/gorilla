"""Admin panel: plan prices, commercial settings and the holiday calendar."""

from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DeleteView, FormView, ListView, TemplateView
from plans.admin_forms import PlanHolidayForm, PlanPriceFormSet, PlanSettingsForm
from plans.models import PlanHoliday, PlanPrice, PlanSettings


def _fmt_price(value):
    return f"{int(value):,}"


class PlanPriceEditView(AdminPermissionRequiredMixin, TemplateView):
    """Edit the base price (and active flag) of the three plan types.

    Prices only matter for requests that have not passed submitted -> awaiting_payment:
    from that moment a request carries its own frozen copy.
    """

    permission_required = "plans.change_planprice"
    template_name = "admin_panel/plans/price_form.html"
    success_url = reverse_lazy("admin_panel:plan_price_edit")

    def get_formset(self, data=None):
        return PlanPriceFormSet(data, queryset=PlanPrice.objects.order_by("id"))

    def post(self, request, *args, **kwargs):
        before = {p.pk: p for p in PlanPrice.objects.all()}
        formset = self.get_formset(request.POST)
        if not formset.is_valid():
            return self.render_to_response(self.get_context_data(formset=formset))
        changes = []
        for form in formset.forms:
            if not form.has_changed():
                continue
            old = before[form.instance.pk]
            form.save()
            changes.append(
                f"{old.title}: قیمت {_fmt_price(old.base_price)} ← {_fmt_price(form.instance.base_price)}"
                f"، {'فعال' if form.instance.is_active else 'غیرفعال'}"
            )
        if changes:
            log_admin_action(
                request,
                action="plan_prices_updated",
                description="قیمت برنامه‌ها ویرایش شد. " + " | ".join(changes),
            )
            messages.success(request, "قیمت‌ها ذخیره شد. این تغییر فقط روی درخواست‌هایی اثر دارد که هنوز به مرحله‌ی پرداخت نرسیده‌اند.")
        else:
            messages.info(request, "تغییری برای ذخیره وجود نداشت.")
        return redirect(self.success_url)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("formset", self.get_formset())
        context["page_title"] = "قیمت برنامه‌ها"
        return context


class PlanSettingsEditView(AdminPermissionRequiredMixin, FormView):
    permission_required = "plans.change_plansettings"
    template_name = "admin_panel/plans/settings_form.html"
    form_class = PlanSettingsForm
    success_url = reverse_lazy("admin_panel:plan_settings_edit")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = PlanSettings.load()
        return kwargs

    def form_valid(self, form):
        changed = list(form.changed_data)
        card_changed = "payment_card_number" in changed
        form.save()
        if changed:
            labels = [form.fields[name].label or name for name in changed]
            detail = "، ".join(labels)
            if card_changed:
                last4 = form.instance.payment_card_number[-4:] or "—"
                detail += f" (شماره کارت جدید با پایان {last4})"
            log_admin_action(
                self.request,
                action="plan_settings_updated",
                obj=form.instance,
                description=f"تنظیمات برنامه‌ها ویرایش شد: {detail}",
            )
            messages.success(
                self.request,
                "تنظیمات ذخیره شد. درخواست‌هایی که پیش‌تر به مرحله‌ی پرداخت رسیده‌اند با شرایط قبلی خود ادامه می‌دهند.",
            )
        else:
            messages.info(self.request, "تغییری برای ذخیره وجود نداشت.")
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "تنظیمات برنامه‌ها"
        context["back_url"] = reverse("admin_panel:plan_request_list")
        return context


class PlanHolidayListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "plans.view_planholiday"
    model = PlanHoliday
    template_name = "admin_panel/plans/holiday_list.html"
    context_object_name = "holidays"
    paginate_by = 40

    def get_queryset(self):
        return PlanHoliday.objects.order_by("-date")


class PlanHolidayCreateView(AdminPermissionRequiredMixin, CreateView):
    permission_required = "plans.add_planholiday"
    model = PlanHoliday
    form_class = PlanHolidayForm
    template_name = "admin_panel/plans/form.html"
    success_url = reverse_lazy("admin_panel:plan_holiday_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(
            self.request, action="create", obj=self.object,
            description=f"تعطیلی ثبت شد: {self.object.date} {self.object.title}".strip(),
        )
        messages.success(self.request, "تعطیلی ثبت شد و در محاسبه‌ی موعد تحویل درخواست‌های بعدی اعمال می‌شود.")
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "افزودن تعطیلی"
        context["back_url"] = self.success_url
        return context


class PlanHolidayDeleteView(AdminPermissionRequiredMixin, DeleteView):
    permission_required = "plans.delete_planholiday"
    model = PlanHoliday
    success_url = reverse_lazy("admin_panel:plan_holiday_list")
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_admin_action(
            request, action="delete", obj=self.object,
            description=f"تعطیلی حذف شد: {self.object.date} {self.object.title}".strip(),
        )
        messages.success(request, "تعطیلی حذف شد.")
        return super().post(request, *args, **kwargs)
