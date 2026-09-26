from admin_panel.views import (
    auth,
    blog,
    dashboard,
    orders,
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
