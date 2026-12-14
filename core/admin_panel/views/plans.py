"""Admin panel: plan requests - list, receipt queue, detail, payment review (T5/T6)."""

from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from django.contrib import messages
from django.db.models import Min, Q
from django.shortcuts import redirect
from django.views import View
from django.views.generic import DetailView, ListView
from django.core.exceptions import PermissionDenied
from plans.admin_forms import CancelRequestAdminForm, RefundForm
from plans.forms import PaymentRejectForm
from plans.models import ActorRole, PlanRequest, ReceiptStatus, RefundState, RequestStatus
from plans.services import payments
from plans.services.exceptions import InvalidRequest, TransitionBlocked, TransitionNotAllowed
from plans.services.state_machine import transition
from django.utils import timezone
from plans.views import not_found_response

VIEW_REQUESTS = "plans.view_planrequest"
VERIFY_PAYMENT = "plans.verify_payment"
CANCEL_REQUEST = "plans.cancel_request"
REFUND_REQUEST = "plans.refund_request"
# Requests the coach still owes work on; used for the "overdue" filter and badge.
OVERDUE_FILTER = {"status__in": [RequestStatus.IN_PROGRESS, RequestStatus.REVISION_REQUESTED]}
CANCELLABLE_BY_STAFF = (
    RequestStatus.AWAITING_VERIFICATION,
    RequestStatus.IN_PROGRESS,
    RequestStatus.REVISION_REQUESTED,
    RequestStatus.DELIVERED,  # T12: superuser only
)


class PlanRequestListView(AdminPermissionRequiredMixin, ListView):
    permission_required = VIEW_REQUESTS
    template_name = "admin_panel/plans/request_list.html"
    context_object_name = "plan_requests"
    paginate_by = 25

    def get_queryset(self):
        qs = PlanRequest.objects.select_related("user").prefetch_related("items")
        status = self.request.GET.get("status", "")
        if status in {value for value, _label in RequestStatus.choices}:
            qs = qs.filter(status=status)
        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(
                Q(request_number__icontains=search)
                | Q(user__email__icontains=search)
                | Q(profile_snapshot__full_name__icontains=search)
                | Q(profile_snapshot__phone__icontains=search)
            )
        if self.request.GET.get("overdue") == "1":
            qs = qs.filter(**OVERDUE_FILTER, due_at__lt=timezone.now())
        if self.request.GET.get("refund") == "pending":
            qs = qs.filter(refund_state=RefundState.PENDING)
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["status_choices"] = RequestStatus.choices
        context["current_status"] = self.request.GET.get("status", "")
        context["search"] = self.request.GET.get("q", "")
        context["overdue"] = self.request.GET.get("overdue") == "1"
        context["refund_pending"] = self.request.GET.get("refund") == "pending"
        context["now"] = timezone.now()
        return context


class PlanReceiptQueueView(AdminPermissionRequiredMixin, ListView):
    """Requests waiting for a payment decision, oldest receipt first."""

    permission_required = VERIFY_PAYMENT
    template_name = "admin_panel/plans/receipt_queue.html"
    context_object_name = "plan_requests"
    paginate_by = 25

    def get_queryset(self):
        return (
            PlanRequest.objects.filter(status=RequestStatus.AWAITING_VERIFICATION)
            .select_related("user")
            .prefetch_related("items")
            .annotate(
                receipt_at=Min(
                    "receipts__created_at", filter=Q(receipts__status=ReceiptStatus.PENDING)
                )
            )
            .order_by("receipt_at", "id")
        )


class PlanRequestDetailView(AdminPermissionRequiredMixin, DetailView):
    permission_required = VIEW_REQUESTS
    template_name = "admin_panel/plans/request_detail.html"
    context_object_name = "plan_request"

    def get_queryset(self):
        return PlanRequest.objects.select_related("user").prefetch_related("items")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        req = self.object
        user = self.request.user
        receipts = list(req.receipts.select_related("reviewed_by"))
        pending = next((r for r in receipts if r.status == ReceiptStatus.PENDING), None)
        draft = req.versions.filter(status="draft").order_by("-number").first()
        context.update(
            snapshot=req.profile_snapshot or {},
            receipts=receipts,
            pending_receipt=pending,
            history=req.status_logs.select_related("actor"),
            can_review=(
                req.status == RequestStatus.AWAITING_VERIFICATION
                and pending is not None
                and user.has_perm(VERIFY_PAYMENT)
            ),
            reject_form=PaymentRejectForm(),
            cancel_form=CancelRequestAdminForm(),
            refund_form=RefundForm(),
            can_cancel=(
                user.has_perm(CANCEL_REQUEST)
                and (
                    req.status in CANCELLABLE_BY_STAFF[:3]
                    or (req.status == RequestStatus.DELIVERED and user.is_superuser)
                )
            ),
            can_refund=(
                user.has_perm(REFUND_REQUEST)
                and req.status == RequestStatus.CANCELLED
                and req.refund_state == RefundState.PENDING
            ),
            draft=draft,
            can_edit=(
                draft is not None
                and req.status in OVERDUE_FILTER["status__in"]
                and user.has_perm("plans.change_planversion")
            ),
            can_view_versions=user.has_perm("plans.view_planversion") and req.versions.exists(),
            is_overdue=(
                req.status in OVERDUE_FILTER["status__in"]
                and req.due_at is not None
                and req.due_at < timezone.now()
            ),
        )
        if user.has_perm("plans.view_planrequestattachment"):
            context["attachments"] = req.attachments.filter(purged_at__isnull=True)
        return context


class _PlanRequestPostView(AdminPermissionRequiredMixin, View):
    """POST-only admin action on one request (a real 404 for unknown ids)."""

    http_method_names = ["post"]

    def post(self, request, pk):
        plan_request = PlanRequest.objects.filter(pk=pk).first()
        if plan_request is None:
            return not_found_response(request)
        return self.handle(request, plan_request)


class PlanPaymentApproveView(_PlanRequestPostView):
    """T5: payment verified -> work starts."""

    permission_required = VERIFY_PAYMENT

    def handle(self, request, plan_request):
        try:
            payments.approve(plan_request, actor=request.user)
        except (TransitionNotAllowed, TransitionBlocked) as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "پرداخت تأیید شد و تهیه‌ی برنامه آغاز شد.")
            log_admin_action(
                request,
                action="plan_payment_approved",
                obj=plan_request,
                description=f"تأیید پرداخت درخواست {plan_request.request_number}",
            )
        return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)


class PlanPaymentRejectView(_PlanRequestPostView):
    """T6: payment rejected with a mandatory reason; the customer may pay again."""

    permission_required = VERIFY_PAYMENT

    def handle(self, request, plan_request):
        form = PaymentRejectForm(request.POST)
        if not form.is_valid():
            for error in form.errors.get("reason", []):
                messages.error(request, error)
            return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)
        reason = form.cleaned_data["reason"]
        try:
            payments.reject(plan_request, actor=request.user, reason=reason)
        except (TransitionNotAllowed, TransitionBlocked) as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "پرداخت رد شد و برای مشتری اطلاع‌رسانی می‌شود.")
            log_admin_action(
                request,
                action="plan_payment_rejected",
                obj=plan_request,
                description=f"رد پرداخت درخواست {plan_request.request_number}: {reason}",
            )
        return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)


class PlanRequestCancelView(_PlanRequestPostView):
    """T11 (paid, in progress) / T12 (delivered, superuser only). Reason is mandatory."""

    permission_required = CANCEL_REQUEST

    def handle(self, request, plan_request):
        form = CancelRequestAdminForm(request.POST)
        if not form.is_valid():
            for error in form.errors.get("reason", []):
                messages.error(request, error)
            return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)
        reason = form.cleaned_data["reason"]
        try:
            transition(
                plan_request, RequestStatus.CANCELLED,
                actor=request.user, actor_role=ActorRole.ADMIN, note=reason,
            )
        except (TransitionNotAllowed, TransitionBlocked) as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            if plan_request.refund_state == RefundState.PENDING:
                messages.success(request, "درخواست لغو شد. تمام مبلغ پرداخت‌شده باید به مشتری بازگردانده شود.")
            else:
                messages.success(request, "درخواست لغو شد.")
            log_admin_action(
                request,
                action="plan_request_cancelled",
                obj=plan_request,
                description=f"لغو درخواست {plan_request.request_number}: {reason}",
            )
        return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)


class PlanRefundView(_PlanRequestPostView):
    """Record that the full paid amount was returned (mandatory tracking reference)."""

    permission_required = REFUND_REQUEST

    def handle(self, request, plan_request):
        form = RefundForm(request.POST)
        if not form.is_valid():
            for error in form.errors.get("refund_reference", []):
                messages.error(request, error)
            return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)
        reference = form.cleaned_data["refund_reference"]
        try:
            payments.mark_refunded(plan_request, actor=request.user, refund_reference=reference)
        except (TransitionNotAllowed, TransitionBlocked, InvalidRequest) as exc:
            messages.error(request, " ".join(exc.messages))
        except PermissionDenied:
            messages.error(request, "دسترسی لازم برای ثبت بازپرداخت را ندارید.")
        else:
            messages.success(request, "بازپرداخت ثبت شد.")
            log_admin_action(
                request,
                action="plan_refund_completed",
                obj=plan_request,
                description=f"بازپرداخت کامل درخواست {plan_request.request_number} ثبت شد: {reference}",
            )
        return redirect("admin_panel:plan_request_detail", pk=plan_request.pk)
