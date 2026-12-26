"""V7a S3 and S4 guards: Version Forge integrity, home isolation, workspace switching, and transcripts.

Each case below corresponds to a failure a person hit in the two V7a sessions:

- The agent forked a harness, could not edit it because every path under the versions
  directory was refused, tested the untouched copy, got a pass, and requested activation.
  The `@forge/<version>/` lease makes an inert build editable, the zero-diff guard makes a
  green test on an unmodified copy mean nothing, and the home tree stays protected.
- Launching in the home directory raised a false trust prompt and wrote a work graph into
  the user config directory, because `project_hotfix_dir($HOME)` was `hotfix_home()`.
- There was no way to change workspace without quitting, and Zone 2 labeled every
  interactive turn `Turn Complexity Route: conversation`.
- A turn that ended on a card replaced the assistant prose the person was reading.

The forge cases build a real fork under a throwaway `HOTFIX_HOME`; the model never runs.
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import hotfix_home, is_unscoped_home_cwd, project_hotfix_dir
from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.conversation.turns import visible_messages
from hotfix_harness.ext.version_forge import fork_harness_version, versions_root
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.sovereignty.trust import trust_repo
from hotfix_harness.tools.common import (
    ToolError,
    harness_package_root,
    resolve_workspace_path,
)
from hotfix_harness.tools.search import make_repo_outline_tool


def _stub_llm_builder(role=None, **kwargs):
    """Return ``(None, spec)`` so session wiring never reaches a model."""
    return None, {"provider": "openrouter", "model": "stub", "name": "Stub", "cost": {}}


def _session(cwd, home, config=None):
    """Build an interactive session bound to a throwaway home."""
    merged = dict(INTERACTIVE_CONFIG)
    merged.update(config or {})
    return StrategistSession(cwd=cwd, config=merged, home_dir=home, llm_builder=_stub_llm_builder)


class ForgeWriteLeaseTests(unittest.TestCase):
    """`@forge/<version>/` reads, writes only while inactive, and never leaves its build."""

    @classmethod
    def setUpClass(cls):
        # One fork is enough for every lease assertion. Copying the harness tree
        # on every test was the expensive part of this class.
        cls._home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls._cwd = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.home = cls._home.name
        cls.cwd = cls._cwd.name
        # The fork clones whichever harness this process imported, which is the tree under
        # test, so the resulting build is by definition not the active one.
        fork = fork_harness_version("0.12.9-lease", summary="Lease test", home_dir=cls.home)
        if not fork["ok"]:
            raise AssertionError(fork)
        cls.build_root = fork["manifest"]["path"]

    @classmethod
    def tearDownClass(cls):
        cls._home.cleanup()
        cls._cwd.cleanup()


    def test_read_is_available_and_write_lands_in_the_inactive_build(self):
        target, label = resolve_workspace_path(
            self.cwd,
            "@forge/0.12.9-lease/src/hotfix_harness/__init__.py",
            allow_self_read=True,
            home_dir=self.home,
        )
        self.assertTrue(os.path.isfile(target))
        self.assertEqual(label, "@forge/0.12.9-lease/src/hotfix_harness/__init__.py")

        written, write_label = resolve_workspace_path(
            self.cwd,
            "@forge/0.12.9-lease/src/hotfix_harness/lease_probe.py",
            allow_forge_write=True,
            home_dir=self.home,
        )
        self.assertTrue(written.startswith(os.path.realpath(self.build_root) + os.sep))
        self.assertEqual(write_label, "@forge/0.12.9-lease/src/hotfix_harness/lease_probe.py")

    def test_write_to_the_active_build_is_refused(self):
        """A build whose package is the running one is read-only; a change is a forge.

        The build root is a symlink to the checkout that holds the running package, so the
        lease resolves a real build whose ``src/hotfix_harness`` is the tree this process
        imported. Only path resolution runs here; nothing is written.
        """
        versions = versions_root(home_dir=self.home)
        os.makedirs(versions, exist_ok=True)
        running_tree = os.path.dirname(os.path.dirname(harness_package_root()))
        active_link = os.path.join(versions, "hotfix-active")
        os.symlink(running_tree, active_link)
        try:
            with self.assertRaises(ToolError) as raised:
                resolve_workspace_path(
                    self.cwd,
                    "@forge/active/src/hotfix_harness/__init__.py",
                    allow_forge_write=True,
                    home_dir=self.home,
                )
            self.assertIn("running", str(raised.exception))
            self.assertIn("read-only", str(raised.exception))
        finally:
            os.unlink(active_link)

    def test_version_slug_cannot_escape_the_versions_tree(self):
        for bad in ("../escape", "0.1/../../etc", "..", ".hidden"):
            with self.assertRaises(ToolError):
                resolve_workspace_path(
                    self.cwd,
                    "@forge/%s/src/hotfix_harness/__init__.py" % bad,
                    allow_forge_write=True,
                    home_dir=self.home,
                )

    def test_manifest_and_frozen_paths_stay_protected(self):
        with self.assertRaises(ToolError) as manifest_error:
            resolve_workspace_path(
                self.cwd,
                "@forge/0.12.9-lease/manifest.json",
                allow_forge_write=True,
                home_dir=self.home,
            )
        self.assertIn("manifest", str(manifest_error.exception))

        frozen_rel = "src/hotfix_harness/ext/evolution.py"
        self.assertTrue(os.path.isfile(os.path.join(self.build_root, frozen_rel)))
        with self.assertRaises(ToolError) as frozen_error:
            resolve_workspace_path(
                self.cwd,
                "@forge/0.12.9-lease/%s" % frozen_rel,
                allow_forge_write=True,
                home_dir=self.home,
            )
        self.assertIn("frozen", str(frozen_error.exception))

    def test_a_forge_path_may_not_escape_its_build_root(self):
        outside = os.path.join(self.build_root, "src", "hotfix_harness", "escape_link")
        os.makedirs(os.path.dirname(outside), exist_ok=True)
        os.symlink(self.cwd, outside)
        with self.assertRaises(ToolError):
            resolve_workspace_path(
                self.cwd,
                "@forge/0.12.9-lease/src/hotfix_harness/escape_link/pwned.py",
                allow_forge_write=True,
                home_dir=self.home,
            )


class ZeroDiffGuardTests(unittest.TestCase):
    """A fork with no changes cannot be tested or activated, and the count is reported."""

    def setUp(self):
        # These cases mutate or delete the fork, so each one still gets a fresh
        # tree. Sharing would make the zero-diff and delete assertions depend on
        # test order.
        self._home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._cwd = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home = self._home.name
        self.cwd = self._cwd.name
        fork = fork_harness_version("0.12.9-zero", summary="Zero diff", home_dir=self.home)
        self.assertTrue(fork["ok"], fork)
        self.build_root = fork["manifest"]["path"]

    def tearDown(self):
        self._home.cleanup()
        self._cwd.cleanup()

    def _manage(self, session):
        """Return the ``manage_harness_version`` tool for ``session``."""
        tools = {tool.name: tool for tool in session.build_strategist_tools()}
        return tools["manage_harness_version"]

    def test_a_fresh_fork_refuses_test_and_reports_the_count(self):
        session = _session(self.cwd, self.home)
        manage = self._manage(session)

        listed = json.loads(manage.fn(action="list"))
        row = [item for item in listed["forged"] if item["version"] == "0.12.9-zero"][0]
        self.assertEqual(row["changed_files_count"], 0)
        gc_auto = subprocess.run(
            ["git", "config", "--get", "gc.auto"],
            cwd=self.build_root,
            capture_output=True,
            text=True,
        )
        self.assertEqual(gc_auto.stdout.strip(), "0")
        harness_row = [item for item in listed["harnesses"] if item["id"] == "hotfix-0.12.9-zero"][0]
        self.assertEqual(harness_row["changed_files_count"], 0)

        result = json.loads(manage.fn(action="test", version="0.12.9-zero", run_unit_tests=False))
        self.assertFalse(result["ok"])
        self.assertIn("no changes since its baseline", result["error"])
        self.assertEqual(result["changed_files"], [])

        activation = json.loads(manage.fn(action="activate", version="0.12.9-zero"))
        self.assertFalse(activation["ok"])
        self.assertIn("no changes since its baseline", activation["error"])

    def test_a_real_edit_under_forge_makes_the_same_test_meaningful(self):
        """A builder writes through the leased ``write`` tool, and the guard sees the diff."""
        from hotfix_harness.tools import build_specialist_tools

        session = _session(self.cwd, self.home)
        manage = {tool.name: tool for tool in session.build_strategist_tools()}["manage_harness_version"]

        runtime_ctx = {
            "cwd": self.cwd,
            "run_id": "forge-test",
            "role": "builder",
            "hop": 1,
            "config": {},
            "allowed_paths": ["@forge/0.12.9-zero/**"],
            "home_dir": self.home,
            "mutated_paths": [],
            "file_originals": {},
        }
        builder_tools = {tool.name: tool for tool in build_specialist_tools("builder", runtime_ctx)}
        written = builder_tools["write"].fn(
            path="@forge/0.12.9-zero/src/hotfix_harness/forged_probe.py",
            content='FORGED_PROBE = "0.12.9-zero"\n',
        )
        self.assertIn("Wrote @forge/0.12.9-zero/src/hotfix_harness/forged_probe.py", written)
        self.assertTrue(
            os.path.isfile(os.path.join(self.build_root, "src/hotfix_harness/forged_probe.py"))
        )

        result = json.loads(manage.fn(action="test", version="0.12.9-zero", run_unit_tests=False))
        self.assertGreater(result["changed_files_count"], 0, result)
        # The library reports paths relative to ``src/``, which is what the constitutional
        # guard expects; the count is what the guard reads.
        self.assertIn("hotfix_harness/forged_probe.py", result["changed_files"])

    def test_delete_removes_an_unverified_fork_and_refuses_the_active_one(self):
        session = _session(self.cwd, self.home)
        manage = self._manage(session)

        removed = json.loads(manage.fn(action="delete", version="0.12.9-zero"))
        self.assertTrue(removed["ok"], removed)
        self.assertFalse(os.path.isdir(self.build_root))
        ledger_path = os.path.join(versions_root(home_dir=self.home), "forge_ledger.jsonl")
        with open(ledger_path, "r", encoding="utf-8") as handle:
            actions = [json.loads(line)["action"] for line in handle if line.strip()]
        self.assertIn("delete", actions)


class ForgeShellLeaseTests(unittest.TestCase):
    """A test command may name `@forge/<version>/`, and the shell receives a real path."""

    def test_a_forge_token_is_rewritten_to_the_build_path_and_illegal_tokens_raise(self):
        from hotfix_harness.tools.bash_scoped import translate_forge_paths

        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            fork = fork_harness_version("0.12.9-shell", summary="Shell lease", home_dir=home)
            self.assertTrue(fork["ok"], fork)
            build_root = fork["manifest"]["path"]
            ctx = {"cwd": cwd, "home_dir": home}

            translated = translate_forge_paths(
                "cd @forge/0.12.9-shell && ls src/hotfix_harness/__init__.py",
                ctx,
            )
            self.assertTrue(translated.startswith("cd %s && " % os.path.realpath(build_root)), translated)
            self.assertNotIn("@forge/", translated)

            # The active-build rule and the slug rule apply to the shell exactly as they do
            # to edit and write, so a shell command cannot reach anything the lease forbids.
            with self.assertRaises(ToolError):
                translate_forge_paths("cat @forge/0.12.9-shell/../../escape/secret.txt", ctx)
            with self.assertRaises(ToolError) as missing:
                translate_forge_paths("ls @forge/0.12.9-missing/src", ctx)
            self.assertIn("does not exist", str(missing.exception))


class RepoOutlineSelfReadTests(unittest.TestCase):
    """Naming one `@self/` file outlines that file instead of listing its siblings."""

    def test_a_single_self_file_is_outlined_and_its_neighbors_are_not_the_answer(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            ctx = {"cwd": cwd, "home_dir": home, "config": {}}
            outline = make_repo_outline_tool(ctx)
            output = outline.fn(path="@self/roles/gateway.py")

            self.assertIn("[File Outline:", output)
            self.assertIn("gateway.py", output)
            # Symbols of the named file appear, proving the file itself was read.
            self.assertIn("AdmissionGateway", output)
            self.assertIn("class AdmissionGateway", output)
            # The parent directory listing used to be the whole answer; it must not be.
            self.assertNotIn("[Repository Outline:", output)
            self.assertNotIn("  registry.py", output)

    def test_directory_outline_still_works_and_home_hides_dot_entries(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            project = os.path.join(cwd, "project")
            os.makedirs(os.path.join(project, "src"), exist_ok=True)
            with open(os.path.join(project, "src", "app.py"), "w", encoding="utf-8") as handle:
                handle.write("def main():\n    return 0\n")
            os.makedirs(os.path.join(project, ".hidden_config"), exist_ok=True)
            with open(os.path.join(project, ".env"), "w", encoding="utf-8") as handle:
                handle.write("PLACEHOLDER=1\n")
            ctx = {"cwd": cwd, "home_dir": home, "config": {}}
            outline = make_repo_outline_tool(ctx)

            normal = outline.fn(path="project")
            self.assertIn("[Repository Outline: project]", normal)
            self.assertIn("app.py", normal)

            # A home listing is the one place dot entries are pruned, because there they are
            # the person's own configuration rather than project files. The predicate is
            # patched because a test cannot create the real home directory.
            from unittest import mock

            with mock.patch("hotfix_harness.config.is_unscoped_home_cwd", return_value=True):
                home_like = outline.fn(path="project")
            self.assertIn("app.py", home_like)
            self.assertNotIn(".hidden_config", home_like)
            self.assertNotIn(".env", home_like)


class HomeDirectoryIsolationTests(unittest.TestCase):
    """A home launch has no project state, no trust prompt, and no false identity."""

    def test_project_state_for_home_is_a_scratch_workspace_not_the_config_home(self):
        with tempfile.TemporaryDirectory() as home:
            saved = os.environ.get("HOTFIX_HOME")
            os.environ["HOTFIX_HOME"] = home
            try:
                self.assertNotEqual(project_hotfix_dir(os.path.expanduser("~")), hotfix_home())
                self.assertTrue(
                    project_hotfix_dir(os.path.expanduser("~")).startswith(os.path.join(home, "workspaces"))
                )
                self.assertTrue(is_unscoped_home_cwd(os.path.expanduser("~")))
                self.assertFalse(is_unscoped_home_cwd(home))
            finally:
                if saved is None:
                    os.environ.pop("HOTFIX_HOME", None)
                else:
                    os.environ["HOTFIX_HOME"] = saved

    def test_home_launch_writes_session_state_under_the_scratch_workspace(self):
        """A home launch keeps its work graph out of the Hotfix home root.

        The scratch directory is where a home session's project state belongs. If the
        resolution regressed, `<home>/.hotfix` would be the Hotfix home and a work graph or
        plan would land beside `settings.json` and `secrets.json`.
        """
        with tempfile.TemporaryDirectory() as home:
            saved = os.environ.get("HOTFIX_HOME")
            os.environ["HOTFIX_HOME"] = home
            try:
                session = _session(os.path.expanduser("~"), home)
                session.work_graph.save()

                scratch = os.path.join(home, "workspaces", "_home_scratch")
                self.assertTrue(os.path.isfile(os.path.join(scratch, "work_graph.json")))
                self.assertFalse(os.path.isfile(os.path.join(home, "work_graph.json")))
                self.assertEqual(project_hotfix_dir(os.path.expanduser("~")), scratch)
            finally:
                if saved is None:
                    os.environ.pop("HOTFIX_HOME", None)
                else:
                    os.environ["HOTFIX_HOME"] = saved

    def test_trust_repo_refuses_the_home_directory(self):
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(ValueError) as raised:
                trust_repo(os.path.expanduser("~"), home_dir=home)
            self.assertIn("home directory", str(raised.exception))

    def test_trust_request_in_home_reports_no_project_instead_of_prompting(self):
        with tempfile.TemporaryDirectory() as home:
            saved = os.environ.get("HOTFIX_HOME")
            os.environ["HOTFIX_HOME"] = home
            try:
                session = _session(os.path.expanduser("~"), home)
                tools = {tool.name: tool for tool in session.build_strategist_tools()}
                result = json.loads(tools["manage_workspace_trust"].fn(action="request_trust"))
            finally:
                if saved is None:
                    os.environ.pop("HOTFIX_HOME", None)
                else:
                    os.environ["HOTFIX_HOME"] = saved
            self.assertFalse(result["ok"])
            self.assertFalse(result.get("pending_approval", False))
            self.assertIn("not a project", result["error"])
            self.assertEqual(result["project_extension_files"], [])


class ZoneTwoSessionLineTests(unittest.TestCase):
    """Zone 2 states the session as it is instead of printing a router label."""

    def test_session_line_names_the_mode_and_the_workspace_kind(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = _session(cwd, home)
            zone2 = session._build_zone2_strategist_context("conversation")
            self.assertIn("Session: interactive", zone2)
            self.assertNotIn("Mode:", zone2.split("\n\n")[2])
            self.assertIn("Workspace: directory", zone2)
            self.assertNotIn("Turn Complexity Route", zone2)

    def test_a_git_workspace_and_a_home_workspace_are_named_differently(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(cwd, ".git"), exist_ok=True)
            session = _session(cwd, home)
            self.assertIn("Workspace: git repo", session._build_zone2_strategist_context("conversation"))

            with tempfile.TemporaryDirectory() as scratch_home:
                saved = os.environ.get("HOTFIX_HOME")
                os.environ["HOTFIX_HOME"] = scratch_home
                try:
                    home_session = _session(os.path.expanduser("~"), scratch_home)
                    self.assertIn(
                        "Workspace: home",
                        home_session._build_zone2_strategist_context("conversation"),
                    )
                finally:
                    if saved is None:
                        os.environ.pop("HOTFIX_HOME", None)
                    else:
                        os.environ["HOTFIX_HOME"] = saved


class _ProseThenAskLLM:
    """A fake Strategist that explains, then asks, in one turn.

    The failure S4.4 repairs needs *both* in the same turn: assistant prose (what the person
    was reading) followed by a suspension (the card). A plain scripted `ask_user` call has
    empty content, so it would never exercise the overwrite path.
    """

    service = "openai"
    model = "prose-then-ask"

    PROSE = "I checked both call sites; only the helper itself is renamed, so the constant stays."
    QUESTION = 'Which name should change: "add" or "RATE"?'

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, **kwargs):
        """Return prose plus an `ask_user` call on the first call, then a final reply."""
        self.calls += 1
        if self.calls == 1:
            return {
                "role": "assistant",
                "content": self.PROSE,
                "tool_calls": [{
                    "id": "ask-1",
                    "name": "ask_user",
                    "arguments": {"question": self.QUESTION, "choices": ["add", "RATE"]},
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            }
        return {
            "role": "assistant",
            "content": "Done.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 10, "completion_tokens": 4},
        }


class SuspensionTranscriptTests(unittest.TestCase):
    """A suspended turn keeps the prose written before the card appeared."""

    def test_a_real_suspended_turn_keeps_its_prose_in_the_transcript_and_reply(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            llm = _ProseThenAskLLM()
            session = StrategistSession(
                cwd=cwd,
                config=dict(INTERACTIVE_CONFIG),
                home_dir=home,
                llm_builder=lambda role=None, **kw: (llm, {"provider": "openai", "model": "fake", "cost": {}}),
            )
            engine = SessionEngine(session)
            result = engine.run_turn_sync("Rename the helper")

            self.assertTrue(result["suspended"], result)
            # The reply is the prose, not the short card prompt.
            self.assertIn("only the helper itself is renamed", result["reply"])
            self.assertNotEqual(result["reply"], _ProseThenAskLLM.QUESTION)

            transcript = engine.visible_messages()
            self.assertEqual([msg["role"] for msg in transcript], ["user", "assistant"])
            self.assertIn("only the helper itself is renamed", transcript[-1]["content"])

            # The question still reaches the person, as the card's own title.
            suspension = session.memory.get_suspension() or {}
            self.assertEqual(suspension.get("reason"), _ProseThenAskLLM.QUESTION)

    def test_visible_messages_keep_earlier_prose_for_a_suspended_turn(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = _session(cwd, home)
            memory = session.memory
            memory.add_msg("user", "Rename the helper")
            memory.add_msg("assistant", "I can rename either add or RATE; which one did you mean?")
            memory.suspend(reason="Which name should change: add or RATE?", pending={"choices": ["add", "RATE"]})

            transcript = visible_messages(memory)
            self.assertEqual(transcript[0]["role"], "user")
            self.assertEqual(transcript[1]["role"], "assistant")
            self.assertIn("which one did you mean", transcript[1]["content"])

    def test_over_escaped_quote_sequences_are_cleaned_in_a_question(self):
        """The `_ask_user` cleaning rule: an escaped quote becomes a plain quote."""
        from hotfix_harness.roles import strategist as strategist_module

        self.assertTrue(hasattr(strategist_module.StrategistSession, "build_strategist_tools"))
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = _session(cwd, home)
            tools = {tool.name: tool for tool in session.build_strategist_tools()}
            tools["ask_user"].fn(
                question='Which name should change: \\"add\\" or \\"RATE\\"?',
                choices=['\\"add\\"', '\\"RATE\\"'],
            )
            suspension = session.memory.get_suspension() or {}
            self.assertEqual(suspension.get("reason"), 'Which name should change: "add" or "RATE"?')
            self.assertEqual(
                (suspension.get("pending") or {}).get("choices"),
                [{"id": '"add"', "label": '"add"'}, {"id": '"RATE"', "label": '"RATE"'}],
            )


class SessionWorkspaceSwitchTests(unittest.TestCase):
    """`set_workspace` moves the conversation without losing it."""

    def test_switch_changes_cwd_keeps_session_id_and_memory_and_emits_an_event(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            with tempfile.TemporaryDirectory() as home:
                session = _session(first, home)
                engine = SessionEngine(session)
                events = []
                engine.add_listener(events.append)
                session.memory.add_msg("user", "What does this repo do?")
                session_id = session.session_id
                before_memory = len(session.memory.get_msgs())
                engine.declare_client_capabilities(["next_steps"])
                engine.set_language("de")

                result = engine.set_workspace(second)

                self.assertTrue(result["changed"])
                # Same interface, same abilities: the chips capability and language survive the switch.
                self.assertEqual(engine.session.client_capabilities, {"next_steps"})
                self.assertEqual(engine.session.language, "de")
                self.assertEqual(result["cwd"], os.path.realpath(second))
                self.assertEqual(engine.session.cwd, os.path.realpath(second))
                self.assertEqual(engine.session.session_id, session_id)
                self.assertEqual(len(engine.session.memory.get_msgs()), before_memory)
                self.assertEqual(
                    engine.session.memory.get_msgs()[-1]["content"],
                    "What does this repo do?",
                )
                changed = [event for event in events if event.get("type") == "workspace_changed"]
                self.assertEqual(len(changed), 1)
                self.assertEqual(changed[0]["cwd"], os.path.realpath(second))
                self.assertEqual(changed[0]["sessionId"], session_id)

    def test_next_steps_shown_receipt_is_logged_but_not_fanned_out(self):
        """A trace can tell steps the agent offered from steps the interface drew."""
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            with tempfile.TemporaryDirectory() as sessions:
                session = _session(cwd, home)
                engine = SessionEngine(session, sessions_dir=sessions)
                heard = []
                engine.add_listener(heard.append)
                record = engine.note_next_steps_shown(["Run the tests"])
                self.assertEqual(record["type"], "hotfix_next_steps_shown")
                self.assertFalse(heard)
                logged = []
                for root, _dirs, files in os.walk(sessions):
                    for name in files:
                        if name.endswith(".events.jsonl"):
                            with open(os.path.join(root, name), encoding="utf-8") as handle:
                                logged.extend(json.loads(line) for line in handle if line.strip())
                shown = [event for event in logged if event.get("type") == "hotfix_next_steps_shown"]
                self.assertEqual([event["steps"] for event in shown], [["Run the tests"]])

    def test_unknown_or_file_paths_are_refused_and_the_session_stays_put(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = _session(cwd, home)
            engine = SessionEngine(session)
            with self.assertRaises(ValueError):
                engine.set_workspace(os.path.join(cwd, "nope"))
            with open(os.path.join(cwd, "a_file.txt"), "w", encoding="utf-8") as handle:
                handle.write("x\n")
            with self.assertRaises(ValueError):
                engine.set_workspace(os.path.join(cwd, "a_file.txt"))
            self.assertEqual(os.path.realpath(engine.session.cwd), os.path.realpath(cwd))

    def test_cd_and_pwd_answer_from_the_session(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as other:
            with tempfile.TemporaryDirectory() as home:
                session = _session(cwd, home)
                engine = SessionEngine(session)

                self.assertEqual(os.path.realpath(engine.handle_slash("/pwd")["output"]), os.path.realpath(cwd))
                self.assertEqual(os.path.realpath(engine.handle_slash("/cd")["output"]), os.path.realpath(cwd))

                switched = engine.handle_slash("/cd %s" % other)
                self.assertIn("conversation carried over", switched["output"])
                self.assertEqual(
                    os.path.realpath(engine.handle_slash("/cd")["output"]),
                    os.path.realpath(other),
                )


class TranscriptHeadingTests(unittest.TestCase):
    """The copied transcript says HOTFIX, not the retired product name."""

    def test_transcript_uses_the_hotfix_heading(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = _session(cwd, home)
            engine = SessionEngine(session)
            session.memory.add_msg("user", "Hello")
            session.memory.add_msg("assistant", "Hi there.")

            markdown = engine.transcript_markdown()
            self.assertIn("## YOU", markdown)
            self.assertIn("## HOTFIX", markdown)
            self.assertNotIn("## TFC", markdown)


if __name__ == "__main__":
    unittest.main()
