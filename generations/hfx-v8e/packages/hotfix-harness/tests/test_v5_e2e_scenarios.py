"""End-to-end behavioral verification of the 5 Hotfix V5 (`hfx-v5a`) scenarios:
  - Scenario A: Parallel Intra-Turn Reconnaissance & Byte-Frozen Zone 1
  - Scenario B: 3-Level (`Depth 0 -> Architect -> Parallel Worktree Builders`) + Completion Critic
  - Scenario C: `@self` Self-Awareness & Dual-Root Isolation from external `/tmp`
  - Scenario D: Conversational MCP Discovery, Masked Secret Onboarding, & Live Specialist Access
  - Scenario E: Side-by-Side Version Forge (`fork -> test -> activate` + `harness_switch`)
"""

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest

from thoughtflow import MEMORY

from hotfix_harness import __version__
from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools import build_specialist_tools


def _init_git_repo(path):
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix E2E"], cwd=path, check=True)
    with open(os.path.join(path, "mod_a.py"), "w", encoding="utf-8") as fh:
        fh.write("def compute_a(x):\n    return x + 1\n")
    with open(os.path.join(path, "mod_b.py"), "w", encoding="utf-8") as fh:
        fh.write("def compute_b(x):\n    return x * 2\n")
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=path, check=True)


class _ScenarioLLM:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def chat(self, messages, tools=None, params=None, stream_fn=None):
        self.calls.append({"messages": messages, "tools": [t["function"]["name"] for t in (tools or [])]})
        return self.handler(messages, tools)


class TestV5EndToEndScenarios(unittest.TestCase):
    def test_version_is_non_empty(self):
        self.assertTrue(bool(__version__))

    def test_scenario_a_parallel_recon_and_frozen_zone1(self):
        with tempfile.TemporaryDirectory() as ws:
            _init_git_repo(ws)
            step = {"n": 0}

            def _handler(_msgs, _tools):
                step["n"] += 1
                if step["n"] == 1:
                    return {
                        "content": "",
                        "tool_calls": [
                            {"id": "r1", "name": "grep", "arguments": {"pattern": "compute_", "mode": "files_only"}},
                            {"id": "r2", "name": "ast_search", "arguments": {"symbol": "compute_a"}},
                            {"id": "r3", "name": "read_slice", "arguments": {"path": "mod_b.py", "start_line": 1, "end_line": 5}},
                        ],
                    }
                return {
                    "content": json.dumps({
                        "status": "passed",
                        "summary": "Found compute_a in mod_a.py and compute_b in mod_b.py.",
                        "evidence": ["mod_a.py:1", "mod_b.py:1"],
                    }),
                    "tool_calls": [],
                }

            llm = _ScenarioLLM(_handler)
            ctx = {"cwd": ws, "run_id": "sc_a", "role": "scout", "hop": 1, "config": {}, "allowed_paths": ["**"]}
            tools = build_specialist_tools("scout", ctx)
            # Prove the three reads run at the same time without timing them: each
            # one waits at a three-party barrier, which only opens when all three
            # are in flight together. Run one after another, the first call would
            # wait alone, the barrier would break, and the peak would stay at 1.
            # Wall-clock bounds failed here whenever the machine was busy.
            barrier = threading.Barrier(3, timeout=30)
            in_flight = {"now": 0, "peak": 0}
            lock = threading.Lock()
            for t_obj in tools:
                if t_obj.name in ("grep", "ast_search", "read_slice"):
                    orig = t_obj.fn

                    def _gated(fn=orig, **kw):
                        with lock:
                            in_flight["now"] += 1
                            in_flight["peak"] = max(in_flight["peak"], in_flight["now"])
                        try:
                            barrier.wait()
                        except threading.BrokenBarrierError:
                            pass
                        try:
                            return fn(**kw)
                        finally:
                            with lock:
                                in_flight["now"] -= 1

                    t_obj.fn = _gated

            agent = MMUAgent(
                llm=llm,
                tools=tools,
                role_spec={"role": "scout", "system_prompt": "You are scout."},
                config=dict(DEFAULT_CONFIG, profile="eval", eval_enforcement=True),
                contract_or_rules="Inspect compute_a and compute_b.",
                max_iterations=4,
                name="scout",
            )
            mem = MEMORY()
            mem.add_msg("user", "Inspect compute_a and compute_b.")
            agent(mem)
            self.assertEqual(in_flight["peak"], 3)
            self.assertFalse(barrier.broken)
            self.assertEqual(llm.calls[0]["tools"], llm.calls[1]["tools"])

    def test_scenario_b_three_level_architect_parallel_worktree_build_and_critic(self):
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as home:
            _init_git_repo(ws)

            def _make_llm(role=None):
                r = role or "strategist"
                state = {"step": 0}

                def _h(_msgs, _tools):
                    state["step"] += 1
                    if r == "strategist":
                        if state["step"] == 1:
                            return {
                                "content": "",
                                "tool_calls": [{
                                    "id": "d0",
                                    "name": "delegate_task",
                                    "arguments": {
                                        "verified_workflow": True,
                                        "assignments": [{
                                            "task_id": "T_arch",
                                            "role": "architect",
                                            "objective": "Upgrade compute_a to x + 10 and compute_b to x * 20 in parallel.",
                                            "allowed_paths": ["mod_a.py", "mod_b.py"],
                                        }],
                                    },
                                }],
                            }
                        return {"content": "Upgraded both mod_a.py and mod_b.py and verified.", "tool_calls": []}

                    if r == "architect":
                        if state["step"] == 1:
                            return {
                                "content": "",
                                "tool_calls": [{
                                    "id": "d1",
                                    "name": "delegate_task",
                                    "arguments": {
                                        "concurrency": "worktree_parallel",
                                        "assignments": [
                                            {
                                                "task_id": "T_ba",
                                                "role": "builder",
                                                "objective": "Update mod_a.py to return x + 10.",
                                                "allowed_paths": ["mod_a.py"],
                                            },
                                            {
                                                "task_id": "T_bb",
                                                "role": "builder",
                                                "objective": "Update mod_b.py to return x * 20.",
                                                "allowed_paths": ["mod_b.py"],
                                            },
                                        ],
                                    },
                                }],
                            }
                        return {
                            "content": json.dumps({
                                "status": "passed",
                                "summary": "Both parallel builders updated mod_a.py and mod_b.py.",
                                "artifacts_written": ["mod_a.py", "mod_b.py"],
                            }),
                            "tool_calls": [],
                        }

                    if r == "builder":
                        obj_txt = json.dumps(_msgs)
                        if state["step"] == 1:
                            if "mod_a.py" in obj_txt and "x + 10" in obj_txt:
                                return {
                                    "content": "",
                                    "tool_calls": [{
                                        "id": "w_a",
                                        "name": "write",
                                        "arguments": {"path": "mod_a.py", "content": "def compute_a(x):\n    return x + 10\n"},
                                    }],
                                }
                            return {
                                "content": "",
                                "tool_calls": [{
                                    "id": "w_b",
                                    "name": "write",
                                    "arguments": {"path": "mod_b.py", "content": "def compute_b(x):\n    return x * 20\n"},
                                }],
                            }
                        if state["step"] == 2:
                            return {
                                "content": "",
                                "tool_calls": [{
                                    "id": "chk",
                                    "name": "bash_scoped",
                                    "arguments": {"command": "python3 -c 'import mod_a, mod_b'"},
                                }],
                            }
                        return {
                            "content": json.dumps({"status": "passed", "summary": "Updated module cleanly."}),
                            "tool_calls": [],
                        }

                    # verifier (1-call Completion Critic)
                    return {
                        "content": json.dumps({
                            "passed": True,
                            "status": "passed",
                            "missing_callers": [],
                            "spec_deviations": [],
                            "scratch_files": [],
                            "reason": "Both mod_a.py and mod_b.py match specification.",
                        }),
                        "tool_calls": [],
                    }

                return _ScenarioLLM(_h), {"provider": "openrouter", "model": "test", "name": "test"}

            sess = StrategistSession(
                cwd=ws,
                llm_builder=_make_llm,
                config={"profile": "interactive", "session_mode": "agent"},
                home_dir=home,
            )
            engine = SessionEngine(sess)
            out = engine.run_turn_sync("Upgrade compute_a and compute_b")
            self.assertIn("Upgraded both", out["reply"])
            with open(os.path.join(ws, "mod_a.py"), "r", encoding="utf-8") as fh:
                self.assertIn("x + 10", fh.read())
            with open(os.path.join(ws, "mod_b.py"), "r", encoding="utf-8") as fh:
                self.assertIn("x * 20", fh.read())
            roles_ran = [r["role"] for r in sess.gateway.completed_runs]
            self.assertIn("architect", roles_ran)
            self.assertIn("builder", roles_ran)
            # V8D closes this two-file wave on the warm spine unless Latch B finds callers.

    def test_scenarios_c_d_e_self_awareness_mcp_and_version_forge(self):
        # Scenarios C, D, and E from an external /tmp workspace in a single session lifecycle
        from tests.test_v5_slice4_self_awareness import TestV5Slice4SelfAwareness
        from tests.test_v5_slice5_extensibility_mcp import TestV5Slice5ExtensibilityMCP

        s4 = TestV5Slice4SelfAwareness()
        s4.test_harness_identity_and_introspect_self_from_external_tmp()
        s4.test_self_dual_root_read_and_secret_and_write_refusal_from_tmp()
        s4.test_version_forge_fork_test_constitutional_guard_and_activate()

        s5 = TestV5Slice5ExtensibilityMCP()
        s5.test_mcp_connection_manager_resilience_and_role_expansion()
        s5.test_manage_mcp_discover_external_and_masked_secret_zero_memory_leak()
        s5.test_manage_capability_hot_reload_and_policy_driven_backends_and_trust()


if __name__ == "__main__":
    unittest.main()
