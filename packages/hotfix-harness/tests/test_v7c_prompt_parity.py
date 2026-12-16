"""V7c prompt parity: eval and interactive Strategists carry the same working doctrine.

The V7c mandate is that behavior is identical across profiles and only identity and persona
differ. The acceleration check is the doctrine half of that promise, so it must be the same
bytes in ``strategist.md`` (eval) and ``strategist_interactive.md`` (interactive), and the
specialist block must be the same bytes in every searching specialist.
"""

import os
import re
import unittest

from hotfix_harness.prompt.assemble import SHIPPED_ROLES_DIR, PROMPT_DIR


def _read_role(name):
    """Return the shipped ``roles/<name>.md`` text."""
    with open(os.path.join(SHIPPED_ROLES_DIR, name), "r", encoding="utf-8") as handle:
        return handle.read()


def _section(text, heading):
    """Return the body of the ``## <heading>`` section, up to the next ``## `` heading."""
    match = re.search(r"^## %s\n(.*?)(?=^## |\Z)" % re.escape(heading), text, flags=re.MULTILINE | re.DOTALL)
    return match.group(1).strip() if match else ""


class PromptParityTests(unittest.TestCase):
    """The acceleration doctrine is byte-identical wherever it appears."""

    def test_strategist_acceleration_check_is_identical_in_both_profiles(self):
        eval_block = _section(_read_role("strategist.md"), "Acceleration check")
        live_block = _section(_read_role("strategist_interactive.md"), "Acceleration check")
        self.assertTrue(eval_block)
        self.assertEqual(eval_block, live_block)
        for phrase in ("waves", "exclude_paths", "survey=true"):
            self.assertIn(phrase, eval_block)

    def test_specialist_acceleration_check_is_identical_across_roles(self):
        blocks = {}
        for role in ("scout", "builder", "debugger", "architect"):
            blocks[role] = _section(_read_role("%s.md" % role), "Acceleration check")
            self.assertTrue(blocks[role], role)
        self.assertEqual(len(set(blocks.values())), 1)

    def test_recon_skill_teaches_survey_prune_target(self):
        path = os.path.join(PROMPT_DIR, "skills_builtin", "filesystem-reconnaissance", "SKILL.md")
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for phrase in ("Survey", "Prune", "Target", "survey=true", "OPENAI_API_KEY"):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
