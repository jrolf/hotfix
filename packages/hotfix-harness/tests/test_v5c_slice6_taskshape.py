"""Hotfix V5c Slice 6 regression tests: shell memory watchdog and SciCode substep checkpoint."""

import os
import tempfile
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.mmu_agent import MMUAgent, extract_tool_error_code
from hotfix_harness.tools.bash_scoped import (
    _execute_scrubbed_shell,
    _process_group_rss_mb,
    make_bash_scoped_tool,
)


class _SubstepReplayLLM:
    """Deterministic LLM stub driving edit -> passing check -> next frame compilation."""

    def __init__(self):
        self.service = "openai"
        self.model = "mock-substep"
        self.step = 0

    def chat(self, messages, tools=None, **kwargs):
        self.step += 1
        if self.step == 1:
            return {
                "role": "assistant",
                "content": "Write step 1.",
                "tool_calls": [{
                    "id": "tc_w1",
                    "name": "write",
                    "arguments": {"path": "sol.py", "content": "x = 1\n"},
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 500, "completion_tokens": 40},
            }
        if self.step == 2:
            return {
                "role": "assistant",
                "content": "Verify step 1.",
                "tool_calls": [{
                    "id": "tc_c1",
                    "name": "bash_scoped",
                    "arguments": {"command": 'python3 -c "import sol; assert sol.x == 1"'},
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 600, "completion_tokens": 40},
            }
        return {
            "role": "assistant",
            "content": "Step 1 verified and complete.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 400, "completion_tokens": 20},
        }

    def __call__(self, msgs, params=None):
        return ['{"objective_and_hard_constraints":["step1"],"verified_facts_and_citations":["sol.x==1"],"completed_mutations_and_commits":["sol.py"],"locked_decisions_and_contracts":[],"dead_ends_and_falsified_hypotheses":[],"open_frontier_and_era_uri":["step2"]}']


class TestV5cSlice6TaskShape(unittest.TestCase):
    """Verify child-process memory watchdog and flag-gated SciCode substep checkpointing."""

    def test_process_group_rss_mb_positive_for_live_child(self):
        """_process_group_rss_mb reports non-negative RSS without raising on invalid pgids."""
        self.assertEqual(_process_group_rss_mb(-1), 0.0)
        self.assertGreaterEqual(_process_group_rss_mb(os.getpgrp()), 0.0)

    def test_memory_watchdog_terminates_bloated_child_without_crashing_parent(self):
        """A child Python probe exceeding memory_watchdog_mb is killed with exit 137 and MEMORY_WATCHDOG."""
        with tempfile.TemporaryDirectory() as td:
            cmd = (
                "python3 -c 'import time; buf = bytearray(90 * 1024 * 1024); "
                "buf[0::4096] = b\"x\" * len(buf[0::4096]); time.sleep(2.5)'"
            )
            code, out = _execute_scrubbed_shell(
                command=cmd,
                cwd=td,
                timeout=10,
                memory_watchdog_mb=25,
            )
            self.assertEqual(code, 137)
            self.assertIn("Error [MEMORY_WATCHDOG]", out)
            self.assertEqual(extract_tool_error_code("[exit_code=137]\n" + out), "MEMORY_WATCHDOG")

    def test_bash_scoped_tool_forwards_shell_memory_watchdog_mb(self):
        """make_bash_scoped_tool reads shell_memory_watchdog_mb from config and surfaces MEMORY_WATCHDOG."""
        with tempfile.TemporaryDirectory() as td:
            cfg = merge_config(DEFAULT_CONFIG, {"profile": "eval", "shell_memory_watchdog_mb": 25})
            tool = make_bash_scoped_tool({
                "cwd": td,
                "config": cfg,
                "role": "builder",
                "allowed_paths": ["**"],
            })
            res = tool.fn(
                command=(
                    "python3 -c 'import time; buf = bytearray(90 * 1024 * 1024); "
                    "buf[0::4096] = b\"y\" * len(buf[0::4096]); time.sleep(2.5)'"
                ),
                timeout=10,
            )
            self.assertIn("[exit_code=137]", res)
            self.assertIn("MEMORY_WATCHDOG", res)

    def test_scicode_substep_checkpoint_rolls_epoch_only_when_enabled(self):
        """enable_scicode_substep_checkpoint triggers epoch rollover after a verified edit when active tokens cross 45% watermark."""
        from hotfix_harness.tools.write import make_write_tool

        for enabled, expected_rollovers in ((False, 0), (True, 1)):
            with tempfile.TemporaryDirectory() as td:
                cfg = merge_config(
                    DEFAULT_CONFIG,
                    {
                        "profile": "eval",
                        "per_agent_context_cap_tokens": 10000,
                        "enable_scicode_substep_checkpoint": enabled,
                    },
                )
                events = []
                ctx = {
                    "cwd": td,
                    "config": cfg,
                    "role": "builder",
                    "allowed_paths": ["**"],
                }
                tools = [make_write_tool(ctx), make_bash_scoped_tool(ctx)]
                llm = _SubstepReplayLLM()
                agent = MMUAgent(
                    llm=llm,
                    tools=tools,
                    role_spec={"role": "builder", "hop": 1, "prompt_body": "Builder."},
                    config=cfg,
                    epochs_dir=os.path.join(td, "epochs"),
                    emit_event=events.append,
                    max_iterations=5,
                )
                mem = MEMORY()
                # Pad initial user history so active Zone 3 exceeds 45% of the 8500 soft watermark (~3825 tokens) while staying below 8500.
                mem.add_msg("user", "Subproblem 1 derivation:\n" + ("alpha beta gamma delta " * 650))
                mem.add_msg("assistant", "Working on derivation:\n" + ("epsilon zeta eta theta " * 450))
                mem.add_msg("user", "Now implement sol.py and verify.")
                agent(mem)
                chk_events = [e for e in events if e.get("type") == "hotfix_substep_checkpoint"]
                self.assertEqual(len(chk_events), expected_rollovers)
                self.assertEqual(agent.substep_checkpoints, expected_rollovers)


if __name__ == "__main__":
    unittest.main()
