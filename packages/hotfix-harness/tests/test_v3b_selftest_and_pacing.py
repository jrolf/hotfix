"""Unit tests for V3b B2 (Warm-Prefix Post-Edit Self-Test Gate) & B3 (Completion Pacing)."""

import unittest

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.llm_factory import resolve_model_spec
from hotfix_harness.roles.mmu_agent import MMUAgent


class _ScriptedSelfTestLLM:
    """Stub LLM that edits a file, attempts premature stop, then runs verification on warm retry."""

    def __init__(self, run_test_before_stop=False):
        self.model = "stub/qwen"
        self.service = "openai"
        self.run_test_before_stop = run_test_before_stop
        self.turn = 0
        self.seen_prompts = []

    def chat(self, messages, tools=None, params=None, **kwargs):
        self.turn += 1
        self.seen_prompts.append(messages)
        if self.turn == 1:
            return {
                "role": "assistant",
                "content": "Writing solution.py.",
                "tool_calls": [
                    {"id": "c1", "function": {"name": "write", "arguments": '{"path": "solution.py", "content": "x = 1"}'}}
                ],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 1000, "completion_tokens": 50, "cached_tokens": 0},
            }
        if self.turn == 2 and self.run_test_before_stop:
            return {
                "role": "assistant",
                "content": "Running python verification.",
                "tool_calls": [
                    {"id": "c2", "function": {"name": "bash_scoped", "arguments": '{"command": "python3 -c \\"assert True\\""}'}}
                ],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 1200, "completion_tokens": 40, "cached_tokens": 1000},
            }
        return {
            "role": "assistant",
            "content": "All done.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 1400, "completion_tokens": 30, "cached_tokens": 1200},
        }


class V3bSelfTestAndPacingTests(unittest.TestCase):
    """Verify warm Post-Edit Self-Test Gate and V3b completion-token pacing."""

    def _make_tools(self):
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
            fn=lambda command: "[exit_code=0]\nok",
        )
        return [write_tool, bash_tool]

    def test_b2_selftest_gate_fires_once_on_unverified_edit(self):
        """Stopping after write without a passing post-edit check triggers V4a green-closure nudges.

        V4a replaced the V3c one-shot "Verification Check" with green closure: the builder is
        nudged (up to ``max_green_closure_nudges``, default 2) until a passing check follows
        its last edit. This stub never runs one, so both nudges fire: 1 + 1 + 2 = 4 turns.
        """
        llm = _ScriptedSelfTestLLM(run_test_before_stop=False)
        agent = MMUAgent(
            llm=llm,
            tools=self._make_tools(),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solution.py")
        mem = agent(mem)

        self.assertEqual(agent.green_closure_nudges, 2)
        self.assertEqual(llm.turn, 4)
        self.assertTrue(
            any("Handoff Check:" in str(m.get("content", "")) for m in llm.seen_prompts[-1])
        )

    def test_b2_selftest_gate_stays_silent_when_post_edit_test_already_ran(self):
        """No extra turn is injected if builder already ran a passing bash_scoped check after its edit."""
        llm = _ScriptedSelfTestLLM(run_test_before_stop=True)
        agent = MMUAgent(
            llm=llm,
            tools=self._make_tools(),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solution.py")
        mem = agent(mem)

        self.assertEqual(agent.green_closure_nudges, 0)
        self.assertEqual(llm.turn, 3)

    def test_b3_completion_ceiling_and_hard_early_stop_guard(self):
        """Builder/debugger ceiling clamps to qwen3.8-27b's declared 8192; 95% token budget clamps max_iterations after HARD_WRAP_UP."""
        spec = resolve_model_spec(DEFAULT_CONFIG, role="builder", provider="openrouter", model="qwen/qwen3.8-27b")
        self.assertEqual(spec["max_tokens"], 8192)
        self.assertEqual(DEFAULT_CONFIG["runaway_cot_threshold_tokens"], 9000)

        cfg = merge_config(DEFAULT_CONFIG, {"trial_token_budget": 100000})
        agent = MMUAgent(
            llm=_ScriptedSelfTestLLM(),
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
            max_iterations=40,
        )
        agent._emitted_phase_cues.add("HARD_WRAP_UP")
        agent.stats["prompt_tokens"] = 85000
        agent.stats["completion_tokens"] = 10000
        agent.iteration_count = 12
        mem = MEMORY()
        mem.add_msg("user", "Continue")
        agent._native_messages(mem)
        self.assertEqual(agent.max_iterations, 12)


if __name__ == "__main__":
    unittest.main()
