from django.core.management.base import BaseCommand

from plans.services import requests


class Command(BaseCommand):
    help = "Cancel requests whose payment deadline has passed (T4, system). Idempotent."

    def handle(self, *args, **options):
        count = requests.expire_overdue_payments()
        self.stdout.write(self.style.SUCCESS(f"{count} درخواست به‌دلیل انقضای مهلت پرداخت لغو شد."))
