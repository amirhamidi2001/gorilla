from admin_panel.forms import AdminLoginForm
from admin_panel.services import get_client_ip, log_admin_action
from django.contrib import messages
from django.contrib.auth import login, logout
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 15 * 60


def _rate_limit_key(request, email):
    ip = get_client_ip(request) or "unknown"
    return f"admin_login_attempts:{ip}:{email.lower().strip()}"


class AdminLoginView(View):
    """
    Dedicated login endpoint for the admin panel, separate from the public
    site login (accounts:login). Only email/password accounts with
    is_staff=True can pass; rate limited per (IP, email) pair to slow down
    brute-force / credential-stuffing attempts.
    """

    template_name = "admin_panel/login.html"

    def get(self, request):
        if request.user.is_authenticated and request.user.is_staff:
            return redirect("admin_panel:dashboard")
        return render(request, self.template_name, {"form": AdminLoginForm()})

    def post(self, request):
        email = request.POST.get("email", "")
        key = _rate_limit_key(request, email)
        attempts = cache.get(key, 0)

        if attempts >= MAX_ATTEMPTS:
            messages.error(
                request,
                "به دلیل تلاش‌های ناموفق مکرر، امکان ورود موقتاً مسدود شده است. لطفاً چند دقیقه دیگر تلاش کنید.",
            )
            log_admin_action(
                request,
                action="login_failure",
                description=f"ورود مسدود شد (rate limit) برای {email}",
            )
            return render(request, self.template_name, {"form": AdminLoginForm()})

        form = AdminLoginForm(request.POST, request=request)
        if form.is_valid():
            cache.delete(key)
            user = form.get_user()
            login(request, user)
            log_admin_action(
                request,
                action="login_success",
                obj=user,
                description="ورود موفق به پنل مدیریت",
            )

            next_url = request.POST.get("next") or request.GET.get("next")
            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirect("admin_panel:dashboard")

        cache.set(key, attempts + 1, timeout=LOCKOUT_SECONDS)
        log_admin_action(
            request,
            action="login_failure",
            description=f"تلاش ورود ناموفق برای {email}",
        )
        return render(request, self.template_name, {"form": form})


class AdminLogoutView(View):
    def get(self, request):
        return self.post(request)

    def post(self, request):
        if request.user.is_authenticated:
            log_admin_action(request, action="logout", description="خروج از پنل مدیریت")
        logout(request)
        messages.success(request, "با موفقیت از پنل مدیریت خارج شدید.")
        return redirect("admin_panel:login")
