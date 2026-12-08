from blog.models import Category as BlogCategory
from blog.models import Post
from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import Group
from order.models import Order
from shop.models import Brand
from shop.models import Category as ShopCategory
from shop.models import Product

User = get_user_model()


class AdminLoginForm(forms.Form):
    """Dedicated login form for /management/login/ - staff accounts only."""

    email = forms.EmailField(
        label="ایمیل",
        widget=forms.EmailInput(
            attrs={"class": "form-input", "autofocus": True, "dir": "ltr"}
        ),
    )
    password = forms.CharField(
        label="رمز عبور",
        widget=forms.PasswordInput(attrs={"class": "form-input", "dir": "ltr"}),
    )

    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        email = cleaned.get("email")
        password = cleaned.get("password")

        if email and password:
            user = authenticate(self.request, email=email, password=password)
            if user is None:
                raise forms.ValidationError("ایمیل یا رمز عبور اشتباه است.")
            if not user.is_staff:
                raise forms.ValidationError("این حساب دسترسی به پنل مدیریت را ندارد.")
            if not user.is_active:
                raise forms.ValidationError("این حساب غیرفعال شده است.")
            self.user_cache = user

        return cleaned

    def get_user(self):
        return self.user_cache


class UserRoleForm(forms.Form):
    """Assign Group-based roles to a user. Never exposes is_superuser/is_staff."""

    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all().order_by("name"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="نقش‌ها",
    )


class OrderStatusForm(forms.Form):
    status = forms.ChoiceField(
        choices=Order.ORDER_STATUS_CHOICES,
        label="وضعیت جدید سفارش",
        widget=forms.Select(attrs={"class": "form-select"}),
    )


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name",
            "slug",
            "category",
            "brand",
            "description",
            "breif_description",
            "price",
            "discount",
            "stock",
            "available",
            "especial",
            "weight",
            "taste",
            "rating",
            "image",
            "hologram",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input"}),
            "slug": forms.TextInput(attrs={"class": "form-input", "dir": "ltr"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "brand": forms.Select(attrs={"class": "form-select"}),
            "description": forms.Textarea(attrs={"class": "form-input", "rows": 5}),
            "breif_description": forms.Textarea(
                attrs={"class": "form-input", "rows": 2}
            ),
            "price": forms.NumberInput(attrs={"class": "form-input"}),
            "discount": forms.NumberInput(attrs={"class": "form-input"}),
            "stock": forms.NumberInput(attrs={"class": "form-input"}),
            "weight": forms.NumberInput(attrs={"class": "form-input"}),
            "taste": forms.TextInput(attrs={"class": "form-input"}),
            "rating": forms.NumberInput(attrs={"class": "form-input"}),
        }

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price is not None and price < 0:
            raise forms.ValidationError("قیمت نمی‌تواند منفی باشد.")
        return price

    def clean_stock(self):
        stock = self.cleaned_data["stock"]
        if stock is not None and stock < 0:
            raise forms.ValidationError("موجودی نمی‌تواند منفی باشد.")
        return stock


class ShopCategoryForm(forms.ModelForm):
    class Meta:
        model = ShopCategory
        fields = ["name", "slug", "description", "parent", "is_active"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input"}),
            "slug": forms.TextInput(attrs={"class": "form-input", "dir": "ltr"}),
            "description": forms.Textarea(attrs={"class": "form-input", "rows": 3}),
            "parent": forms.Select(attrs={"class": "form-select"}),
        }


class PostForm(forms.ModelForm):
    class Meta:
        model = Post
        fields = [
            "title",
            "content",
            "image",
            "category",
            "tags",
            "status",
            "login_require",
        ]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-input"}),
            "content": forms.Textarea(attrs={"class": "form-input", "rows": 10}),
            "category": forms.SelectMultiple(attrs={"class": "form-select"}),
        }
