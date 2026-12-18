"""Slice 5 unit tests for Hotfix V5c independent verification, failure-typed repair, and rollback:

  1. Reproduce-first on Lane B runs Scout's `test_command` before Builder edits (`hotfix_reproduce_check`)
     and skips cleanly with `hotfix_reproduce_skipped` when host imports fail.
  2. Blind `acceptance_author` behind `enable_acceptance_author`: sees ONLY the verbatim task text
     (zero Builder diff or CoT), writes `/tmp/acceptance_probe.py` to scratch, and passes disagreements
     into the Completion Critic (`hotfix_acceptance_probe`).
  3. Failure-typed repair: Tier-1 / missing-caller failures continue the warm Builder, whereas
     behavioral `spec_deviations` or failing blind acceptance probes dispatch a fresh `debugger`.
  4. Repair rollback: any repair that lowers passing acceptance checks (or breaks Tier-1 after a
     previously passing Tier-1 snapshot) is automatically rolled back (`hotfix_repair_outcome`).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.undo import snapshot_tree
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.strategist import StrategistSession, plan_turn_stages, run_verify_repair_rounds


def _init_repo(root, rel_files):
    """Initialize a clean git repo populated with `rel_files`."""
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=root, check=True)
    for rel, body in rel_files.items():
        abs_p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(abs_p), exist_ok=True)
        with open(abs_p, "w", encoding="utf-8") as handle:
            handle.write(body)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)


class _RoleQueueLLM:
    """Role-keyed deterministic LLM recording wire messages per role."""

    def __init__(self, queues):
        self.queues = {k: list(v) for k, v in queues.items()}
        self.calls = {}

    def for_role(self, role):
        rkey = str(role or "builder")
        parent = self

        class _Client:
            service = "openai"

            def chat(self_inner, messages, tools=None, params=None, stream=False, cancel=None, on_stream_event=None):
                seq = parent.queues.get(rkey) or []
                rec = parent.calls.setdefault(rkey, [])
                idx = min(len(rec), max(0, len(seq) - 1))
                rec.append({"messages": list(messages), "tools": tools})
                out = dict(seq[idx]) if seq else {"role": "assistant", "content": '{"status":"completed","summary":"ok","artifacts_written":[],"uncertainties":[]}', "tool_calls": [], "finish_reason": "stop"}
                out.setdefault("usage", {"prompt_tokens": 100, "completion_tokens": 30, "cached_tokens": 60})
                return out

        return _Client(), {"provider": "openrouter", "model": "qwen/qwen4-35b-a3b", "reasoning": True}


class TestV5cSlice5Verification(unittest.TestCase):
    """Verify Lane B reproduce-first, blind acceptance_author, failure-typed repair, and rollback."""

    def test_reproduce_first_runs_scout_test_command_on_lane_b_and_injects_output(self):
        """Lane B executes Scout's `test_command` pre-edit and injects its output into Builder."""
        files = {
            "pkg/math_mod.py": "def inc(x):\n    return x\n",
            "tests/test_inc.py": (
                "import unittest\nfrom pkg.math_mod import inc\n"
                "class T(unittest.TestCase):\n"
                "    def test_inc(self):\n        self.assertEqual(inc(4), 5)\n"
            ),
        }
        for i in range(26):
            files[f"extra/m_{i:02d}.py"] = f"V = {i}\n"

        with tempfile.TemporaryDirectory() as ws:
            _init_repo(ws, files)
            events = []
            llm = _RoleQueueLLM({
                "scout": [{
                    "role": "assistant",
                    "content": json.dumps({
                        "status": "completed",
                        "summary": "Edit pkg/math_mod.py.",
                        "spans": [
                            {"path": "pkg/math_mod.py", "lines": "1-2", "tag": "target", "reason": "add 1"},
                            {"path": "tests/test_inc.py", "lines": "1-5", "tag": "test", "reason": "unit test"},
                        ],
                        "evidence": ["pkg/math_mod.py:1-2"],
                        "test_command": "python3 -m unittest tests/test_inc.py",
                        "artifacts_written": [],
                        "uncertainties": [],
                    }),
                    "tool_calls": [],
                    "finish_reason": "stop",
                }],
                "builder": [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "b1",
                            "type": "function",
                            "function": {"name": "edit", "arguments": json.dumps({"path": "pkg/math_mod.py", "oldText": "return x", "newText": "return x + 1"})},
                        }],
                        "finish_reason": "tool_calls",
                    },
                    {
                        "role": "assistant",
                        "content": '{"status":"completed","summary":"Fixed inc(x)","artifacts_written":["pkg/math_mod.py"],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                ],
                "verifier": [{
                    "role": "assistant",
                    "content": '{"passed": true, "status": "passed", "missing_callers": [], "spec_deviations": [], "scratch_files": [], "reason": "Passed", "next_action": ""}',
                    "tool_calls": [],
                    "finish_reason": "stop",
                }],
            })
            cfg = load_config(
                cwd=ws,
                overrides={
                    "bare": True,
                    "profile": "eval",
                    "eval_enforcement": True,
                    "require_green_closure": False,
                    "harness_route": "staged",
                },
            )
            sess = StrategistSession(cwd=ws, llm_builder=llm.for_role, config=cfg, emit_event=events.append)
            sess.run_turn("Fix inc(x) in pkg/math_mod.py to return x + 1.")

            repro_ev = next(e for e in events if e.get("type") == "hotfix_reproduce_check")
            self.assertTrue(repro_ev["reproduced_failure"])
            builder_wire = json.dumps(llm.calls["builder"][0]["messages"])
            self.assertIn("Pre-Edit Reproduction Check", builder_wire)

    def test_blind_acceptance_author_sees_zero_diff_and_triggers_debugger_plus_rollback_guard(self):
        """Acceptance author sees no Builder diff/CoT; behavioral failure invokes debugger; regressing repair rolls back."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_repo(
                ws,
                {
                    "calc.py": "BUILDER_SECRET_MARKER = 1\ndef clamp_pos(x):\n    return x\n",
                    "test_basic.py": (
                        "import unittest\nfrom calc import clamp_pos\n"
                        "class T(unittest.TestCase):\n"
                        "    def test_pos(self):\n        self.assertEqual(clamp_pos(5), 5)\n"
                    ),
                },
            )
            base_tree = snapshot_tree(ws)
            # Simulate Builder's initial partial edit (passes test_basic.py, misses negative numbers).
            with open(os.path.join(ws, "calc.py"), "w", encoding="utf-8") as handle:
                handle.write("# BUILDER_DIFF_MARKER\ndef clamp_pos(x):\n    return int(x)\n")

            events = []
            llm = _RoleQueueLLM({
                "acceptance_author": [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "aa_w",
                            "type": "function",
                            "function": {
                                "name": "write",
                                "arguments": json.dumps({
                                    "path": "/tmp/acceptance_probe.py",
                                    "content": "from calc import clamp_pos\nassert clamp_pos(-3) == 0, 'negative must clamp to 0'\n",
                                }),
                            },
                        }],
                        "finish_reason": "tool_calls",
                    },
                    {
                        "role": "assistant",
                        "content": '{"status":"completed","summary":"Wrote /tmp/acceptance_probe.py","artifacts_written":["/tmp/acceptance_probe.py"],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                ],
                "verifier": [
                    {
                        "role": "assistant",
                        "content": json.dumps({
                            "passed": False,
                            "status": "failed",
                            "missing_callers": [],
                            "spec_deviations": ["clamp_pos(-3) returned -3 instead of 0"],
                            "scratch_files": [],
                            "reason": "Acceptance probe failed on negative input.",
                            "next_action": "Return max(0, int(x)) in clamp_pos.",
                        }),
                        "tool_calls": [],
                        "finish_reason": "stop",
                    }
                ],
                # Fresh debugger accidentally introduces a syntax/regression breaking test_basic.py -> MUST roll back!
                "debugger": [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "dbg_bad",
                            "type": "function",
                            "function": {
                                "name": "edit",
                                "arguments": json.dumps({
                                    "path": "calc.py",
                                    "oldText": "return int(x)",
                                    "newText": "return 0  # breaks clamp_pos(5) == 5!",
                                }),
                            },
                        }],
                        "finish_reason": "tool_calls",
                    },
                    {
                        "role": "assistant",
                        "content": '{"status":"completed","summary":"Patched calc.py","artifacts_written":["calc.py"],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                ],
            })

            cfg = load_config(
                cwd=ws,
                overrides={
                    "bare": True,
                    "profile": "eval",
                    "eval_enforcement": True,
                    "enable_acceptance_author": True,
                    "scratch_root": scratch,
                    "require_green_closure": False,
                },
            )
            gw = AdmissionGateway(
                cwd=ws,
                config=cfg,
                llm_builder=llm.for_role,
                artifact_store=ArtifactStore(os.path.join(ws, ".hotfix", "artifacts")),
                emit_event=events.append,
            )
            plan = plan_turn_stages(dict(cfg, trial_wall_budget_seconds=300, trial_token_budget=500000), agent_registry=gw.agent_registry)
            contract = {
                "task_id": "T_clamp",
                "role": "builder",
                "objective": "Implement clamp_pos(x) returning max(0, int(x)).",
                "allowed_paths": ["**"],
                "acceptance_checks": ["python3 -m unittest test_basic.py"],
            }
            res = run_verify_repair_rounds(
                gateway=gw,
                build_contract=contract,
                mutated_paths=["calc.py"],
                plan=plan,
                user_task="Implement clamp_pos(x) returning max(0, int(x)).",
                warm_handle={"agent": object(), "memory": object()},
                verifier_role="verifier",
                repair_role="debugger",
                has_role=gw.agent_registry.has,
                base_tree=base_tree,
            )

            # 1. Acceptance author never saw BUILDER_DIFF_MARKER.
            aa_wire = json.dumps(llm.calls["acceptance_author"][0]["messages"])
            self.assertNotIn("BUILDER_DIFF_MARKER", aa_wire)
            probe_ev = next(e for e in events if e.get("type") == "hotfix_acceptance_probe")
            self.assertTrue(probe_ev["ran"])
            self.assertFalse(probe_ev["passed"])

            # 2. Critic received the failing acceptance probe output.
            critic_wire = json.dumps(llm.calls["verifier"][0]["messages"])
            self.assertIn("Blind Acceptance Author Probe", critic_wire)

            # 3. Behavioral failure dispatched fresh `debugger` (not warm builder) and rolled back its regression!
            self.assertIn("debugger", llm.calls)
            rep_ev = next(e for e in events if e.get("type") == "hotfix_repair_outcome")
            self.assertEqual(rep_ev["repair_mode"], "fresh_debugger")
            self.assertTrue(rep_ev["lowered_passes"])
            self.assertTrue(rep_ev["rolled_back"])
            self.assertEqual(res["tier"], "repaired_rolled_back")

            # Confirm calc.py was restored to pre-repair state (`return int(x)`), NOT `return 0`!
            with open(os.path.join(ws, "calc.py"), "r", encoding="utf-8") as handle:
                restored_src = handle.read()
            self.assertIn("return int(x)", restored_src)
            self.assertNotIn("return 0  # breaks", restored_src)


if __name__ == "__main__":
    unittest.main()
