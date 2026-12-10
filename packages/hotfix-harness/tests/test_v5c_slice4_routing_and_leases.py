"""Slice 4 unit tests for Hotfix V5c shape-based routing, structured Scout contract, and leases:

  1. Shape-based lane selection (`A` small direct builder, `B` large scout->builder across profiles,
     `C` scout->multi-contract on strictly disjoint target clusters, `T` container readiness probe).
  2. Guaranteed Scout JSON synthesis when Scout hits `max_iterations` on a tool call without a verdict.
  3. Narrowed Builder `allowed_paths` lease derived from Scout's map, `LEASE_DENIED` error code and
     actionable message, and Strategist single-widening warm continuation (`hotfix_lease_widened`).
  4. Role-own builtin starter skill bullets rendered cleanly without raw frontmatter in `--bare` mode,
     plus per-builder sub-delegation caps (`2` scouts, `1` debugger, depth `2`, leaf scouts).
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.prompt import load_role_disposition
from hotfix_harness.prompt.skills import load_seed_skill
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.specialists import probe_workspace_environment
from hotfix_harness.roles.strategist import (
    StrategistSession,
    _derive_builder_lease_from_scout_map,
    _detect_disjoint_lane_c_clusters,
    _extract_structured_scout_map,
    classify_turn_routing,
    select_workspace_lane,
)
from hotfix_harness.tools.common import ToolError, check_path_lease


def _init_repo_with_files(root, rel_files, executable_files=()):
    """Create a clean git repository populated with `rel_files` (`{rel_path: content}`)."""
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=root, check=True)
    for rel, body in rel_files.items():
        abs_p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(abs_p), exist_ok=True)
        with open(abs_p, "w", encoding="utf-8") as handle:
            handle.write(body)
        if rel in executable_files:
            os.chmod(abs_p, 0o755)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)


class _ScriptedRoleLLM:
    """Deterministic role-keyed LLM queue supporting tool calls and tool-free synthesis."""

    def __init__(self, queues):
        self.queues = {role: list(seq) for role, seq in queues.items()}
        self.calls_by_role = {}

    def for_role(self, role):
        role_key = str(role or "builder")
        parent = self

        class _Client:
            service = "openai"

            def chat(self_inner, messages, tools=None, params=None, stream=False, cancel=None, on_stream_event=None):
                seq = parent.queues.get(role_key) or parent.queues.get("default") or []
                rec_list = parent.calls_by_role.setdefault(role_key, [])
                idx = min(len(rec_list), max(0, len(seq) - 1))
                rec_list.append({"messages": list(messages), "tools": tools, "params": dict(params or {})})
                reply = dict(seq[idx]) if seq else {"role": "assistant", "content": '{"status":"completed","summary":"ok","artifacts_written":[],"uncertainties":[]}', "tool_calls": [], "finish_reason": "stop"}
                reply.setdefault("usage", {"prompt_tokens": 120, "completion_tokens": 40, "cached_tokens": 80})
                return reply

            def call(self_inner, msgs, params=None, **kwargs):
                """Closing thought replay. Does not consume the chat queue."""
                seq = parent.queues.get(role_key) or []
                for item in reversed(seq):
                    content = str(item.get("content") or "")
                    if item.get("tool_calls"):
                        continue
                    if content.strip():
                        return [content]
                return ['{"status":"completed","summary":"ok","artifacts_written":[],"uncertainties":[]}']

        return _Client(), {"provider": "openrouter", "model": "qwen/qwen4-35b-a3b", "reasoning": True}


class TestV5cSlice4RoutingAndLeases(unittest.TestCase):
    """Verify shape-based routing lanes A/B/C/T, Scout synthesis, narrowed leases, and delegation caps."""

    def test_role_seed_skills_render_clean_bullets_in_bare_mode_and_builder_has_delegation_rule(self):
        """Role-own starter skills strip frontmatter headers cleanly and render in `--bare` mode."""
        for role_name in ("scout", "builder", "debugger", "verifier", "architect", "researcher"):
            body = load_seed_skill(role_name)
            self.assertTrue(body.startswith("- "), f"{role_name} seed skill should start with bullet, got: {body[:60]!r}")
            self.assertNotIn("trigger:", body)
            self.assertNotIn("roles:", body)

        builder_disp = load_role_disposition("builder", zone1_frozen=True)
        self.assertIn("Delegation Rule", builder_disp)
        self.assertIn("delegate_task", builder_disp)

    def test_shape_based_routing_lanes_ignore_refactor_prose_and_emit_events(self):
        """Workspace shape selects Lane A (`<=25` files), Lane B (`>25` files), and Lane T (`tb_exec`)."""
        huge_prose = "Perform a multi-module refactor across all modules touching six files."
        small_env = {"tracked_file_count": 4, "has_tb_exec": False}
        large_env = {"tracked_file_count": 40, "has_tb_exec": False}
        tb_env = {"tracked_file_count": 8, "has_tb_exec": True}

        self.assertEqual(classify_turn_routing(huge_prose, config=DEFAULT_CONFIG, env_info=small_env), "single_specialist")
        self.assertEqual(select_workspace_lane(small_env, True, DEFAULT_CONFIG), ("A", "small_workspace_direct_builder"))
        self.assertEqual(select_workspace_lane(large_env, True, DEFAULT_CONFIG), ("B", "large_workspace_scout_then_builder"))
        self.assertEqual(select_workspace_lane(tb_env, True, DEFAULT_CONFIG), ("T", "container_tb_exec_present"))

    def test_lane_a_skips_scout_with_event_and_lane_t_runs_bounded_readiness_probe(self):
        """Lane A logs `hotfix_scout_skipped`; Lane T runs one `./tb_exec` readiness probe first."""
        with tempfile.TemporaryDirectory() as ws_small:
            _init_repo_with_files(ws_small, {"calc.py": "RATE = 1\n"})
            events_a = []
            script_a = _ScriptedRoleLLM({
                "builder": [
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "tc_edit_a",
                            "type": "function",
                            "function": {
                                "name": "edit",
                                "arguments": json.dumps({"path": "calc.py", "oldText": "RATE = 1", "newText": "RATE = 2"}),
                            },
                        }],
                        "finish_reason": "tool_calls",
                    },
                    {
                        "role": "assistant",
                        "content": 'Updated RATE.\n{"status":"completed","summary":"Set RATE=2","artifacts_written":["calc.py"],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                ],
                "verifier": [
                    {
                        "role": "assistant",
                        "content": '{"passed": true, "status": "passed", "missing_callers": [], "spec_deviations": [], "scratch_files": [], "reason": "RATE=2 verified", "next_action": ""}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    }
                ],
            })
            cfg_a = load_config(cwd=ws_small, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            sess_a = StrategistSession(cwd=ws_small, llm_builder=script_a.for_role, config=cfg_a, emit_event=events_a.append)
            sess_a.run_turn("Update RATE to 2 in calc.py")

            route_ev = next(e for e in events_a if e.get("type") == "hotfix_route_decision")
            skip_ev = next(e for e in events_a if e.get("type") == "hotfix_scout_skipped")
            self.assertEqual(route_ev["lane"], "A")
            self.assertEqual(skip_ev["reason"], "tracked_files_at_or_below_threshold")

        with tempfile.TemporaryDirectory() as ws_tb:
            _init_repo_with_files(
                ws_tb,
                {
                    "tb_exec": '#!/usr/bin/env bash\necho "CONTAINER_READY_MARKER"\n',
                    "container_workdir/app.py": "PORT = 8000\n",
                },
                executable_files=("tb_exec",),
            )
            probe_workspace_environment(ws_tb)
            events_t = []
            script_t = _ScriptedRoleLLM({
                "builder": [
                    {
                        "role": "assistant",
                        "content": '{"status":"completed","summary":"checked container","artifacts_written":[],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    }
                ]
            })
            cfg_t = load_config(cwd=ws_tb, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            sess_t = StrategistSession(cwd=ws_tb, llm_builder=script_t.for_role, config=cfg_t, emit_event=events_t.append)
            sess_t.run_turn("Update PORT in container app.")

            route_t = next(e for e in events_t if e.get("type") == "hotfix_route_decision")
            ready_t = next(e for e in events_t if e.get("type") == "hotfix_container_readiness")
            self.assertEqual(route_t["lane"], "T")
            self.assertTrue(ready_t["ok"])
            self.assertIn("CONTAINER_READY_MARKER", ready_t["output_prefix"])

    def test_scout_guaranteed_synthesis_on_iter_cap_narrows_lease_and_widens_once_on_lease_denied(self):
        """Scout synthesizes JSON when cut off on a tool turn; Builder gets narrowed lease and 1 widening."""
        files = {
            "pkg_alpha/__init__.py": "",
            "pkg_alpha/core.py": "def compute():\n    return 1\n",
            "pkg_beta/__init__.py": "",
            "pkg_beta/caller.py": "from pkg_alpha.core import compute\nVAL = compute()\n",
            "tests/test_alpha.py": "from pkg_alpha.core import compute\ndef test_c():\n    assert compute() == 2\n",
        }
        for i in range(26):
            files[f"pkg_extra/mod_{i:02d}.py"] = f"X_{i} = {i}\n"

        with tempfile.TemporaryDirectory() as ws:
            _init_repo_with_files(ws, files)
            events = []
            script = _ScriptedRoleLLM({
                "scout": [
                    # Turn 1 hits scout_preloc_max_iters=1 on a tool call without JSON!
                    {
                        "role": "assistant",
                        "content": "Inspecting pkg_alpha/core.py first.",
                        "tool_calls": [{
                            "id": "tc_s1",
                            "type": "function",
                            "function": {"name": "read_slice", "arguments": json.dumps({"path": "pkg_alpha/core.py", "start_line": 1, "end_line": 10})},
                        }],
                        "finish_reason": "tool_calls",
                    },
                    # Turn 2 is the guaranteed tools=None synthesis call!
                    {
                        "role": "assistant",
                        "content": json.dumps({
                            "status": "completed",
                            "summary": "Edit pkg_alpha/core.py.",
                            "spans": [
                                {"path": "pkg_alpha/core.py", "lines": "1-2", "tag": "target", "reason": "return 2"},
                                {"path": "tests/test_alpha.py", "lines": "1-3", "tag": "test", "reason": "unit test"},
                            ],
                            "evidence": ["pkg_alpha/core.py:1-2"],
                            "test_command": "pytest tests/test_alpha.py",
                            "artifacts_written": [],
                            "uncertainties": [],
                        }),
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                ],
                "builder": [
                    # Initial Builder gets lease ["pkg_alpha/**"]. Edits pkg_alpha/core.py, then tries pkg_beta/caller.py -> LEASE_DENIED!
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc_b1",
                                "type": "function",
                                "function": {"name": "edit", "arguments": json.dumps({"path": "pkg_alpha/core.py", "oldText": "return 1", "newText": "return 2"})},
                            },
                            {
                                "id": "tc_b2",
                                "type": "function",
                                "function": {"name": "edit", "arguments": json.dumps({"path": "pkg_beta/caller.py", "oldText": "VAL = compute()", "newText": "VAL = compute()  # updated"})},
                            },
                        ],
                        "finish_reason": "tool_calls",
                    },
                    {
                        "role": "assistant",
                        "content": json.dumps({
                            "status": "partial",
                            "summary": "Updated pkg_alpha/core.py; need lease for pkg_beta/caller.py.",
                            "artifacts_written": ["pkg_alpha/core.py"],
                            "uncertainties": ["Need write lease for pkg_beta/caller.py"],
                        }),
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                    # Warm continuation after single lease widening succeeds on pkg_beta/caller.py!
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "tc_b3",
                            "type": "function",
                            "function": {"name": "edit", "arguments": json.dumps({"path": "pkg_beta/caller.py", "oldText": "VAL = compute()", "newText": "VAL = compute()  # updated"})},
                        }],
                        "finish_reason": "tool_calls",
                    },
                    {
                        "role": "assistant",
                        "content": json.dumps({
                            "status": "completed",
                            "summary": "Updated both pkg_alpha/core.py and pkg_beta/caller.py.",
                            "artifacts_written": ["pkg_alpha/core.py", "pkg_beta/caller.py"],
                            "uncertainties": [],
                        }),
                        "tool_calls": [],
                        "finish_reason": "stop",
                    },
                ],
                "verifier": [
                    {
                        "role": "assistant",
                        "content": '{"passed": true, "status": "passed", "missing_callers": [], "spec_deviations": [], "scratch_files": [], "reason": "All updated", "next_action": ""}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    }
                ],
            })

            cfg = load_config(
                cwd=ws,
                overrides={
                    "bare": True,
                    "profile": "eval",
                    "eval_enforcement": True,
                    "scout_preloc_max_iters": 1,
                    "require_green_closure": False,
                    "enable_phase_decide": False,
                },
            )
            sess = StrategistSession(cwd=ws, llm_builder=script.for_role, config=cfg, emit_event=events.append)
            sess.run_turn("Update compute() to return 2 and refresh caller.py.")

            # The tool turn is the only scout chat. The closing thought carries the map.
            self.assertEqual(len(script.calls_by_role["scout"]), 1)

            # Verify Builder started with narrowed lease ["pkg_alpha/**"] and evidence pointers.
            b_start = next(
                e for e in events
                if e.get("type") == "hotfix_delegation_node" and e.get("role") == "builder" and e.get("phase") == "started"
            )
            self.assertEqual(b_start["contract"]["allowed_paths"], ["pkg_alpha/**"])
            self.assertIn("pkg_alpha/core.py:1-2", b_start["contract"]["evidence_pointers"])

            # Verify LEASE_DENIED fired and Strategist widened the lease once to include pkg_beta/**.
            lease_errs = [
                e for e in events
                if e.get("type") == "tool_execution_end" and e.get("error_code") == "LEASE_DENIED"
            ]
            self.assertEqual(len(lease_errs), 1)
            widen_ev = next(e for e in events if e.get("type") == "hotfix_lease_widened")
            self.assertIn("pkg_beta/**", widen_ev["added_paths"])
            with open(os.path.join(ws, "pkg_beta/caller.py"), "r", encoding="utf-8") as handle:
                self.assertIn("# updated", handle.read())

    def test_lane_c_disjoint_cluster_detection_and_lease_denial_message(self):
        """Disjoint uncoupled target packages trigger Lane C; coupled caller maps stay on Lane B."""
        disjoint_map = {
            "spans": [
                {"path": "billing/invoice.py", "lines": "10-30", "tag": "target", "reason": "fix rounding"},
                {"path": "notifications/email.py", "lines": "5-20", "tag": "target", "reason": "fix subject"},
            ],
            "pointers": ["billing/invoice.py:10-30", "notifications/email.py:5-20"],
            "test_command": "",
        }
        clusters = _detect_disjoint_lane_c_clusters(disjoint_map, config=DEFAULT_CONFIG)
        self.assertEqual(len(clusters), 2)

        coupled_map = {
            "spans": [
                {"path": "billing/invoice.py", "lines": "10-30", "tag": "target", "reason": "change sig"},
                {"path": "notifications/email.py", "lines": "5-20", "tag": "caller", "reason": "calls invoice"},
            ],
            "pointers": ["billing/invoice.py:10-30", "notifications/email.py:5-20"],
            "test_command": "",
        }
        self.assertEqual(_detect_disjoint_lane_c_clusters(coupled_map, config=DEFAULT_CONFIG), [])

        with self.assertRaises(ToolError) as ctx:
            check_path_lease("other_pkg/mod.py", ["billing/**"])
        self.assertIn("Error [LEASE_DENIED]", str(ctx.exception))
        self.assertIn("uncertainties", str(ctx.exception))

    def test_per_builder_delegation_caps_and_leaf_scouts(self):
        """Builder is capped at 2 scouts and 1 debugger; scouts are leaf specialists (`hop <= 2`)."""
        with tempfile.TemporaryDirectory() as ws:
            _init_repo_with_files(ws, {"app.py": "X = 1\n"})
            script = _ScriptedRoleLLM({
                "scout": [
                    {
                        "role": "assistant",
                        "content": '{"status":"completed","summary":"found X","spans":[],"evidence":[],"artifacts_written":[],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    }
                ],
                "debugger": [
                    {
                        "role": "assistant",
                        "content": '{"status":"completed","summary":"isolated X","artifacts_written":[],"uncertainties":[]}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                    }
                ],
            })
            cfg = load_config(cwd=ws, overrides={"bare": True})
            gw = AdmissionGateway(
                cwd=ws,
                config=cfg,
                llm_builder=script.for_role,
                artifact_store=ArtifactStore(os.path.join(ws, ".hotfix", "artifacts")),
            )

            # Leaf scouts have no sub-delegation tool.
            self.assertIsNone(gw.make_subdelegate_tool(1, "scout", "S1", [], "r001_h1_scout", set()))
            # Depth 2 specialists have no sub-delegation tool (`max_delegation_hops == 2`).
            self.assertIsNone(gw.make_subdelegate_tool(2, "debugger", "D1", ["**"], "r002_h2_debugger", set()))

            # Hop-1 Builder (`r010_h1_builder`) can spawn 2 scouts, then the 3rd is rejected.
            s1 = gw.run_ephemeral_specialist({"task_id": "S1", "role": "scout", "objective": "find A"}, parent_hop=1, parent_role="builder", parent_task_id="B1", parent_run_id="r010_h1_builder")
            s2 = gw.run_ephemeral_specialist({"task_id": "S2", "role": "scout", "objective": "find B"}, parent_hop=1, parent_role="builder", parent_task_id="B1", parent_run_id="r010_h1_builder")
            s3 = gw.run_ephemeral_specialist({"task_id": "S3", "role": "scout", "objective": "find C"}, parent_hop=1, parent_role="builder", parent_task_id="B1", parent_run_id="r010_h1_builder")
            self.assertTrue(s1["ok"])
            self.assertTrue(s2["ok"])
            self.assertFalse(s3["ok"])
            self.assertIn("Per-builder delegation cap reached", s3["verdict"]["summary"])

            # Same Builder can spawn 1 debugger, then the 2nd is rejected.
            d1 = gw.run_ephemeral_specialist({"task_id": "D1", "role": "debugger", "objective": "debug A"}, parent_hop=1, parent_role="builder", parent_task_id="B1", parent_run_id="r010_h1_builder", parent_allowed_paths=["**"])
            d2 = gw.run_ephemeral_specialist({"task_id": "D2", "role": "debugger", "objective": "debug B"}, parent_hop=1, parent_role="builder", parent_task_id="B1", parent_run_id="r010_h1_builder", parent_allowed_paths=["**"])
            self.assertTrue(d1["ok"])
            self.assertFalse(d2["ok"])
            self.assertIn("Per-builder delegation cap reached", d2["verdict"]["summary"])


if __name__ == "__main__":
    unittest.main()
