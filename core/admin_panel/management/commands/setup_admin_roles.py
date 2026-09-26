from admin_panel.permissions import ROLE_PERMISSIONS
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Create or update the admin panel roles (Django Groups) and their permissions."
    )

    def handle(self, *args, **options):
        for role_name, perm_strings in ROLE_PERMISSIONS.items():
            group, created = Group.objects.get_or_create(name=role_name)

            perms = []
            missing = []
            for perm_string in perm_strings:
                app_label, codename = perm_string.split(".")
                try:
                    perms.append(
                        Permission.objects.get(
                            content_type__app_label=app_label, codename=codename
                        )
                    )
                except Permission.DoesNotExist:
                    missing.append(perm_string)

            group.permissions.set(perms)

            verb = "ایجاد شد" if created else "به‌روزرسانی شد"
            self.stdout.write(
                self.style.SUCCESS(f"نقش «{role_name}» {verb} ({len(perms)} دسترسی).")
            )
            if missing:
                self.stdout.write(
                    self.style.WARNING(
                        f"  دسترسی‌های یافت‌نشده (migrate را اجرا کنید): {missing}"
                    )
                )

        self.stdout.write(
            self.style.SUCCESS(
                "Super Admin از طریق is_superuser مدیریت می‌شود، نه یک Group."
            )
        )
