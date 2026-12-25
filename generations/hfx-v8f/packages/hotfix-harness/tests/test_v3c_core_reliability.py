"""Unit tests for ThoughtFlow Coder V3c Slice 1 (length recovery, budget pacing, warm Tier-1 repair)."""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.phase_governor import evaluate_phase_governor
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools.edit import make_edit_tool


def _init_git_repo(path):
    """Initialize a clean local git repository for deterministic Strategist tests."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=path, check=True)


class _LengthTruncThenEditLLM:
    """Mock LLM that hits finish_reason='length' with no tool_calls on turn 1, then edits on turn 2."""

    service = "openai"
    model = "len-recover-mock"

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {
                "role": "assistant",
                "content": "Let me derive this carefully...",
                "tool_calls": [],
                "finish_reason": "length",
                "usage": {"prompt_tokens": 200, "completion_tokens": 16384, "cached_tokens": 0},
            }
        if self.calls == 2:
            # Verify the warm continuation nudge was appended inside the same prefix.
            assert any("Continuation Notice" in str(m.get("content") or "") for m in messages)
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "e1",
                    "name": "edit",
                    "arguments": {"path": "app.py", "edits": [{"oldText": "return 1", "newText": "return 2"}]},
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 400, "completion_tokens": 60, "cached_tokens": 300},
            }
        return {
            "role": "assistant",
            "content": "Updated app.py cleanly.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 500, "completion_tokens": 40, "cached_tokens": 400},
        }


class _AlwaysLengthTruncLLM:
    """Mock LLM that always truncates mid-reasoning so we verify the max-2 retry bound."""

    service = "openai"
    model = "always-len-mock"

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        return {
            "role": "assistant",
            "content": "Still thinking...",
            "tool_calls": [],
            "finish_reason": "length",
            "usage": {"prompt_tokens": 100, "completion_tokens": 16384, "cached_tokens": 0},
        }


class V3cCoreReliabilityTests(unittest.TestCase):
    """Verify V3c Slice 1 reliability, budget pacing, and warm Tier-1 repair invariants."""

    # V8A default re-enters an empty stop in every profile; this test pins the V7C behavior (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_artifact_floor": False})
    def test_length_truncation_warm_continuation_recovers_and_is_bounded(self):
        """Empty tool_calls with finish_reason='length' retries warmly and stops after max_length_truncation_retries."""
        with tempfile.TemporaryDirectory() as tmp:
            app_path = os.path.join(tmp, "app.py")
            with open(app_path, "w", encoding="utf-8") as handle:
                handle.write("def val():\n    return 1\n")

            llm = _LengthTruncThenEditLLM()
            cfg = merge_config(DEFAULT_CONFIG, {"require_green_closure": False})
            agent = MMUAgent(
                llm=llm,
                tools=[make_edit_tool({
                    "cwd": tmp,
                    "contract": {"allowed_paths": ["**"]},
                    "mutated_paths": [],
                    "config": cfg,
                })],
                role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
                config=cfg,
                max_iterations=10,
            )
            mem = MEMORY()
            mem.add_msg("user", "Change val() to return 2.")
            agent(mem)

            with open(app_path, "r", encoding="utf-8") as handle:
                self.assertIn("return 2", handle.read())
            self.assertEqual(llm.calls, 3)

            # Bounded to 1 initial call + 2 retries = 3 total calls when model never emits tool_calls.
            stuck_llm = _AlwaysLengthTruncLLM()
            stuck_agent = MMUAgent(
                llm=stuck_llm,
                tools=[],
                role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
                config=cfg,
                max_iterations=10,
            )
            stuck_mem = MEMORY()
            stuck_mem.add_msg("user", "Think forever.")
            stuck_agent(stuck_mem)
            self.assertEqual(stuck_llm.calls, 3)

    def test_phase_governor_renders_dynamic_configured_percentages(self):
        """STABILIZE and HARD_WRAP_UP directives reflect configured ratios instead of hardcoded strings."""
        cfg = merge_config(
            DEFAULT_CONFIG,
            {
                "trial_token_budget": 100000,
                "stabilize_budget_ratio": 0.72,
                "hard_wrap_budget_ratio": 0.88,
                "enable_stabilize_verify": True,
                "enable_hard_wrap_up": True,
            },
        )
        stab = evaluate_phase_governor(
            {"turn": 4, "elapsed_s": 10.0, "total_tokens": 73000, "mutated_files": 1, "emitted_cues": set()},
            cfg,
        )
        self.assertEqual(stab["cue"], "STABILIZE_VERIFY")
        self.assertIn(">=72%", stab["notice"])

        wrap = evaluate_phase_governor(
            {"turn": 8, "elapsed_s": 10.0, "total_tokens": 89000, "mutated_files": 1, "emitted_cues": {"STABILIZE_VERIFY"}},
            cfg,
        )
        self.assertEqual(wrap["cue"], "HARD_WRAP_UP")
        self.assertIn(">=88%", wrap["notice"])

    # V8A default replaces the V7C Lane A critic close; this test pins the V7C path (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_lane_a_spine": False, "enable_v8d_adaptive_spine": False})
    def test_warm_tier1_repair_reuses_builder_prefix_without_cold_debugger(self):
        """When Tier-1 fails, strategist repairs inside the warm builder MEMORY (no cold debugger), then verifies."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            os.makedirs(os.path.join(tmp, "tests"), exist_ok=True)
            with open(os.path.join(tmp, "calc.py"), "w", encoding="utf-8") as handle:
                handle.write("def double(x):\n    return x + 1\n")
            with open(os.path.join(tmp, "tests", "test_calc.py"), "w", encoding="utf-8") as handle:
                handle.write(
                    "import unittest\nfrom calc import double\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_d(self):\n        self.assertEqual(double(5), 10)\n"
                )
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            class WarmRepairLLM:
                service = "openai"
                model = "warm-repair-mock"

                def chat(self, messages, tools=None, **kwargs):
                    sys_txt = (messages[0]["content"] if messages else "").lower()
                    if "**verifier**" in sys_txt:
                        return {
                            "role": "assistant",
                            "content": '{"passed": true, "reason": "unittest passes", "next_action": ""}',
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 120, "completion_tokens": 15},
                        }
                    if "**builder**" not in sys_txt:
                        raise AssertionError("Cold debugger should not run when warm repair succeeds!")
                    user_msgs = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
                    in_warm_repair = any("Verification failed:" in u for u in user_msgs)
                    tool_count = sum(1 for m in messages if m.get("role") == "tool")

                    if not in_warm_repair and tool_count == 0:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "b1",
                                "name": "edit",
                                "arguments": {"path": "calc.py", "edits": [{"oldText": "return x + 1", "newText": "return x * 3"}]},
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 180, "completion_tokens": 25},
                        }
                    if not in_warm_repair:
                        return {
                            "role": "assistant",
                            "content": "Initial edit done.",
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 20},
                        }
                    if tool_count == 1:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "b2",
                                "name": "edit",
                                "arguments": {"path": "calc.py", "edits": [{"oldText": "return x * 3", "newText": "return x * 2"}]},
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 260, "completion_tokens": 25},
                        }
                    return {
                        "role": "assistant",
                        "content": (
                            'Fixed double(x) warmly.\n'
                            '{"status": "completed", "summary": "Fixed", "artifacts_written": ["calc.py"], '
                            '"uncertainties": ["speculative note"]}'
                        ),
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 290, "completion_tokens": 25},
                    }

            cfg = merge_config(DEFAULT_CONFIG, {"require_green_closure": False})
            sess = StrategistSession(
                cwd=tmp,
                config=cfg,
                llm_builder=lambda role=None: (WarmRepairLLM(), {"model": "warm-repair-mock", "cost": {}}),
            )
            res = sess.run_turn("Fix double(x) in calc.py so tests/test_calc.py passes.")
            self.assertEqual(res["execution_route"], "fast_path")
            # V4a: warm repair fixes the Tier-1 failure, then round 2 runs the clean-room verifier.
            self.assertEqual(res["verifier_tier"], "tier2_after_repair")
            self.assertEqual(res["metrics"]["roles_invoked"], ["builder", "builder", "verifier"])


if __name__ == "__main__":
    unittest.main()
