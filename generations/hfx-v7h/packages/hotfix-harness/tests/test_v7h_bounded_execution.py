"""V7h Bounded Execution: intent wall caps, root-scan rewrite, epoch memo, and refusal replay.

Everything here is hermetic: temp working directories (never home), a monkeypatched
``_execute_scrubbed_shell`` wherever the test only needs to see the timeout or the command
that would have run, and real shell runs only for tiny read-only commands in a temp dir.
"""

import os
import tempfile
import unittest
from unittest import mock

from thoughtflow import TOOL

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.tools import build_specialist_tools
from hotfix_harness.tools.bash_scoped import (
    bounded_timeout,
    classify_command_intent,
    make_bash_scoped_tool,
    rewrite_root_scan,
)
from hotfix_harness.tools.common import bump_workspace_epoch, workspace_epoch
from hotfix_harness.tools.edit import make_edit_tool
from hotfix_harness.tools.write import make_write_tool

EXEC = "hotfix_harness.tools.bash_scoped._execute_scrubbed_shell"


def _config(tmp, **overrides):
    """Return a bare eval config for ``tmp`` with the recon governor off, plus ``overrides``."""
    base = {"bare": True, "profile": "eval", "eval_enforcement": True, "bash_recon_max_consecutive": 0}
    base.update(overrides)
    return load_config(cwd=tmp, overrides=base)


def _ctx(tmp, **overrides):
    """Return a tool runtime context rooted at ``tmp`` with a whole-workspace lease."""
    return {"cwd": tmp, "config": _config(tmp, **overrides), "allowed_paths": ["**"], "mutated_paths": []}


class ClassificationTests(unittest.TestCase):
    """Intent classification and the per-intent wall caps."""

    def test_intents(self):
        """Test runners are checks, pure reads explore, and everything else (including scripts) other."""
        self.assertEqual(classify_command_intent("pytest -x tests"), "check")
        self.assertEqual(classify_command_intent("python3 -m unittest tests.test_a"), "check")
        self.assertEqual(classify_command_intent("./tb_exec 'ls'"), "check")
        self.assertEqual(classify_command_intent("cd pkg && go test ./..."), "check")
        self.assertEqual(classify_command_intent("npm run test"), "check")
        self.assertEqual(classify_command_intent("uv run pytest"), "check")
        self.assertEqual(classify_command_intent("make -j4 check"), "check")
        self.assertEqual(classify_command_intent("grep -rn foo src"), "explore")
        self.assertEqual(classify_command_intent("sed -n '1,20p' mod.py"), "explore")
        self.assertEqual(classify_command_intent("python s.py"), "other")
        self.assertEqual(classify_command_intent("make build"), "other")

    def test_mentioning_a_runner_is_not_running_it(self):
        """A search for the word pytest is exploration, not a test run."""
        self.assertEqual(classify_command_intent("grep -rn pytest src"), "explore")

    def test_bounded_timeout_caps(self):
        """The cap is the smaller of the request and the intent's limit, never below one second."""
        cfg = dict(DEFAULT_CONFIG)
        self.assertEqual(bounded_timeout("explore", 120, cfg), 10)
        self.assertEqual(bounded_timeout("explore", None, cfg), 10)
        self.assertEqual(bounded_timeout("explore", 3, cfg), 3)
        self.assertEqual(bounded_timeout("check", 600, cfg), 90)
        self.assertEqual(bounded_timeout("check", 30, cfg), 30)
        self.assertEqual(bounded_timeout("other", 600, cfg), 120)
        self.assertEqual(bounded_timeout("other", None, cfg), 120)
        self.assertEqual(bounded_timeout("other", -5, cfg), 1)
        self.assertEqual(bounded_timeout("check", "junk", cfg), 90)


class TimeoutPassthroughTests(unittest.TestCase):
    """The timeout that reaches the shell runner, with the kill switch on and off."""

    def _timeout_for(self, command, requested=120, **overrides):
        """Run ``command`` through ``bash_scoped`` and return the timeout the runner received."""
        with tempfile.TemporaryDirectory() as tmp:
            tool = make_bash_scoped_tool(_ctx(tmp, **overrides))
            with mock.patch(EXEC, return_value=(0, "ok")) as runner:
                tool.fn(command=command, timeout=requested)
            return runner.call_args.kwargs["timeout"]

    def test_explore_check_other_caps(self):
        """Explore gets 10 s, check 90 s, and other 120 s."""
        self.assertEqual(self._timeout_for("ls -la"), 10)
        self.assertEqual(self._timeout_for("pytest -x", requested=600), 90)
        self.assertEqual(self._timeout_for("python3 script.py", requested=600), 120)

    def test_kill_switch_passes_the_request_through(self):
        """With bounded execution off the requested timeout is untouched."""
        self.assertEqual(self._timeout_for("ls -la", enable_bounded_execution=False), 120)
        self.assertEqual(self._timeout_for("pytest -x", requested=600, enable_bounded_execution=False), 600)

    def test_timeout_note_names_the_cap(self):
        """A timed-out explore or check command is told why and how to narrow it."""
        with tempfile.TemporaryDirectory() as tmp:
            events = []
            ctx = _ctx(tmp)
            ctx["emit_event"] = events.append
            # Shaped like the specialist runtime (seeded stats), so no fallback event is due.
            ctx["_bounded_stats"] = {}
            tool = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(124, "partial\n[Timed out after 10s]")):
                result = tool.fn(command="ls -R .")
            self.assertIn("Bounded execution: explore commands stop after 10s", result)
            self.assertEqual(events, [{"type": "hotfix_bounded_exec", "kind": "timeout", "intent": "explore"}])
            self.assertEqual(ctx["_bounded_stats"]["timeout"], 1)


class MemoTests(unittest.TestCase):
    """The snapshot-keyed memo of repeated read-only commands."""

    def test_second_identical_explore_is_cached_until_a_write(self):
        """A repeat is replayed; an ``edit`` or ``write`` bumps the epoch and the next run is real."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("one\n")
            ctx = _ctx(tmp)
            bash = make_bash_scoped_tool(ctx)
            edit = make_edit_tool(ctx)
            write = make_write_tool(ctx)

            first = bash.fn(command="cat a.txt")
            second = bash.fn(command="cat   a.txt")
            self.assertIn("[exit_code=0]", first)
            self.assertNotIn("Same command already ran", first)
            self.assertIn("[exit_code=0]", second)
            self.assertIn("Same command already ran and no file has changed since", second)
            self.assertIn("one", second)

            edit.fn(path="a.txt", edits=[{"oldText": "one", "newText": "two"}])
            third = bash.fn(command="cat a.txt")
            self.assertNotIn("Same command already ran", third)
            self.assertIn("two", third)

            write.fn(path="a.txt", content="three\n")
            fourth = bash.fn(command="cat a.txt")
            self.assertNotIn("Same command already ran", fourth)
            self.assertIn("three", fourth)
            self.assertEqual(ctx["_bounded_stats"]["memo_hit"], 1)

    def test_check_and_other_commands_are_never_cached(self):
        """Only explore commands are memoized, and a non-explore command bumps the epoch."""
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _ctx(tmp)
            bash = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(0, "ran")) as runner:
                for command in ("pytest -x", "pytest -x", "python3 s.py", "python3 s.py"):
                    result = bash.fn(command=command)
                    self.assertNotIn("Same command already ran", result)
            self.assertEqual(runner.call_count, 4)
            self.assertEqual(workspace_epoch(ctx), 4)

    def test_a_non_explore_command_invalidates_the_memo(self):
        """A script run between two identical reads forces the second read to execute."""
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _ctx(tmp)
            bash = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(0, "out")) as runner:
                bash.fn(command="ls")
                bash.fn(command="python3 s.py")
                bash.fn(command="ls")
            self.assertEqual(runner.call_count, 3)

    def test_kill_switch_never_caches(self):
        """With bounded execution off every identical read runs."""
        with tempfile.TemporaryDirectory() as tmp:
            bash = make_bash_scoped_tool(_ctx(tmp, enable_bounded_execution=False))
            with mock.patch(EXEC, return_value=(0, "out")) as runner:
                bash.fn(command="ls")
                bash.fn(command="ls")
            self.assertEqual(runner.call_count, 2)

    def test_memo_switch_alone_disables_caching(self):
        """``bounded_memo_reads=False`` keeps the caps but stops the replay."""
        with tempfile.TemporaryDirectory() as tmp:
            bash = make_bash_scoped_tool(_ctx(tmp, bounded_memo_reads=False))
            with mock.patch(EXEC, return_value=(0, "out")) as runner:
                bash.fn(command="ls")
                bash.fn(command="ls")
            self.assertEqual(runner.call_count, 2)
            self.assertEqual(runner.call_args.kwargs["timeout"], 10)

    def test_delegation_bumps_the_parent_epoch(self):
        """A finished sub-delegation invalidates the parent's memo, since a child may have written files."""
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _ctx(tmp)
            delegate = TOOL(
                name="delegate_task",
                description="d",
                parameters={"type": "object", "properties": {}},
                fn=lambda: "done",
            )
            tools = {t.name: t for t in build_specialist_tools("builder", ctx, delegate_tool=delegate)}
            before = workspace_epoch(ctx)
            self.assertEqual(tools["delegate_task"].fn(), "done")
            self.assertEqual(workspace_epoch(ctx), before + 1)

    def test_epoch_helpers(self):
        """The epoch starts at zero and counts bumps."""
        ctx = {}
        self.assertEqual(workspace_epoch(ctx), 0)
        bump_workspace_epoch(ctx)
        bump_workspace_epoch(ctx)
        self.assertEqual(workspace_epoch(ctx), 2)


class RootScanTests(unittest.TestCase):
    """Root-wide scans are rewritten to the workspace; compound forms keep the refusal."""

    def test_rewrite_helper(self):
        """Only root words change; a root-looking pattern, pipes, and a home cwd are left alone."""
        with tempfile.TemporaryDirectory() as tmp:
            new_cmd, note = rewrite_root_scan("grep -rn TODO ~", tmp)
            self.assertEqual(new_cmd, "grep -rn TODO .")
            self.assertIn("narrowed to the workspace", note)
            self.assertEqual(rewrite_root_scan("grep -r / /", tmp)[0], "grep -r / .")
            self.assertEqual(rewrite_root_scan("find / -name '*.py' 2>/dev/null", tmp)[0], "find . -name '*.py' 2>/dev/null")
            self.assertIsNone(rewrite_root_scan("grep -rn TODO ~ | head", tmp))
            self.assertIsNone(rewrite_root_scan("grep -rn TODO src", tmp))
            self.assertIsNone(rewrite_root_scan("find / -name x -delete", tmp))
        self.assertIsNone(rewrite_root_scan("rg foo", os.path.expanduser("~")))

    def test_rewritten_scan_runs_in_the_workspace(self):
        """``grep -rn TODO ~`` runs as ``grep -rn TODO .`` in the temp workspace and finds its file."""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "note.txt"), "w", encoding="utf-8") as handle:
                handle.write("TODO: ship it\n")
            ctx = _ctx(tmp)
            bash = make_bash_scoped_tool(ctx)
            result = bash.fn(command="grep -rn TODO ~")
            self.assertIn("[exit_code=0]", result)
            self.assertIn("[Rewritten: recursive scan of ~ narrowed to the workspace]", result)
            self.assertIn("note.txt", result)
            self.assertEqual(ctx["_bounded_stats"]["rewrite"], 1)

    def test_piped_form_keeps_the_refusal(self):
        """The piped form is not rewritten, so the plain refusal stands."""
        with tempfile.TemporaryDirectory() as tmp:
            bash = make_bash_scoped_tool(_ctx(tmp))
            result = bash.fn(command="grep -rn TODO ~ | head")
            self.assertIn("Unpruned recursive scan", result)

    def test_kill_switch_keeps_the_refusal(self):
        """With bounded execution off the plain scan is refused as in V7A."""
        with tempfile.TemporaryDirectory() as tmp:
            bash = make_bash_scoped_tool(_ctx(tmp, enable_bounded_execution=False))
            result = bash.fn(command="grep -rn TODO ~")
            self.assertIn("Unpruned recursive scan", result)
            self.assertNotIn("Rewritten", result)


class RefusalReplayTests(unittest.TestCase):
    """The second identical refusal is short."""

    def test_second_identical_refusal_is_replayed(self):
        """First refusal is the full text; the repeat names REPEATED_REFUSAL and keeps the first sentence."""
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _ctx(tmp)
            bash = make_bash_scoped_tool(ctx)
            first = bash.fn(command="grep -rn TODO ~ | head")
            second = bash.fn(command="grep -rn  TODO ~ | head")
            self.assertIn("Unpruned recursive scan", first)
            self.assertNotIn("REPEATED_REFUSAL", first)
            self.assertTrue(second.startswith("Error [REPEATED_REFUSAL]: This exact command was already refused"))
            self.assertIn("Do not retry it.", second)
            self.assertIn("Unpruned recursive scan", second)
            self.assertLess(len(second), len(first) + 100)
            self.assertEqual(ctx["_bounded_stats"]["replay"], 1)

    def test_different_commands_are_refused_in_full(self):
        """Two different refused commands each get the full refusal."""
        with tempfile.TemporaryDirectory() as tmp:
            bash = make_bash_scoped_tool(_ctx(tmp))
            first = bash.fn(command="grep -rn TODO ~ | head")
            second = bash.fn(command="grep -rn FIXME ~ | head")
            self.assertNotIn("REPEATED_REFUSAL", first)
            self.assertNotIn("REPEATED_REFUSAL", second)

    def test_kill_switch_repeats_the_full_refusal(self):
        """With bounded execution off the same refusal text comes back every time."""
        with tempfile.TemporaryDirectory() as tmp:
            bash = make_bash_scoped_tool(_ctx(tmp, enable_bounded_execution=False))
            first = bash.fn(command="grep -rn TODO ~ | head")
            second = bash.fn(command="grep -rn TODO ~ | head")
            self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
