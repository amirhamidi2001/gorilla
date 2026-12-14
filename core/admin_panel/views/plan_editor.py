"""Admin panel: plan content editor, copy tool, delivery (T7/T9) and version history.

Rules enforced here (server side, whatever the browser sends):

* Only the request's current ``draft`` version is ever edited - the client never
  names a version. Published versions are read-only.
* Only ``in_progress`` / ``revision_requested`` requests are editable.
* Every POST locks the request row first, so a save cannot interleave with delivery.
* Every tab/day is saved by its own POST using single-level inline formsets.
"""

from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.views import View
from plans.editor_forms import (
    MAX_NUTRITION_DAYS,
    CopyConfirmForm,
    CopySourceForm,
    NutritionDayForm,
    NutritionMealFormSet,
    NutritionPlanForm,
    SupplementLineFormSet,
    SupplementPlanForm,
    TrainingDayForm,
    TrainingExerciseFormSet,
    TrainingPlanForm,
)
from plans.models import (
    ActorRole,
    NutritionDay,
    NutritionPlan,
    PlanRequest,
    PlanType,
    PlanVersion,
    PublishedVersionImmutable,
    RequestStatus,
    SupplementPlan,
    TrainingPlan,
    VersionStatus,
)
from plans.services import completeness, copying, versions
from plans.services.exceptions import (
    InvalidRequest,
    TransitionBlocked,
    TransitionNotAllowed,
)
from plans.services.state_machine import transition
from plans.views import not_found_response

CHANGE_VERSION = "plans.change_planversion"
VIEW_VERSION = "plans.view_planversion"
EDITABLE_STATUSES = (RequestStatus.IN_PROGRESS, RequestStatus.REVISION_REQUESTED)
TAB_LABELS = {
    PlanType.TRAINING: "برنامه تمرینی",
    PlanType.NUTRITION: "برنامه غذایی",
    PlanType.SUPPLEMENT: "مکمل و دارو",
}
PLAN_MODELS = {
    PlanType.TRAINING: ("training_plan", TrainingPlan),
    PlanType.NUTRITION: ("nutrition_plan", NutritionPlan),
    PlanType.SUPPLEMENT: ("supplement_plan", SupplementPlan),
}


class EditorUnavailable(Exception):
    """The request has no editable draft right now."""


def get_editable_draft(req):
    """The request's open draft, or ``EditorUnavailable`` with a Persian reason."""
    if req.status in (RequestStatus.DELIVERED, RequestStatus.CLOSED):
        raise EditorUnavailable(
            "برنامه‌ی تحویل‌شده فقط‌خواندنی است؛ برای اصلاح، مشتری باید درخواست اصلاح ثبت کند."
        )
    if req.status not in EDITABLE_STATUSES:
        raise EditorUnavailable("این درخواست در وضعیتی نیست که بتوان برنامه‌اش را ویرایش کرد.")
    draft = versions.current_draft(req)
    if draft is None:
        raise EditorUnavailable("پیش‌نویسی برای ویرایش وجود ندارد؛ نسخه‌های منتشرشده فقط‌خواندنی‌اند.")
    return draft


def _plan(draft, plan_type):
    """The plan row of ``plan_type`` in ``draft`` (created empty if it is missing)."""
    attr, model = PLAN_MODELS[plan_type]
    try:
        return getattr(draft, attr)
    except ObjectDoesNotExist:
        kwargs = {"days_count": versions.DEFAULT_TRAINING_DAYS} if plan_type == PlanType.TRAINING else {}
        plan = model.objects.create(version=draft, **kwargs)
        if plan_type == PlanType.TRAINING:
            versions.ensure_training_days(plan)
        return plan


def _ordered_types(req):
    return list(req.items.values_list("plan_type", flat=True))


def editor_url(req, tab=None, **params):
    url = reverse("admin_panel:plan_editor", args=[req.pk])
    query = {"tab": tab, **params} if tab else {}
    if query:
        url += "?" + "&".join(f"{k}={v}" for k, v in query.items() if v is not None)
    return url


def _detail_redirect(req):
    return redirect("admin_panel:plan_request_detail", pk=req.pk)


# -- rendering --------------------------------------------------------------------------------------


class EditorRenderMixin:
    template_name = "admin_panel/plans/editor.html"

    def render_editor(self, request, req, draft, *, tab=None, day=None, bound=None):
        bound = bound or {}
        types = _ordered_types(req)
        tab = tab if tab in types else types[0]
        problems = completeness.check_version(draft)
        per_tab = {t: completeness.CHECKERS[PlanType(t)](draft) for t in types}
        context = {
            "plan_request": req,
            "draft": draft,
            "tab": tab,
            "tabs": [
                {
                    "key": t,
                    "label": TAB_LABELS[PlanType(t)],
                    "url": editor_url(req, t),
                    "complete": not per_tab[t],
                }
                for t in types
            ],
            "problems": problems,
            "can_deliver": not problems,
            "revision_note": draft.revision_note,
            "page_title": f"ویرایش برنامه — {req.request_number}",
        }
        plan = _plan(draft, PlanType(tab))
        if tab == PlanType.TRAINING:
            context.update(self._training(plan, day, bound))
        elif tab == PlanType.NUTRITION:
            context.update(self._nutrition(plan, day, bound))
        else:
            context.update(self._supplement(plan, bound))
        return TemplateResponse(request, self.template_name, context)

    def _training(self, plan, day, bound):
        if plan.days.count() < plan.days_count:
            versions.ensure_training_days(plan)  # a fresh draft starts without day rows
        days = list(plan.days.prefetch_related("exercises").order_by("day_number"))
        try:
            number = int(day) if day is not None else (days[0].day_number if days else None)
        except (TypeError, ValueError):
            number = days[0].day_number if days else None
        selected = next((d for d in days if d.day_number == number), days[0] if days else None)
        formset = bound.get("formset")
        if selected is not None and formset is None:
            count = selected.exercises.count()
            formset = TrainingExerciseFormSet(
                instance=selected, prefix="exercises",
                initial=[{"order": count + 1}, {"order": count + 2}],
            )
        return {
            "plan": plan,
            "plan_form": bound.get("plan_form") or TrainingPlanForm(instance=plan),
            "training_days": [{"obj": d, "has_exercises": bool(d.exercises.all())} for d in days],
            "selected_day": selected,
            "day_form": bound.get("day_form") or (TrainingDayForm(instance=selected, prefix="day") if selected else None),
            "formset": formset,
        }

    def _nutrition(self, plan, day, bound):
        days = list(plan.days.prefetch_related("meals").order_by("order", "id"))
        selected = None
        if day is not None and str(day).isdigit():
            selected = next((d for d in days if d.pk == int(day)), None)
        selected = selected or (days[0] if days else None)
        formset = bound.get("formset")
        if selected is not None and formset is None:
            count = selected.meals.count()
            formset = NutritionMealFormSet(
                instance=selected, prefix="meals",
                initial=[{"order": count + 1}, {"order": count + 2}],
            )
        return {
            "plan": plan,
            "plan_form": bound.get("plan_form") or NutritionPlanForm(instance=plan),
            "nutrition_days": [{"obj": d, "has_meals": bool(d.meals.all())} for d in days],
            "selected_day": selected,
            "day_form": bound.get("day_form") or (NutritionDayForm(instance=selected, prefix="day") if selected else None),
            "formset": formset,
            "new_day_form": bound.get("new_day_form") or NutritionDayForm(prefix="newday", initial={"order": len(days) + 1}),
            "can_add_day": len(days) < MAX_NUTRITION_DAYS,
        }

    def _supplement(self, plan, bound):
        count = plan.lines.count()
        formset = bound.get("formset") or SupplementLineFormSet(
            instance=plan, prefix="lines",
            initial=[{"order": count + 1}, {"order": count + 2}],
        )
        return {
            "plan": plan,
            "plan_form": bound.get("plan_form") or SupplementPlanForm(instance=plan, prefix="plan"),
            "formset": formset,
        }


class _EditorGetView(AdminPermissionRequiredMixin, EditorRenderMixin, View):
    permission_required = CHANGE_VERSION
    http_method_names = ["get"]

    def get(self, request, pk):
        req = get_object_or_404(PlanRequest.objects.select_related("user"), pk=pk)
        try:
            draft = get_editable_draft(req)
        except EditorUnavailable as exc:
            messages.error(request, str(exc))
            return _detail_redirect(req)
        return self.render_editor(
            request, req, draft, tab=request.GET.get("tab"), day=request.GET.get("day")
        )


PlanEditorView = _EditorGetView


class _EditorPostView(AdminPermissionRequiredMixin, EditorRenderMixin, View):
    """POST-only editor action: lock the request, find the draft, then ``handle``."""

    permission_required = CHANGE_VERSION
    http_method_names = ["post"]
    tab = None
    tab_label = ""

    def post(self, request, pk, **kwargs):
        try:
            with transaction.atomic():
                req = PlanRequest.objects.select_for_update().select_related("user").filter(pk=pk).first()
                if req is None:
                    return not_found_response(request)
                try:
                    draft = get_editable_draft(req)
                except EditorUnavailable as exc:
                    messages.error(request, str(exc))
                    return _detail_redirect(req)
                return self.handle(request, req, draft, **kwargs)
        except PublishedVersionImmutable:
            messages.error(request, "نسخه‌ی منتشرشده قابل ویرایش نیست.")
            return redirect("admin_panel:plan_request_detail", pk=pk)

    def handle(self, request, req, draft, **kwargs):  # pragma: no cover - interface
        raise NotImplementedError

    def saved(self, request, req, draft, *, what, tab, **params):
        messages.success(request, f"{what} ذخیره شد.")
        log_admin_action(
            request,
            action="plan_content_saved",
            obj=req,
            description=f"ذخیره‌ی {what} (نسخه {draft.number}) درخواست {req.request_number}",
        )
        return redirect(editor_url(req, tab, **params))


# -- training ------------------------------------------------------------------------------------------


class TrainingPlanSaveView(_EditorPostView):
    def handle(self, request, req, draft):
        plan = _plan(draft, PlanType.TRAINING)
        form = TrainingPlanForm(request.POST, instance=plan)
        if form.is_valid():
            try:
                with transaction.atomic():
                    form.save()
                    versions.ensure_training_days(plan)
            except InvalidRequest as exc:
                form.add_error("days_count", exc.message)
            else:
                return self.saved(request, req, draft, what="مشخصات کلی برنامه تمرینی", tab=PlanType.TRAINING)
        return self.render_editor(request, req, draft, tab=PlanType.TRAINING, bound={"plan_form": form})


class TrainingDaySaveView(_EditorPostView):
    def handle(self, request, req, draft, day_number):
        plan = _plan(draft, PlanType.TRAINING)
        day = plan.days.filter(day_number=day_number).first()
        if day is None:
            return not_found_response(request)
        day_form = TrainingDayForm(request.POST, instance=day, prefix="day")
        formset = TrainingExerciseFormSet(request.POST, instance=day, prefix="exercises")
        if day_form.is_valid() and formset.is_valid():
            day_form.save()
            formset.save()
            return self.saved(
                request, req, draft, what=f"روز {day_number} برنامه تمرینی",
                tab=PlanType.TRAINING, day=day_number,
            )
        return self.render_editor(
            request, req, draft, tab=PlanType.TRAINING, day=day_number,
            bound={"day_form": day_form, "formset": formset},
        )


# -- nutrition --------------------------------------------------------------------------------------------


class NutritionPlanSaveView(_EditorPostView):
    def handle(self, request, req, draft):
        plan = _plan(draft, PlanType.NUTRITION)
        form = NutritionPlanForm(request.POST, instance=plan)
        if form.is_valid():
            form.save()
            return self.saved(request, req, draft, what="مشخصات کلی برنامه غذایی", tab=PlanType.NUTRITION)
        return self.render_editor(request, req, draft, tab=PlanType.NUTRITION, bound={"plan_form": form})


class NutritionDayAddView(_EditorPostView):
    def handle(self, request, req, draft):
        plan = _plan(draft, PlanType.NUTRITION)
        count = plan.days.count()
        form = NutritionDayForm(request.POST, prefix="newday")
        if count >= MAX_NUTRITION_DAYS:
            form.add_error(None, f"حداکثر {MAX_NUTRITION_DAYS} روز قابل افزودن است.")
        elif form.is_valid():
            day = form.save(commit=False)
            day.plan = plan
            day.save()
            return self.saved(request, req, draft, what=f"روز «{day.label}» برنامه غذایی", tab=PlanType.NUTRITION, day=day.pk)
        return self.render_editor(request, req, draft, tab=PlanType.NUTRITION, bound={"new_day_form": form})


class NutritionDaySaveView(_EditorPostView):
    def handle(self, request, req, draft, day_pk):
        plan = _plan(draft, PlanType.NUTRITION)
        day = plan.days.filter(pk=day_pk).first()  # only days of the draft are reachable
        if day is None:
            return not_found_response(request)
        day_form = NutritionDayForm(request.POST, instance=day, prefix="day")
        formset = NutritionMealFormSet(request.POST, instance=day, prefix="meals")
        if day_form.is_valid() and formset.is_valid():
            day_form.save()
            formset.save()
            return self.saved(request, req, draft, what=f"روز «{day.label}» برنامه غذایی", tab=PlanType.NUTRITION, day=day.pk)
        return self.render_editor(
            request, req, draft, tab=PlanType.NUTRITION, day=day.pk,
            bound={"day_form": day_form, "formset": formset},
        )


class NutritionDayDeleteView(_EditorPostView):
    def handle(self, request, req, draft, day_pk):
        plan = _plan(draft, PlanType.NUTRITION)
        day = plan.days.filter(pk=day_pk).first()
        if day is None:
            return not_found_response(request)
        label = day.label
        day.delete()
        return self.saved(request, req, draft, what=f"حذف روز «{label}» برنامه غذایی", tab=PlanType.NUTRITION)


# -- supplements / drugs ----------------------------------------------------------------------------------------


class SupplementSaveView(_EditorPostView):
    def handle(self, request, req, draft):
        plan = _plan(draft, PlanType.SUPPLEMENT)
        plan_form = SupplementPlanForm(request.POST, instance=plan, prefix="plan")
        formset = SupplementLineFormSet(request.POST, instance=plan, prefix="lines")
        if plan_form.is_valid() and formset.is_valid():
            plan_form.save()
            formset.save()
            return self.saved(request, req, draft, what="برنامه مکمل و دارو", tab=PlanType.SUPPLEMENT)
        return self.render_editor(
            request, req, draft, tab=PlanType.SUPPLEMENT,
            bound={"plan_form": plan_form, "formset": formset},
        )


# -- delivery (T7 / T9) --------------------------------------------------------------------------------------------


class PlanDeliverView(_EditorPostView):
    """Runs ``check_version`` and delivers; incomplete drafts are refused with the problem list."""

    def handle(self, request, req, draft):
        problems = completeness.check_version(draft)
        if problems:
            self._report(request, problems)
            return redirect(editor_url(req))
        try:
            transition(req, RequestStatus.DELIVERED, actor=request.user, actor_role=ActorRole.ADMIN)
        except TransitionBlocked as exc:
            self._report(request, exc.messages)
            return redirect(editor_url(req))
        except TransitionNotAllowed as exc:
            messages.error(request, " ".join(exc.messages))
            return _detail_redirect(req)
        messages.success(request, "برنامه تحویل داده شد و برای مشتری اطلاع‌رسانی می‌شود.")
        log_admin_action(
            request,
            action="plan_delivered",
            obj=req,
            description=f"تحویل برنامه‌ی درخواست {req.request_number} (نسخه {draft.number})",
        )
        return _detail_redirect(req)

    @staticmethod
    def _report(request, problems):
        messages.error(request, "برنامه هنوز کامل نیست و تحویل داده نشد:")
        for problem in problems:
            messages.error(request, problem)


# -- copy tool --------------------------------------------------------------------------------------------------------


class PlanCopyView(AdminPermissionRequiredMixin, View):
    """Copy content from an earlier version / another request (confirmation required)."""

    permission_required = CHANGE_VERSION
    http_method_names = ["get", "post"]
    template_name = "admin_panel/plans/editor_copy.html"

    def _respond(self, request, req, draft, **context):
        context.update(plan_request=req, draft=draft, page_title="کپی محتوا از نسخه‌ی دیگر")
        return TemplateResponse(request, self.template_name, context)

    def get(self, request, pk):
        req = get_object_or_404(PlanRequest.objects.select_related("user"), pk=pk)
        try:
            draft = get_editable_draft(req)
        except EditorUnavailable as exc:
            messages.error(request, str(exc))
            return _detail_redirect(req)
        return self._respond(request, req, draft, stage="choose", form=CopySourceForm(target_version=draft))

    def post(self, request, pk):
        try:
            with transaction.atomic():
                req = PlanRequest.objects.select_for_update().select_related("user").filter(pk=pk).first()
                if req is None:
                    return not_found_response(request)
                try:
                    draft = get_editable_draft(req)
                except EditorUnavailable as exc:
                    messages.error(request, str(exc))
                    return _detail_redirect(req)
                if request.POST.get("stage") == "confirm":
                    return self._confirm(request, req, draft)
                return self._preview(request, req, draft)
        except PublishedVersionImmutable:
            messages.error(request, "نسخه‌ی منتشرشده قابل ویرایش نیست.")
            return _detail_redirect(PlanRequest(pk=pk))

    def _preview(self, request, req, draft):
        form = CopySourceForm(request.POST, target_version=draft)
        if not form.is_valid():
            return self._respond(request, req, draft, stage="choose", form=form)
        source = form.cleaned_data["source"]
        return self._respond(request, req, draft, **self._confirm_context(draft, source, req))

    def _confirm_context(self, draft, source, req, confirm_form=None):
        types = copying.common_plan_types(source, req)
        rows = []
        for plan_type in types:
            target_counts = copying.content_counts(draft, plan_type)
            rows.append({
                "key": plan_type,
                "label": TAB_LABELS[PlanType(plan_type)],
                "source": copying.content_counts(source, plan_type),
                "target": target_counts,
                "replaces": bool(target_counts.get("items")),
            })
        return {
            "stage": "confirm",
            "source": source,
            "rows": rows,
            "confirm_form": confirm_form
            or CopyConfirmForm(
                initial={"source_version": source.pk, "plan_types": types},
                choices=[(r["key"], r["label"]) for r in rows],
            ),
        }

    def _confirm(self, request, req, draft):
        try:
            source_pk = int(request.POST.get("source_version", ""))
        except ValueError:
            source_pk = None
        source = PlanVersion.objects.select_related("request").filter(pk=source_pk).first()
        if source is None:
            messages.error(request, "منبع کپی معتبر نیست.")
            return redirect(reverse("admin_panel:plan_editor_copy", args=[req.pk]))
        choices = [(t, TAB_LABELS[PlanType(t)]) for t in copying.common_plan_types(source, req)]
        form = CopyConfirmForm(request.POST, choices=choices)
        if not form.is_valid():
            return self._respond(request, req, draft, **self._confirm_context(draft, source, req, form))
        try:
            copied = copying.replace_plan_content(
                draft, source, form.cleaned_data["plan_types"], include_notes=False
            )
        except InvalidRequest as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect(reverse("admin_panel:plan_editor_copy", args=[req.pk]))
        messages.success(request, "محتوا کپی شد (یادداشت‌های شخصی کپی نمی‌شوند).")
        log_admin_action(
            request,
            action="plan_content_copied",
            obj=req,
            description=(
                f"کپی محتوا از {source.request.request_number} نسخه {source.number} "
                f"به نسخه {draft.number} درخواست {req.request_number}: "
                + "، ".join(TAB_LABELS[PlanType(t)] for t in copied)
            ),
        )
        return redirect(editor_url(req, copied[0]))


# -- version history -------------------------------------------------------------------------------------------------------------


def _version_content(version):
    """Plan rows of a version for the read-only page (None when absent)."""
    content = {}
    for plan_type, (attr, _model) in PLAN_MODELS.items():
        try:
            content[plan_type] = getattr(version, attr)
        except ObjectDoesNotExist:
            content[plan_type] = None
    return content


class PlanVersionListView(AdminPermissionRequiredMixin, View):
    permission_required = VIEW_VERSION
    http_method_names = ["get"]
    template_name = "admin_panel/plans/version_list.html"

    def get(self, request, pk):
        req = get_object_or_404(PlanRequest.objects.select_related("user"), pk=pk)
        context = {
            "plan_request": req,
            "versions": req.versions.select_related("published_by").order_by("-number"),
            "page_title": f"نسخه‌های برنامه — {req.request_number}",
        }
        return TemplateResponse(request, self.template_name, context)


class PlanVersionDetailView(AdminPermissionRequiredMixin, View):
    """Read-only view of any version (draft or published)."""

    permission_required = VIEW_VERSION
    http_method_names = ["get"]
    template_name = "admin_panel/plans/version_detail.html"

    def get(self, request, pk, number):
        req = get_object_or_404(PlanRequest.objects.select_related("user"), pk=pk)
        version = req.versions.select_related("published_by").filter(number=number).first()
        if version is None:
            raise Http404
        content = _version_content(version)
        context = {
            "plan_request": req,
            "version": version,
            "content": content,
            "training": content[PlanType.TRAINING],
            "nutrition": content[PlanType.NUTRITION],
            "supplement": content[PlanType.SUPPLEMENT],
            "is_draft": version.status == VersionStatus.DRAFT,
            "page_title": f"نسخه {version.number} — {req.request_number}",
        }
        return TemplateResponse(request, self.template_name, context)
