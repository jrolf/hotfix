"""One-call discovery and import of Cursor and Claude Code customizations.

A person who asks "can you use my Cursor skills?" should get one tool call that lists
everything other tools keep on the machine, then one call that copies what they pick.
These tests use a temporary home holding ``.cursor/skills/a`` and ``.claude/skills/b``
and check that:

- ``discover_external`` lists both, grouped, each marked available;
- ``import_external`` with ``names=["a"]`` installs only ``a``, which then shows up in
  ``introspect_extensions``, and ``b`` stays available;
- the Zone 2 "found, not imported" note appears, and after importing everything it is
  gone from the next epoch's context;
- without an approving message, import asks through a card instead of copying.
"""

import json
import os
import tempfile
import unittest

from hotfix_harness.roles.strategist import StrategistSession


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class _NoLLM:
    """The tools under test never call the model."""

    def chat(self, messages, tools=None, params=None, stream_fn=None):
        return {"content": "Done.", "tool_calls": []}


class ExternalImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.user_home = os.path.join(root, "home")
        self.hotfix_home = os.path.join(root, "hotfix_home")
        self.cwd = os.path.join(root, "repo")
        for folder in (self.user_home, self.hotfix_home, self.cwd):
            os.makedirs(folder)
        _write(self.user_home, ".cursor/skills/a/SKILL.md", "---\nname: a\ndescription: Skill A from Cursor\n---\n\nDo A.\n")
        _write(self.user_home, ".claude/skills/b/SKILL.md", "---\nname: b\ndescription: Skill B from Claude\n---\n\nDo B.\n")
        self.session = StrategistSession(
            cwd=self.cwd,
            llm_builder=lambda role=None: (_NoLLM(), {"provider": "openrouter", "model": "test", "name": "test"}),
            config={"profile": "interactive", "session_mode": "agent"},
            home_dir=self.hotfix_home,
        )
        self.session._external_user_home = self.user_home
        self.suspended = []
        self.tools = {t.name: t for t in self.session.build_strategist_tools()}

    def tearDown(self):
        self.tmp.cleanup()

    def _capability(self, **kwargs):
        return json.loads(self.tools["manage_capability"].fn(**kwargs))

    def _statuses(self):
        found = self._capability(action="discover_external")
        statuses = {}
        for group in found["groups"]:
            for item in group["items"]:
                statuses[(group["ecosystem"], item["name"])] = item["status"]
        return found, statuses

    def test_discover_then_import_one_by_name(self):
        found, statuses = self._statuses()
        self.assertEqual(statuses, {("cursor", "a"): "available", ("claude", "b"): "available"})
        self.assertEqual(found["not_imported"], 2)

        self.session.capability_manager.mint_human_turn_token("Yes, import it")
        result = self._capability(action="import_external", names=["a"])

        self.assertEqual([item["rel_dest"] for item in result["imported"]], ["skills/a/SKILL.md"])
        self.assertTrue(os.path.isfile(os.path.join(self.hotfix_home, "skills", "a", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(self.hotfix_home, "skills", "b")))
        skill_names = [skill["name"] for skill in self.session.introspect_extensions()["skills"]]
        self.assertIn("a", skill_names)
        self.assertNotIn("b", skill_names)
        _found, statuses = self._statuses()
        self.assertEqual(statuses[("cursor", "a")], "imported")
        self.assertEqual(statuses[("claude", "b")], "available")

    def test_zone2_hint_appears_once_and_is_gone_after_import(self):
        before = self.session._build_zone2_strategist_context("conversation")
        self.assertIn("Found on this machine, not imported: 1 Claude Code skill, 1 Cursor skill.", before)
        self.assertIn("discover_external", before)

        self.session.capability_manager.mint_human_turn_token("Yes, import all of them")
        self._capability(action="import_external", names=["all"])

        after = self.session._build_zone2_strategist_context("conversation")
        self.assertNotIn("Found on this machine", after)

    def test_without_an_approving_message_import_asks_first(self):
        self.session.capability_manager.clear_human_turn_token()
        result = self._capability(action="import_external", names=["b"])

        self.assertTrue(result["approval_required"])
        self.assertEqual([item["name"] for item in result["items"]], ["b"])
        self.assertFalse(os.path.exists(os.path.join(self.hotfix_home, "skills", "b")))
        pending = (self.session.memory.get_suspension() or {}).get("pending") or {}
        self.assertEqual(pending.get("kind"), "external_import_approval")

        # Answering the card with its Import choice copies exactly what it listed.
        reply = self.session.intercept_pending_answer("Import")
        self.assertIn("imported 1 item", reply)
        self.assertTrue(os.path.isfile(os.path.join(self.hotfix_home, "skills", "b", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(self.hotfix_home, "skills", "a")))


if __name__ == "__main__":
    unittest.main()
