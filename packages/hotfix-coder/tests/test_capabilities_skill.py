"""The capabilities skill, its 21 guides, the Keys screen groups, and the Add key flow."""

import os

from hotfix_coder.skills.capabilities import HERE, load_services
from hotfix_harness.prompt.skills import discover_extra_skills

SECTIONS = [
    "## What it unlocks",
    "## Plans and no-cost tier",
    "## Getting a key",
    "## Key names",
    "## Storing it",
    "## Testing it",
    "## How the agent uses it",
    "## Limits and costs",
    "## Troubleshooting",
]

import unittest


class CapabilitiesSkillTests(unittest.TestCase):
    """Guide template completeness and skill discovery."""

    def test_every_service_has_a_guide_in_the_fixed_template(self):
        """Each guide exists, has every section in order, names its secrets, and carries a checked date."""
        for entry in load_services():
            path = os.path.join(HERE, entry["guide"])
            assert os.path.isfile(path), entry["id"]
            text = open(path, encoding="utf-8").read()
            assert text.startswith("# " + entry["name"])
            positions = [text.index(section) for section in SECTIONS]
            assert positions == sorted(positions), entry["id"]
            assert "Date checked: 20" in text
            for secret in entry["secrets"]:
                assert secret in text
            assert entry["key_url"] in text
            lowered = text.lower()
            assert "unverified" not in lowered and "verified" not in lowered.replace("verify_integration", "")
            for dash in ("\u2014", "\u2013", " -- "):
                assert dash not in text

    def test_skill_lists_all_services_and_is_discovered(self):
        """The single SKILL.md names every service guide and loads through the harness skill_dirs seam."""
        text = open(os.path.join(HERE, "SKILL.md"), encoding="utf-8").read()
        for entry in load_services():
            assert entry["guide"] in text
        from hotfix_coder.skills.capabilities import client_skill_dirs

        found = discover_extra_skills(role="strategist", skill_dirs=client_skill_dirs(), hermetic=True)
        assert "capabilities" in [skill["name"] for skill in found]


if __name__ == "__main__":
    unittest.main()
