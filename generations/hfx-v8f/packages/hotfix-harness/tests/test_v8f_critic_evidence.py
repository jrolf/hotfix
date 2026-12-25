"""F10: a critic rejection counts only when it names evidence."""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.roles.strategist import critic_rejection_has_evidence


class V8FCriticEvidenceTests(unittest.TestCase):
    """path:line and backticked commands count; vague text does not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        with open(os.path.join(self.root, "a.py"), "w") as handle:
            handle.write("VALUE = 1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _res(self, reason, next_action=""):
        return {
            "outcome": {"reason": reason, "next_action": next_action, "passed": False},
            "run_record": {"verdict": {"uncertainties": [], "evidence": []}},
        }

    def test_existing_path_line_is_evidence(self):
        self.assertTrue(critic_rejection_has_evidence(self._res("see a.py:12"), self.root))

    def test_backticked_pytest_is_evidence(self):
        self.assertTrue(
            critic_rejection_has_evidence(self._res("run `pytest tests/test_a.py`"), self.root)
        )

    def test_vague_reason_is_not_evidence(self):
        self.assertFalse(critic_rejection_has_evidence(self._res("looks incomplete"), self.root))

    def test_missing_file_path_line_is_not_evidence(self):
        self.assertFalse(critic_rejection_has_evidence(self._res("see missing.py:12"), self.root))

    def test_switch_defaults_on(self):
        # Off-path: the call site reads this key and leaves the V8E repair round when it is False.
        self.assertTrue(DEFAULT_CONFIG.get("enable_v8f_critic_evidence"))
