"""V7D Part A defect fixes: lease denial stop, multi-contract recovery, scout merge, Tier-1, shell."""

import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import AdmissionGateway, _merge_area_outcomes
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.specialists import _apply_lease_denial_stop_verdict
from hotfix_harness.roles.strategist import (
    _detect_disjoint_lane_c_clusters,
    _extract_structured_scout_map,
    run_tier1_deterministic_checks,
    run_verified_multi_contract_workflow,
)
from hotfix_harness.tools.bash_scoped import _ensure_timeout_shim, make_bash_scoped_tool
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env


def _lease_denied_result(path):
    """Return a tool error string matching the LEASE_DENIED extractor."""
    return (
        "Error [LEASE_DENIED]: Write denied: path %r is outside allowed_paths. "
        "Include it in uncertainties so the Strategist can widen the lease." % path
    )


def _stub_mmu_for_lease_tests():
    """Return a minimal MMUAgent instance for lease-denial finalize tests."""
    agent = object.__new__(MMUAgent)
    agent.config = merge_config(DEFAULT_CONFIG, {"max_lease_denials_per_path": 2})
    agent.lease_denied_paths = []
    agent.lease_denial_counts = {}
    agent.lease_denial_stop = None
    agent.role_name = "builder"
    agent.hop = 1
    agent.agent_id = "T_stub"
    agent.iteration_count = 2
    agent.max_iterations = 24
    agent.emit_event = None
    agent._tool_lock = threading.Lock()
    agent.stats = {"calls": 1}
    agent._call_started = {}
    agent.finalized_calls = 0
    agent.mutated_files = set()
    agent.last_edit_step = 0
    agent.tokens_at_first_edit = None
    agent.consecutive_readonly_steps = 0
    agent._counted_readonly_this_turn = False
    agent.container_mutations = 0
    agent._last_substep_checkpoint_edit = 0
    agent._pending_substep_checkpoint = False
    agent.config.setdefault("turn_search_memo", {})
    agent._emitted_v7c_notices = set()
    agent._pending_notices = []
    agent.memo_hits = 0
    agent.seen_result_paths = set()
    agent.calls_without_new_path = 0
    agent.last_green_step = 0
    agent.green_since_last_edit = False
    agent.post_green_calls = 0
    agent.refusal_counts = {}
    agent.refusal_retries = 0
    agent.broad_search_answers = 0
    agent.search_calls = 0
    agent.lookup_calls = 0
    agent.refusals = 0
    agent._last_single_ro_delegate = None
    agent._active_turn_batch_size = 1
    agent.hook_bus = None
    agent._tool_map = {}
    return agent


class TestV7dLeaseDenialStop(unittest.TestCase):
    """A1: repeated LEASE_DENIED on one path ends the specialist with a blocked verdict."""

    def test_second_denial_stops_with_blocked_verdict(self):
        events = []
        agent = _stub_mmu_for_lease_tests()
        agent.emit_event = events.append
        args = {"path": "pkg/out_of_lease.py"}
        err = _lease_denied_result("pkg/out_of_lease.py")
        agent._finalize_tool_execution("edit", args, "call-1", err)
        self.assertIsNone(agent.lease_denial_stop)
        agent._finalize_tool_execution("edit", args, "call-2", err)
        self.assertIsNotNone(agent.lease_denial_stop)
        self.assertEqual(agent.lease_denial_stop["path"], "pkg/out_of_lease.py")
        stop_events = [ev for ev in events if ev.get("type") == "hotfix_lease_denial_stop"]
        self.assertEqual(len(stop_events), 1)
        verdict = _apply_lease_denial_stop_verdict({"status": "partial", "uncertainties": []}, agent)
        self.assertEqual(verdict["status"], "blocked")
        self.assertIn("pkg/out_of_lease.py", verdict["uncertainties"])


class TestV7dMultiContractRecovery(unittest.TestCase):
    """A2: empty or lease-denied multi-contract waves run one recovery builder."""

    def test_recovery_on_empty_wave(self):
        with tempfile.TemporaryDirectory() as tmp:
            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                artifact_store=ArtifactStore(os.path.join(tmp, ".hotfix")),
                work_graph=WorkGraph(cwd=tmp),
            )
            gw.emit_event = []
            gw._emit = lambda ev: gw.emit_event.append(ev)

            def _no_edit(raw, **kwargs):
                return {
                    "ok": True,
                    "task_id": raw.get("task_id"),
                    "role": raw.get("role"),
                    "verdict": {"status": "completed", "summary": "nothing"},
                    "mutated_paths": [],
                    "lease_denied_paths": [],
                    "stats": {},
                }

            gw.run_ephemeral_specialist = _no_edit
            recovery_runs = [{"ok": True, "task_id": "T_multi_recovery", "role": "builder"}]

            with mock.patch(
                "hotfix_harness.roles.strategist.run_verified_build_workflow",
                return_value=recovery_runs,
            ) as recovery_mock:
                contracts = [
                    {
                        "task_id": "B1",
                        "role": "builder",
                        "objective": "Edit a.py",
                        "allowed_paths": ["alpha/**"],
                        "evidence_pointers": ["alpha/a.py:1-3"],
                    },
                    {
                        "task_id": "B2",
                        "role": "builder",
                        "objective": "Edit b.py",
                        "allowed_paths": ["beta/**"],
                    },
                ]
                out = run_verified_multi_contract_workflow(gw, contracts, user_task="Fix both modules")
                self.assertEqual(len(out), 3)
                recovery_mock.assert_called_once()
                ev = next(e for e in gw.emit_event if e.get("type") == "hotfix_multi_contract_recovery")
                self.assertEqual(ev["reason"], "no_edit")

    def test_scouts_only_verified_batch_skips_recovery(self):
        """Read-only verified batches dispatch once and never run multi-contract recovery."""
        with tempfile.TemporaryDirectory() as tmp:
            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                artifact_store=ArtifactStore(os.path.join(tmp, ".hotfix")),
                work_graph=WorkGraph(cwd=tmp),
            )
            gw.emit_event = []
            gw._emit = lambda ev: gw.emit_event.append(ev)
            dispatch_calls = []

            def _dispatch(raw_contracts, **kwargs):
                dispatch_calls.append(kwargs)
                return [
                    {
                        "ok": True,
                        "task_id": raw.get("task_id"),
                        "role": raw.get("role"),
                        "contract": raw,
                        "verdict": {"status": "completed", "summary": "mapped"},
                        "mutated_paths": [],
                        "quarantined_text": "scout ok",
                    }
                    for raw in raw_contracts
                ]

            gw.dispatch_contracts = _dispatch
            recovery_runs = [{"ok": True, "task_id": "T_recovery", "role": "builder"}]

            with mock.patch(
                "hotfix_harness.roles.strategist.run_verified_build_workflow",
                return_value=recovery_runs,
            ) as recovery_mock:
                scouts = [
                    {"task_id": "S1", "role": "scout", "objective": "Map alpha"},
                    {"task_id": "S2", "role": "scout", "objective": "Map beta"},
                ]
                out = run_verified_multi_contract_workflow(
                    gw,
                    scouts,
                    user_task="Map both",
                    waves=[["S1", "S2"]],
                )
                self.assertEqual(len(out), 2)
                recovery_mock.assert_not_called()
                self.assertFalse(any(e.get("type") == "hotfix_multi_contract_recovery" for e in gw.emit_event))
                self.assertTrue(dispatch_calls)
                self.assertEqual(dispatch_calls[0].get("waves"), [["S1", "S2"]])


class TestV7dScoutMerge(unittest.TestCase):
    """A3: split-scout spans interleave across areas and block Lane C."""

    def test_round_robin_spans_and_lane_c_block(self):
        areas = ["alpha", "beta"]
        outcomes = []
        for area in areas:
            spans = [{"path": "%s/f%d.py" % (area, i), "lines": "1-2", "tag": "target"} for i in range(4)]
            outcomes.append({
                "ok": True,
                "task_id": "S_%s" % area,
                "verdict": {"status": "completed", "summary": area, "spans": spans},
                "stats": {},
            })
        merged = _merge_area_outcomes({"task_id": "S0", "role": "scout"}, outcomes, areas)
        paths = [sp["path"] for sp in merged["verdict"]["spans"]]
        self.assertEqual(paths[:4], ["alpha/f0.py", "beta/f0.py", "alpha/f1.py", "beta/f1.py"])
        self.assertTrue(merged["verdict"].get("recon_split"))
        scout_map = _extract_structured_scout_map(merged, os.getcwd(), max_pointers=12)
        self.assertTrue(scout_map.get("recon_split"))
        disjoint = {
            "recon_split": True,
            "spans": [
                {"path": "billing/a.py", "lines": "1-2", "tag": "target"},
                {"path": "notify/b.py", "lines": "3-4", "tag": "target"},
            ],
        }
        self.assertEqual(_detect_disjoint_lane_c_clusters(disjoint, config=DEFAULT_CONFIG), [])


class TestV7dTier1Timeout(unittest.TestCase):
    """A4/A5: Tier-1 timeouts are inconclusive; python resolves from PATH."""

    def test_exit_124_becomes_inconclusive_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "a.py"), "w", encoding="utf-8") as handle:
                handle.write("X = 1\n")
            cfg = merge_config(DEFAULT_CONFIG, {"tier1_timeout_is_inconclusive": True})
            with mock.patch(
                "hotfix_harness.roles.strategist._run_readonly_check_cmd",
                return_value=(124, "timed"),
            ):
                res = run_tier1_deterministic_checks(
                    tmp,
                    {"allowed_paths": ["**"], "acceptance_checks": ["pytest -q"]},
                    ["a.py"],
                    config=cfg,
                )
            self.assertTrue(res["passed"])
            self.assertEqual(res["timed_out_checks"], 1)
            self.assertFalse(any("failed" in d for d in res.get("defects") or []))
            self.assertTrue(any("inconclusive" in ev for ev in res["evidence"]))

    def test_tier1_resolves_python_from_path(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as bindir:
            fake_py = os.path.join(bindir, "python3")
            with open(fake_py, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\nexit 0\n")
            os.chmod(fake_py, 0o755)
            with open(os.path.join(tmp, "a.py"), "w", encoding="utf-8") as handle:
                handle.write("X = 1\n")
            captured = []

            def _capture(cwd, argv_or_cmd, use_shell=False, timeout_s=30):
                if not use_shell:
                    captured.append(list(argv_or_cmd))
                return 0, "ok"

            env = scrubbed_subprocess_env()
            env["PATH"] = bindir
            with mock.patch("hotfix_harness.roles.strategist.scrubbed_subprocess_env", return_value=env):
                with mock.patch("hotfix_harness.roles.strategist._run_readonly_check_cmd", side_effect=_capture):
                    run_tier1_deterministic_checks(
                        tmp,
                        {"allowed_paths": ["**"], "acceptance_checks": ["python3 -m pytest -q"]},
                        ["a.py"],
                        config=DEFAULT_CONFIG,
                    )
            self.assertTrue(captured)
            self.assertEqual(captured[0][0], fake_py)


class TestV7dShellEvalCap(unittest.TestCase):
    """A6: eval shell timeout clamp and macOS timeout shim."""

    def test_eval_clamps_timeout_to_150_seconds(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = merge_config(DEFAULT_CONFIG, {"profile": "eval", "eval_enforcement": True})
            tool = make_bash_scoped_tool({"cwd": tmp, "config": cfg, "scratch_root": tmp})
            with mock.patch("hotfix_harness.tools.bash_scoped._execute_scrubbed_shell") as shell_mock:
                shell_mock.return_value = (0, "ok")
                tool.fn("echo hi", timeout=999)
                kwargs = shell_mock.call_args.kwargs
                self.assertLessEqual(kwargs["timeout"], 150)
                self.assertTrue(kwargs.get("eval_timeout_hint"))

    def test_timeout_shim_exits_124(self):
        with tempfile.TemporaryDirectory() as scratch:
            env = scrubbed_subprocess_env()
            real_timeout = shutil.which("timeout", path=env.get("PATH", ""))
            if real_timeout:
                fake_bin = os.path.join(scratch, "bin_empty")
                os.makedirs(fake_bin, exist_ok=True)
                env["PATH"] = fake_bin
            _ensure_timeout_shim(scratch, env)
            shim = os.path.join(scratch, "bin", "timeout")
            self.assertTrue(os.path.isfile(shim))
            proc = __import__("subprocess").run(
                [shim, "1", sys.executable, "-c", "import time; time.sleep(5)"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 124)


if __name__ == "__main__":
    unittest.main()