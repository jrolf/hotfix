"""V4c conversation-invariance gate: benchmark enforcement must never reach a conversation.

V4c adds eval-only behavior (draft-first tool gating, forced drafts, reduced-thinking ceiling
retries, token-aware finishing, contract-aware verification). The conversational harness is a
product we keep, so this suite proves the seam holds:

- ``eval_enforcement`` defaults to False everywhere and ``INTERACTIVE_CONFIG`` pins it False.
- ``eval_enforced`` is False in any interactive session even if a stray override turns the
  umbrella flag on (the profile check is defense in depth).

The former double scripted-conversation play was removed from the unit battery. The
config seam below is the cheap contract that remains.
"""

import unittest

from hotfix_harness.config import DEFAULT_CONFIG, eval_enforced, merge_config
from hotfix_harness.conversation import INTERACTIVE_CONFIG


class EnforcementSeamTests(unittest.TestCase):
    """The umbrella flag is off by default and can never apply to an interactive session."""

    def test_default_and_interactive_configs_are_off(self):
        self.assertFalse(DEFAULT_CONFIG["eval_enforcement"])
        self.assertFalse(INTERACTIVE_CONFIG["eval_enforcement"])
        self.assertFalse(eval_enforced(DEFAULT_CONFIG))
        self.assertFalse(eval_enforced(merge_config(DEFAULT_CONFIG, INTERACTIVE_CONFIG)))

    def test_stray_flag_cannot_enable_enforcement_in_an_interactive_session(self):
        for mode in ("agent", "plan", "ask"):
            stray = dict(INTERACTIVE_CONFIG)
            stray["session_mode"] = mode
            stray["eval_enforcement"] = True
            merged = merge_config(DEFAULT_CONFIG, stray)
            self.assertEqual(merged["profile"], "interactive")
            self.assertFalse(eval_enforced(merged), "mode %s must not enforce" % mode)

    def test_eval_profile_enforces_only_when_asked(self):
        self.assertFalse(eval_enforced({"profile": "eval"}))
        self.assertTrue(eval_enforced({"profile": "eval", "eval_enforcement": True}))


if __name__ == "__main__":
    unittest.main()
