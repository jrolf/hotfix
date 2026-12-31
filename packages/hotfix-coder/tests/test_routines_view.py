"""What the routines card and dashboard say. Pure functions: no widget is mounted."""

from datetime import datetime, timedelta
import os
import unittest

from rich.cells import cell_len

from hotfix_coder.neo_v7 import routines_view as view
from hotfix_harness.routines import store


NOW = datetime(2026, 12, 26, 16, 0)


def _routine(**changes):
    """Return a normalized routine that runs on weekdays."""
    draft = {
        "name": "CI briefing", "summary": "Checks CI.", "prompt": "Check the CI.", "cwd": "/work",
        "model": "openrouter/qwen/qwen4-35b-a3b", "triggers": [{"kind": "schedule", "cron": "0 8 * * 1-5"}],
    }
    draft.update(changes)
    return store.normalize_routine(draft)


def _run(run_id, state="succeeded", **changes):
    """Return one ledger record that started an hour ago."""
    started = NOW - timedelta(hours=1)
    run = {
        "run_id": run_id, "routine_id": "ci-briefing", "name": "CI briefing", "state": state, "source": "schedule",
        "started_at": store.stamp(started), "started_ts": started.timestamp(), "summary": "All `green`.", "seconds": 91,
    }
    run.update(changes)
    return run


def _data(routines=(), runs=(), **scheduler):
    """Return the dict the dashboard draws from."""
    return {"routines": list(routines), "runs": list(runs), "scheduler": scheduler, "scheduler_on": True,
            "last_check": 20, "now": NOW}


class CardTests(unittest.TestCase):
    """The card shows what needs a decision and nothing else."""

    def test_a_plain_routine_has_five_lines(self):
        self.assertEqual(view.card_lines(_routine(), NOW), [
            ("Does", "Checks CI."), ("When", "Weekdays at 8:00 AM"),
            ("Next", "Mon Dec 28, Tue Dec 29, Wed Dec 30"), ("Folder", "/work"), ("Model", "qwen4-35b-a3b"),
        ])

    def test_only_an_exception_earns_a_line(self):
        lines = dict(view.card_lines(_routine(notify="always", advanced={"spend_limit_dollars": 2}), NOW))
        self.assertEqual((lines["Notify"], lines["Spend limit"]), ("Always", "$2.00"))
        self.assertNotIn("Next", dict(view.card_lines(_routine(triggers=[]), NOW)))

    def test_times_replace_dates_when_all_are_today(self):
        lines = dict(view.card_lines(_routine(triggers=[{"kind": "schedule", "every_minutes": 15}]), NOW))
        self.assertEqual(lines["Next"], "4:15 PM, 4:30 PM, 4:45 PM")

    def test_an_edit_shows_only_what_changes(self):
        before = _routine()
        after = _routine(triggers=[{"kind": "schedule", "cron": "30 7 * * 1-5"}])
        self.assertEqual(view.card_lines(after, NOW, before), [("When", "Weekdays at 7:30 AM")])
        self.assertEqual(view.card_lines(_routine(prompt="Other."), NOW, before), [("Prompt", "Changed")])


class PageTests(unittest.TestCase):
    """Rows, headers, and keys of the dashboard."""

    def test_overview_orders_running_needs_upcoming_recent(self):
        data = _data([_routine()], [_run("a", "running"), _run("b", "needs_you"), _run("c")])
        rows = view.overview_rows(data)
        self.assertEqual([row["heading"] for row in rows if "heading" in row], ["RUNNING", "NEEDS YOU", "UPCOMING", "RECENT"])
        self.assertEqual(rows[-1]["cells"][-1], "All green.")

    def test_a_frequent_routine_gets_one_agenda_line_a_day(self):
        routine = _routine(triggers=[{"kind": "schedule", "every_minutes": 15}])
        rows = [row for row in view.agenda_rows(_data([routine]), days=2) if "cells" in row]
        self.assertEqual(len(rows), 3)
        self.assertIn("96 runs", rows[1]["cells"][2])

    def test_runs_filter_and_routine_rows(self):
        data = _data([_routine(enabled=False)], [_run("a", "failed", dollars=0.02), _run("b")])
        self.assertEqual([row["key"] for row in view.run_rows(data, chosen="problems") if row.get("key")], ["run:a"])
        cells = view.routine_rows(data)[1]["cells"]
        self.assertEqual(cells[2:], ["failed", "paused", "2 runs  $0.02"])

    def test_every_key_line_follows_the_interface_rules(self):
        pages = [("overview", ""), ("routines", ""), ("runs", ""), ("schedule", ""), ("schedule_off", ""),
                 ("routine", "prompt"), ("routine", "version"), ("run", ""), ("delete", "")]
        labels = {}
        self.assertEqual(view.back_label(), "Back")
        self.assertNotIn("esc", view.back_label().lower())
        for page, tab in pages:
            for live in (False, True):
                keys = view.key_line(page, tab, live=live)
                self.assertTrue(view.back_label())
                self.assertNotEqual(view.back_label().lower(), "esc")
                self.assertFalse(any(key == "esc" or label.lower() == "esc" for key, label in keys))
                self.assertEqual(len({key for key, _label in keys}), len(keys))
                for key, label in keys:
                    self.assertLessEqual(len(label.split()), 2)
                    self.assertEqual(key, key.lower())
                    labels.setdefault(label, set()).add(key)
        self.assertTrue(all(len(keys) == 1 for keys in labels.values()), labels)

    def test_no_tab_shares_a_name_with_a_page(self):
        self.assertFalse(set(view.TABS) & set(view.PAGES))

    def test_slash_words_come_in_pairs(self):
        for word in ("/routine", "/schedule", "/run"):
            self.assertEqual(view.SLASH_PAGES[word], view.SLASH_PAGES[word + "s"])

    def test_settings_step_and_reject_bad_numbers(self):
        routine = _routine()
        self.assertEqual(view.with_setting(routine, "notify")["notify"], "always")
        self.assertEqual(view.with_setting(routine, "agent_start")["advanced"]["agent_start"], "ask")
        self.assertEqual(routine["advanced"]["agent_start"], "allowed")
        with self.assertRaises(ValueError):
            view.with_setting(routine, "time_limit_minutes", "soon")

    def test_edited_routine_reads_the_hand_fields(self):
        folder = os.path.dirname(os.path.abspath(__file__))
        routine = view.edited_routine(
            _routine(cwd=folder), "Nightly", folder, "Check it twice.",
            '[{"kind": "schedule", "in_minutes": 10}]',
        )
        self.assertEqual(routine["name"], "Nightly")
        self.assertEqual(routine["prompt"], "Check it twice.")
        self.assertEqual(routine["triggers"][0]["in_minutes"], 10)
        with self.assertRaises(ValueError):
            view.edited_routine(_routine(), "Nightly", "/work", "Go.", "not json")

    def test_version_diff_names_each_change(self):
        lines = view.version_diff(_routine(), _routine(prompt="Check it twice.", notify="never"))
        self.assertIn("+ Notify: Never", lines)
        self.assertIn("- Check the CI.", lines)
        self.assertIn("+ Check it twice.", lines)

    def test_since_text_counts_what_ran(self):
        runs = [_run("a"), _run("b", "failed"), _run("c", "skipped")]
        seen = (NOW - timedelta(days=1)).timestamp()
        self.assertIn("2 times", view.since_text(runs, seen))
        self.assertEqual(view.since_text(runs, NOW.timestamp()), "")

    def test_layout_lines_up_columns_and_fits_the_width(self):
        rows = view.run_rows(_data([_routine()], [_run("a", summary="word " * 60), _run("b", "failed")]))
        lines = view.layout(rows, 70)
        self.assertEqual(len(lines), len(rows))
        self.assertTrue(all(cell_len(line) <= 70 for line in lines))
        self.assertTrue(lines[1].rstrip().endswith("..."))


if __name__ == "__main__":
    unittest.main()
