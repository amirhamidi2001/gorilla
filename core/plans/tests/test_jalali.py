from datetime import date

from django.test import SimpleTestCase

from plans.utils.jalali import (
    format_jalali,
    gregorian_to_jalali,
    is_jalali_leap,
    jalali_month_length,
    jalali_to_gregorian,
    parse_jalali_date,
    to_ascii_digits,
    to_persian_digits,
)

# (Gregorian, Jalali) pairs: Nowruz days, leap days, month edges, historic dates.
KNOWN_PAIRS = [
    (date(2016, 3, 20), (1395, 1, 1)),
    (date(2017, 3, 21), (1396, 1, 1)),  # follows leap year 1395
    (date(2018, 3, 21), (1397, 1, 1)),
    (date(2019, 3, 21), (1398, 1, 1)),
    (date(2020, 3, 20), (1399, 1, 1)),
    (date(2021, 3, 20), (1399, 12, 30)),  # leap day of 1399
    (date(2021, 3, 21), (1400, 1, 1)),
    (date(2022, 3, 21), (1401, 1, 1)),
    (date(2023, 3, 21), (1402, 1, 1)),
    (date(2024, 3, 20), (1403, 1, 1)),
    (date(2025, 3, 20), (1403, 12, 30)),  # leap day of 1403
    (date(2025, 3, 21), (1404, 1, 1)),
    (date(2026, 3, 21), (1405, 1, 1)),
    (date(1979, 2, 11), (1357, 11, 22)),
    (date(2000, 1, 1), (1378, 10, 11)),
    (date(2023, 12, 31), (1402, 10, 10)),
    (date(2024, 2, 29), (1402, 12, 10)),
    (date(2024, 7, 4), (1403, 4, 14)),
    (date(2024, 9, 22), (1403, 7, 1)),
    (date(2024, 12, 21), (1403, 10, 1)),
    (date(2026, 12, 8), (1405, 9, 17)),
]


class JalaliConversionTests(SimpleTestCase):
    def test_known_pairs_both_directions(self):
        self.assertGreaterEqual(len(KNOWN_PAIRS), 20)
        for greg, jal in KNOWN_PAIRS:
            with self.subTest(greg=greg):
                self.assertEqual(
                    gregorian_to_jalali(greg.year, greg.month, greg.day), jal
                )
                self.assertEqual(jalali_to_gregorian(*jal), (greg.year, greg.month, greg.day))

    def test_round_trip_every_day_1300_to_1500(self):
        day = jalali_to_gregorian(1300, 1, 1)
        day = date(*day)
        end = date(*jalali_to_gregorian(1500, 12, 29))
        count = 0
        while day <= end:
            jal = gregorian_to_jalali(day.year, day.month, day.day)
            self.assertEqual(date(*jalali_to_gregorian(*jal)), day, (day, jal))
            day = date.fromordinal(day.toordinal() + 1)
            count += 1
        self.assertGreater(count, 70000)

    def test_official_leap_years(self):
        for year in (1395, 1399, 1403, 1408, 1412, 1416, 1420):
            with self.subTest(year=year):
                self.assertTrue(is_jalali_leap(year))
                self.assertEqual(jalali_month_length(year, 12), 30)
        for year in (1396, 1397, 1398, 1400, 1401, 1402, 1404, 1405):
            with self.subTest(year=year):
                self.assertFalse(is_jalali_leap(year))
                self.assertEqual(jalali_month_length(year, 12), 29)

    def test_leap_day_exists_only_in_leap_years(self):
        self.assertEqual(jalali_to_gregorian(1403, 12, 30), (2025, 3, 20))
        with self.assertRaises(ValueError):
            jalali_to_gregorian(1404, 12, 30)

    def test_month_lengths(self):
        self.assertEqual([jalali_month_length(1404, m) for m in range(1, 12)],
                         [31] * 6 + [30] * 5)

    def test_out_of_range_year_rejected(self):
        with self.assertRaises(ValueError):
            jalali_to_gregorian(900, 1, 1)


class JalaliParseTests(SimpleTestCase):
    def test_latin_and_persian_digits(self):
        expected = date(2024, 8, 2)
        for text in ("1403/05/12", "۱۴۰۳/۰۵/۱۲", "١٤٠٣/٠٥/١٢", " 1403-5-12 ", "1403.05.12"):
            with self.subTest(text=text):
                self.assertEqual(parse_jalali_date(text), expected)

    def test_ignores_invisible_direction_marks(self):
        self.assertEqual(parse_jalali_date("\u200f۱۴۰۳/۰۵/۱۲\u200e"), date(2024, 8, 2))

    def test_invalid_inputs(self):
        for text in ("", None, "abc", "1403/5", "1403/13/01", "1403/07/31",
                     "1403/00/10", "1404/12/30", "03/05/12", "1403/05/12/01"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_jalali_date(text)

    def test_format_round_trip(self):
        d = date(2024, 8, 2)
        self.assertEqual(format_jalali(d), "1403/05/12")
        self.assertEqual(format_jalali(d, persian_digits=True), "۱۴۰۳/۰۵/۱۲")
        self.assertEqual(parse_jalali_date(format_jalali(d, persian_digits=True)), d)

    def test_digit_helpers(self):
        self.assertEqual(to_ascii_digits("۱۲۳٤٥"), "12345")
        self.assertEqual(to_persian_digits("2024"), "۲۰۲۴")
