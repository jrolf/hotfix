"""V5 Slice 1 spot-check suite: intra-turn parallelism, dual-axis reservation, and Completion Critic."""

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from thoughtflow import MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.specialists import (
    format_environment_fact_block,
    probe_workspace_environment,
    verifier_outcome,
)
from hotfix_harness.roles.strategist import (
    StrategistSession,
    clean_untracked_scratch_files,
    find_untracked_scratch_files,
    run_tier1_deterministic_checks,
)


def _init_git_repo(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)


class V5Slice1PhysicsTests(unittest.TestCase):
    """Validate Slice 1 execution physics, intra-turn parallelism, and Completion Critic."""

    def test_intra_turn_parallel_read_tools_speedup_and_deterministic_order(self):
        """4 read calls run at the same time and still commit in exact call order.

        Concurrency is proven with a four-party barrier rather than a wall-clock
        bound: it opens only when all four calls are in flight together, so a
        sequential run breaks it. After the barrier, later calls finish first
        (shorter sleeps), which is what makes the call-order check meaningful.
        """
        barrier = threading.Barrier(4, timeout=30)

        def _slow_read(idx):
            barrier.wait()
            time.sleep(0.08 - (0.02 * int(idx)))
            return "slice_%s" % idx

        read_tool = TOOL(
            name="read_slice",
            description="Concurrent-safe read",
            parameters={"type": "object", "properties": {"idx": {"type": "integer"}}},
            fn=_slow_read,
        )
        read_tool.concurrent_safe = True

        events = []

        class _FourReadLLM:
            service = "openai"
            model = "stub/parallel"

            def __init__(self):
                self.turn = 0

            def chat(self, messages, tools=None, **kwargs):
                self.turn += 1
                if self.turn == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "c_%d" % i, "function": {"name": "read_slice", "arguments": json.dumps({"idx": i})}}
                            for i in range(4)
                        ],
                        "finish_reason": "tool_calls",
                        "usage": {"prompt_tokens": 200, "completion_tokens": 30},
                    }
                return {
                    "role": "assistant",
                    "content": "Read all 4 slices.",
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 300, "completion_tokens": 15},
                }

        agent = MMUAgent(
            llm=_FourReadLLM(),
            tools=[read_tool],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=DEFAULT_CONFIG,
            emit_event=events.append,
        )
        mem = MEMORY()
        mem.add_msg("user", "Inspect 4 files in parallel.")

        agent(mem)

        self.assertFalse(barrier.broken, "the four reads did not run concurrently")
        tool_msgs = [m for m in mem.get_msgs() if m.get("role") == "tool"]
        self.assertEqual([m.get("content") for m in tool_msgs], ["slice_0", "slice_1", "slice_2", "slice_3"])
        self.assertEqual([m.get("tool_call_id") for m in tool_msgs], ["c_0", "c_1", "c_2", "c_3"])

    def test_multi_call_delegate_task_coalesces_into_single_wave(self):
        """Multiple delegate_task calls in one assistant turn coalesce via tool.coalesce_batch."""
        batches_seen = []

        def _single_fn(assignments):
            batches_seen.append(("single", assignments))
            return "single"

        def _coalesce_fn(batch_items):
            merged = []
            for item in batch_items:
                merged.extend(item["args"]["assignments"])
            batches_seen.append(("coalesced", merged))
            return ["verdict_for_%s" % item["args"]["assignments"][0]["task_id"] for item in batch_items]

        del_tool = TOOL(
            name="delegate_task",
            description="Delegate",
            parameters={"type": "object", "properties": {"assignments": {"type": "array"}}},
            fn=_single_fn,
        )
        del_tool.coalesce_batch = _coalesce_fn

        class _MultiDelegateLLM:
            service = "openai"
            model = "stub/coalesce"

            def __init__(self):
                self.turn = 0

            def chat(self, messages, tools=None, **kwargs):
                self.turn += 1
                if self.turn == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "d1", "function": {"name": "delegate_task", "arguments": json.dumps({"assignments": [{"task_id": "S1"}]})}},
                            {"id": "d2", "function": {"name": "delegate_task", "arguments": json.dumps({"assignments": [{"task_id": "S2"}]})}},
                            {"id": "d3", "function": {"name": "delegate_task", "arguments": json.dumps({"assignments": [{"task_id": "S3"}]})}},
                        ],
                        "finish_reason": "tool_calls",
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                    }
                return {"role": "assistant", "content": "Synthesized.", "tool_calls": [], "finish_reason": "stop", "usage": {}}

        agent = MMUAgent(
            llm=_MultiDelegateLLM(),
            tools=[del_tool],
            role_spec={"role": "strategist", "hop": 0, "disposition": "Strategist"},
            config=DEFAULT_CONFIG,
        )
        mem = MEMORY()
        mem.add_msg("user", "Scout 3 subsystems.")
        agent(mem)

        self.assertEqual(len(batches_seen), 1)
        self.assertEqual(batches_seen[0][0], "coalesced")
        self.assertEqual([x["task_id"] for x in batches_seen[0][1]], ["S1", "S2", "S3"])
        tool_msgs = [m for m in mem.get_msgs() if m.get("role") == "tool"]
        self.assertEqual([m.get("content") for m in tool_msgs], ["verdict_for_S1", "verdict_for_S2", "verdict_for_S3"])

    # V8A default replaces the V7C Lane A critic close; this test pins the V7C path (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_lane_a_spine": False, "enable_v8d_adaptive_spine": False})
    def test_completion_critic_partial_verdict_triggers_warm_repair_and_token_reserve_protects_verify(self):
        """12% token reservation stops hungry builder at 88% so critic + warm repair complete."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            with open(os.path.join(tmp, "math_mod.py"), "w", encoding="utf-8") as h:
                h.write("def scale(v):\n    return v\n")
            with open(os.path.join(tmp, "__init__.py"), "w", encoding="utf-8") as h:
                h.write("# package init\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            critic_calls = []

            class _TokenReserveCriticLLM:
                service = "openai"
                model = "stub/v5-critic"

                def __init__(self):
                    self.builder_turns = 0

                def chat(self, messages, tools=None, **kwargs):
                    sys_txt = str(messages[0].get("content") or "")
                    if "Fresh-Context Completion Critic" in sys_txt:
                        critic_calls.append(messages[-1]["content"])
                        if len(critic_calls) == 1:
                            return {
                                "role": "assistant",
                                "content": json.dumps({
                                    "passed": False,
                                    "status": "partial",
                                    "missing_callers": ["__init__.py does not re-export scale"],
                                    "spec_deviations": [],
                                    "scratch_files": [],
                                    "reason": "scale updated in math_mod.py, but __init__.py missing re-export",
                                    "next_action": "Export scale in __init__.py via `from .math_mod import scale`.",
                                }),
                                "tool_calls": [],
                                "finish_reason": "stop",
                                "usage": {"prompt_tokens": 2000, "completion_tokens": 200},
                            }
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "passed": True,
                                "status": "passed",
                                "missing_callers": [],
                                "spec_deviations": [],
                                "scratch_files": [],
                                "reason": "Both math_mod.py and __init__.py match specification.",
                                "next_action": "",
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 2000, "completion_tokens": 150},
                        }

                    # Builder turns: turn 1 edits math_mod.py and burns 850k tokens (>844.8k build cap on 1M budget),
                    # proving build stops cleanly at stage cap while critic + warm repair still run in the 115.2k reserve!
                    self.builder_turns += 1
                    if self.builder_turns == 1:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "b_edit_1",
                                "name": "edit",
                                "arguments": {
                                    "path": "math_mod.py",
                                    "edits": [{"oldText": "return v", "newText": "return v * 10"}],
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 840000, "completion_tokens": 10000},
                        }
                    if self.builder_turns == 2:
                        # Warm repair turn triggered by partial critic verdict!
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "b_edit_2",
                                "name": "write",
                                "arguments": {
                                    "path": "__init__.py",
                                    "content": "from .math_mod import scale\n",
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 15000, "completion_tokens": 500},
                        }
                    return {
                        "role": "assistant",
                        "content": 'Exported scale.\n{"status": "completed", "summary": "Updated math_mod.py and __init__.py", "artifacts_written": ["math_mod.py", "__init__.py"], "uncertainties": []}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 16000, "completion_tokens": 200},
                    }

            cfg = merge_config(
                DEFAULT_CONFIG,
                {
                    "profile": "eval",
                    "eval_enforcement": True,
                    "trial_wall_budget_seconds": 570,
                    "trial_token_budget": 1000000,
                    "trial_token_ledger": {"prompt": 0, "completion": 0, "total": 0},
                    "require_green_closure": False,
                },
            )
            sess = StrategistSession(
                cwd=tmp,
                config=cfg,
                llm_builder=lambda role=None: (_TokenReserveCriticLLM(), {"model": "stub/v5-critic", "cost": {}}),
            )
            res = sess.run_turn("Update scale(v) in math_mod.py to return v * 10 and re-export scale in __init__.py.")
            self.assertEqual(len(critic_calls), 2)
            self.assertEqual(res["verifier_tier"], "tier2_after_repair")
            with open(os.path.join(tmp, "__init__.py"), "r", encoding="utf-8") as h:
                self.assertIn("from .math_mod import scale", h.read())

    def test_verifier_outcome_treats_partial_with_gaps_as_actionable_failure(self):
        """A partial verdict with uncertainties or recommended_next must NOT be inconclusive."""
        out = verifier_outcome({
            "status": "partial",
            "summary": "Core logic works, caller in cli.py still passes old arg.",
            "uncertainties": ["cli.py line 42 not updated"],
            "recommended_next": "Update cli.py line 42.",
        })
        self.assertFalse(out["passed"])
        self.assertFalse(out["inconclusive"])
        self.assertIn("Update cli.py", out["next_action"])

    def test_environment_probe_and_scratch_file_hygiene(self):
        """Workspace probe detects tb_exec + unbuilt Cython and Tier-1 flags/cleans scratch probes."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            tb_path = os.path.join(tmp, "tb_exec")
            with open(tb_path, "w", encoding="utf-8") as h:
                h.write("#!/bin/sh\nexit 0\n")
            os.chmod(tb_path, 0o755)
            os.makedirs(os.path.join(tmp, "pkg"), exist_ok=True)
            with open(os.path.join(tmp, "pkg", "_fast.pyx"), "w", encoding="utf-8") as h:
                h.write("def f(): return 1\n")
            with open(os.path.join(tmp, "pkg", "api.py"), "w", encoding="utf-8") as h:
                h.write("def ok():\n    return 42\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            env_info = probe_workspace_environment(tmp)
            self.assertTrue(env_info["has_tb_exec"])
            self.assertTrue(env_info["has_unbuilt_native_ext"])
            fact = format_environment_fact_block(env_info)
            self.assertIn("./tb_exec", fact)
            self.assertIn("Unbuilt C/Cython", fact)

            # Create an untracked temporary probe script; Tier-1 flags it and cleanup removes it.
            scratch_file = os.path.join(tmp, "tmp_probe_check.py")
            with open(scratch_file, "w", encoding="utf-8") as h:
                h.write("print('debug')\n")
            self.assertEqual(find_untracked_scratch_files(tmp, user_prompt="Update pkg/api.py"), ["tmp_probe_check.py"])

            t1 = run_tier1_deterministic_checks(
                tmp,
                {"allowed_paths": ["**"]},
                ["pkg/api.py"],
                user_prompt="Update pkg/api.py",
            )
            self.assertFalse(t1["passed"])
            self.assertTrue(any("tmp_probe_check.py" in d for d in t1["defects"]))

            removed = clean_untracked_scratch_files(tmp, user_prompt="Update pkg/api.py")
            self.assertEqual(removed, ["tmp_probe_check.py"])
            self.assertFalse(os.path.exists(scratch_file))


if __name__ == "__main__":
    unittest.main()
