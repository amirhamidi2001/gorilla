"""
Service layer for the admin panel.

Keeps business rules (order status transitions, role changes, comment
moderation, ...) out of views/templates so they are enforced exactly once
and are easy to unit test.
"""

from django.core.exceptions import PermissionDenied, ValidationError


def get_client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def log_admin_action(request, action, obj=None, description="", model_name=""):
    """
    Write one AuditLog row. Never raises - a logging failure must not break
    the admin action it is describing.
    """
    from admin_panel.models import AuditLog

    try:
        user = getattr(request, "user", None)
        if user is not None and not user.is_authenticated:
            user = None

        AuditLog.objects.create(
            user=user,
            action=action,
            model_name=model_name
            or (obj.__class__.__name__ if obj is not None else ""),
            object_id=str(getattr(obj, "pk", "")) if obj is not None else "",
            object_repr=str(obj)[:255] if obj is not None else "",
            description=description,
            ip_address=get_client_ip(request) if request is not None else None,
        )
    except Exception:  # pragma: no cover - logging must never crash a request
        pass


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

ORDER_TRANSITIONS = {
    "pending": {"payment_verified", "cancelled"},
    "payment_verified": {"processing", "cancelled"},
    "processing": {"shipped", "cancelled"},
    "shipped": {"delivered"},
    "delivered": set(),
    "cancelled": set(),
}


def change_order_status(request, order, new_status):
    """
    Move an order to ``new_status`` if the transition is allowed.

    Regular staff can only follow ``ORDER_TRANSITIONS``. Superusers may
    force any transition (e.g. correcting a mistake), which is itself
    logged so the override is traceable.
    """
    if not request.user.has_perm("order.change_order_status"):
        raise PermissionDenied("شما اجازه تغییر وضعیت سفارش را ندارید.")

    valid_statuses = {choice for choice, _ in order.ORDER_STATUS_CHOICES}
    if new_status not in valid_statuses:
        raise ValidationError("وضعیت انتخاب‌شده معتبر نیست.")

    old_status = order.status
    if new_status == old_status:
        return order

    allowed_next = ORDER_TRANSITIONS.get(old_status, set())
    if new_status not in allowed_next and not request.user.is_superuser:
        raise ValidationError(
            "این تغییر وضعیت مجاز نیست. مسیر مجاز سفارش را رعایت کنید."
        )

    order.status = new_status
    order.save(update_fields=["status", "updated_date"])

    log_admin_action(
        request,
        action="status_change",
        obj=order,
        description=f"وضعیت سفارش از «{old_status}» به «{new_status}» تغییر یافت.",
    )
    return order


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


def set_user_active(request, target_user, is_active):
    """Activate/deactivate a user, protecting the acting user and superusers."""
    if not request.user.has_perm("accounts.change_user"):
        raise PermissionDenied("شما اجازه تغییر وضعیت کاربران را ندارید.")

    if target_user.pk == request.user.pk and not is_active:
        raise PermissionDenied("شما نمی‌توانید حساب خودتان را غیرفعال کنید.")

    if target_user.is_superuser and not request.user.is_superuser:
        raise PermissionDenied(
            "فقط مدیر ارشد می‌تواند وضعیت مدیر ارشد دیگر را تغییر دهد."
        )

    target_user.is_active = is_active
    target_user.save(update_fields=["is_active"])

    log_admin_action(
        request,
        action="activate" if is_active else "deactivate",
        obj=target_user,
        description=f"وضعیت فعال بودن کاربر به {is_active} تغییر یافت.",
    )
    return target_user


def set_user_groups(request, target_user, group_ids):
    """
    Replace a target user's group (role) membership.

    Hard security rule: nobody except an existing superuser may grant
    superuser/staff-elevating roles, and this function never touches the
    ``is_superuser``/``is_staff`` flags themselves - those are only ever
    changed through :func:`set_user_superuser`, which is superuser-only.
    """
    if not request.user.has_perm("accounts.change_user"):
        raise PermissionDenied("شما اجازه تغییر نقش کاربران را ندارید.")

    if target_user.is_superuser and not request.user.is_superuser:
        raise PermissionDenied(
            "فقط مدیر ارشد می‌تواند نقش مدیر ارشد دیگر را تغییر دهد."
        )

    from django.contrib.auth.models import Group

    groups = list(Group.objects.filter(id__in=group_ids))
    target_user.groups.set(groups)

    log_admin_action(
        request,
        action="role_change",
        obj=target_user,
        description=f"نقش‌های کاربر به [{', '.join(g.name for g in groups)}] تغییر یافت.",
    )
    return target_user


def set_user_superuser(request, target_user, make_superuser):
    """
    The one and only place `is_superuser` may be toggled from the admin UI.

    Only an existing superuser may call this. A superuser can never
    demote themselves, and the last remaining superuser can never be
    demoted by anyone - this prevents the panel from locking everyone out
    of superuser-only surfaces (role management, audit log, Django admin).
    """
    from accounts.models import User

    if not request.user.is_superuser:
        raise PermissionDenied("فقط مدیر ارشد می‌تواند دسترسی مدیر ارشد را تغییر دهد.")

    if target_user.pk == request.user.pk:
        raise PermissionDenied("شما نمی‌توانید سطح دسترسی خودتان را تغییر دهید.")

    if not make_superuser:
        remaining = (
            User.objects.filter(is_superuser=True).exclude(pk=target_user.pk).count()
        )
        if remaining == 0:
            raise PermissionDenied("حذف دسترسی آخرین مدیر ارشد سیستم مجاز نیست.")

    target_user.is_superuser = make_superuser
    target_user.is_staff = target_user.is_staff or make_superuser
    target_user.save(update_fields=["is_superuser", "is_staff"])

    log_admin_action(
        request,
        action="role_change",
        obj=target_user,
        description=f"دسترسی مدیر ارشد به {make_superuser} تغییر یافت.",
    )
    return target_user


def delete_user_account(request, target_user):
    """Delete a user, protecting the acting user and the last superuser."""
    if (
        not request.user.has_perm("accounts.delete_user")
        and not request.user.is_superuser
    ):
        raise PermissionDenied("شما اجازه حذف کاربر را ندارید.")

    from accounts.models import User

    if target_user.pk == request.user.pk:
        raise PermissionDenied("شما نمی‌توانید حساب خودتان را حذف کنید.")

    if target_user.is_superuser:
        remaining = (
            User.objects.filter(is_superuser=True).exclude(pk=target_user.pk).count()
        )
        if remaining == 0:
            raise PermissionDenied("حذف آخرین مدیر ارشد سیستم مجاز نیست.")
        if not request.user.is_superuser:
            raise PermissionDenied("فقط مدیر ارشد می‌تواند مدیر ارشد دیگر را حذف کند.")

    description = f"کاربر {target_user.email} حذف شد."
    log_admin_action(request, action="delete", obj=target_user, description=description)
    target_user.delete()


# ---------------------------------------------------------------------------
# Blog moderation
# ---------------------------------------------------------------------------


def set_comment_approved(request, comment, approved):
    if not request.user.has_perm("blog.approve_comment"):
        raise PermissionDenied("شما اجازه تأیید یا رد نظرات را ندارید.")

    comment.approved = approved
    comment.save(update_fields=["approved"])

    log_admin_action(
        request,
        action="update",
        obj=comment,
        description=f"نظر {'تأیید' if approved else 'رد'} شد.",
    )
    return comment


def set_post_status(request, post, published):
    if not request.user.has_perm("blog.publish_article"):
        raise PermissionDenied("شما اجازه انتشار مقاله را ندارید.")

    from django.utils import timezone

    post.status = published
    if published and not post.published_at:
        post.published_at = timezone.now()
    post.save(update_fields=["status", "published_at"])

    log_admin_action(
        request,
        action="update",
        obj=post,
        description=f"وضعیت انتشار مقاله به {published} تغییر یافت.",
    )
    return post
