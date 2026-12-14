def admin_context(request):
    """
    Adds permission-aware notification counts + basic profile info to every
    admin_panel template. Only runs its queries for staff users, and each
    count is only computed if the user actually has permission to see that
    resource - a user without order permissions should not learn "there are
    3 pending orders" just because the badge renders on every page.
    """
    if not request.path.startswith("/management/"):
        return {}

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.is_staff:
        return {}

    notifications = []

    if user.has_perm("order.view_order"):
        from order.models import Order

        pending = Order.objects.filter(status="pending").count()
        if pending:
            notifications.append(
                {
                    "text": f"{pending} سفارش در انتظار بررسی",
                    "url": "admin_panel:order_list",
                }
            )

    if user.has_perm("plans.verify_payment"):
        from plans.models import PlanRequest

        awaiting = PlanRequest.objects.filter(status="awaiting_verification").count()
        if awaiting:
            notifications.append(
                {
                    "text": f"{awaiting} رسید پرداخت برنامه در انتظار بررسی",
                    "url": "admin_panel:plan_receipt_queue",
                }
            )

    if user.has_perm("plans.view_planrequest"):
        from django.utils import timezone
        from plans.models import PlanRequest

        overdue = PlanRequest.objects.filter(
            status__in=["in_progress", "revision_requested"], due_at__lt=timezone.now()
        ).count()
        if overdue:
            notifications.append(
                {
                    "text": f"{overdue} درخواست برنامه از موعد تحویل گذشته است",
                    "url": "admin_panel:plan_request_list",
                }
            )

    if user.has_perm("blog.approve_comment"):
        from blog.models import Comment

        pending_comments = Comment.objects.filter(approved=False).count()
        if pending_comments:
            notifications.append(
                {
                    "text": f"{pending_comments} کامنت در انتظار تأیید",
                    "url": "admin_panel:comment_list",
                }
            )

    if user.has_perm("shop.manage_inventory"):
        from django.conf import settings as dj_settings
        from shop.models import Product

        threshold = getattr(dj_settings, "LOW_STOCK_THRESHOLD", 5)
        out_of_stock = Product.objects.filter(stock=0).count()
        if out_of_stock:
            notifications.append(
                {
                    "text": f"{out_of_stock} محصول ناموجود",
                    "url": "admin_panel:product_list",
                }
            )

    if user.has_perm("website.view_contact"):
        from website.models import Contact

        unread = Contact.objects.filter(is_read=False).count()
        if unread:
            notifications.append(
                {"text": f"{unread} پیام تماس جدید", "url": "admin_panel:contact_list"}
            )

    return {
        "admin_notifications": notifications,
        "admin_notifications_count": len(notifications),
    }
