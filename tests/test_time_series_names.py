from datetime import date, datetime, timezone

from django.db.models import Count
from django.test import TestCase
from django.utils import translation

from slick_reporting.fields import ComputationField
from slick_reporting.generator import ReportGenerator

from .models import SimpleSales, UserJoined

RowCount = ComputationField.create(Count, "id", name="row_count", verbose_name="Count")


def utc(*args):
    """An aware datetime in UTC."""
    return datetime(*args, tzinfo=timezone.utc)


class TimeSeriesNameTests(TestCase):
    """A period from the 1st of a month (1 January for a year) carries its month (year), another its dates."""

    def get_names(
        self, start_date, end_date, pattern="monthly", language="en", model=SimpleSales, date_field="doc_date"
    ):
        """The time series column names of a report over the window, in ``language``."""
        with translation.override(language):
            report = ReportGenerator(
                model,
                date_field=date_field,
                columns=["__time_series__"],
                time_series_columns=[RowCount],
                time_series_pattern=pattern,
                start_date=start_date,
                end_date=end_date,
            )
            return [str(col["verbose_name"]) for col in report.get_time_series_parsed_columns()]

    def test_a_month_from_the_1st_keeps_its_name(self):
        names = self.get_names(utc(2026, 1, 1), utc(2026, 3, 31, 23, 59, 59))
        self.assertEqual(names, ["Count January 2026", "Count February 2026", "Count March 2026"])

    def test_a_month_from_the_1st_cut_by_the_report_end_keeps_its_name(self):
        names = self.get_names(utc(2026, 11, 1), utc(2026, 12, 15, 23, 59, 59))
        self.assertEqual(names, ["Count November 2026", "Count December 2026"])

    def test_a_period_from_the_27th_is_named_by_its_dates(self):
        names = self.get_names(utc(2025, 12, 27), utc(2026, 12, 26, 23, 59, 59))
        self.assertEqual(len(names), 12)
        self.assertEqual(names[0], "Count 27 Dec 2025 to 26 Jan 2026")
        self.assertEqual(names[-1], "Count 27 Nov 2026 to 26 Dec 2026")

    def test_a_period_from_the_31st_is_named_by_its_dates(self):
        names = self.get_names(utc(2026, 1, 31), utc(2026, 3, 27, 23, 59, 59))
        self.assertEqual(names, ["Count 31 Jan 2026 to 27 Feb 2026", "Count 28 Feb 2026 to 27 Mar 2026"])

    def test_a_leap_february(self):
        self.assertEqual(self.get_names(utc(2024, 2, 1), utc(2024, 2, 29, 23, 59, 59)), ["Count February 2024"])
        names = self.get_names(utc(2024, 1, 29), utc(2024, 3, 28, 23, 59, 59))
        self.assertEqual(names, ["Count 29 Jan 2024 to 28 Feb 2024", "Count 29 Feb 2024 to 28 Mar 2024"])

    def test_a_short_report_within_one_month(self):
        self.assertEqual(
            self.get_names(utc(2026, 12, 5), utc(2026, 12, 20, 23, 59, 59)), ["Count 5 Dec 2026 to 20 Dec 2026"]
        )
        self.assertEqual(self.get_names(utc(2026, 12, 1), utc(2026, 12, 20, 23, 59, 59)), ["Count December 2026"])

    def test_a_report_end_inside_a_day_names_that_day(self):
        self.assertEqual(
            self.get_names(utc(2026, 12, 5), utc(2026, 12, 20, 15, 0)), ["Count 5 Dec 2026 to 20 Dec 2026"]
        )
        self.assertEqual(self.get_names(utc(2026, 12, 5), utc(2026, 12, 20)), ["Count 5 Dec 2026 to 20 Dec 2026"])

    def test_weekly(self):
        names = self.get_names(utc(2026, 12, 7), utc(2026, 12, 20, 23, 59, 59), "weekly")
        self.assertEqual(names, [" Count Week 1 2026/12/07", " Count Week 2 2026/12/14"])
        names = self.get_names(utc(2026, 12, 7), utc(2026, 12, 13, 23, 59, 59), "weekly", language="ar")
        self.assertEqual(names, [" Count أسبوع 1 2026/12/07"])

    def test_date_starts(self):
        on_dates = {"model": UserJoined, "date_field": "date_joined"}
        names = self.get_names(date(2025, 12, 27), date(2026, 1, 31), **on_dates)
        self.assertEqual(names, ["Count 27 Dec 2025 to 26 Jan 2026", "Count 27 Jan 2026 to 31 Jan 2026"])
        self.assertEqual(self.get_names(date(2026, 1, 1), date(2026, 1, 31), **on_dates), ["Count January 2026"])

    def test_yearly(self):
        self.assertEqual(self.get_names(utc(2026, 1, 1), utc(2026, 12, 31, 23, 59, 59), "annually"), ["Count 2026"])
        names = self.get_names(utc(2025, 12, 27), utc(2026, 12, 26, 23, 59, 59), "annually")
        self.assertEqual(names, ["Count 27 Dec 2025 to 26 Dec 2026"])

    def test_arabic(self):
        names = self.get_names(utc(2026, 11, 1), utc(2026, 11, 30, 23, 59, 59), language="ar")
        self.assertEqual(names, ["Count نوفمبر 2026"])
        names = self.get_names(utc(2026, 11, 27), utc(2026, 12, 26, 23, 59, 59), language="ar")
        self.assertEqual(names, ["Count من 27 نوفمبر 2026 إلى 26 ديسمبر 2026"])

    def test_an_override_keeps_its_result(self):
        class FirstTenDays(RowCount):
            @classmethod
            def get_time_series_field_verbose_name(cls, date_period, index, dates, pattern):
                return f"First 10 days {date_period[0].month}-{date_period[0].year}"

        with translation.override("en"):
            report = ReportGenerator(
                SimpleSales,
                date_field="doc_date",
                columns=["__time_series__"],
                time_series_columns=[FirstTenDays],
                time_series_pattern="monthly",
                start_date=utc(2026, 11, 27),
                end_date=utc(2026, 12, 26, 23, 59, 59),
            )
            names = [col["verbose_name"] for col in report.get_time_series_parsed_columns()]
        self.assertEqual(names, ["First 10 days 11-2026"])
