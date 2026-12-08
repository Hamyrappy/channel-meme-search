"""Daily scheduler of the nightly job: parsing CMS_NIGHTLY_AT and the next run time."""
import datetime
import unittest
from unittest import mock

from cms import schedule

AT = datetime.time(3, 10)


def moment(day: int, hour: int, minute: int, second: int = 0) -> datetime.datetime:
    return datetime.datetime(2026, 12, day, hour, minute, second)


class NextRunTest(unittest.TestCase):
    def test_later_today(self):
        self.assertEqual(schedule.next_run(moment(8, 1, 0), AT), moment(8, 3, 10))

    def test_already_passed_today_goes_to_tomorrow(self):
        self.assertEqual(schedule.next_run(moment(8, 18, 0), AT), moment(9, 3, 10))

    def test_exactly_now_waits_a_day(self):
        # Right after a run the loop asks again; it must not run twice in one minute.
        self.assertEqual(schedule.next_run(moment(8, 3, 10), AT), moment(9, 3, 10))

    def test_a_second_before(self):
        self.assertEqual(schedule.next_run(moment(8, 3, 9, 59), AT), moment(8, 3, 10))

    def test_month_and_year_boundary(self):
        self.assertEqual(schedule.next_run(datetime.datetime(2026, 12, 31, 23, 0), AT),
                         datetime.datetime(2027, 1, 1, 3, 10))


class ParseAtTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(schedule.parse_at("03:10"), AT)
        self.assertEqual(schedule.parse_at(" 3:10 "), AT)
        self.assertEqual(schedule.parse_at("23:59"), datetime.time(23, 59))

    def test_invalid(self):
        for value in ("", "3", "03-10", "24:00", "03:60", "03:1", "ab:cd", "03:10:00"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                schedule.parse_at(value)


class MainTest(unittest.TestCase):
    def test_bad_setting_exits_without_looping(self):
        with mock.patch.object(schedule.config, "setting", return_value="soon"), \
                mock.patch.object(schedule, "run_nightly") as run:
            self.assertEqual(schedule.main(), 78)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
