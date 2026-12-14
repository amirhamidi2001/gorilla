from django.core.management.base import BaseCommand

from plans.services import retention


class Command(BaseCommand):
    help = (
        "Delete body photos / blood tests of CLOSED or CANCELLED requests older than "
        "PLANS_ATTACHMENT_RETENTION_DAYS. Idempotent."
    )

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=None, help="Override the retention days.")
        parser.add_argument("--dry-run", action="store_true", help="Only count, delete nothing.")

    def handle(self, *args, **options):
        count = retention.purge_expired_attachments(days=options["days"], dry_run=options["dry_run"])
        verb = "قابل حذف است" if options["dry_run"] else "حذف شد"
        self.stdout.write(self.style.SUCCESS(f"{count} پیوست {verb}."))
