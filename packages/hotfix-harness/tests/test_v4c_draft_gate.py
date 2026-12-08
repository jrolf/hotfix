"""Unit tests for V4c Slice A: draft-first enforcement (``tfc/roles/draft_gate.py``).

Covers the pure mode function, the token-aware draft cues in the phase governor, and the
``MMUAgent`` wiring: tool filtering, denial of tools a model calls anyway, the forced
edit-and-write-only call, re-entry after an empty stop, and the guarantee that none of it
happens without ``eval_enforcement`` or in an interactive profile.
"""

import unittest

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.draft_gate import (
    allowed_tool_names,
    draft_gate_mode,
    filter_tool_schemas,
    schema_tool_name,
)
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.phase_governor import evaluate_phase_governor

EVAL_ON = {"eval_enforcement": True, "profile": "eval"}


class DraftGateModeTests(unittest.TestCase):
    """The mode function is plain data in, a plain string out."""

    def test_no_gate_before_the_hard_cue_or_without_enforcement(self):
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, None, 0.9, 0), "")
        self.assertEqual(draft_gate_mode({"profile": "eval"}, "builder", False, 9, 0.9, 0), "")
        self.assertEqual(draft_gate_mode({"eval_enforcement": True, "profile": "interactive"}, "builder", False, 9, 0.9, 0), "")

    def test_only_the_builder_is_gated_and_a_draft_lifts_the_gate(self):
        for role in ("verifier", "debugger", "strategist", "scout"):
            self.assertEqual(draft_gate_mode(EVAL_ON, role, False, 9, 0.9, 0), "")
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", True, 9, 0.9, 0), "")

    def test_lock_then_forced_by_calls_or_pressure(self):
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, 1, 0.1, 0), "")
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, 2, 0.1, 0), "lock")
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, 5, 0.1, 0), "forced")
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, 2, 0.6, 0), "forced")

    def test_forced_calls_are_bounded_then_the_lock_remains(self):
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, 9, 0.9, 2), "lock")

    def test_force_next_forces_even_before_the_hard_cue(self):
        self.assertEqual(draft_gate_mode(EVAL_ON, "builder", False, None, 0.0, 0, force_next=True), "forced")

    def test_allowed_tools_and_schema_filtering(self):
        schemas = [
            {"type": "function", "function": {"name": name}}
            for name in ("bash_scoped", "grep", "read_slice", "edit", "write", "run_checks")
        ]
        lock = [schema_tool_name(s) for s in filter_tool_schemas(schemas, allowed_tool_names(EVAL_ON, "lock"))]
        forced = [schema_tool_name(s) for s in filter_tool_schemas(schemas, allowed_tool_names(EVAL_ON, "forced"))]
        self.assertEqual(lock, ["read_slice", "edit", "write", "run_checks"])
        self.assertEqual(forced, ["edit", "write"])
        # An empty result would end the run, so the unfiltered list is returned instead.
        self.assertEqual(filter_tool_schemas(schemas[:2], ["edit"]), schemas[:2])


class TokenAwareDraftCueTests(unittest.TestCase):
    """Under enforcement the draft cues also watch token pressure."""

    def _state(self):
        return {"turn": 1, "elapsed_s": 5.0, "total_tokens": 400000, "mutated_files": 0, "emitted_cues": []}

    def test_token_pressure_fires_the_hard_cue_only_under_enforcement(self):
        config = {"trial_wall_budget_seconds": 570, "trial_token_budget": 900000, "profile": "eval"}
        plain = evaluate_phase_governor(self._state(), config)
        enforced = evaluate_phase_governor(self._state(), dict(config, eval_enforcement=True))
        self.assertIsNone(plain["cue"])
        self.assertEqual(enforced["cue"], "COMMIT_DRAFT")


def _tools():
    """Return a builder tool set; ``write`` and ``edit`` count as drafts, the rest are research."""
    def make(name):
        return TOOL(
            name=name,
            description=name,
            parameters={"type": "object", "properties": {"path": {"type": "string"}, "command": {"type": "string"}}},
            fn=lambda path="", command="": "ran %s" % name,
        )
    return [make("bash_scoped"), make("grep"), make("read_slice"), make("write"), make("edit"), make("run_checks")]


def _call(name, call_id):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": call_id, "function": {"name": name, "arguments": '{"path": "solution.py", "command": "ls"}'}}],
        "finish_reason": "tool_calls",
        "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cached_tokens": 0},
    }


class _ResearcherLLM:
    """Researches with bash until bash is not offered, then writes; records offered tool names."""

    def __init__(self, obey_filter=True, stop_at=40):
        self.model = "stub/researcher"
        self.service = "openai"
        self.obey_filter = obey_filter
        self.stop_at = stop_at
        self.turn = 0
        self.offered = []
        self.last_messages = []

    def chat(self, messages, tools=None, **kwargs):
        self.turn += 1
        self.last_messages = messages
        names = [schema_tool_name(s) for s in (tools or [])]
        self.offered.append(names)
        if self.turn >= self.stop_at:
            return {"role": "assistant", "content": "Done.", "tool_calls": [], "finish_reason": "stop",
                    "usage": {"prompt_tokens": 100, "completion_tokens": 5, "cached_tokens": 0}}
        if self.obey_filter and "bash_scoped" not in names:
            return _call("write", "w%d" % self.turn)
        return _call("bash_scoped", "b%d" % self.turn)


def _config(**extra):
    base = {"first_draft_max_turns": 1, "hard_draft_max_turns": 2, "draft_lock_after_turns": 1}
    base.update(extra)
    return merge_config(DEFAULT_CONFIG, base)


def _run(llm, config):
    agent = MMUAgent(
        llm=llm,
        tools=_tools(),
        role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
        config=config,
    )
    mem = MEMORY()
    mem.add_msg("user", "Implement solution.py")
    agent(mem)
    return agent


class DraftGateAgentTests(unittest.TestCase):
    """The gate reaches the model's tool list and the tool executor."""

    def test_researcher_is_locked_out_of_bash_until_it_writes(self):
        llm = _ResearcherLLM()
        agent = _run(llm, _config(**EVAL_ON))
        self.assertTrue(agent.has_draft())
        self.assertIn("bash_scoped", llm.offered[0])
        locked = [names for names in llm.offered if "bash_scoped" not in names]
        self.assertTrue(locked, "the lock must remove bash from the offered tools")
        self.assertIn("edit", locked[0])
        self.assertNotIn("grep", locked[0])

    def test_without_enforcement_research_is_never_blocked(self):
        llm = _ResearcherLLM(stop_at=12)
        agent = _run(llm, _config())
        self.assertFalse(agent.has_draft())
        self.assertTrue(all("bash_scoped" in names for names in llm.offered))

    def test_interactive_profile_is_never_gated_even_with_the_flag(self):
        llm = _ResearcherLLM(stop_at=12)
        agent = _run(llm, _config(eval_enforcement=True, profile="interactive"))
        self.assertFalse(agent.has_draft())
        self.assertTrue(all("bash_scoped" in names for names in llm.offered))

    def test_a_model_that_ignores_the_filter_is_denied_by_the_executor(self):
        llm = _ResearcherLLM(obey_filter=False, stop_at=14)
        agent = _run(llm, _config(**EVAL_ON, max_no_draft_reentries=0))
        self.assertFalse(agent.has_draft())
        forced = [names for names in llm.offered if names == ["edit", "write"]]
        self.assertTrue(forced, "pressure of calls must escalate to the forced draft tools")
        self.assertLessEqual(agent.forced_drafts, 2)
        # The disallowed bash calls came back as tool errors the model could read.
        self.assertIn("is disabled", str(llm.last_messages))

    def test_empty_stop_is_re_entered_with_a_forced_draft(self):
        llm = _ResearcherLLM(stop_at=1)
        agent = _run(llm, _config(**EVAL_ON))
        self.assertGreater(agent.no_draft_reentries, 0)
        self.assertIn(["edit", "write"], llm.offered[1:])

    def test_empty_stop_is_left_alone_without_enforcement(self):
        llm = _ResearcherLLM(stop_at=1)
        agent = _run(llm, _config())
        self.assertEqual(agent.no_draft_reentries, 0)
        self.assertEqual(llm.turn, 1)


if __name__ == "__main__":
    unittest.main()
