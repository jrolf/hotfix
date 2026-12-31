"""When triggers fire and how they read. The time is always an argument."""

from datetime import datetime, timedelta
import unittest

from hotfix_harness.routines import schedule


def _cron(expression, **extra):
    return dict({"kind": "schedule", "cron": expression}, **extra)


class ScheduleTests(unittest.TestCase):
    """2026-12-28 is a Monday."""

    NOW = datetime(2026, 12, 28, 10, 7)

    def test_next_times(self):
        weekdays = schedule.next_times(_cron("0 8 * * 1-5"), self.NOW, 4)
        self.assertEqual([moment.day for moment in weekdays], [29, 30, 31, 1])
        quarter = {"kind": "schedule", "every_minutes": 15}
        self.assertEqual(schedule.next_time(quarter, self.NOW), datetime(2026, 12, 28, 10, 15))
        once = {"kind": "schedule", "at": "2026-12-28T10:09"}
        self.assertEqual(schedule.next_times(once, self.NOW, 3), [datetime(2026, 12, 28, 10, 9)])
        self.assertIsNone(schedule.next_time(once, datetime(2026, 12, 28, 10, 9)))

    def test_start_end_and_skip(self):
        trigger = _cron("0 9 * * *", start="2027-01-02", end="2027-01-05T23:00", skip=["2027-01-03"])
        self.assertEqual([moment.day for moment in schedule.next_times(trigger, self.NOW, 9)], [2, 4, 5])

    def test_due_covers_many_missed_times_with_one_run(self):
        trigger = _cron("0 9 * * *")
        baseline = self.NOW - timedelta(days=5)
        self.assertEqual(schedule.due(trigger, baseline, self.NOW), ("fire", datetime(2026, 12, 28, 9, 0)))
        self.assertEqual(schedule.due(trigger, baseline, self.NOW, "skip")[0], "missed")
        self.assertEqual(schedule.due(trigger, self.NOW, self.NOW), ("", None))

    def test_a_one_time_run_older_than_the_grace_period_is_missed(self):
        trigger = {"kind": "schedule", "at": "2026-12-20T09:00"}
        self.assertEqual(schedule.due(trigger, datetime(2026, 12, 19), self.NOW)[0], "missed")

    def test_wall_clock_time_survives_the_clock_change(self):
        # In the United States 2:30 AM does not exist on 2027-03-14. At 3:00 it is simply past due.
        trigger = _cron("30 2 * * *")
        baseline = datetime(2027, 3, 13, 2, 30)
        self.assertEqual(schedule.due(trigger, baseline, datetime(2027, 3, 14, 3, 0))[0], "fire")
        nine = schedule.next_times(_cron("0 9 * * *"), datetime(2027, 3, 13, 10, 0), 2)
        self.assertEqual([moment.hour for moment in nine], [9, 9])

    def test_words(self):
        cases = (
            (_cron("0 8 * * 1-5"), "Weekdays at 8:00 AM"),
            (_cron("30 17 * * 1"), "Mondays at 5:30 PM"),
            (_cron("0 9,17 * * *"), "Every day at 9:00 AM and 5:00 PM"),
            (_cron("*/15 * * * *"), "Every 15 minutes"),
            (_cron("0 6 1 * *"), "Monthly on day 1 at 6:00 AM"),
            (_cron("5 4 * 2 *"), "On schedule 5 4 * 2 *"),
            ({"kind": "schedule", "every_minutes": 120}, "Every 2 hours"),
            ({"kind": "schedule", "at": "2026-12-28T16:05"}, "Once on Mon Dec 28 at 4:05 PM"),
            (_cron("0 9 * * *", skip=["2026-12-31"]), "Every day at 9:00 AM, except Thu Dec 31"),
            ({"kind": "routine", "after": "scan", "on": "relevant"}, "After scan, when relevant"),
            ({"kind": "schedule", "in_minutes": 10}, "In 10 minutes"),
            ({"kind": "schedule", "in_minutes": 10, "at": "2026-12-28T18:12"}, "In 10 minutes (about 6:12 PM)"),
            ({"kind": "routine", "after": "scan-news", "on": "succeeded", "delay_minutes": 120},
             "2 hours after scan-news succeeded"),
        )
        for trigger, words in cases:
            with self.subTest(words=words):
                self.assertEqual(schedule.check_trigger(trigger), "")
                self.assertEqual(schedule.describe(trigger), words)

    def test_bad_triggers_say_what_is_wrong(self):
        for trigger in ({}, _cron("0 9 * *"), _cron("0 9 * * *", at="2026-12-28"), {"kind": "schedule"},
                        {"kind": "routine"}, {"kind": "schedule", "every_minutes": 0},
                        {"kind": "schedule", "in_minutes": 0},
                        {"kind": "routine", "after": "scan", "delay_minutes": 0}):
            with self.subTest(trigger=trigger):
                self.assertTrue(schedule.check_trigger(trigger))

    def test_in_minutes_and_delay_minutes_are_accepted(self):
        self.assertEqual(schedule.check_trigger({"kind": "schedule", "in_minutes": 10}), "")
        self.assertEqual(schedule.check_trigger({"kind": "routine", "after": "scan", "delay_minutes": 15}), "")


if __name__ == "__main__":
    unittest.main()
