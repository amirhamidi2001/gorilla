from admin_panel.views import (
    auth,
    blog,
    dashboard,
    orders,
    plan_editor,
    plan_library,
    plan_settings,
    plans,
    settings_view,
    shop,
    users,
    website,
)
from django.urls import path

app_name = "admin_panel"

urlpatterns = [
    # Auth
    path("login/", auth.AdminLoginView.as_view(), name="login"),
    path("logout/", auth.AdminLogoutView.as_view(), name="logout"),
    # Dashboard
    path("", dashboard.DashboardView.as_view(), name="dashboard"),
    # Users
    path("users/", users.UserListView.as_view(), name="user_list"),
    path("users/<int:pk>/", users.UserDetailView.as_view(), name="user_detail"),
    path(
        "users/<int:pk>/toggle-active/",
        users.UserToggleActiveView.as_view(),
        name="user_toggle_active",
    ),
    path(
        "users/<int:pk>/roles/",
        users.UserUpdateRolesView.as_view(),
        name="user_update_roles",
    ),
    path(
        "users/<int:pk>/toggle-superuser/",
        users.UserToggleSuperuserView.as_view(),
        name="user_toggle_superuser",
    ),
    path("users/<int:pk>/delete/", users.UserDeleteView.as_view(), name="user_delete"),
    # Orders
    path("orders/", orders.OrderListView.as_view(), name="order_list"),
    path("orders/<int:pk>/", orders.OrderDetailView.as_view(), name="order_detail"),
    path(
        "orders/<int:pk>/status/",
        orders.OrderChangeStatusView.as_view(),
        name="order_change_status",
    ),
    # Plans
    path("plans/requests/", plans.PlanRequestListView.as_view(), name="plan_request_list"),
    path("plans/receipts/", plans.PlanReceiptQueueView.as_view(), name="plan_receipt_queue"),
    path(
        "plans/requests/<int:pk>/",
        plans.PlanRequestDetailView.as_view(),
        name="plan_request_detail",
    ),
    path(
        "plans/requests/<int:pk>/approve/",
        plans.PlanPaymentApproveView.as_view(),
        name="plan_payment_approve",
    ),
    path(
        "plans/requests/<int:pk>/reject/",
        plans.PlanPaymentRejectView.as_view(),
        name="plan_payment_reject",
    ),
    path(
        "plans/requests/<int:pk>/cancel/",
        plans.PlanRequestCancelView.as_view(),
        name="plan_request_cancel",
    ),
    path(
        "plans/requests/<int:pk>/refund/",
        plans.PlanRefundView.as_view(),
        name="plan_request_refund",
    ),
    # Plans: content editor, copy, delivery, versions
    path("plans/requests/<int:pk>/editor/", plan_editor.PlanEditorView.as_view(), name="plan_editor"),
    path("plans/requests/<int:pk>/editor/training/", plan_editor.TrainingPlanSaveView.as_view(), name="plan_editor_training"),
    path("plans/requests/<int:pk>/editor/training/day/<int:day_number>/", plan_editor.TrainingDaySaveView.as_view(), name="plan_editor_training_day"),
    path("plans/requests/<int:pk>/editor/nutrition/", plan_editor.NutritionPlanSaveView.as_view(), name="plan_editor_nutrition"),
    path("plans/requests/<int:pk>/editor/nutrition/days/add/", plan_editor.NutritionDayAddView.as_view(), name="plan_editor_nutrition_day_add"),
    path("plans/requests/<int:pk>/editor/nutrition/days/<int:day_pk>/", plan_editor.NutritionDaySaveView.as_view(), name="plan_editor_nutrition_day"),
    path("plans/requests/<int:pk>/editor/nutrition/days/<int:day_pk>/delete/", plan_editor.NutritionDayDeleteView.as_view(), name="plan_editor_nutrition_day_delete"),
    path("plans/requests/<int:pk>/editor/supplement/", plan_editor.SupplementSaveView.as_view(), name="plan_editor_supplement"),
    path("plans/requests/<int:pk>/editor/copy/", plan_editor.PlanCopyView.as_view(), name="plan_editor_copy"),
    path("plans/requests/<int:pk>/editor/deliver/", plan_editor.PlanDeliverView.as_view(), name="plan_editor_deliver"),
    path("plans/requests/<int:pk>/versions/", plan_editor.PlanVersionListView.as_view(), name="plan_version_list"),
    path("plans/requests/<int:pk>/versions/<int:number>/", plan_editor.PlanVersionDetailView.as_view(), name="plan_version_detail"),
    # Plans: exercise library
    path("plans/library/categories/", plan_library.ExerciseCategoryListView.as_view(), name="plan_category_list"),
    path("plans/library/categories/new/", plan_library.ExerciseCategoryCreateView.as_view(), name="plan_category_create"),
    path("plans/library/categories/<int:pk>/edit/", plan_library.ExerciseCategoryUpdateView.as_view(), name="plan_category_update"),
    path("plans/library/categories/<int:pk>/delete/", plan_library.ExerciseCategoryDeleteView.as_view(), name="plan_category_delete"),
    path("plans/library/exercises/", plan_library.ExerciseListView.as_view(), name="plan_exercise_list"),
    path("plans/library/exercises/new/", plan_library.ExerciseCreateView.as_view(), name="plan_exercise_create"),
    path("plans/library/exercises/<int:pk>/edit/", plan_library.ExerciseUpdateView.as_view(), name="plan_exercise_update"),
    path("plans/library/exercises/<int:pk>/delete/", plan_library.ExerciseDeleteView.as_view(), name="plan_exercise_delete"),
    # Plans: prices, settings, holidays
    path("plans/prices/", plan_settings.PlanPriceEditView.as_view(), name="plan_price_edit"),
    path("plans/settings/", plan_settings.PlanSettingsEditView.as_view(), name="plan_settings_edit"),
    path("plans/holidays/", plan_settings.PlanHolidayListView.as_view(), name="plan_holiday_list"),
    path("plans/holidays/new/", plan_settings.PlanHolidayCreateView.as_view(), name="plan_holiday_create"),
    path("plans/holidays/<int:pk>/delete/", plan_settings.PlanHolidayDeleteView.as_view(), name="plan_holiday_delete"),
    # Shop: products
    path("products/", shop.ProductListView.as_view(), name="product_list"),
    path("products/create/", shop.ProductCreateView.as_view(), name="product_create"),
    path(
        "products/<int:pk>/edit/",
        shop.ProductUpdateView.as_view(),
        name="product_update",
    ),
    path(
        "products/<int:pk>/delete/",
        shop.ProductDeleteView.as_view(),
        name="product_delete",
    ),
    # Shop: categories
    path("categories/", shop.CategoryListView.as_view(), name="category_list"),
    path(
        "categories/create/", shop.CategoryCreateView.as_view(), name="category_create"
    ),
    path(
        "categories/<int:pk>/edit/",
        shop.CategoryUpdateView.as_view(),
        name="category_update",
    ),
    path(
        "categories/<int:pk>/delete/",
        shop.CategoryDeleteView.as_view(),
        name="category_delete",
    ),
    # Blog: posts
    path("blog/posts/", blog.PostListView.as_view(), name="post_list"),
    path("blog/posts/create/", blog.PostCreateView.as_view(), name="post_create"),
    path(
        "blog/posts/<int:pk>/edit/", blog.PostUpdateView.as_view(), name="post_update"
    ),
    path(
        "blog/posts/<int:pk>/delete/", blog.PostDeleteView.as_view(), name="post_delete"
    ),
    path("blog/tags/", blog.TagListView.as_view(), name="tag_list"),
    path("blog/comments/", blog.CommentListView.as_view(), name="comment_list"),
    # Website
    path("contacts/", website.ContactListView.as_view(), name="contact_list"),
    path(
        "contacts/<int:pk>/", website.ContactDetailView.as_view(), name="contact_detail"
    ),
    path(
        "contacts/<int:pk>/delete/",
        website.ContactDeleteView.as_view(),
        name="contact_delete",
    ),
    path("newsletter/", website.NewsletterListView.as_view(), name="newsletter_list"),
    # Settings / Audit log
    path("settings/", settings_view.SettingsView.as_view(), name="settings"),
    path("audit-log/", settings_view.AuditLogListView.as_view(), name="audit_log"),
]
