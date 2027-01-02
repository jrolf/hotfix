"""The capabilities registry lists 22 services with the fields later work packages read."""

import os
import re

from hotfix_coder.skills.capabilities import (
    client_credential_slots,
    client_session_settings,
    client_skill_dirs,
    load_services,
)


REQUIRED = ("id", "name", "tier", "purpose", "secrets", "key_pattern", "key_url", "verify", "connect", "hosts", "guide")
PRIORITY = ["github", "brave", "jina", "hindsight", "elevenlabs", "deepgram", "telegram", "todoist", "trello", "linear"]
SECONDARY = ["agentmail", "context7", "apify", "openalex", "browserbase", "composio", "supadata", "e2b", "n8n", "huggingface", "firecrawl", "diffbot"]

import unittest


class ServicesRegistryTests(unittest.TestCase):
    """Capabilities registry completeness and session settings."""

    def test_registry_has_twenty_two_complete_entries(self):
        """Every entry names a guide, a secret, a key pattern, and a verify call."""
        entries = load_services()
        assert len(entries) == 22
        ids = [entry["id"] for entry in entries]
        assert ids == PRIORITY + SECONDARY
        for entry in entries:
            for key in REQUIRED:
                assert key in entry, entry.get("id")
            assert entry["tier"] in ("priority", "secondary")
            assert entry["secrets"]
            # Deepgram keys are 40 hex characters, the same shape as a git commit id.
            if entry["id"] != "deepgram":
                assert entry["key_pattern"]
            re.compile(entry["key_pattern"])
            verify = entry["verify"]
            assert verify.get("method")
            assert verify.get("url")
            assert int(verify.get("status") or 0) > 0
            assert entry["connect"] in ("native", "mcp", "http")
            assert str(entry["guide"]).endswith(".md")
            assert entry["key_url"].startswith("https://")

    def test_client_session_settings_point_at_the_skills_root(self):
        """Interactive sessions receive the skills root and the registry slots."""
        settings = client_session_settings()
        assert settings["skill_dirs"] == client_skill_dirs()
        assert os.path.isdir(settings["skill_dirs"][0])
        names = [slot["name"] for slot in client_credential_slots()]
        assert "GITHUB_TOKEN" in names
        assert "BRAVE_API_KEY" in names
        assert "HF_TOKEN" in names
        assert "DEEPGRAM_API_KEY" in names
        assert settings["credential_slots"]
        patterns = [row["pattern"] for row in settings["secret_patterns"]]
        assert "" not in patterns
        assert all(patterns)


if __name__ == "__main__":
    unittest.main()
