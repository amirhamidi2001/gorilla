from admin_panel import services
from admin_panel.forms import OrderStatusForm
from admin_panel.mixins import AdminPermissionRequiredMixin
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import DetailView, ListView, View
from order.models import Order, OrderItem

STATUS_FILTER_MAP = {
    "pending": "pending",
    "payment_verified": "payment_verified",
    "processing": "processing",
    "shipped": "shipped",
    "delivered": "delivered",
    "cancelled": "cancelled",
}


class OrderListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "order.view_order"
    model = Order
    template_name = "admin_panel/order/order_list.html"
    context_object_name = "orders"
    paginate_by = 25

    def get_queryset(self):
        qs = (
            Order.objects.select_related("user")
            .prefetch_related(
                Prefetch("items", queryset=OrderItem.objects.only("id", "order_id"))
            )
            .order_by("-created_date")
        )

        status = self.request.GET.get("status")
        if status in STATUS_FILTER_MAP:
            qs = qs.filter(status=status)

        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(order_number__icontains=search)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["status_choices"] = Order.ORDER_STATUS_CHOICES
        context["current_status"] = self.request.GET.get("status", "")
        context["search"] = self.request.GET.get("q", "")
        return context


class OrderDetailView(AdminPermissionRequiredMixin, DetailView):
    permission_required = "order.view_order"
    model = Order
    template_name = "admin_panel/order/order_detail.html"
    context_object_name = "order"

    def get_queryset(self):
        return Order.objects.select_related("user").prefetch_related(
            Prefetch("items", queryset=OrderItem.objects.select_related("product"))
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["status_form"] = OrderStatusForm(initial={"status": self.object.status})
        return context


class OrderChangeStatusView(AdminPermissionRequiredMixin, View):
    permission_required = "order.change_order_status"

    def post(self, request, pk):
        order = get_object_or_404(Order, pk=pk)
        form = OrderStatusForm(request.POST)
        if form.is_valid():
            try:
                services.change_order_status(
                    request, order, form.cleaned_data["status"]
                )
                messages.success(request, "وضعیت سفارش با موفقیت به‌روزرسانی شد.")
            except (PermissionDenied, ValidationError) as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, "وضعیت انتخاب‌شده نامعتبر است.")
        return redirect("admin_panel:order_detail", pk=pk)
