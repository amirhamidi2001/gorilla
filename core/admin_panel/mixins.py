from admin_panel.services import log_admin_action
from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse


class AdminAccessMixin(AccessMixin):
    """
    Single source of truth for admin panel access control.

    Every admin panel view should mix this in (directly or through one of
    the aliases below). Behaviour, checked in order:

    1. Anonymous -> redirect to the dedicated admin login (never the public
       site login, never a bare 403 that leaks whether the page exists).
    2. Authenticated but not staff -> 403.
    3. ``superuser_required = True`` and user is not a superuser -> 403.
    4. ``permission_required`` set (str or iterable of str) and the user is
       missing any of them -> 403.

    Every denial is written to the audit log so repeated probing is
    visible. This mixin only decides *whether* a request may reach the
    view - it never assumes the reverse (i.e. the absence of a permission
    check elsewhere is not "safe by default").
    """

    permission_required = None
    superuser_required = False

    def get_permission_required(self):
        if self.permission_required is None:
            return ()
        if isinstance(self.permission_required, str):
            return (self.permission_required,)
        return tuple(self.permission_required)

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{reverse('admin_panel:login')}?next={request.path}")

        if not request.user.is_staff:
            log_admin_action(
                request,
                action="permission_denied",
                description=f"دسترسی غیرمجاز (staff نیست) به {request.path}",
            )
            raise PermissionDenied("شما اجازه دسترسی به پنل مدیریت را ندارید.")

        if self.superuser_required and not request.user.is_superuser:
            log_admin_action(
                request,
                action="permission_denied",
                description=f"تلاش برای دسترسی سطح مدیر ارشد به {request.path}",
            )
            raise PermissionDenied("این بخش فقط برای مدیر ارشد قابل دسترسی است.")

        required = self.get_permission_required()
        if required and not request.user.has_perms(required):
            log_admin_action(
                request,
                action="permission_denied",
                description=f"عدم دسترسی به [{', '.join(required)}] برای {request.path}",
            )
            raise PermissionDenied("شما دسترسی لازم برای این عملیات را ندارید.")

        return super().dispatch(request, *args, **kwargs)


class AdminLoginRequiredMixin(AdminAccessMixin):
    """Just requires an authenticated staff user - no extra permission."""


class AdminPermissionRequiredMixin(AdminAccessMixin):
    """Requires an authenticated staff user with the given permission(s)."""


class SuperuserRequiredMixin(AdminAccessMixin):
    """Requires an authenticated superuser."""

    superuser_required = True
