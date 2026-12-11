"""Unit tests for V3a W2 (Phase-Budget Governor) and W3 (Runaway-CoT Guard & Wall-Aware LLM)."""

import time
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.llm_factory import ResilientTimeoutLLM, resolve_model_spec
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.phase_governor import evaluate_phase_governor


class _StubLLM:
    """Minimal stub LLM for testing ResilientTimeoutLLM and MMUAgent telemetry."""

    def __init__(self):
        self.model = "stub/model"
        self.service = "openai"

    def chat(self, messages, tools=None, params=None, **kwargs):
        return {"role": "assistant", "content": "ok", "tool_calls": [], "finish_reason": "stop", "usage": {}}


class V3aGovernorAndCotTests(unittest.TestCase):
    """Verify Phase-Budget Governor cues, Runaway-CoT detection, and wall-aware timeout clamping."""

    def test_phase_governor_one_shot_cues(self):
        """COMMIT_DRAFT, STABILIZE_VERIFY, and HARD_WRAP_UP each fire at most once.

        V4a disables STABILIZE_VERIFY and HARD_WRAP_UP by default (Slice E), so this test
        re-enables them through their ablation flags to keep covering the V3a mechanism.
        """
        cfg = merge_config(
            DEFAULT_CONFIG,
            {
                "trial_wall_budget_seconds": 330,
                "trial_token_budget": 450000,
                "enable_stabilize_verify": True,
                "enable_hard_wrap_up": True,
            },
        )
        emitted = set()

        # Early turn with plenty of budget -> silent.
        res0 = evaluate_phase_governor(
            {"turn": 3, "elapsed_s": 40.0, "total_tokens": 50000, "mutated_files": 0, "emitted_cues": emitted},
            cfg,
        )
        self.assertIsNone(res0["cue"])

        # Turn 11 with 0 edits -> COMMIT_DRAFT fires once under V5b pacing thresholds (10..13).
        res1 = evaluate_phase_governor(
            {"turn": 11, "elapsed_s": 80.0, "total_tokens": 80000, "mutated_files": 0, "emitted_cues": emitted},
            cfg,
        )
        self.assertEqual(res1["cue"], "COMMIT_DRAFT")
        self.assertIn("COMMIT_DRAFT", res1["notice"])
        emitted.add(res1["cue"])

        # Turn 12 still 0 edits (< hard_draft_max_turns=14) -> does NOT nag again!
        res2 = evaluate_phase_governor(
            {"turn": 12, "elapsed_s": 130.0, "total_tokens": 110000, "mutated_files": 0, "emitted_cues": emitted},
            cfg,
        )
        self.assertIsNone(res2["cue"])

        # 75% wall budget -> STABILIZE_VERIFY fires once.
        res3 = evaluate_phase_governor(
            {"turn": 16, "elapsed_s": 250.0, "total_tokens": 200000, "mutated_files": 1, "emitted_cues": emitted},
            cfg,
        )
        self.assertEqual(res3["cue"], "STABILIZE_VERIFY")
        emitted.add(res3["cue"])

        # 90% token budget -> HARD_WRAP_UP fires once.
        res4 = evaluate_phase_governor(
            {"turn": 18, "elapsed_s": 260.0, "total_tokens": 410000, "mutated_files": 1, "emitted_cues": emitted},
            cfg,
        )
        self.assertEqual(res4["cue"], "HARD_WRAP_UP")

    def test_runaway_cot_guard_and_builder_output_ceiling(self):
        """Builder max_tokens clamps to qwen3.8-27b's declared 8192; >9k completion turn arms notice."""
        builder_spec = resolve_model_spec(DEFAULT_CONFIG, role="builder", provider="openrouter", model="qwen/qwen3.8-27b")
        self.assertEqual(builder_spec["max_tokens"], 8192)

        agent = MMUAgent(
            llm=_StubLLM(),
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=merge_config(DEFAULT_CONFIG, {"enable_runaway_cot_guard": True}),
        )
        agent.record_step_telemetry(
            prompt_chars=2000,
            message={
                "role": "assistant",
                "content": "thinking...",
                "tool_calls": [{"function": {"name": "read_slice"}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 14500},
            },
        )
        self.assertIn("Runaway-CoT Guard", agent._pending_cot_notice)

        # Consumed on next _native_messages call.
        mem = MEMORY()
        mem.add_msg("user", "Solve task.")
        msgs = agent._native_messages(mem)
        self.assertEqual(agent._pending_cot_notice, "")
        self.assertTrue(any("Runaway-CoT Guard" in str(m.get("content", "")) for m in msgs))

    def test_resilient_timeout_clamps_to_deadline(self):
        """ResilientTimeoutLLM clamps per-call timeout and disables retries when <60s remain."""
        wrapped = ResilientTimeoutLLM(
            _StubLLM(),
            wall_timeout_s=90,
            max_retries=2,
            deadline_monotonic=time.monotonic() + 35.0,
        )
        timeout_s, retries = wrapped._effective_budget()
        self.assertLessEqual(timeout_s, 30.0)
        self.assertGreaterEqual(timeout_s, 15.0)
        self.assertEqual(retries, 0)


if __name__ == "__main__":
    unittest.main()
