"""Unit tests for V4a Slice B: per-call ceilings, ResilientTimeoutLLM, and MMUAgent recovery."""

import time
import unittest
from unittest import mock
from unittest.mock import patch

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.llm_factory import (
    CallCeilingExceeded,
    ResilientTimeoutLLM,
    StageDeadlineReached,
    ceiling_policy_from_config,
    per_call_ceiling,
)
from hotfix_harness.roles.mmu_agent import MMUAgent


class _SlowInnerLLM:
    """Fake inner LLM that sleeps longer than any test ceiling so the wrapper abandons the call."""

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        time.sleep(1.0)
        return {
            "role": "assistant",
            "content": "done",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cached_tokens": 0},
        }


class _CeilingThenStopLLM:
    """First chat raises CallCeilingExceeded; second returns a normal stop (exercises MMU recovery)."""

    service = "openai"
    model = "ceiling-recover-mock"

    def __init__(self):
        self.calls = 0
        self.seen_prompts = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        self.seen_prompts.append(messages)
        if self.calls == 1:
            raise CallCeilingExceeded("synthetic ceiling for test")
        return {
            "role": "assistant",
            "content": "Stopped after ceiling recovery.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 50, "completion_tokens": 10, "cached_tokens": 0},
        }


class V4aCallCeilingTests(unittest.TestCase):
    """Verify per-call ceiling math, wrapper abort semantics, and agent-level ceiling recovery."""

    def test_per_call_ceiling_table(self):
        """Ceiling picks draft vs working caps, one-third share, and the floor as documented."""
        self.assertEqual(per_call_ceiling(456.0, has_draft=False), 45.0)
        self.assertEqual(per_call_ceiling(456.0, has_draft=True), 90.0)
        self.assertEqual(per_call_ceiling(60.0, has_draft=True), 20.0)
        self.assertEqual(per_call_ceiling(9.0, has_draft=True), 15.0)
        self.assertEqual(per_call_ceiling(None, has_draft=False), 45.0)
        self.assertEqual(per_call_ceiling(None, has_draft=True), 90.0)

    def test_per_call_ceiling_escalates_after_consecutive_aborts(self):
        """Each consecutive abort adds one cap step, still bounded by a third of stage time."""
        self.assertEqual(per_call_ceiling(456.0, has_draft=False, prior_aborts=1), 90.0)
        self.assertEqual(per_call_ceiling(456.0, has_draft=False, prior_aborts=2), 135.0)
        self.assertAlmostEqual(per_call_ceiling(300.0, has_draft=False, prior_aborts=3), 100.0)

    def test_ceiling_policy_from_config_disabled(self):
        """When per_call_ceiling_enabled is False the policy hook stays off."""
        cfg = merge_config(DEFAULT_CONFIG, {"per_call_ceiling_enabled": False})
        self.assertIsNone(ceiling_policy_from_config(cfg))
        self.assertIsNotNone(ceiling_policy_from_config(DEFAULT_CONFIG))

    @patch("hotfix_harness.llm_factory.time.monotonic", return_value=1000.0)
    def test_resilient_timeout_ceiling_abandons_without_retry(self, _fake_mono):
        """A bound ceiling policy turns a slow inner chat into CallCeilingExceeded with one inner call."""
        inner = _SlowInnerLLM()
        policy = {"fraction": 1.0, "draft_s": 0.3, "working_s": 0.3, "floor_s": 0.2}
        wrapper = ResilientTimeoutLLM(inner, wall_timeout_s=180, max_retries=2)
        wrapper.bind_stage(
            deadline_monotonic=2000.0,
            has_draft_fn=lambda: False,
            ceiling_policy=policy,
        )
        with self.assertRaises(CallCeilingExceeded):
            wrapper.chat([], tools=None)
        self.assertEqual(inner.calls, 1)
        self.assertIsNotNone(wrapper.last_call_ceiling_s)

    @patch("hotfix_harness.llm_factory.time.monotonic", return_value=1000.0)
    def test_resilient_timeout_stage_deadline_refuses_inner(self, _fake_mono):
        """Once the stage deadline is in the past, chat raises StageDeadlineReached without calling inner."""
        inner = _SlowInnerLLM()
        wrapper = ResilientTimeoutLLM(inner, wall_timeout_s=180, max_retries=2)
        wrapper.bind_stage(deadline_monotonic=500.0, ceiling_policy={"draft_s": 45, "working_s": 90, "floor_s": 15})
        with self.assertRaises(StageDeadlineReached):
            wrapper.chat([], tools=None)
        self.assertEqual(inner.calls, 0)

    def test_ceiling_floor_never_outlives_stage_deadline(self):
        """With 9s of stage left the 15s ceiling floor is clipped to the stage deadline."""
        anchor = time.monotonic()
        wrapper = ResilientTimeoutLLM(_SlowInnerLLM(), wall_timeout_s=180, max_retries=2)
        wrapper.bind_stage(
            deadline_monotonic=anchor + 9.0,
            has_draft_fn=lambda: True,
            ceiling_policy={"fraction": 0.3333, "draft_s": 45, "working_s": 90, "floor_s": 15},
        )
        timeout_s, retries = wrapper._effective_budget()
        self.assertLessEqual(timeout_s, 9.0)
        self.assertGreater(timeout_s, 8.0)
        self.assertEqual(retries, 0)

    def test_v3c_effective_budget_without_ceiling_policy(self):
        """Without a ceiling policy, trial remaining under 90s disables retries and clamps timeout."""
        anchor = time.monotonic()
        deadline = anchor + 60.0
        wrapper = ResilientTimeoutLLM(_SlowInnerLLM(), wall_timeout_s=180, max_retries=2, deadline_monotonic=deadline)
        timeout_s, retries = wrapper._effective_budget()
        self.assertEqual(retries, 0)
        self.assertLessEqual(timeout_s, 45.0)
        self.assertGreaterEqual(timeout_s, 20.0)

    # V8A default re-enters an empty stop in every profile; this test pins the V7C behavior (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_artifact_floor": False})
    def test_mmu_agent_ceiling_recovery_emits_abort_event(self):
        """MMUAgent re-enters after CallCeilingExceeded with a Time Check notice and records tfc_call_abort."""
        events = []
        llm = _CeilingThenStopLLM()
        agent = MMUAgent(
            llm=llm,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=merge_config(DEFAULT_CONFIG, {"require_green_closure": False}),
            stage_deadline_monotonic=time.monotonic() + 120.0,
            emit_event=lambda payload: events.append(payload),
            max_iterations=6,
        )
        mem = MEMORY()
        mem.add_msg("user", "Ship something.")
        agent(mem)

        self.assertEqual(llm.calls, 2)
        self.assertEqual(agent.ceiling_aborts, 1)
        # The second call completed, so the escalation counter is back to zero.
        self.assertEqual(agent.consecutive_ceiling_aborts, 0)
        second_user_text = " ".join(
            str(m.get("content") or "") for m in llm.seen_prompts[-1] if m.get("role") == "user"
        )
        self.assertIn("Time Check:", second_user_text)
        abort_events = [e for e in events if e.get("type") in ("hotfix_ceiling_abort", "tfc_call_abort")]
        self.assertEqual(len(abort_events), 1)
        self.assertEqual(abort_events[0].get("kind"), "ceiling")

    def test_mmu_agent_past_stage_deadline_makes_zero_llm_calls(self):
        """The chat proxy must refuse to start once the stage deadline has already passed."""
        llm = _CeilingThenStopLLM()
        agent = MMUAgent(
            llm=llm,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=merge_config(DEFAULT_CONFIG, {"require_green_closure": False}),
            stage_deadline_monotonic=time.monotonic() - 1.0,
            max_iterations=4,
        )
        mem = MEMORY()
        mem.add_msg("user", "Too late.")
        agent(mem)
        self.assertEqual(llm.calls, 0)
        self.assertEqual(agent.last_abort, "deadline")


if __name__ == "__main__":
    unittest.main()