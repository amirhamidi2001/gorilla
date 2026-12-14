from datetime import datetime, timezone

from django.template import Context, Template
from django.test import SimpleTestCase


class PlanTagsTests(SimpleTestCase):
    def render(self, source, **ctx):
        return Template("{% load plan_tags %}" + source).render(Context(ctx))

    def test_reexported_filters(self):
        self.assertEqual(self.render("{{ v|fadigits }}", v="12"), "۱۲")
        self.assertEqual(self.render("{{ v|toman }}", v=1500000), "۱,۵۰۰,۰۰۰ تومان")
        self.assertTrue(self.render("{{ v|jalali }}", v=datetime(2024, 8, 2, tzinfo=timezone.utc)))

    def test_jalali_tehran_uses_tehran_time(self):
        # 21:00 UTC on 8 Dec 2026 is already 9 Dec (00:30) in Tehran: 1405/09/18.
        value = datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc)
        self.assertEqual(self.render("{{ v|jalali_tehran }}", v=value), "۱۴۰۵/۰۹/۱۸ - ۰۰:۳۰")
        self.assertEqual(self.render("{{ v|jalali_tehran:False }}", v=value), "۱۴۰۵/۰۹/۱۸")
        # The stock filter shows UTC, one day earlier.
        self.assertIn("۱۴۰۵/۰۹/۱۷", self.render("{{ v|jalali }}", v=value))

    def test_empty_value(self):
        self.assertEqual(self.render("{{ v|jalali_tehran }}", v=None), "")
