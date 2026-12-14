from datetime import timedelta

from accounts.models import User
from admin_panel.mixins import AdminLoginRequiredMixin
from blog.models import Comment, Post
from django.conf import settings
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.views.generic import TemplateView
from order.models import Order
from shop.models import Product
from website.models import Contact


class DashboardView(AdminLoginRequiredMixin, TemplateView):
    """
    Landing page of the admin panel. Every card the user does NOT have
    permission to see is simply omitted rather than shown with fake/zero
    data, and each section is computed with a single aggregate query
    (Count/Sum/annotate) instead of looping over querysets in Python.
    """

    template_name = "admin_panel/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        now = timezone.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        if user.has_perm("accounts.view_user"):
            week_ago = now - timedelta(days=7)
            user_stats = User.objects.aggregate(
                total=Count("id"),
                new_this_week=Count("id", filter=Q(created_date__gte=week_ago)),
                active=Count("id", filter=Q(is_active=True)),
            )
            context["user_stats"] = user_stats

        if user.has_perm("order.view_order"):
            order_stats = Order.objects.aggregate(
                total=Count("id"),
                pending=Count("id", filter=Q(status="pending")),
                processing=Count("id", filter=Q(status="processing")),
                delivered=Count("id", filter=Q(status="delivered")),
                cancelled=Count("id", filter=Q(status="cancelled")),
            )
            sales_stats = Order.objects.exclude(status="cancelled").aggregate(
                today=Sum("total", filter=Q(created_date__gte=today_start)),
                this_month=Sum("total", filter=Q(created_date__gte=month_start)),
                total=Sum("total"),
            )
            context["order_stats"] = order_stats
            context["sales_stats"] = sales_stats
            context["recent_orders"] = Order.objects.select_related("user").order_by(
                "-created_date"
            )[:6]

        if user.has_perm("plans.view_planrequest"):
            from plans.models import PlanRequest, PlanSettings
            from plans.services import capacity

            plan_counts = PlanRequest.objects.aggregate(
                awaiting_verification=Count("id", filter=Q(status="awaiting_verification")),
                in_progress=Count("id", filter=Q(status="in_progress")),
                revision_requested=Count("id", filter=Q(status="revision_requested")),
            )
            plan_counts["slots_used"] = capacity.used_slots(now)
            plan_counts["slots_max"] = PlanSettings.load().max_concurrent
            context["plan_stats"] = plan_counts

        if user.has_perm("shop.view_product"):
            threshold = getattr(settings, "LOW_STOCK_THRESHOLD", 5)
            product_stats = Product.objects.aggregate(
                total=Count("id"),
                active=Count("id", filter=Q(available=True)),
                out_of_stock=Count("id", filter=Q(stock=0)),
                low_stock=Count("id", filter=Q(stock__gt=0, stock__lte=threshold)),
            )
            context["product_stats"] = product_stats

        if user.has_perm("blog.view_post"):
            content_stats = Post.objects.aggregate(
                total=Count("id"),
                published=Count("id", filter=Q(status=True)),
            )
            content_stats["pending_comments"] = Comment.objects.filter(
                approved=False
            ).count()
            context["content_stats"] = content_stats

        if user.has_perm("website.view_contact"):
            context["unread_contacts"] = Contact.objects.filter(is_read=False).count()

        return context
