"""NEO-04A skill loader: what reaches the prompt, and what an eval session never sees."""

import os
import tempfile
import unittest

from hotfix_harness.session_factory import build_session


def _session(root, **config):
    """Return a session in ``root`` whose client names one skill root holding ``demo``."""
    folder = os.path.join(root, "client", "demo")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as handle:
        handle.write("---\nname: demo\ntrigger: Show a demo\n---\nDo the demo for $ARGUMENTS.\n")
    settings = {"skill_dirs": [os.path.join(root, "client")], "neo_profile": "neo-06"}
    settings.update(config)
    return build_session(root, settings, home_dir=os.path.join(root, "home"))


class SkillLoaderTests(unittest.TestCase):
    """Skills a client names are offered interactively and nowhere else."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name

    def test_client_skill_is_listed_and_expands_from_a_slash(self):
        session = _session(self.root, profile="interactive", neo_profile="neo-06")
        self.assertIn("- demo: Show a demo", session._prefix_extra())
        self.assertIn("Do the demo for two cats.", session._expand("/demo two cats"))
        self.assertEqual(session._expand("/unknown x"), "/unknown x")

    def test_eval_and_bare_sessions_load_no_skills(self):
        for config in ({"profile": "eval", "neo_profile": "neo-06"}, {"profile": "interactive", "bare": True, "neo_profile": "neo-06"}):
            session = _session(self.root, **config)
            self.assertNotIn("demo", session._prefix_extra())
            self.assertEqual(session._expand("/demo x"), "/demo x")


if __name__ == "__main__":
    unittest.main()
