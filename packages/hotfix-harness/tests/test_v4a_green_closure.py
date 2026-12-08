"""Unit tests for V4a Slice D: green closure, executable checks, and exit-code parsing."""

from types import SimpleNamespace
import unittest

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.mmu_agent import (
    MMUAgent,
    _is_executable_check,
    _tool_exit_code,
)


class _GreenClosureScriptedLLM:
    """Drives write-then-stop or write-then-check flows for green-closure nudge counting."""

    def __init__(self, bash_fn, run_check=True):
        self.model = "stub/green-closure"
        self.service = "openai"
        self.bash_fn = bash_fn
        self.run_check = run_check
        self.turn = 0
        self.seen_prompts = []

    def chat(self, messages, tools=None, **kwargs):
        self.turn += 1
        self.seen_prompts.append(messages)
        if self.turn == 1:
            return {
                "role": "assistant",
                "content": "Writing solution.py.",
                "tool_calls": [
                    {
                        "id": "w1",
                        "function": {"name": "write", "arguments": '{"path": "solution.py", "content": "x = 1"}'},
                    }
                ],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cached_tokens": 0},
            }
        if self.turn == 2 and self.run_check:
            return {
                "role": "assistant",
                "content": "Running python check.",
                "tool_calls": [
                    {
                        "id": "b1",
                        "function": {"name": "bash_scoped", "arguments": '{"command": "python3 -c \\"assert True\\""}'},
                    }
                ],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 120, "completion_tokens": 20, "cached_tokens": 0},
            }
        return {
            "role": "assistant",
            "content": "Done.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 140, "completion_tokens": 10, "cached_tokens": 0},
        }


class V4aGreenClosureTests(unittest.TestCase):
    """Verify executable-check detection, exit-code scraping, and Handoff Check nudging."""

    def test_is_executable_check_table(self):
        """Commands that run code or tests count; installs and plain reads do not."""
        self.assertTrue(_is_executable_check("python3 /tmp/check_slugify.py"))
        self.assertTrue(_is_executable_check("./tb_exec 'go test ./...'"))
        self.assertFalse(_is_executable_check("cat src/app.py"))
        self.assertFalse(_is_executable_check("pip install requests"))
        self.assertFalse(_is_executable_check("npm install left-pad"))

    def test_tool_exit_code_plain_offloaded_and_missing(self):
        """Exit codes are found inside the tool head even when line numbers or offload wrappers appear."""
        self.assertEqual(_tool_exit_code("[exit_code=0]\nok"), 0)
        offloaded = (
            '<offloaded_observation artifact_id="x" lines="80" est_tokens="900">\n'
            "     1|[exit_code=1]\n"
            "     2|traceback"
        )
        self.assertEqual(_tool_exit_code(offloaded), 1)
        self.assertIsNone(_tool_exit_code("no exit marker here"))

    def _make_tools(self, bash_fn):
        write_tool = TOOL(
            name="write",
            description="Write file",
            parameters={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}},
            fn=lambda path, content="": "Wrote %s" % path,
        )
        bash_tool = TOOL(
            name="bash_scoped",
            description="Run shell",
            parameters={"type": "object", "properties": {"command": {"type": "string"}}},
            fn=bash_fn,
        )
        return [write_tool, bash_tool]

    def test_green_closure_nudges_when_no_passing_check_after_write(self):
        """Write then stop triggers both default Handoff Check nudges (four LLM turns total)."""
        llm = _GreenClosureScriptedLLM(bash_fn=lambda command: "[exit_code=0]\nok", run_check=False)
        agent = MMUAgent(
            llm=llm,
            tools=self._make_tools(lambda command: "[exit_code=0]\nok"),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solution.py")
        agent(mem)

        self.assertEqual(agent.green_closure_nudges, 2)
        self.assertEqual(llm.turn, 4)
        last_user = [m for m in llm.seen_prompts[-1] if m.get("role") == "user"]
        self.assertTrue(any("Handoff Check:" in str(m.get("content") or "") for m in last_user))

    def test_green_closure_silent_after_passing_python_check(self):
        """A passing python3 check after the last edit satisfies green closure with no nudges."""
        llm = _GreenClosureScriptedLLM(bash_fn=lambda command: "[exit_code=0]\nok", run_check=True)
        agent = MMUAgent(
            llm=llm,
            tools=self._make_tools(lambda command: "[exit_code=0]\nok"),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solution.py")
        agent(mem)

        self.assertEqual(agent.green_closure_nudges, 0)
        self.assertEqual(llm.turn, 3)

    def test_green_closure_nudges_when_offloaded_check_fails(self):
        """A failing check buried inside offload markup must not count as green."""
        failing = (
            '<offloaded_observation artifact_id="x" lines="80" est_tokens="900">\n'
            "     1|[exit_code=1]\n"
            "     2|AssertionError"
        )

        def bash_fn(command):
            return failing

        llm = _GreenClosureScriptedLLM(bash_fn=bash_fn, run_check=True)
        agent = MMUAgent(
            llm=llm,
            tools=self._make_tools(bash_fn),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solution.py")
        agent(mem)

        self.assertGreaterEqual(agent.green_closure_nudges, 1)
        handoff_seen = any(
            "Handoff Check:" in str(m.get("content") or "")
            for prompts in llm.seen_prompts
            for m in prompts
        )
        self.assertTrue(handoff_seen)

    def test_green_closure_disabled_and_verifier_exempt(self):
        """require_green_closure off or a non-mutating role never injects Handoff Check."""
        cfg = merge_config(DEFAULT_CONFIG, {"require_green_closure": False})
        llm = _GreenClosureScriptedLLM(bash_fn=lambda command: "[exit_code=0]\nok", run_check=False)
        disabled = MMUAgent(
            llm=llm,
            tools=self._make_tools(lambda command: "ok"),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement")
        disabled(mem)
        self.assertEqual(disabled.green_closure_nudges, 0)

        llm2 = _GreenClosureScriptedLLM(bash_fn=lambda command: "ok", run_check=False)
        verifier = MMUAgent(
            llm=llm2,
            tools=self._make_tools(lambda command: "ok"),
            role_spec={"role": "verifier", "hop": 1, "disposition": "Verifier"},
            config=DEFAULT_CONFIG,
        )
        mem2 = MEMORY()
        mem2.add_msg("user", "Audit")
        verifier(mem2)
        self.assertEqual(verifier.green_closure_nudges, 0)

    def test_stage_end_reports_green_after_last_edit(self):
        """tfc_stage_end carries the raw green-closure fact the Phase 3 gate reads.

        Edited-then-checked is True, edited-without-check is False, and a stage that
        edited nothing (or has no agent, like a Tier-1 gate) reports None.
        """
        events = []
        fake_gateway = SimpleNamespace(_emit=events.append)

        def stage_end_for(agent):
            exec_out = {"agent": agent, "verdict": {"status": "completed"}, "mutated_paths": []}
            AdmissionGateway._stage_end(fake_gateway, "build", "builder", "run1", None, 0.0, exec_out)
            return events[-1]["green_after_last_edit"]

        checked = SimpleNamespace(mutated_files={"a.py"}, last_edit_step=3, last_test_exec_step=4)
        unchecked = SimpleNamespace(mutated_files={"a.py"}, last_edit_step=5, last_test_exec_step=4)
        no_edits = SimpleNamespace(mutated_files=set(), last_edit_step=0, last_test_exec_step=0)

        self.assertIs(stage_end_for(checked), True)
        self.assertIs(stage_end_for(unchecked), False)
        self.assertIsNone(stage_end_for(no_edits))
        self.assertIsNone(stage_end_for(None))


if __name__ == "__main__":
    unittest.main()