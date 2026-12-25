"""F7: the scout map is filled from successful read_slice ledger entries."""

import os
import tempfile
import unittest

from hotfix_harness.roles.strategist import _extract_structured_scout_map


class V8FLedgerHandoffTests(unittest.TestCase):
    """An empty verdict still yields pointers when the scout read real files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        with open(os.path.join(self.root, "alpha.py"), "w") as handle:
            handle.write("A = 1\n")
        with open(os.path.join(self.root, "beta.py"), "w") as handle:
            handle.write("B = 2\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _scout(self, ledger):
        return {
            "verdict": {},
            "prose_reply": "",
            "tool_ledger": ledger,
        }

    def test_ledger_reads_become_pointers(self):
        scout = self._scout([
            {"tool": "read_slice", "target": "alpha.py", "ok": True},
            {"tool": "read_slice", "target": "beta.py", "ok": True},
        ])
        result = _extract_structured_scout_map(
            scout,
            self.root,
            config={"enable_v8f_ledger_handoff": True},
        )
        joined = " ".join(result["pointers"])
        self.assertIn("alpha.py", joined)
        self.assertIn("beta.py", joined)

    def test_switch_off_does_not_use_ledger(self):
        scout = self._scout([
            {"tool": "read_slice", "target": "alpha.py", "ok": True},
            {"tool": "read_slice", "target": "beta.py", "ok": True},
        ])
        result = _extract_structured_scout_map(
            scout,
            self.root,
            config={"enable_v8f_ledger_handoff": False},
        )
        self.assertEqual(result["pointers"], [])

    def test_path_outside_workspace_is_dropped(self):
        scout = self._scout([
            {"tool": "read_slice", "target": "/etc/passwd", "ok": True},
            {"tool": "read_slice", "target": "../outside.py", "ok": True},
        ])
        result = _extract_structured_scout_map(
            scout,
            self.root,
            config={"enable_v8f_ledger_handoff": True},
        )
        self.assertEqual(result["pointers"], [])
