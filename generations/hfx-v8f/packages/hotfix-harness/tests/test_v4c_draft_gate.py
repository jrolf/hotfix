"""Unit tests for V5 non-mutating Zone 4 pacing reminders & byte-frozen Zone 1 tool schemas.

Replaces the retired V4c coercive tool-schema hiding tests:
- Zone 1 tool schemas stay byte-identical across 20+ exploration turns and re-entries.
- Read-only tools and ``bash_scoped`` are NEVER blocked or removed mid-run.
- ``should_emit_pacing_reminder`` fires at most once in Zone 4 when both consecutive read-only
  turns >= 14 and budget pressure >= 0.45 with zero drafts.
- Interactive sessions remain completely untouched even if ``eval_enforcement`` is set.
"""

import json
import unittest

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.draft_gate import (
    PACING_REMINDER_NOTICE,
    schema_tool_name,
    should_emit_pacing_reminder,
)
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.phase_governor import evaluate_phase_governor

EVAL_ON = {"eval_enforcement": True, "profile": "eval"}


class PacingReminderPolicyTests(unittest.TestCase):
    """Pure non-mutating pacing reminder predicate."""

    def test_silent_without_enforcement_or_in_interactive_or_after_draft(self):
        self.assertFalse(should_emit_pacing_reminder({"profile": "eval"}, "builder", False, 20, 0.8))
        self.assertFalse(should_emit_pacing_reminder({"eval_enforcement": True, "profile": "interactive"}, "builder", False, 20, 0.8))
        self.assertFalse(should_emit_pacing_reminder(EVAL_ON, "builder", True, 20, 0.8))
        self.assertFalse(should_emit_pacing_reminder(EVAL_ON, "scout", False, 20, 0.8))
        self.assertFalse(should_emit_pacing_reminder(EVAL_ON, "builder", False, 20, 0.8, already_reminded=True))

    def test_requires_both_consecutive_readonly_steps_and_budget_pressure(self):
        self.assertFalse(should_emit_pacing_reminder(EVAL_ON, "builder", False, 13, 0.80))
        self.assertFalse(should_emit_pacing_reminder(EVAL_ON, "builder", False, 16, 0.30))
        self.assertTrue(should_emit_pacing_reminder(EVAL_ON, "builder", False, 14, 0.45))


class TokenAwareDraftCueTests(unittest.TestCase):
    """Under enforcement the draft cues also watch token pressure."""

    def _state(self):
        return {"turn": 1, "elapsed_s": 5.0, "total_tokens": 420000, "mutated_files": 0, "emitted_cues": []}

    def test_token_pressure_fires_commit_draft_only_under_enforcement(self):
        config = {"trial_wall_budget_seconds": 570, "trial_token_budget": 900000, "profile": "eval"}
        plain = evaluate_phase_governor(self._state(), config)
        enforced = evaluate_phase_governor(self._state(), dict(config, eval_enforcement=True))
        self.assertIsNone(plain["cue"])
        self.assertEqual(enforced["cue"], "COMMIT_DRAFT")


def _tools():
    def make(name):
        return TOOL(
            name=name,
            description=name,
            parameters={"type": "object", "properties": {"path": {"type": "string"}, "command": {"type": "string"}}},
            fn=lambda path="", command="": "ran %s" % name,
        )
    return [make("bash_scoped"), make("grep"), make("read_slice"), make("write"), make("edit"), make("run_checks")]


class _TwentyTurnExplorerLLM:
    """Runs 22 consecutive read-only turns before stopping; records exact serialized tool schemas."""

    def __init__(self, stop_at=22):
        self.model = "stub/explorer"
        self.service = "openai"
        self.stop_at = stop_at
        self.turn = 0
        self.serialized_schemas = []
        self.offered_names = []
        self.seen_messages = []

    def chat(self, messages, tools=None, **kwargs):
        self.turn += 1
        self.serialized_schemas.append(json.dumps(tools or [], sort_keys=True))
        self.offered_names.append([schema_tool_name(s) for s in (tools or [])])
        self.seen_messages.append(list(messages))
        if self.turn >= self.stop_at:
            return {
                "role": "assistant",
                "content": "Done.",
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 1000, "completion_tokens": 20, "cached_tokens": 900},
            }
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "r%d" % self.turn, "function": {"name": "read_slice", "arguments": '{"path": "a.py"}'}}],
            "finish_reason": "tool_calls",
            "usage": {"prompt_tokens": 30000, "completion_tokens": 200, "cached_tokens": 28000},
        }


class FrozenSchemaAndPacingAgentTests(unittest.TestCase):
    """Zone 1 tool schemas never mutate across 20+ turns, and pacing reminder fires once in Zone 4."""

    def test_zone1_schemas_remain_byte_identical_across_22_turns(self):
        llm = _TwentyTurnExplorerLLM(stop_at=22)
        cfg = merge_config(
            DEFAULT_CONFIG,
            dict(
                EVAL_ON,
                trial_token_budget=800000,
                max_no_draft_reentries=0,
            ),
        )
        agent = MMUAgent(
            llm=llm,
            tools=_tools(),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
            max_iterations=30,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solver.py")
        agent(mem)

        self.assertEqual(len(llm.serialized_schemas), 22)
        first_schema_bytes = llm.serialized_schemas[0]
        for turn_idx, schema_bytes in enumerate(llm.serialized_schemas):
            self.assertEqual(
                schema_bytes,
                first_schema_bytes,
                "Zone 1 tool schemas mutated on turn %d!" % (turn_idx + 1),
            )
            self.assertIn("bash_scoped", llm.offered_names[turn_idx])
            self.assertIn("grep", llm.offered_names[turn_idx])

        # Pacing reminder fired at most once in Zone 4 after >= 14 read-only steps & >45% token pressure.
        self.assertTrue(agent._emitted_pacing_reminder)
        reminder_turns = [
            idx for idx, msgs in enumerate(llm.seen_messages)
            if any(PACING_REMINDER_NOTICE in str(m.get("content", "")) for m in msgs)
        ]
        self.assertEqual(len(reminder_turns), 1)

    def test_empty_stop_reenters_once_without_stripping_tools(self):
        llm = _TwentyTurnExplorerLLM(stop_at=1)
        cfg = merge_config(DEFAULT_CONFIG, EVAL_ON)
        agent = MMUAgent(
            llm=llm,
            tools=_tools(),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solver.py")
        agent(mem)
        self.assertEqual(agent.no_draft_reentries, 1)
        self.assertEqual(llm.turn, 2)
        self.assertEqual(llm.serialized_schemas[0], llm.serialized_schemas[1])
        self.assertIn("bash_scoped", llm.offered_names[1])

    def test_empty_stop_is_left_alone_with_v8a_floor_off_and_no_enforcement(self):
        llm = _TwentyTurnExplorerLLM(stop_at=1)
        agent = MMUAgent(
            llm=llm,
            tools=_tools(),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=merge_config(DEFAULT_CONFIG, {"enable_v8a_artifact_floor": False}),
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solver.py")
        agent(mem)
        self.assertEqual(agent.no_draft_reentries, 0)
        self.assertEqual(llm.turn, 1)


if __name__ == "__main__":
    unittest.main()
