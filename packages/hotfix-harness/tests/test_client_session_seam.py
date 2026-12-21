"""Client session seam: extra skill roots and extra credential slots."""

import os
import tempfile
import unittest

from hotfix_harness.prompt.skills import discover_extra_skills
from hotfix_harness.sovereignty.credentials import describe_credentials


class ClientSessionSeamTests(unittest.TestCase):
    """A client can add skill folders and key slots without the harness importing it."""

    def test_skill_dirs_loads_a_client_skill(self):
        """``skill_dirs`` finds ``<name>/SKILL.md`` the same way home skills do."""
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as home:
            skill_dir = os.path.join(root, "capabilities")
            os.makedirs(skill_dir)
            with open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8") as handle:
                handle.write("---\nname: capabilities\ndescription: Add a service.\n---\n\nBody.\n")
            names = [sk["name"] for sk in discover_extra_skills(home_dir=home, skill_dirs=[root])]
            self.assertIn("capabilities", names)
            bare = discover_extra_skills(home_dir=home, skill_dirs=[root], bare=True)
            self.assertEqual(bare, [])

    def test_extra_slots_merge_without_replacing_built_in_names(self):
        """A new slot appears. Brave keeps its built-in row."""
        with tempfile.TemporaryDirectory() as home:
            extra = [
                {"name": "GITHUB_TOKEN", "label": "GitHub", "category": "Integrations", "purpose": "GitHub API."},
                {"name": "BRAVE_API_KEY", "label": "Should not replace", "category": "Integrations", "purpose": "Nope."},
            ]
            rows = {row["name"]: row for row in describe_credentials(home_dir=home, env={}, extra_slots=extra)}
            self.assertEqual(rows["GITHUB_TOKEN"]["label"], "GitHub")
            self.assertEqual(rows["GITHUB_TOKEN"]["category"], "Integrations")
            self.assertEqual(rows["BRAVE_API_KEY"]["label"], "Brave Search")
