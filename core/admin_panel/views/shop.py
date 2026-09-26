from admin_panel.forms import ProductForm, ShopCategoryForm
from admin_panel.mixins import AdminPermissionRequiredMixin
from admin_panel.services import log_admin_action
from django.conf import settings
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView
from shop.models import Brand, Category, Product


class ProductListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "shop.view_product"
    model = Product
    template_name = "admin_panel/shop/product_list.html"
    context_object_name = "products"
    paginate_by = 25

    def get_queryset(self):
        qs = Product.objects.select_related("category", "brand").order_by("-created_at")

        search = self.request.GET.get("q", "").strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(description__icontains=search))

        category = self.request.GET.get("category")
        if category:
            qs = qs.filter(category_id=category)

        brand = self.request.GET.get("brand")
        if brand:
            qs = qs.filter(brand_id=brand)

        availability = self.request.GET.get("available")
        if availability == "1":
            qs = qs.filter(available=True)
        elif availability == "0":
            qs = qs.filter(available=False)

        stock_status = self.request.GET.get("stock")
        threshold = getattr(settings, "LOW_STOCK_THRESHOLD", 5)
        if stock_status == "out":
            qs = qs.filter(stock=0)
        elif stock_status == "low":
            qs = qs.filter(stock__gt=0, stock__lte=threshold)
        elif stock_status == "in":
            qs = qs.filter(stock__gt=threshold)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["categories"] = Category.objects.all().order_by("name")
        context["brands"] = Brand.objects.all().order_by("name")
        context["low_stock_threshold"] = getattr(settings, "LOW_STOCK_THRESHOLD", 5)
        context["query_params"] = self.request.GET.urlencode()
        return context


class ProductCreateView(AdminPermissionRequiredMixin, CreateView):
    permission_required = "shop.add_product"
    model = Product
    form_class = ProductForm
    template_name = "admin_panel/shop/product_form.html"
    success_url = reverse_lazy("admin_panel:product_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(
            self.request,
            action="create",
            obj=self.object,
            description="محصول جدید ایجاد شد.",
        )
        messages.success(self.request, "محصول با موفقیت ایجاد شد.")
        return response


class ProductUpdateView(AdminPermissionRequiredMixin, UpdateView):
    permission_required = "shop.change_product"
    model = Product
    form_class = ProductForm
    template_name = "admin_panel/shop/product_form.html"
    success_url = reverse_lazy("admin_panel:product_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(
            self.request,
            action="update",
            obj=self.object,
            description="محصول ویرایش شد.",
        )
        messages.success(self.request, "محصول با موفقیت به‌روزرسانی شد.")
        return response


class ProductDeleteView(AdminPermissionRequiredMixin, DeleteView):
    permission_required = "shop.delete_product"
    model = Product
    success_url = reverse_lazy("admin_panel:product_list")

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_admin_action(
            request, action="delete", obj=self.object, description="محصول حذف شد."
        )
        messages.success(request, "محصول با موفقیت حذف شد.")
        return super().post(request, *args, **kwargs)


class CategoryListView(AdminPermissionRequiredMixin, ListView):
    permission_required = "shop.view_category"
    model = Category
    template_name = "admin_panel/shop/category_list.html"
    context_object_name = "categories"
    paginate_by = 30

    def get_queryset(self):
        return Category.objects.select_related("parent").order_by("name")


class CategoryCreateView(AdminPermissionRequiredMixin, CreateView):
    permission_required = "shop.add_category"
    model = Category
    form_class = ShopCategoryForm
    template_name = "admin_panel/shop/category_form.html"
    success_url = reverse_lazy("admin_panel:category_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(
            self.request,
            action="create",
            obj=self.object,
            description="دسته‌بندی ایجاد شد.",
        )
        messages.success(self.request, "دسته‌بندی با موفقیت ایجاد شد.")
        return response


class CategoryUpdateView(AdminPermissionRequiredMixin, UpdateView):
    permission_required = "shop.change_category"
    model = Category
    form_class = ShopCategoryForm
    template_name = "admin_panel/shop/category_form.html"
    success_url = reverse_lazy("admin_panel:category_list")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_admin_action(
            self.request,
            action="update",
            obj=self.object,
            description="دسته‌بندی ویرایش شد.",
        )
        messages.success(self.request, "دسته‌بندی با موفقیت به‌روزرسانی شد.")
        return response


class CategoryDeleteView(AdminPermissionRequiredMixin, DeleteView):
    permission_required = "shop.delete_category"
    model = Category
    success_url = reverse_lazy("admin_panel:category_list")

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_admin_action(
            request, action="delete", obj=self.object, description="دسته‌بندی حذف شد."
        )
        messages.success(request, "دسته‌بندی با موفقیت حذف شد.")
        return super().post(request, *args, **kwargs)
