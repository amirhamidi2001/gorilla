"""Forms of the admin content editor (single-level inline formsets only)."""

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.forms.models import ModelChoiceIterator
from shop.models import Product

from plans.models import (
    Exercise,
    NutritionDay,
    NutritionMeal,
    NutritionPlan,
    PlanType,
    SupplementLine,
    SupplementPlan,
    TrainingDay,
    TrainingDayExercise,
    TrainingPlan,
)
from plans.models.content import MAX_TRAINING_DAYS, MIN_TRAINING_DAYS
from plans.services import copying
from plans.utils.jalali import to_ascii_digits

INPUT = {"class": "form-input"}
SELECT = {"class": "form-select"}
NUM = {"class": "form-input", "dir": "ltr", "inputmode": "numeric", "style": "max-width:90px;"}

MAX_EXERCISES_PER_DAY = 30
MAX_MEALS_PER_DAY = 12
MAX_SUPPLEMENT_LINES = 30
MAX_NUTRITION_DAYS = 6


def _normalise_suffixes(data, suffixes):
    """Copy ``data`` turning Persian digits of fields ending in ``suffixes`` into ASCII."""
    if data is None:
        return data
    data = data.copy()
    for key in list(data.keys()):
        if key.rsplit("-", 1)[-1] in suffixes:
            data[key] = to_ascii_digits(data[key]).strip()
    return data


def _int_field(label, minimum, maximum, required=True, widget_attrs=None):
    return forms.IntegerField(
        label=label,
        min_value=minimum,
        max_value=maximum,
        required=required,
        widget=forms.TextInput(attrs={**NUM, **(widget_attrs or {})}),
        error_messages={
            "invalid": "یک عدد صحیح وارد کنید.",
            "min_value": f"مقدار باید دست‌کم {minimum} باشد.",
            "max_value": f"مقدار نمی‌تواند بیشتر از {maximum} باشد.",
            "required": "این فیلد اجباری است.",
        },
    )


def _textarea(rows=3):
    return forms.Textarea(attrs={**INPUT, "rows": rows})


# -- training ------------------------------------------------------------------------------------


class TrainingPlanForm(forms.ModelForm):
    days_count = _int_field("تعداد روزهای تمرین", MIN_TRAINING_DAYS, MAX_TRAINING_DAYS)

    class Meta:
        model = TrainingPlan
        fields = ["days_count", "general_notes", "progression_notes"]
        widgets = {"general_notes": _textarea(), "progression_notes": _textarea()}

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(_normalise_suffixes(data, {"days_count"}), *args, **kwargs)


class TrainingDayForm(forms.ModelForm):
    class Meta:
        model = TrainingDay
        fields = ["title", "notes"]
        widgets = {"title": forms.TextInput(attrs=INPUT), "notes": _textarea(2)}


class GroupedExerciseIterator(ModelChoiceIterator):
    """Yields library exercises as ``(category name, [choices])`` groups (optgroups)."""

    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        current, label, items = None, "", []
        for exercise in self.queryset:
            if exercise.category_id != current:
                if items:
                    yield (label, items)
                current, label, items = exercise.category_id, exercise.category.name, []
            items.append(self.choice(exercise))
        if items:
            yield (label, items)


class ExerciseChoiceField(forms.ModelChoiceField):
    iterator = GroupedExerciseIterator

    def label_from_instance(self, obj):
        return obj.name


def exercise_queryset(current_pk=None):
    """Active exercises of active categories (the currently chosen one is always kept)."""
    condition = Q(is_active=True, category__is_active=True)
    if current_pk:
        condition |= Q(pk=current_pk)
    return (
        Exercise.objects.filter(condition)
        .select_related("category")
        .order_by("category__name", "sort_order", "name")
    )


class TrainingExerciseForm(forms.ModelForm):
    exercise = ExerciseChoiceField(
        queryset=Exercise.objects.none(),
        required=False,
        empty_label="— انتخاب از کتابخانه —",
        label="حرکت (کتابخانه)",
        widget=forms.Select(attrs=SELECT),
    )
    exercise_name = forms.CharField(
        label="نام حرکت",
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={**INPUT, "placeholder": "یا نام حرکت را بنویسید"}),
        help_text="اگر از کتابخانه انتخاب کنید و خالی بگذارید، نام همان حرکت ثبت می‌شود.",
    )
    sets = _int_field("ست", 1, 50, required=False)
    rest_seconds = _int_field("استراحت (ثانیه)", 0, 3600, required=False)
    order = _int_field("ترتیب", 0, 999)

    class Meta:
        model = TrainingDayExercise
        fields = ["order", "exercise", "exercise_name", "sets", "reps", "rest_seconds", "notes"]
        widgets = {
            "reps": forms.TextInput(attrs={**INPUT, "dir": "ltr", "style": "max-width:110px;"}),
            "notes": forms.TextInput(attrs=INPUT),
        }

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(
            _normalise_suffixes(data, {"sets", "rest_seconds", "order"}), *args, **kwargs
        )
        self.fields["exercise"].queryset = exercise_queryset(self.instance.exercise_id)
        self.fields["reps"].required = False

    def clean(self):
        cleaned = super().clean()
        exercise = cleaned.get("exercise")
        name = (cleaned.get("exercise_name") or "").strip()
        if not exercise and not name:
            raise ValidationError("یک حرکت از کتابخانه انتخاب کنید یا نام حرکت را بنویسید.")
        cleaned["exercise_name"] = name or exercise.name
        return cleaned


TrainingExerciseFormSet = forms.inlineformset_factory(
    TrainingDay,
    TrainingDayExercise,
    form=TrainingExerciseForm,
    extra=2,
    can_delete=True,
    max_num=MAX_EXERCISES_PER_DAY,
    validate_max=True,
)


# -- nutrition --------------------------------------------------------------------------------------


class NutritionPlanForm(forms.ModelForm):
    class Meta:
        model = NutritionPlan
        fields = ["target_note", "hydration_note", "general_notes"]
        widgets = {"target_note": _textarea(), "hydration_note": _textarea(2), "general_notes": _textarea()}


class NutritionDayForm(forms.ModelForm):
    order = _int_field("ترتیب", 0, 99)

    class Meta:
        model = NutritionDay
        fields = ["label", "order"]
        widgets = {"label": forms.TextInput(attrs={**INPUT, "placeholder": "مثلاً روز تمرین"})}
        error_messages = {"label": {"required": "عنوان روز را بنویسید."}}

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(_normalise_suffixes(data, {"order"}), *args, **kwargs)


class NutritionMealForm(forms.ModelForm):
    order = _int_field("ترتیب", 0, 99)

    class Meta:
        model = NutritionMeal
        fields = ["order", "title", "time_note", "content"]
        widgets = {
            "title": forms.TextInput(attrs=INPUT),
            "time_note": forms.TextInput(attrs={**INPUT, "style": "max-width:130px;", "placeholder": "مثلاً ۸:۰۰"}),
            "content": _textarea(3),
        }
        error_messages = {
            "title": {"required": "عنوان وعده را بنویسید."},
            "content": {"required": "محتوای وعده را بنویسید."},
        }

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(_normalise_suffixes(data, {"order"}), *args, **kwargs)


NutritionMealFormSet = forms.inlineformset_factory(
    NutritionDay,
    NutritionMeal,
    form=NutritionMealForm,
    extra=2,
    can_delete=True,
    max_num=MAX_MEALS_PER_DAY,
    validate_max=True,
)


# -- supplements / drugs ---------------------------------------------------------------------------------


class SupplementPlanForm(forms.ModelForm):
    class Meta:
        model = SupplementPlan
        fields = ["general_warnings"]
        widgets = {"general_warnings": _textarea(3)}


class SupplementLineForm(forms.ModelForm):
    product = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        required=False,
        empty_label="— بدون اتصال به فروشگاه —",
        label="محصول فروشگاه (فقط مکمل)",
        widget=forms.Select(attrs=SELECT),
    )
    order = _int_field("ترتیب", 0, 99)

    class Meta:
        model = SupplementLine
        fields = [
            "order", "kind", "name", "product", "dose", "timing", "timing_note",
            "duration", "warning", "notes",
        ]
        widgets = {
            "kind": forms.Select(attrs=SELECT),
            "name": forms.TextInput(attrs=INPUT),
            "dose": forms.TextInput(attrs=INPUT),
            "timing": forms.Select(attrs=SELECT),
            "timing_note": forms.TextInput(attrs=INPUT),
            "duration": forms.TextInput(attrs=INPUT),
            "warning": _textarea(2),
            "notes": _textarea(2),
        }
        error_messages = {
            "name": {"required": "نام را بنویسید."},
            "dose": {"required": "دوز را بنویسید."},
        }

    def __init__(self, data=None, *args, **kwargs):
        super().__init__(_normalise_suffixes(data, {"order"}), *args, **kwargs)
        self.fields["product"].queryset = Product.objects.order_by("name")
        self.fields["product"].label_from_instance = lambda product: product.name
        self.fields["name"].required = False  # may be taken from the chosen product

    def clean(self):
        cleaned = super().clean()
        kind, product = cleaned.get("kind"), cleaned.get("product")
        if kind == "drug" and product is not None:
            self.add_error("product", "دارو نمی‌تواند به محصول فروشگاه متصل شود؛ فقط مکمل‌ها می‌توانند.")
        name = (cleaned.get("name") or "").strip()
        if not name and product is not None and kind != "drug":
            name = product.name
        if not name:
            self.add_error("name", "نام را بنویسید.")
        cleaned["name"] = name
        return cleaned


SupplementLineFormSet = forms.inlineformset_factory(
    SupplementPlan,
    SupplementLine,
    form=SupplementLineForm,
    extra=2,
    can_delete=True,
    max_num=MAX_SUPPLEMENT_LINES,
    validate_max=True,
)


# -- copy tool ------------------------------------------------------------------------------------------------


class CopySourceForm(forms.Form):
    """Step 1: choose a source - an earlier version of this customer, or a request number."""

    source_version = forms.ModelChoiceField(
        queryset=None,
        required=False,
        widget=forms.RadioSelect,
        label="نسخه‌های قبلی همین مشتری",
        error_messages={"invalid_choice": "نسخه‌ی انتخاب‌شده معتبر نیست."},
    )
    request_number = forms.CharField(
        label="یا شماره‌ی درخواست",
        required=False,
        max_length=20,
        widget=forms.TextInput(attrs={**INPUT, "dir": "ltr", "placeholder": "PLN2612090001"}),
        help_text="آخرین نسخه‌ی منتشرشده‌ی آن درخواست کپی می‌شود.",
    )

    def __init__(self, data=None, *args, target_version, **kwargs):
        super().__init__(data, *args, **kwargs)
        self.target_version = target_version
        self.fields["source_version"].queryset = copying.copy_candidates(target_version.request)
        self.fields["source_version"].label_from_instance = lambda v: (
            f"{v.request.request_number} — نسخه {v.number}"
        )

    def clean(self):
        cleaned = super().clean()
        chosen = cleaned.get("source_version")
        number = (cleaned.get("request_number") or "").strip()
        if chosen and number:
            raise ValidationError("یا یک نسخه‌ی قبلی را انتخاب کنید یا شماره‌ی درخواست را بنویسید، نه هر دو.")
        if not chosen and not number:
            raise ValidationError("یک منبع برای کپی انتخاب کنید.")
        source = chosen
        if number:
            source = copying.find_source_by_number(number)
            if source is None:
                raise ValidationError("درخواستی با این شماره و نسخه‌ی منتشرشده پیدا نشد.")
        if source.pk == self.target_version.pk:
            raise ValidationError("نسخه را نمی‌توان در خودش کپی کرد.")
        if not copying.common_plan_types(source, self.target_version.request):
            raise ValidationError("این منبع هیچ نوع برنامه‌ی مشترکی با درخواست فعلی ندارد.")
        cleaned["source"] = source
        return cleaned


class CopyConfirmForm(forms.Form):
    """Step 2: confirm what gets replaced."""

    source_version = forms.IntegerField(widget=forms.HiddenInput)
    plan_types = forms.MultipleChoiceField(
        label="برنامه‌هایی که جایگزین می‌شوند",
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "دست‌کم یک برنامه را برای جایگزینی انتخاب کنید."},
    )

    def __init__(self, data=None, *args, choices=(), **kwargs):
        super().__init__(data, *args, **kwargs)
        self.fields["plan_types"].choices = list(choices)
