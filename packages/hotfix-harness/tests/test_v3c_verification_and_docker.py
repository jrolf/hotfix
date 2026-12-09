"""Unit tests for ThoughtFlow Coder V3c Slice 2 (strict test detection, docker_45 pacing, wider slices)."""

import unittest

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.mmu_agent import MMUAgent, _is_mutating_tb_exec, _is_verification_command
from hotfix_harness.roles.phase_governor import evaluate_phase_governor
from hotfix_harness.tools.read_slice import DEFAULT_SLICE_LIMIT, MAX_SLICE_LIMIT


class _DummyLLM:
    service = "openai"
    model = "dummy"

    def chat(self, messages, tools=None, **kwargs):
        return {
            "role": "assistant",
            "content": "ok",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 50, "completion_tokens": 10},
        }


class V3cVerificationAndDockerTests(unittest.TestCase):
    """Verify V3c Slice 2 strict test detection, COMMIT_DRAFT_HARD, ./tb_exec tracking, and wider windows."""

    def test_verification_command_detection_avoids_false_positives(self):
        """Exploratory python/tb_exec commands must not disarm the Self-Test Gate; real tests must."""
        self.assertFalse(_is_verification_command('python3 -c "import os; print(os.listdir())"'))
        self.assertFalse(_is_verification_command("./tb_exec ls -la /app"))
        self.assertFalse(_is_verification_command("bash -c 'echo hello'"))

        self.assertTrue(_is_verification_command("python3 /tmp/verify_spec.py"))
        self.assertTrue(_is_verification_command("pytest tests/test_core.py"))
        self.assertTrue(_is_verification_command("python3 -m unittest tests/test_calc.py"))
        self.assertTrue(_is_verification_command('python3 -c "from app import f; assert f(1) == 2"'))
        self.assertTrue(_is_verification_command("cargo test --quiet"))

    def test_tb_exec_container_progress_suppresses_commit_draft(self):
        """Mutating ./tb_exec commands count as workspace progress so COMMIT_DRAFT does not misfire."""
        self.assertFalse(_is_mutating_tb_exec("./tb_exec ls -la"))
        self.assertFalse(_is_mutating_tb_exec("./tb_exec cat /etc/hosts"))
        self.assertTrue(_is_mutating_tb_exec("./tb_exec 'echo ok > /app/out.txt'"))
        self.assertTrue(_is_mutating_tb_exec("./tb_exec make build"))

        bash_tool = TOOL(
            name="bash_scoped",
            description="Run shell",
            parameters={"type": "object", "properties": {"command": {"type": "string"}}},
            fn=lambda command: "[exit_code=0]\nbuilt",
        )
        agent = MMUAgent(
            llm=_DummyLLM(),
            tools=[bash_tool],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
        )
        agent._execute_tool("bash_scoped", {"command": "./tb_exec make build"})
        self.assertEqual(agent.container_mutations, 1)

        agent.iteration_count = 11
        mem = MEMORY()
        mem.add_msg("user", "Continue")
        agent._native_messages(mem)
        self.assertNotIn("COMMIT_DRAFT", agent._emitted_phase_cues)
        self.assertNotIn("COMMIT_DRAFT_HARD", agent._emitted_phase_cues)

    def test_commit_draft_hard_escalates_on_extended_zero_edit_exploration(self):
        """COMMIT_DRAFT_HARD fires once at turn >= 14 or wall >= 60% when zero edits exist."""
        cfg = merge_config(DEFAULT_CONFIG, {"trial_wall_budget_seconds": 300})
        first = evaluate_phase_governor(
            {"turn": 11, "elapsed_s": 50.0, "total_tokens": 10000, "mutated_files": 0, "emitted_cues": set()},
            cfg,
        )
        self.assertEqual(first["cue"], "COMMIT_DRAFT")

        second = evaluate_phase_governor(
            {"turn": 14, "elapsed_s": 185.0, "total_tokens": 20000, "mutated_files": 0, "emitted_cues": {"COMMIT_DRAFT"}},
            cfg,
        )
        self.assertEqual(second["cue"], "COMMIT_DRAFT_HARD")

    def test_wider_read_slice_and_inline_caps(self):
        """V3c widens read_slice and shell inline caps to cut pagination turns."""
        self.assertEqual(DEFAULT_SLICE_LIMIT, 280)
        self.assertEqual(MAX_SLICE_LIMIT, 600)
        self.assertEqual(DEFAULT_CONFIG["read_slice_inline_cap_tokens"], 3500)
        self.assertEqual(DEFAULT_CONFIG["shell_inline_cap_tokens"], 1400)


if __name__ == "__main__":
    unittest.main()
