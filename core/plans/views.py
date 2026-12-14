"""Customer-facing views: pricing, new request, my requests, request detail."""

from accounts.models import Profile
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView

from plans.files import private_file_response
from plans.forms import (
    ClientProfileForm,
    ContinueToPaymentForm,
    ReceiptForm,
    RequestForm,
    RevisionRequestForm,
)
from plans.models import (
    ActorRole,
    AttachmentKind,
    ClientProfile,
    PlanPrice,
    PlanRequest,
    PaymentReceipt,
    PlanRequestAttachment,
    PlanSettings,
    ReceiptStatus,
    RequestOrigin,
    RequestStatus,
    VersionStatus,
)
from plans.pdf import PdfUnavailable, ensure_pdf
from plans.presentation import published_versions, version_context
from plans.services import capacity, payments
from plans.services import requests as request_service
from plans.services.exceptions import (
    InvalidRequest,
    TransitionBlocked,
    TransitionNotAllowed,
)
from plans.services.state_machine import transition

CANCELLABLE = (RequestStatus.SUBMITTED, RequestStatus.AWAITING_PAYMENT)
VIEW_ATTACHMENT_PERM = "plans.view_planrequestattachment"
VIEW_RECEIPT_PERMS = ("plans.view_paymentreceipt", "plans.verify_payment")


class AccountContextMixin(LoginRequiredMixin):
    """Login required; adds the account ``profile`` the dashboard sidebar needs."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["profile"] = Profile.objects.filter(user=self.request.user).first()
        return context


def _user_requests(request):
    """Every customer-side query on requests goes through here (rule 7)."""
    return PlanRequest.objects.filter(user=request.user)


def revision_availability(req, now):
    """``(allowed, reason)`` for the customer's free revision (T8 re-checks it)."""
    if req.status != RequestStatus.DELIVERED:
        return False, ""
    if req.valid_until is None or now > req.valid_until:
        return False, "مدت اعتبار برنامه به پایان رسیده است و دیگر امکان درخواست اصلاح نیست."
    if req.free_revisions_used >= (req.free_revisions_allowed or 0):
        return False, "حق اصلاح رایگان شما استفاده شده است."
    return True, ""


def _plan_context(req, now):
    """Delivered plan content, revision and renewal data for the detail page."""
    context = {"has_plans": False, "can_revise": False, "revision_reason": "", "can_renew": False}
    if req.status != RequestStatus.CANCELLED:
        versions = published_versions(req)
        if versions:
            latest = versions[0]
            context.update(
                has_plans=True,
                latest_version=latest,
                older_versions=versions[1:],
                **{f"plan_{k}": v for k, v in version_context(latest, allow_cart=True).items()},
            )
    context["can_revise"], context["revision_reason"] = revision_availability(req, now)
    context["revision_form"] = RevisionRequestForm()
    context["revision_in_progress"] = req.status == RequestStatus.REVISION_REQUESTED
    if req.status in request_service.RENEWABLE_STATUSES:
        types, price = request_service.renewal_price(req)
        open_renewal = req.renewals.exclude(
            status__in=[RequestStatus.CLOSED, RequestStatus.CANCELLED]
        ).first()
        context.update(
            can_renew=bool(types) and open_renewal is None,
            renewal_total=price,
            renewal_types=types,
            open_renewal=open_renewal,
        )
    return context


class PricingView(TemplateView):
    """Public page: what is offered, prices and terms."""

    template_name = "plans/pricing.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["prices"] = [
            p for p in PlanPrice.objects.filter(is_active=True, base_price__gt=0)
        ]
        context["plan_settings"] = PlanSettings.load()
        context["capacity_full"] = capacity.is_full()
        return context


class RequestCreateView(AccountContextMixin, TemplateView):
    """Fitness profile + plan selection + optional uploads in one page."""

    template_name = "plans/request_form.html"

    def _profile_instance(self):
        return ClientProfile.objects.filter(user=self.request.user).first()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("profile_form", ClientProfileForm(instance=self._profile_instance()))
        context.setdefault("request_form", RequestForm())
        context["capacity_full"] = capacity.is_full()
        context["plan_settings"] = PlanSettings.load()
        context["account_complete"] = request_service.account_profile_complete(self.request.user)
        return context

    def create_plan_request(self, request, profile, plan_types, uploads):
        """Hook: subclasses (renewal) add origin/parent. Runs inside ``atomic``."""
        return request_service.create_request_with_uploads(
            request.user, plan_types, profile=profile, uploads=uploads
        )

    def post(self, request, *args, **kwargs):
        profile_form = ClientProfileForm(request.POST, instance=self._profile_instance())
        request_form = RequestForm(request.POST, request.FILES)
        if not (profile_form.is_valid() & request_form.is_valid()):
            return self.render_to_response(
                self.get_context_data(profile_form=profile_form, request_form=request_form)
            )

        uploads = [
            (AttachmentKind.BODY_PHOTO, f) for f in request_form.cleaned_data["body_photos"]
        ] + [(AttachmentKind.BLOOD_TEST, f) for f in request_form.cleaned_data["blood_tests"]]
        try:
            with transaction.atomic():
                profile = profile_form.save(commit=False)
                profile.user = request.user
                profile.save()
                plan_request = self.create_plan_request(
                    request, profile, request_form.cleaned_data["plan_types"], uploads
                )
        except InvalidRequest as exc:
            for message in exc.messages:
                request_form.add_error(None, message)
            return self.render_to_response(
                self.get_context_data(profile_form=profile_form, request_form=request_form)
            )

        messages.success(request, "درخواست شما ثبت شد. برای ادامه، مراحل پرداخت را شروع کنید.")
        if plan_request.profile_snapshot.get("minor_with_supplement"):
            messages.warning(
                request,
                "چون سن شما کمتر از ۱۸ سال است، درخواست شما با حساسیت بیشتری بررسی می‌شود.",
            )
        return redirect("plans:request_detail", pk=plan_request.pk)


class RenewRequestView(RequestCreateView):
    """Renewal / new request based on a delivered or closed one.

    The form is prefilled from the saved fitness profile and the old plan types.
    The price is always the full CURRENT price of each plan.
    """

    def _load_old(self):
        old = _user_requests(self.request).filter(pk=self.kwargs["pk"]).first()
        self.old = old
        return old

    def _blocked_response(self, old):
        try:
            request_service.check_renewable(old)
        except InvalidRequest as exc:
            for message in exc.messages:
                messages.error(self.request, message)
            return redirect("plans:request_detail", pk=old.pk)
        return None

    def get(self, request, *args, **kwargs):
        old = self._load_old()
        if old is None:
            raise Http404
        return self._blocked_response(old) or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        old = self._load_old()
        if old is None:
            return not_found_response(request)
        return self._blocked_response(old) or super().post(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        types, price = request_service.renewal_price(self.old)
        kwargs.setdefault("request_form", RequestForm(initial={"plan_types": types}))
        context = super().get_context_data(**kwargs)
        context["renewal_of"] = self.old
        context["renewal_total"] = price
        return context

    def create_plan_request(self, request, profile, plan_types, uploads):
        request_service.check_renewable(self.old, lock=True)
        return request_service.create_request_with_uploads(
            request.user,
            plan_types,
            profile=profile,
            uploads=uploads,
            origin=RequestOrigin.RENEWAL,
            parent=self.old,
        )


class MyRequestsView(AccountContextMixin, ListView):
    template_name = "plans/my_requests.html"
    context_object_name = "plan_requests"
    paginate_by = 10

    def get_queryset(self):
        return _user_requests(self.request).prefetch_related("items")


class RequestDetailView(AccountContextMixin, DetailView):
    template_name = "plans/request_detail.html"
    context_object_name = "plan_request"

    def get_queryset(self):
        return _user_requests(self.request).prefetch_related("items")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        req = self.object
        context["attachments"] = req.attachments.filter(purged_at__isnull=True)
        context["history"] = req.status_logs.exclude(from_status="")
        context["can_continue"] = req.status == RequestStatus.SUBMITTED
        context["can_cancel"] = req.status in CANCELLABLE
        context["continue_form"] = ContinueToPaymentForm()
        context["account_complete"] = request_service.account_profile_complete(self.request.user)
        context["capacity_full"] = capacity.is_full()
        plan_settings = PlanSettings.load()
        context["plan_settings"] = plan_settings
        now = timezone.now()
        awaiting = req.status == RequestStatus.AWAITING_PAYMENT
        expired = req.payment_expired(now)
        # The card number is only revealed after the capacity gate (T1), and only
        # while the payment window is open.
        context["payment_open"] = awaiting and not expired and plan_settings.payment_configured
        context["show_payment_info"] = context["payment_open"]
        context["payment_expired"] = awaiting and expired
        context["receipt_form"] = ReceiptForm()
        receipts = list(req.receipts.all())
        context["receipts"] = receipts
        context["pending_receipt"] = next(
            (r for r in receipts if r.status == ReceiptStatus.PENDING), None
        )
        context["last_rejected_receipt"] = (
            next((r for r in receipts if r.status == ReceiptStatus.REJECTED), None)
            if awaiting
            else None
        )
        context["snapshot"] = req.profile_snapshot or {}
        context.update(_plan_context(req, now))
        return context


def not_found_response(request):
    """A real 404 for POST requests.

    The project's ``Custom404View`` (handler404) only implements GET, so raising
    ``Http404`` while handling a POST would be turned into a 405. Rule 7 says
    "someone else's request returns 404", so POST views answer directly.
    """
    return render(request, "website/404.html", status=404)


class _OwnedRequestPostView(LoginRequiredMixin, View):
    """Base for POST-only actions on one of the user's own requests (else 404)."""

    http_method_names = ["post"]

    def post(self, request, pk):
        plan_request = _user_requests(request).filter(pk=pk).first()
        if plan_request is None:
            return not_found_response(request)
        return self.handle(request, plan_request)

    def handle(self, request, plan_request):  # pragma: no cover - interface
        raise NotImplementedError


class ContinueToPaymentView(_OwnedRequestPostView):
    """T1: lock price/terms, pass the capacity gate, reveal payment instructions."""

    def handle(self, request, plan_request):
        form = ContinueToPaymentForm(request.POST)
        if not form.is_valid():
            for error in form.errors.get("accept_terms", []):
                messages.error(request, error)
            return redirect("plans:request_detail", pk=plan_request.pk)
        try:
            transition(
                plan_request,
                RequestStatus.AWAITING_PAYMENT,
                actor=request.user,
                actor_role=ActorRole.CUSTOMER,
                accept_terms=True,
            )
        except TransitionBlocked as exc:
            for message in exc.messages:
                messages.error(request, message)
        except TransitionNotAllowed:
            messages.info(request, "این درخواست دیگر قابل ادامه نیست.")
        else:
            messages.success(
                request, "اطلاعات پرداخت برای شما نمایش داده شد. مهلت پرداخت را در نظر داشته باشید."
            )
        return redirect("plans:request_detail", pk=plan_request.pk)


class ReceiptUploadView(_OwnedRequestPostView):
    """T3: the customer uploads a payment receipt while the payment window is open."""

    def handle(self, request, plan_request):
        form = ReceiptForm(request.POST, request.FILES)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect("plans:request_detail", pk=plan_request.pk)
        try:
            payments.submit_receipt(
                plan_request,
                user=request.user,
                image=form.cleaned_data["image"],
                tracking_code=form.cleaned_data["tracking_code"],
            )
        except (InvalidRequest, TransitionBlocked) as exc:
            for message in exc.messages:
                messages.error(request, message)
        except TransitionNotAllowed:
            messages.info(request, "برای این درخواست در حال حاضر پرداختی انتظار نمی‌رود.")
        else:
            messages.success(
                request, "رسید پرداخت ثبت شد و پس از بررسی، نتیجه به شما اطلاع داده می‌شود."
            )
        return redirect("plans:request_detail", pk=plan_request.pk)


class CancelRequestView(_OwnedRequestPostView):
    """T2 / T4: cancel before paying. After payment customers cannot cancel."""

    def handle(self, request, plan_request):
        try:
            transition(
                plan_request,
                RequestStatus.CANCELLED,
                actor=request.user,
                actor_role=ActorRole.CUSTOMER,
                note="لغو توسط مشتری",
            )
        except (TransitionNotAllowed, TransitionBlocked):
            messages.error(request, "این درخواست قابل لغو نیست. برای لغو با پشتیبانی تماس بگیرید.")
        else:
            messages.success(request, "درخواست شما لغو شد.")
        return redirect("plans:request_detail", pk=plan_request.pk)


class RevisionRequestView(_OwnedRequestPostView):
    """T8: the customer asks for their one free revision of a delivered plan."""

    def handle(self, request, plan_request):
        form = RevisionRequestForm(request.POST)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect("plans:request_detail", pk=plan_request.pk)
        try:
            transition(
                plan_request,
                RequestStatus.REVISION_REQUESTED,
                actor=request.user,
                actor_role=ActorRole.CUSTOMER,
                message=form.cleaned_data["message"],
            )
        except TransitionBlocked as exc:
            for message in exc.messages:
                messages.error(request, message)
        except TransitionNotAllowed:
            messages.error(request, "برای این درخواست در حال حاضر نمی‌توان اصلاح خواست.")
        else:
            messages.success(
                request, "درخواست اصلاح شما ثبت شد و پس از اعمال تغییرات، نسخه‌ی جدید برای شما نمایش داده می‌شود."
            )
        return redirect("plans:request_detail", pk=plan_request.pk)


def _delivered_version_or_404(request, pk, number):
    """A published version of the user's own, non-cancelled request, else 404."""
    plan_request = get_object_or_404(_user_requests(request), pk=pk)
    if plan_request.status == RequestStatus.CANCELLED:
        raise Http404
    version = get_object_or_404(
        plan_request.versions.filter(status=VersionStatus.PUBLISHED), number=number
    )
    return plan_request, version


class VersionDetailView(AccountContextMixin, TemplateView):
    """One published version. Older versions are read-only (no purchase buttons)."""

    template_name = "plans/version_detail.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        plan_request, version = _delivered_version_or_404(
            self.request, self.kwargs["pk"], self.kwargs["number"]
        )
        latest = published_versions(plan_request)[0]
        is_latest = latest.pk == version.pk
        context["plan_request"] = plan_request
        context["is_latest"] = is_latest
        context["latest_version"] = latest
        context.update(
            {f"plan_{k}": v for k, v in version_context(version, allow_cart=is_latest).items()}
        )
        return context


VIEW_VERSION_PERM = "plans.view_planversion"


class VersionPdfView(LoginRequiredMixin, View):
    """PDF of a published version (generated once, cached in private storage).

    Allowed for the owner, or for staff with ``plans.view_planversion``. Everyone
    else gets a 404. Drafts never have a PDF.
    """

    http_method_names = ["get"]

    def get(self, request, pk, number):
        is_staff_viewer = request.user.has_perm(VIEW_VERSION_PERM)
        if is_staff_viewer:
            plan_request = get_object_or_404(PlanRequest, pk=pk)
            version = get_object_or_404(
                plan_request.versions.filter(status=VersionStatus.PUBLISHED), number=number
            )
        else:
            plan_request, version = _delivered_version_or_404(request, pk, number)
        try:
            version = ensure_pdf(version)
        except PdfUnavailable:
            if is_staff_viewer and plan_request.user_id != request.user.pk:
                return HttpResponse("تهیه‌ی فایل PDF اکنون ممکن نیست.", status=503, content_type="text/plain; charset=utf-8")
            messages.error(request, "تهیه‌ی فایل PDF اکنون ممکن نیست. لطفاً بعداً دوباره تلاش کنید.")
            return redirect("plans:request_detail", pk=plan_request.pk)
        return private_file_response(
            version.pdf_file,
            filename=f"plan-{plan_request.request_number}-v{version.number}.pdf",
            download=True,
        )


class AttachmentFileView(LoginRequiredMixin, View):
    """Access-controlled file download: the owner, or staff allowed to view attachments."""

    http_method_names = ["get"]

    def get(self, request, pk, attachment_pk):
        queryset = PlanRequestAttachment.objects.filter(
            pk=attachment_pk, request_id=pk, purged_at__isnull=True
        )
        if not request.user.has_perm(VIEW_ATTACHMENT_PERM):
            queryset = queryset.filter(request__user=request.user)
        attachment = get_object_or_404(queryset)
        extension = attachment.file.name.rsplit(".", 1)[-1] if "." in attachment.file.name else "bin"
        return private_file_response(
            attachment.file, filename=f"attachment-{attachment.pk}.{extension}"
        )


class ReceiptFileView(LoginRequiredMixin, View):
    """Receipt image: the owner, or staff who may review payments."""

    http_method_names = ["get"]

    def get(self, request, pk, receipt_pk):
        queryset = PaymentReceipt.objects.filter(pk=receipt_pk, request_id=pk)
        if not any(request.user.has_perm(p) for p in VIEW_RECEIPT_PERMS):
            queryset = queryset.filter(request__user=request.user)
        receipt = get_object_or_404(queryset)
        extension = receipt.image.name.rsplit(".", 1)[-1] if "." in receipt.image.name else "bin"
        return private_file_response(receipt.image, filename=f"receipt-{receipt.pk}.{extension}")
