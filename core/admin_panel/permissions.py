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

PLAN_PERMS = [
    # Requests and their workflow.
    "plans.view_planrequest",
    "plans.change_planrequest",
    "plans.verify_payment",
    "plans.cancel_request",
    "plans.refund_request",
    "plans.view_planrequestitem",
    "plans.view_planrequestattachment",
    "plans.view_paymentreceipt",
    "plans.view_planstatuslog",
    "plans.view_plannotification",
    # Health data entered by customers (kept behind its own permission).
    "plans.view_clientprofile",
    # Authoring the delivered content.
    "plans.view_planversion",
    "plans.change_planversion",
    "plans.view_trainingplan",
    "plans.change_trainingplan",
    "plans.view_trainingday",
    "plans.change_trainingday",
    "plans.view_trainingdayexercise",
    "plans.change_trainingdayexercise",
    "plans.view_nutritionplan",
    "plans.change_nutritionplan",
    "plans.view_nutritionday",
    "plans.change_nutritionday",
    "plans.view_nutritionmeal",
    "plans.change_nutritionmeal",
    "plans.view_supplementplan",
    "plans.change_supplementplan",
    "plans.view_supplementline",
    "plans.change_supplementline",
    # Exercise library.
    "plans.manage_library",
    "plans.view_exercisecategory",
    "plans.add_exercisecategory",
    "plans.change_exercisecategory",
    "plans.delete_exercisecategory",
    "plans.view_exercise",
    "plans.add_exercise",
    "plans.change_exercise",
    "plans.delete_exercise",
    # Prices, terms and calendar.
    "plans.view_planprice",
    "plans.change_planprice",
    "plans.view_plansettings",
    "plans.change_plansettings",
    "plans.view_planholiday",
    "plans.add_planholiday",
    "plans.change_planholiday",
    "plans.delete_planholiday",
]
# ``plans.force_status`` is deliberately NOT in PLAN_PERMS: forcing a status is a
# superuser action (superusers pass every has_perm check implicitly).

# View-only roles must not see health data, body photos, blood tests, payment
# receipts or e-mail bodies, so those view permissions stay out of the Viewer role.
_PLAN_SENSITIVE_VIEW_PERMS = {
    "plans.view_clientprofile",
    "plans.view_planrequestattachment",
    "plans.view_paymentreceipt",
    "plans.view_plannotification",
}
PLAN_VIEWER_PERMS = [p for p in PLAN_PERMS if p not in _PLAN_SENSITIVE_VIEW_PERMS]

VIEW_ONLY_PERMS = [
    p
    for p in (
        SHOP_PERMS
        + ORDER_PERMS
        + USER_PERMS
        + BLOG_PERMS
        + WEBSITE_PERMS
        + PLAN_VIEWER_PERMS
    )
    if p.split(".")[1].startswith("view_")
]

# Role -> list of permission strings. Super Admin is intentionally handled
# via Django's built-in `is_superuser` flag (which implicitly grants every
# permission) rather than an explicit list here.
ROLE_PERMISSIONS = {
    ROLE_ADMIN: sorted(
        set(
            SHOP_PERMS
            + ORDER_PERMS
            + USER_PERMS
            + BLOG_PERMS
            + WEBSITE_PERMS
            + PLAN_PERMS
        )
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
