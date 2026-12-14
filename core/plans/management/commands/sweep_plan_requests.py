from django.core.management.base import BaseCommand

from plans.services import requests


class Command(BaseCommand):
    help = (
        "Housekeeping for plan requests: cancel requests whose payment deadline "
        "expired (T4) and close delivered requests whose validity ended (T10). "
        "Safe to run often (e.g. every 10 minutes from cron)."
    )

    def handle(self, *args, **options):
        expired = requests.expire_overdue_payments()
        closed = requests.close_expired_deliveries()
        self.stdout.write(
            self.style.SUCCESS(
                f"{expired} درخواست به‌دلیل انقضای مهلت پرداخت لغو و {closed} درخواست بسته شد."
            )
        )
