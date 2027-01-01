"""Settings defaults, validation, save, and consent."""

import os
import tempfile
import unittest

from hotfix_server import settings
from hotfix_server import store


class SettingsTests(unittest.TestCase):
    """Validation refuses a combination that would pass the memory ceiling."""

    def test_load_returns_defaults_when_nothing_is_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            values = settings.load(tmp)
            self.assertEqual(values["control_port"], 8791)
            self.assertEqual(values["total_cap_mb"], 5120)
            self.assertEqual(settings.problems(values), [])

    def test_problems_rejects_unknown_keys_and_bad_budget_lines(self):
        values = dict(settings.DEFAULTS)
        values["not_a_setting"] = 1
        found = settings.problems(values)
        self.assertTrue(any("Unknown setting" in item for item in found))

        values = dict(settings.DEFAULTS)
        values["total_cap_mb"] = 6000
        found = settings.problems(values)
        self.assertTrue(any("total_cap_mb" in item for item in found))

        values = dict(settings.DEFAULTS)
        values["max_running_turns"] = 4
        found = settings.problems(values)
        self.assertTrue(any("core_reserve_mb" in item for item in found))

        values = dict(settings.DEFAULTS)
        values["admit_line_mb"] = 5000
        found = settings.problems(values)
        self.assertTrue(any("Memory lines" in item for item in found))

        values = dict(settings.DEFAULTS)
        values["cold_check_seconds"] = 4
        found = settings.problems(values)
        self.assertTrue(any("cold_check_seconds" in item for item in found))

        values = dict(settings.DEFAULTS)
        values["long_poll_seconds"] = 51
        found = settings.problems(values)
        self.assertTrue(any("long_poll_seconds" in item for item in found))

        values = dict(settings.DEFAULTS)
        values["queue_per_chat"] = 0
        found = settings.problems(values)
        self.assertTrue(any("positive" in item for item in found))

    def test_save_writes_nothing_when_there_is_a_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                settings.save({"total_cap_mb": 9000}, tmp)
            path = os.path.join(store.server_home(tmp), "server.json")
            self.assertFalse(os.path.exists(path))

    def test_save_overlays_a_valid_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = settings.save({"control_port": 8800}, tmp)
            self.assertEqual(saved["control_port"], 8800)
            self.assertEqual(settings.load(tmp)["control_port"], 8800)

    def test_consent_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(settings.consent(tmp), {})
            recorded = settings.record_consent("0.18.6", 1700000000, tmp)
            self.assertEqual(recorded["version"], "0.18.6")
            self.assertEqual(settings.consent(tmp)["version"], "0.18.6")
            self.assertEqual(len(settings.CONSENT_LINES), 5)
