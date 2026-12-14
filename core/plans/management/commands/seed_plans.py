from django.core.management.base import BaseCommand
from django.db import transaction

from plans.models import (
    Exercise,
    ExerciseCategory,
    PlanPrice,
    PlanSettings,
    PlanType,
)

PRICE_TITLES = {
    PlanType.TRAINING: "برنامه تمرینی",
    PlanType.NUTRITION: "برنامه غذایی",
    PlanType.SUPPLEMENT: "برنامه مکمل و دارو",
}

# (category, [(exercise, instructions), ...])
SAMPLE_LIBRARY = [
    (
        "سینه",
        [
            ("پرس سینه با هالتر", "روی نیمکت صاف دراز بکشید، هالتر را تا میانه‌ی سینه پایین بیاورید و با کنترل بالا ببرید."),
            ("پرس بالا سینه با دمبل", "روی نیمکت شیبدار بخوابید و دمبل‌ها را بدون قفل کردن کامل آرنج بالا ببرید."),
            ("flys با دمبل", "با آرنج کمی خم، دمبل‌ها را در یک قوس به طرفین باز و دوباره جمع کنید."),
        ],
    ),
    (
        "پشت",
        [
            ("بارفیکس", "با دست‌های کمی بازتر از عرض شانه آویزان شوید و چانه را تا بالای میله بالا بکشید."),
            ("زیربغل هالتر خم", "با کمر صاف و زانوی کمی خم، هالتر را به سمت پایین شکم بکشید."),
            ("زیربغل سیم‌کش", "میله را تا بالای سینه بکشید و شانه‌ها را پایین نگه دارید."),
        ],
    ),
    (
        "پا",
        [
            ("اسکوات با هالتر", "پاها به عرض شانه، زانوها در راستای پنجه، تا موازی شدن ران با زمین پایین بروید."),
            ("پرس پا", "کمر را به پشتی بچسبانید و بدون قفل کردن زانوها وزنه را هل دهید."),
            ("لانگ", "یک قدم بلند بردارید و زانوی عقب را تا نزدیک زمین پایین ببرید."),
        ],
    ),
    (
        "شانه",
        [
            ("پرس بالای سر دمبل", "دمبل‌ها را از کنار شانه بدون قوس زیاد کمر به بالای سر هل دهید."),
            ("نشر از جانب", "با آرنج کمی خم، دمبل‌ها را تا ارتفاع شانه از طرفین بالا ببرید."),
        ],
    ),
    (
        "بازو",
        [
            ("جلوبازو هالتر", "آرنج‌ها را کنار بدن ثابت نگه دارید و هالتر را بدون تاب دادن بدن بالا بیاورید."),
            ("پشت بازو سیم‌کش", "آرنج‌ها را ثابت نگه دارید و دسته را تا انتهای حرکت پایین بدهید."),
        ],
    ),
    (
        "شکم",
        [
            ("پلانک", "بدن را در یک خط مستقیم روی آرنج‌ها و پنجه‌ها نگه دارید."),
            ("کرانچ", "شانه‌ها را کمی از زمین جدا کنید و شکم را منقبض کنید؛ از کشیدن گردن بپرهیزید."),
        ],
    ),
    (
        "هوازی",
        [
            ("دویدن روی تردمیل", "با گرم‌کردن شروع کنید و شدت را به‌تدریج بالا ببرید."),
            ("دوچرخه ثابت", "ارتفاع زین را طوری تنظیم کنید که زانو در پایین‌ترین نقطه کمی خم باشد."),
        ],
    ),
]


class Command(BaseCommand):
    help = (
        "Create the PlanSettings row, make sure the three PlanPrice rows exist "
        "(inactive, price 0) and add sample Persian exercise categories/exercises. "
        "Safe to run repeatedly; existing rows are never overwritten."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--skip-library",
            action="store_true",
            help="Do not create the sample exercise library.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        settings_row = PlanSettings.load()
        self.stdout.write(f"تنظیمات برنامه‌ها آماده است (شناسه {settings_row.pk}).")

        created_prices = 0
        for plan_type, title in PRICE_TITLES.items():
            _obj, created = PlanPrice.objects.get_or_create(
                plan_type=plan_type,
                defaults={"title": title, "base_price": 0, "is_active": False},
            )
            created_prices += created
        self.stdout.write(f"قیمت‌ها: {created_prices} ردیف جدید ساخته شد.")

        if options["skip_library"]:
            return

        created_categories = created_exercises = 0
        for category_name, exercises in SAMPLE_LIBRARY:
            category, created = ExerciseCategory.objects.get_or_create(name=category_name)
            created_categories += created
            for position, (name, instructions) in enumerate(exercises):
                _ex, created = Exercise.objects.get_or_create(
                    category=category,
                    name=name,
                    defaults={"instructions": instructions, "sort_order": position},
                )
                created_exercises += created
        self.stdout.write(
            self.style.SUCCESS(
                f"کتابخانه: {created_categories} دسته و {created_exercises} حرکت جدید ساخته شد."
            )
        )
        self.stdout.write(
            self.style.WARNING(
                "قیمت‌ها صفر و غیرفعال هستند و شماره کارت خالی است؛ آن‌ها را در پنل مدیریت تنظیم کنید."
            )
        )
