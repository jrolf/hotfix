"""Unit tests for V4c Slice B: reduced-thinking retries after a per-call ceiling abort.

A model that thinks past the per-call ceiling will think past a longer one too, so under
``eval_enforcement`` the retry caps ``max_tokens`` and lowers reasoning effort, and repeated
aborts hand off to the Slice A forced draft (edit and write only).
"""

import unittest

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.llm_factory import CallCeilingExceeded, reduced_thinking_params
from hotfix_harness.roles.draft_gate import schema_tool_name
from hotfix_harness.roles.mmu_agent import MMUAgent

OPENROUTER_SPEC = {
    "model": "stub/reasoner",
    "max_tokens": 32000,
    "reasoning": True,
    "base_url": "https://openrouter.ai/api/v1",
}


class ReducedThinkingParamsTests(unittest.TestCase):
    """The override dict is plain data keyed off the model spec."""

    def test_openrouter_reasoning_model_gets_low_effort_and_a_cap(self):
        overrides = reduced_thinking_params(OPENROUTER_SPEC, {"ceiling_retry_max_tokens": 8000})
        self.assertEqual(overrides, {"max_tokens": 8000, "reasoning": {"effort": "low"}})

    def test_qwen_template_model_gets_thinking_disabled_for_non_math_task(self):
        spec = {"max_tokens": 32000, "reasoning": True, "base_url": "http://local/v1", "compat": {"thinkingFormat": "qwen-chat-template"}}
        overrides = reduced_thinking_params(spec, {}, task_text="Rename button label in settings.py")
        self.assertEqual(overrides["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(overrides["max_tokens"], 10240)

    def test_math_or_scientific_task_preserves_reasoning_effort(self):
        overrides = reduced_thinking_params(
            OPENROUTER_SPEC,
            {},
            task_text="Compute eigenvalues of the sparse Hamiltonian matrix using Lanczos iteration.",
        )
        self.assertEqual(overrides, {"max_tokens": 10240})
        self.assertNotIn("reasoning", overrides)
        self.assertNotIn("chat_template_kwargs", overrides)

    def test_non_reasoning_model_only_gets_the_cap_and_never_a_higher_one(self):
        self.assertEqual(reduced_thinking_params({"max_tokens": 4000}, {}), {"max_tokens": 4000})


def _tools():
    def make(name):
        return TOOL(
            name=name,
            description=name,
            parameters={"type": "object", "properties": {"path": {"type": "string"}, "command": {"type": "string"}}},
            fn=lambda path="", command="": "ran %s" % name,
        )
    return [make("bash_scoped"), make("write"), make("edit"), make("read_slice")]


class _AbortingLLM:
    """Raises ``CallCeilingExceeded`` for the first calls, then writes a file."""

    def __init__(self, aborts):
        self.model = "stub/reasoner"
        self.service = "openai"
        self.aborts = aborts
        self.calls = []

    def chat(self, messages, tools=None, params=None, **kwargs):
        self.calls.append({"params": params, "tools": [schema_tool_name(s) for s in (tools or [])]})
        if len(self.calls) <= self.aborts:
            raise CallCeilingExceeded("simulated per-call ceiling")
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "w1", "function": {"name": "write", "arguments": '{"path": "solution.py"}'}}],
            "finish_reason": "tool_calls",
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cached_tokens": 0},
        }


def _run(llm, **extra):
    config = merge_config(DEFAULT_CONFIG, extra)
    agent = MMUAgent(
        llm=llm,
        tools=_tools(),
        role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
        config=config,
        model_spec=OPENROUTER_SPEC,
    )
    memory = MEMORY()
    memory.add_msg("user", "Implement solution.py")
    agent(memory)
    return agent


class CeilingRetryAgentTests(unittest.TestCase):
    """Retries after an abort are lighter, and repeated aborts escalate to the forced draft."""

    def test_retry_after_one_abort_thinks_less(self):
        llm = _AbortingLLM(aborts=1)
        _run(llm, eval_enforcement=True, profile="eval")
        self.assertIsNone(llm.calls[0]["params"])
        retry_params = llm.calls[1]["params"]
        self.assertEqual(retry_params["max_tokens"], 10240)
        self.assertEqual(retry_params["reasoning"], {"effort": "low"})

    def test_two_aborts_keep_zone1_tool_schemas_byte_frozen(self):
        llm = _AbortingLLM(aborts=2)
        agent = _run(llm, eval_enforcement=True, profile="eval")
        # V5 invariant: Zone 1 tool schemas remain byte-frozen across ceiling recoveries.
        self.assertEqual(llm.calls[2]["tools"], ["bash_scoped", "edit", "read_slice", "write"])
        self.assertTrue(agent.has_draft())

    def test_without_enforcement_the_retry_is_unchanged(self):
        llm = _AbortingLLM(aborts=2)
        _run(llm)
        self.assertTrue(all(call["params"] is None for call in llm.calls))
        self.assertTrue(all("bash_scoped" in call["tools"] for call in llm.calls))

    def test_interactive_profile_keeps_the_retry_unchanged_even_with_the_flag(self):
        llm = _AbortingLLM(aborts=2)
        _run(llm, eval_enforcement=True, profile="interactive")
        self.assertTrue(all(call["params"] is None for call in llm.calls))


if __name__ == "__main__":
    unittest.main()
