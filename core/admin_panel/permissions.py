"""
Role / permission definitions for the custom admin panel.

Roles are implemented as plain Django ``Group`` objects so that the
standard ``user.has_perm()`` / ``PermissionRequiredMixin`` machinery keeps
working everywhere, including in the (still available) default Django
admin. The mapping below is only used by the
``setup_admin_roles`` management command to create/update the groups; at
request time we never special-case a role by name, we only ever check
concrete permissions.
"""

ROLE_SUPER_ADMIN = "Super Admin"
ROLE_ADMIN = "Admin"
ROLE_SHOP_MANAGER = "Shop Manager"
ROLE_ORDER_MANAGER = "Order Manager"
ROLE_CONTENT_MANAGER = "Content Manager"
ROLE_SUPPORT_MANAGER = "Support Manager"
ROLE_VIEWER = "Viewer"

ALL_ROLES = [
    ROLE_SUPER_ADMIN,
    ROLE_ADMIN,
    ROLE_SHOP_MANAGER,
    ROLE_ORDER_MANAGER,
    ROLE_CONTENT_MANAGER,
    ROLE_SUPPORT_MANAGER,
    ROLE_VIEWER,
]

# app_label.codename permission strings, grouped by the resource they guard.
# "view_*"/"add_*"/"change_*"/"delete_*" are Django's automatic per-model
# permissions; anything else refers to a custom permission declared on the
# model's Meta.permissions.
SHOP_PERMS = [
    "shop.view_product",
    "shop.add_product",
    "shop.change_product",
    "shop.delete_product",
    "shop.manage_inventory",
    "shop.view_category",
    "shop.add_category",
    "shop.change_category",
    "shop.delete_category",
    "shop.view_brand",
    "shop.add_brand",
    "shop.change_brand",
    "shop.delete_brand",
    "shop.view_review",
    "shop.change_review",
]

ORDER_PERMS = [
    "order.view_order",
    "order.change_order",
    "order.change_order_status",
    "order.view_orderitem",
    "order.view_address",
]

USER_PERMS = [
    "accounts.view_user",
    "accounts.add_user",
    "accounts.change_user",
    "accounts.view_profile",
    "accounts.change_profile",
]

BLOG_PERMS = [
    "blog.view_post",
    "blog.add_post",
    "blog.change_post",
    "blog.delete_post",
    "blog.publish_article",
    "blog.view_category",
    "blog.add_category",
    "blog.change_category",
    "blog.delete_category",
    "blog.view_comment",
    "blog.change_comment",
    "blog.delete_comment",
    "blog.approve_comment",
]

WEBSITE_PERMS = [
    "website.view_contact",
    "website.change_contact",
    "website.delete_contact",
    "website.view_newsletter",
    "website.delete_newsletter",
]

VIEW_ONLY_PERMS = [
    p
    for p in (SHOP_PERMS + ORDER_PERMS + USER_PERMS + BLOG_PERMS + WEBSITE_PERMS)
    if p.split(".")[1].startswith("view_")
]

# Role -> list of permission strings. Super Admin is intentionally handled
# via Django's built-in `is_superuser` flag (which implicitly grants every
# permission) rather than an explicit list here.
ROLE_PERMISSIONS = {
    ROLE_ADMIN: sorted(
        set(SHOP_PERMS + ORDER_PERMS + USER_PERMS + BLOG_PERMS + WEBSITE_PERMS)
    ),
    ROLE_SHOP_MANAGER: SHOP_PERMS,
    ROLE_ORDER_MANAGER: ORDER_PERMS,
    ROLE_CONTENT_MANAGER: BLOG_PERMS,
    ROLE_SUPPORT_MANAGER: WEBSITE_PERMS,
    ROLE_VIEWER: VIEW_ONLY_PERMS,
}

# Permissions that are never granted through the role UI, because they
# control access to the admin panel's own security-sensitive surfaces
# (user role/superuser management, audit log). Only superusers may exercise
# these regardless of any group membership.
SUPERUSER_ONLY_ACTIONS = {
    "grant_superuser",
    "revoke_superuser",
    "delete_user",
    "view_audit_log",
}
