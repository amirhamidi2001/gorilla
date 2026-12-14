from datetime import date, datetime, timezone

from django.test import SimpleTestCase

from plans.utils.business_days import (
    DEFAULT_WORKING_WEEKDAYS,
    TEHRAN,
    add_business_days,
    format_weekdays,
    parse_weekdays,
    tehran_date,
)

SATURDAY = datetime(2026, 12, 12, 9, 0, tzinfo=TEHRAN)
TUESDAY = datetime(2026, 12, 8, 15, 30, tzinfo=TEHRAN)


def at_end_of(day):
    return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=TEHRAN)


class AddBusinessDaysTests(SimpleTestCase):
    def test_fixture_weekdays(self):
        self.assertEqual(SATURDAY.weekday(), 5)
        self.assertEqual(TUESDAY.weekday(), 1)

    def test_verified_saturday_is_due_tuesday(self):
        due = add_business_days(SATURDAY, 3)
        self.assertEqual(due, at_end_of(date(2026, 12, 15)))
        self.assertEqual(due.weekday(), 1)

    def test_verified_tuesday_is_due_sunday(self):
        due = add_business_days(TUESDAY, 3)
        self.assertEqual(due, at_end_of(date(2026, 12, 13)))
        self.assertEqual(due.weekday(), 6)

    def test_due_time_is_end_of_day_in_tehran(self):
        due = add_business_days(SATURDAY, 3)
        self.assertEqual((due.hour, due.minute, due.second), (23, 59, 59))
        self.assertEqual(due.utcoffset().total_seconds(), 3.5 * 3600)

    def test_verification_day_never_counts(self):
        # Verified on a day off (Friday): counting starts the next working day.
        friday = datetime(2026, 12, 11, 10, 0, tzinfo=TEHRAN)
        self.assertEqual(add_business_days(friday, 1), at_end_of(date(2026, 12, 12)))
        self.assertEqual(add_business_days(friday, 3), at_end_of(date(2026, 12, 14)))

    def test_official_holiday_is_skipped(self):
        # Nowruz 1405: Sat 21 - Tue 24 March 2026 are public holidays.
        holidays = {date(2026, 3, d) for d in (21, 22, 23, 24)}
        self.assertEqual(date(2026, 3, 21).weekday(), 5)
        verified = datetime(2026, 3, 18, 11, 0, tzinfo=TEHRAN)  # Wednesday
        # Without holidays: Sat 21, Sun 22, Mon 23.
        self.assertEqual(add_business_days(verified, 3), at_end_of(date(2026, 3, 23)))
        # With holidays: Wed 25, Sat 28, Sun 29.
        self.assertEqual(
            add_business_days(verified, 3, holidays=holidays),
            at_end_of(date(2026, 3, 29)),
        )

    def test_single_midweek_holiday(self):
        # Tuesday verification, Saturday 12 Dec is a holiday: Wed, Sun, Mon.
        due = add_business_days(TUESDAY, 3, holidays=[date(2026, 12, 12)])
        self.assertEqual(due, at_end_of(date(2026, 12, 14)))

    def test_midnight_edge_uses_tehran_date_not_utc(self):
        # 21:00 UTC on Tuesday 8 Dec is 00:30 on Wednesday 9 Dec in Tehran.
        utc_value = datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc)
        self.assertEqual(utc_value.weekday(), 1)
        self.assertEqual(tehran_date(utc_value), date(2026, 12, 9))
        # Wednesday: Sat 12 (1), Sun 13 (2), Mon 14 (3). A UTC-based result would be Sun 13.
        self.assertEqual(add_business_days(utc_value, 3), at_end_of(date(2026, 12, 14)))

    def test_just_before_tehran_midnight_stays_on_same_day(self):
        # 20:29 UTC on Tuesday is 23:59 Tuesday in Tehran.
        utc_value = datetime(2026, 12, 8, 20, 29, tzinfo=timezone.utc)
        self.assertEqual(tehran_date(utc_value), date(2026, 12, 8))
        self.assertEqual(add_business_days(utc_value, 3), at_end_of(date(2026, 12, 13)))

    def test_zero_days_is_end_of_same_tehran_day(self):
        self.assertEqual(add_business_days(TUESDAY, 0), at_end_of(date(2026, 12, 8)))

    def test_custom_weekdays(self):
        monday_to_friday = (0, 1, 2, 3, 4)
        due = add_business_days(TUESDAY, 3, weekdays=monday_to_friday)
        self.assertEqual(due, at_end_of(date(2026, 12, 11)))  # Wed, Thu, Fri

    def test_accepts_plain_date(self):
        self.assertEqual(add_business_days(date(2026, 12, 12), 3), at_end_of(date(2026, 12, 15)))

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            add_business_days(datetime(2026, 12, 12, 9, 0), 3)

    def test_rejects_empty_week_and_negative_n(self):
        with self.assertRaises(ValueError):
            add_business_days(SATURDAY, 3, weekdays=())
        with self.assertRaises(ValueError):
            add_business_days(SATURDAY, -1)

    def test_fully_blocked_calendar_raises_instead_of_looping(self):
        blocked = {date.fromordinal(date(2026, 12, 1).toordinal() + i) for i in range(4000)}
        with self.assertRaises(ValueError):
            add_business_days(SATURDAY, 1, holidays=blocked)


class WeekdayParsingTests(SimpleTestCase):
    def test_round_trip(self):
        self.assertEqual(parse_weekdays(format_weekdays((5, 6, 0, 1, 2))), (5, 6, 0, 1, 2))

    def test_invalid_falls_back_to_default(self):
        for value in ("", None, "x,y", "9", "-1"):
            with self.subTest(value=value):
                self.assertEqual(parse_weekdays(value), DEFAULT_WORKING_WEEKDAYS)

    def test_duplicates_removed(self):
        self.assertEqual(parse_weekdays("5,5,6"), (5, 6))
