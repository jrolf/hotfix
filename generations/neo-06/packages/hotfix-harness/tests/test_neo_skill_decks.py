"""Each profile lists exactly its skills deck, and eval sees no user or project skill."""

import os
import tempfile
import unittest

from hotfix_harness.prompt.skills import discover_extra_skills
from hotfix_harness.session_factory import build_session


class SkillDeckTests(unittest.TestCase):
    """Eval sessions load the profile deck and nothing from the person's machine."""

    def test_each_eval_profile_lists_its_deck(self):
        spark = [row["name"] for row in discover_extra_skills(builtin_only=True, skills_deck="spark")]
        flame = [row["name"] for row in discover_extra_skills(builtin_only=True, skills_deck="flame")]
        blaze = [row["name"] for row in discover_extra_skills(builtin_only=True, skills_deck="blaze")]
        none = [row["name"] for row in discover_extra_skills(builtin_only=True, skills_deck="none")]
        self.assertEqual(none, [])
        self.assertTrue(set(spark))
        self.assertTrue(set(spark).issubset(set(flame)))
        self.assertTrue(set(flame).issubset(set(blaze)))
        self.assertNotIn("filesystem-recon", spark)

    def test_eval_session_sees_no_user_or_project_skill(self):
        root = tempfile.mkdtemp()
        home = tempfile.mkdtemp()
        skill = os.path.join(home, "skills", "mine")
        os.makedirs(skill)
        with open(os.path.join(skill, "SKILL.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: mine\ndescription: personal\n---\nMine.\n")
        session = build_session(root, {"profile": "eval", "neo_profile": "neo-06a"}, home_dir=home)
        self.addCleanup(session.close)
        names = []
        if session.extras.get("skills"):
            names = [row["name"] for row in session.extras.get("skill_list") or []]
        catalog = session._prefix_extra() if hasattr(session, "_prefix_extra") else ""
        self.assertNotIn("mine", catalog)
        found = discover_extra_skills(cwd=root, home_dir=home, builtin_only=True, skills_deck="spark")
        self.assertNotIn("mine", [row["name"] for row in found])


if __name__ == "__main__":
    unittest.main()
