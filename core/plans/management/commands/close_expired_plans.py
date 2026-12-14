from django.core.management.base import BaseCommand

from plans.services import requests


class Command(BaseCommand):
    help = (
        "Close DELIVERED requests whose validity ended (T10, system). Requests in "
        "revision (or any other status) are never touched. Idempotent."
    )

    def handle(self, *args, **options):
        count = requests.close_expired_deliveries()
        self.stdout.write(self.style.SUCCESS(f"{count} درخواست با پایان اعتبار بسته شد."))
