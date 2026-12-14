from django.core.management.base import BaseCommand

from plans import notifications
from plans.services import requests


class Command(BaseCommand):
    help = (
        "Queue overdue-delivery notices for the admin, then (re)send every pending or "
        "failed plan e-mail that still has attempts left. Idempotent."
    )

    def handle(self, *args, **options):
        overdue = requests.queue_overdue_notices()
        result = notifications.send_pending()
        self.stdout.write(
            self.style.SUCCESS(
                f"{overdue} اعلان تأخیر ایجاد شد؛ {result['sent']} ایمیل ارسال شد، "
                f"{result['failed']} ناموفق ماند، {result['exhausted']} ایمیل پس از "
                f"{notifications.MAX_ATTEMPTS} تلاش رها شده است."
            )
        )
