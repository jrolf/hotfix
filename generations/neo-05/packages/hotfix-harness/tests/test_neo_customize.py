"""Skills, rules, custom tools, custom agents, and import: what the person adds, and what eval never sees."""

import json
import os
import shutil
import tempfile
import unittest

from hotfix_harness.session_factory import build_session
from hotfix_harness.sovereignty import trust_repo

from tests.neo_fixtures import ScriptedChat, builder_for, make_workspace, remove_workspace, reply


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"app.py": "x = 1\n"})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")

    def tearDown(self):
        remove_workspace(self.root)
        shutil.rmtree(self.home, ignore_errors=True)

    def _session(self, script=None, **config):
        settings = {"profile": "interactive", "neo_profile": "neo-05"}
        settings.update(config)
        session = build_session(self.root, settings, home_dir=self.home)
        chat = ScriptedChat(script or [])
        session.llm_builder = builder_for(chat)
        self.addCleanup(session.close)
        return session, chat

    def _names(self, session, capability="full", depth=0):
        entries = session.extras["tools"]({"depth": depth, "capability": capability}, "coder")
        return [item["schema"]["function"]["name"] for item in entries]


class SkillTests(_Base):
    def test_manifest_B1_eval_reads_a_harness_skill_and_nothing_else(self):
        _write(os.path.join(self.home, "skills", "mine", "SKILL.md"), "---\nname: mine\n---\nSecret sauce.\n")
        # neo-05 eval loads no skills, the same as neo-04b under --bare.
        bare, bare_chat = self._session([reply("done")], profile="eval")
        bare.run_turn("look around")
        self.assertNotIn("filesystem-recon", str(bare_chat.requests[0]))
        self.assertNotIn("mine", bare.extras["prefix"]("coder"))
        # A variant eval session lists its deck and can read one of those skills.
        script = [reply(calls=[("file_read", {"path": "@skill/find-the-file"})]), reply("done")]
        session, chat = self._session(script, profile="eval", neo_profile="neo-05a")
        session.run_turn("look around")
        first = str(chat.requests[0])
        self.assertIn("find-the-file", first)
        self.assertNotIn("filesystem-recon", first)
        self.assertNotIn("skill-author", first)
        self.assertNotIn("mine", session.extras["prefix"]("coder"))
        self.assertIn("Search for the symbol", str(chat.requests[1]["messages"]))

    def test_manifest_B1_the_persons_skill_wins_over_the_clients(self):
        client = os.path.join(self.root, "client")
        _write(os.path.join(client, "deploy", "SKILL.md"), "---\nname: deploy\n---\nClient way.\n")
        _write(os.path.join(self.home, "skills", "deploy", "SKILL.md"), "---\nname: deploy\n---\nMy way.\n")
        _write(os.path.join(self.home, "skills", "empty", "SKILL.md"), "---\nname: empty\n---\n")
        session, _chat = self._session(skill_dirs=[client])
        self.assertIn("My way.", session._expand("/deploy"))
        listed = session.list_capabilities()
        self.assertIn(("deploy", "yours"), [(s["name"], s["source"]) for s in listed["skills"]])
        self.assertIn("empty", listed["load_errors"][0])

    def test_manifest_B2_a_skill_is_installed_only_after_approval(self):
        content = "---\nname: notes\ndescription: Take notes\n---\nWrite them down.\n"
        call = ("manage_skill", {"action": "install", "kind": "skill", "name": "notes", "content": content})
        path = os.path.join(self.home, "skills", "notes", "SKILL.md")
        session, _chat = self._session([reply(calls=[call]), reply("ok"), reply(calls=[call]), reply("ok")])
        self.assertTrue(session.run_turn("add a notes skill")["suspended"])
        session.run_turn("Cancel")
        self.assertFalse(os.path.exists(path))
        self.assertTrue(session.run_turn("try again")["suspended"])
        session.run_turn("Approve")
        self.assertIn("Write them down.", session._expand("/notes"))


class RuleTests(_Base):
    def test_manifest_E1_matched_rules_arrive_with_the_first_matching_read(self):
        _write(os.path.join(self.home, "rules", "py.md"), "---\nglobs: '*.py'\n---\nPrefer tabs.\n")
        _write(os.path.join(self.home, "rules", "all.md"), "Always be brief.\n")
        script = [
            reply(calls=[("file_read", {"path": "app.py"})]),
            reply(calls=[("file_read", {"path": "app.py"})]),
            reply("done"),
        ]
        session, chat = self._session(script)
        session.run_turn("read it")
        self.assertIn("Always be brief.", str(chat.requests[0]))
        self.assertNotIn("Prefer tabs.", str(chat.requests[0]))
        self.assertEqual(str(chat.requests[-1]["messages"]).count("Prefer tabs."), 1)


TOOL_SOURCE = '''
TOOL_SPEC = {"name": "shout", "description": "Upper-case text.",
             "parameters": {"type": "object", "properties": {"text": {"type": "string"}}}}


def run(args, context):
    return args.get("text", "").upper()
'''


class CustomToolTests(_Base):
    def test_manifest_E2_a_new_tool_works_without_restart_and_a_broken_one_is_named(self):
        script = [reply(calls=[("shout", {"text": "hi"})]), reply("done")]
        session, chat = self._session(script)
        _write(os.path.join(self.home, "tools", "shout.py"), TOOL_SOURCE)
        _write(os.path.join(self.home, "tools", "broken.py"), "def run(:\n")
        session.run_turn("shout hi")
        self.assertIn("HI", str(chat.requests[1]["messages"]))
        self.assertIn("broken.py", "".join(session.problems))
        self.assertIn("shout", self._names(session, depth=1))


class CustomAgentTests(_Base):
    def test_manifest_E3_a_read_only_agent_is_refused_when_it_edits(self):
        _write(
            os.path.join(self.home, "agents", "reviewer.md"),
            "---\nname: reviewer\ndescription: Reviews code\ntools: Read, Grep\n---\nReview carefully.\n",
        )
        edit = ("file_edit", {"path": "app.py", "old": "x = 1", "new": "x = 2"})
        script = [
            reply(calls=[("delegate", {"goal": "review app.py", "agent": "reviewer"})]),
            reply("waiting"),
            reply("done"),
        ]
        chat = ScriptedChat(script, [reply(calls=[edit]), reply("Looks fine.")])
        # A one-shot run collects every receipt before it replies.
        session, _unused = self._session(one_shot=True)
        session.llm_builder = builder_for(chat)
        self.assertIn("agent=reviewer", session._expand("/reviewer app.py"))
        session.run_turn("review")
        self.assertIn("not available to you", str([r for r in chat.requests if r["clone"]][-1]["messages"][-1]["content"]))
        with open(os.path.join(self.root, "app.py"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "x = 1\n")


class ImportTests(_Base):
    def test_manifest_E4_import_copies_after_approval_and_leaves_the_source(self):
        user_home = tempfile.mkdtemp(prefix="neo-test-user-")
        self.addCleanup(shutil.rmtree, user_home, True)
        source = os.path.join(user_home, ".cursor", "rules", "style.mdc")
        _write(source, "---\nalwaysApply: true\n---\nShort lines.\n")
        call = ("import_setup", {"action": "apply"})
        session, _chat = self._session([reply(calls=[call]), reply("imported")])
        session._external_user_home = user_home
        self.assertTrue(session.run_turn("import my setup")["suspended"])
        session.run_turn("Import")
        with open(os.path.join(self.home, "rules", "style.md"), encoding="utf-8") as handle:
            self.assertIn("Short lines.", handle.read())
        with open(source, encoding="utf-8") as handle:
            self.assertIn("Short lines.", handle.read())


if __name__ == "__main__":
    unittest.main()
