"""V8A Lane A close: tool ledger, behavioral-run rule, ledger bounce, rollback, and probe repair."""

import os
import shutil
import subprocess
import tempfile
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.lane_a_close import (
    has_behavioral_run_after_last_edit,
    is_behavioral_entry,
    needs_behavioral_bounce,
)
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.specialists import _count_workspace_files
from hotfix_harness.roles.stage_clock import plan_stages
from hotfix_harness.roles.strategist import run_verify_repair_rounds
from tests.test_v7b_critic import _init_git_repo


def _entry(tool, target, ok=True, edit_seq=0):
    return {"tool": tool, "target": target, "ok": ok, "edit_seq": edit_seq, "exit_code": 0 if ok else 1}


class LedgerRuleTests(unittest.TestCase):
    def test_behavioral_entries(self):
        self.assertTrue(is_behavioral_entry(_entry("run_checks", "pytest")))
        self.assertTrue(is_behavioral_entry(_entry("bash_scoped", "pytest -x tests")))
        self.assertTrue(is_behavioral_entry(_entry("bash_scoped", "python solution.py")))
        self.assertTrue(is_behavioral_entry(_entry("bash_scoped", "python3 -c 'import a; print(a.f(2))'")))
        self.assertFalse(is_behavioral_entry(_entry("bash_scoped", "python -m py_compile a.py")))
        self.assertFalse(is_behavioral_entry(_entry("bash_scoped", "python -c 'import ast; ast.parse(open(\"a.py\").read())'")))
        self.assertFalse(is_behavioral_entry(_entry("bash_scoped", "python a.py", ok=False)))
        self.assertFalse(is_behavioral_entry(_entry("bash_scoped", "grep -rn foo .")))
        self.assertFalse(is_behavioral_entry(_entry("read_slice", "a.py")))

    def test_run_must_follow_last_edit(self):
        ran_then_edited = [
            _entry("write", "a.py", edit_seq=1),
            _entry("bash_scoped", "python a.py", edit_seq=1),
            _entry("edit", "a.py", edit_seq=2),
        ]
        self.assertFalse(has_behavioral_run_after_last_edit(ran_then_edited))
        self.assertTrue(needs_behavioral_bounce(ran_then_edited, ["a.py"]))
        edited_then_ran = ran_then_edited + [_entry("bash_scoped", "python a.py", edit_seq=2)]
        self.assertFalse(needs_behavioral_bounce(edited_then_ran, ["a.py"]))

    def test_exemptions(self):
        edit_only = [_entry("write", "NOTES.md", edit_seq=1)]
        self.assertFalse(needs_behavioral_bounce(edit_only, ["NOTES.md"]))
        self.assertFalse(needs_behavioral_bounce(edit_only, ["config.json", "README.md"]))
        self.assertFalse(needs_behavioral_bounce([], ["a.py"]))
        self.assertFalse(needs_behavioral_bounce([_entry("bash_scoped", "ls")], ["a.py"]))
        code_edit = [_entry("write", "a.py", edit_seq=1)]
        self.assertTrue(needs_behavioral_bounce(code_edit, ["a.py", "NOTES.md"]))


class AgentLedgerTests(unittest.TestCase):
    def test_agent_records_edit_sequence_and_exit_status(self):
        agent = MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=load_config(overrides={"bare": True}),
        )
        agent._finalize_tool_execution("write", {"path": "a.py"}, "c1", "Wrote a.py (1 lines, 5 bytes).")
        agent._finalize_tool_execution("bash_scoped", {"command": "python a.py"}, "c2", "[exit_code=0]\nok")
        agent._finalize_tool_execution("bash_scoped", {"command": "python b.py"}, "c3", "[exit_code=1]\nboom")
        ledger = agent.tool_ledger
        self.assertEqual([e["tool"] for e in ledger], ["write", "bash_scoped", "bash_scoped"])
        self.assertEqual([e["edit_seq"] for e in ledger], [1, 1, 1])
        self.assertEqual([e["ok"] for e in ledger], [True, True, False])
        self.assertTrue(has_behavioral_run_after_last_edit(ledger))


class _FakeAgent:
    def __init__(self, ledger):
        self.tool_ledger = ledger


class LaneACloseTests(unittest.TestCase):
    def _close(self, ledger, bounce_mutates=True, lane="A", overrides=None):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        cfg = load_config(
            cwd=ws,
            overrides=dict({"bare": True, "profile": "eval", "eval_enforcement": True, "max_verify_rounds": 2}, **(overrides or {})),
        )
        cfg["scratch_root"] = scratch
        events = []
        gateway = AdmissionGateway(
            cwd=ws,
            config=cfg,
            work_graph=WorkGraph(os.path.join(scratch, "wg.json")),
            artifact_store=ArtifactStore(os.path.join(scratch, "art")),
            llm_builder=lambda role="verifier", **_kw: (self.fail("no model call expected on Lane A"), {}),
            emit_event=events.append,
        )
        prompts = []

        def _warm(handle, prompt, max_extra_iters=6, deadline_monotonic=None, token_limit=None, stage=None):
            prompts.append((prompt, max_extra_iters))
            return {
                "ok": True,
                "prose_reply": "Ran it.",
                "mutated_paths": ["solution.py"],
                "verdict": {"status": "completed", "summary": "Ran it."},
            }

        gateway.continue_warm_specialist = _warm
        res = run_verify_repair_rounds(
            gateway=gateway,
            build_contract={"task_id": "T1", "objective": "Implement double(x).", "role": "builder"},
            mutated_paths=["solution.py"],
            plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
            user_task="Implement double(x).",
            warm_handle={"agent": _FakeAgent(ledger), "memory": object()},
            verifier_role="verifier",
            lane=lane,
        )
        return res, events, prompts

    def test_run_after_edit_closes_without_bounce_or_critic(self):
        ledger = [_entry("write", "solution.py", edit_seq=1), _entry("bash_scoped", "python solution.py", edit_seq=1)]
        res, events, prompts = self._close(ledger)
        self.assertTrue(res["passed"])
        self.assertEqual(res["tier"], "tier1")
        self.assertEqual(prompts, [])
        signature = [e for e in events if e.get("type") == "hotfix_v8a_lane_a_spine"]
        self.assertEqual(len(signature), 1)
        self.assertFalse(signature[0]["bounced"])

    def test_edit_without_run_bounces_once_through_the_warm_builder(self):
        ledger = [_entry("write", "solution.py", edit_seq=1)]
        res, events, prompts = self._close(ledger)
        self.assertEqual(len(prompts), 1)
        self.assertIn("Run the code you changed", prompts[0][0])
        self.assertEqual(prompts[0][1], 4)
        signature = [e for e in events if e.get("type") == "hotfix_v8a_lane_a_spine"]
        self.assertTrue(signature[0]["bounced"])

    def test_kill_switch_restores_the_critic_close(self):
        ledger = [_entry("write", "solution.py", edit_seq=1)]
        with self.assertRaises(AssertionError):
            self._close(ledger, overrides={"enable_v8a_lane_a_spine": False, "enable_v8d_adaptive_spine": False})

    def test_lane_b_closes_on_the_v8d_warm_spine(self):
        ledger = [
            _entry("write", "solution.py", edit_seq=1),
            _entry("bash_scoped", "python solution.py", edit_seq=1),
        ]
        res, events, prompts = self._close(ledger, lane="B")
        self.assertTrue(res["passed"])
        self.assertEqual(prompts, [])
        signature = [e for e in events if e.get("type") == "hotfix_v8e_adaptive_spine"]
        self.assertEqual(len(signature), 1)

    def test_lane_b_kill_switch_restores_the_critic_close(self):
        ledger = [_entry("write", "solution.py", edit_seq=1)]
        with self.assertRaises(AssertionError):
            self._close(ledger, lane="B", overrides={"enable_v8d_adaptive_spine": False})


class ProbeRepairTests(unittest.TestCase):
    def test_fresh_git_repo_with_untracked_files_is_not_counted_as_tiny(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            for index in range(40):
                with open(os.path.join(tmp, "f%d.py" % index), "w", encoding="utf-8") as handle:
                    handle.write("x = 1\n")
            self.assertEqual(_count_workspace_files(tmp), 40)

    def test_non_git_folder_is_walked(self):
        with tempfile.TemporaryDirectory() as tmp:
            for index in range(30):
                with open(os.path.join(tmp, "f%d.py" % index), "w", encoding="utf-8") as handle:
                    handle.write("x = 1\n")
            self.assertEqual(_count_workspace_files(tmp), 30)


if __name__ == "__main__":
    unittest.main()
