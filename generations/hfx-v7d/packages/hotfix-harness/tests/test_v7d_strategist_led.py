"""V7D Part B: strategist-led eval route, delegation physics, fallback, and Zone 2 shape."""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.roles.time_ledger import LEDGER_FIELD_NAMES, build_time_ledger

_EVAL_LED = merge_config(
    DEFAULT_CONFIG,
    {
        "profile": "eval",
        "eval_enforcement": True,
        "eval_strategist_led": True,
        "enable_fast_path": True,
        "trial_wall_budget_seconds": 600,
        "eval_strategist_fallback_min_seconds": 120,
        "bare": True,
    },
)

_EVAL_BASE = merge_config(
    DEFAULT_CONFIG,
    {
        "profile": "eval",
        "eval_enforcement": True,
        "enable_fast_path": True,
        "trial_wall_budget_seconds": 600,
        "bare": True,
    },
)


def _init_git_repo(path, files=None):
    """Create a tiny git repo under ``path`` with optional tracked files."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    for rel, body in (files or {}).items():
        full = os.path.join(path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(body)
    if files:
        subprocess.run(["git", "add", "."], cwd=path, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class _StrategistScriptLLM:
    """Minimal strategist-only scripted model for delegate/fallback tests."""

    service = "openai"
    model = "scripted-strategist-led"

    def __init__(self, strategist_steps):
        """``strategist_steps`` is a list of assistant dicts for hop-0 only."""
        self.strategist_steps = list(strategist_steps)
        self.idx = 0
        self.verified_calls = []

    def chat(self, messages, tools=None, params=None, **kwargs):
        sys_txt = (messages[0]["content"] if messages else "").lower()
        if "**strategist**" not in sys_txt and "strategist" not in sys_txt[:200].lower():
            return {
                "role": "assistant",
                "content": '{"status":"completed","summary":"builder step","artifacts_written":[],"uncertainties":[]}',
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            }
        step = self.strategist_steps[min(self.idx, len(self.strategist_steps) - 1)]
        self.idx += 1
        return dict(step, usage=step.get("usage") or {"prompt_tokens": 200, "completion_tokens": 40})


class StrategistLedEvalTests(unittest.TestCase):
    """Part B behavior for eval_strategist_led and forced verified delegation."""

    def test_flag_off_keeps_fast_path_route(self):
        """With strategist-led off, single_specialist routing may still use fast_path."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp, {"a.py": "X = 1\n"})
            events = []
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_BASE),
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                emit_event=events.append,
            )
            with mock.patch(
                "hotfix_harness.roles.strategist.classify_turn_routing",
                return_value="single_specialist",
            ), mock.patch.object(
                sess,
                "_try_single_specialist_fast_path",
                return_value={"handled": True, "reply": "done", "verifier_tier": "tier1"},
            ):
                out = sess.run_turn("Fix a.py")
            self.assertEqual(out["execution_route"], "fast_path")

    def test_flag_on_builder_delegation_uses_hop0_eval_led_and_verified(self):
        """Strategist-led eval runs the model and forces verified multi-contract dispatch."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp, {"a.py": "X = 1\n"})
            llm = _StrategistScriptLLM([
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "d1",
                        "name": "delegate_task",
                        "arguments": {
                            "verified_workflow": True,
                            "assignments": [{
                                "task_id": "B1",
                                "role": "builder",
                                "objective": "Set X to 2 in a.py",
                                "allowed_paths": ["a.py"],
                            }],
                        },
                    }],
                    "finish_reason": "tool_calls",
                },
                {
                    "role": "assistant",
                    "content": "Done.",
                    "tool_calls": [],
                    "finish_reason": "stop",
                },
            ])
            events = []
            verified_kwargs = []

            def _capture_verified(gateway, items, **kwargs):
                verified_kwargs.append(kwargs)
                return [{"quarantined_text": "ok", "role": "builder", "mutated_paths": ["a.py"]}]

            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_LED),
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                emit_event=events.append,
            )
            with mock.patch(
                "hotfix_harness.roles.strategist.classify_turn_routing",
                return_value="single_specialist",
            ), mock.patch(
                "hotfix_harness.roles.strategist.run_verified_multi_contract_workflow",
                side_effect=_capture_verified,
            ):
                out = sess.run_turn("Set X to 2 in a.py")
            self.assertEqual(out["execution_route"], "hop0_eval_led")
            self.assertTrue(verified_kwargs)

    def test_talk_only_strategist_triggers_fallback_and_edits(self):
        """A strategist that never delegates falls back to fast path when wall budget allows."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp, {"a.py": "X = 1\n"})
            llm = _StrategistScriptLLM([
                {
                    "role": "assistant",
                    "content": "I will think about this task.",
                    "tool_calls": [],
                    "finish_reason": "stop",
                },
            ])
            events = []
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_LED),
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                emit_event=events.append,
            )
            with mock.patch(
                "hotfix_harness.roles.strategist.classify_turn_routing",
                return_value="planned_dag",
            ), mock.patch.object(
                sess,
                "_try_single_specialist_fast_path",
                return_value={"handled": True, "reply": "patched", "verifier_tier": "tier1"},
            ) as fp_mock:
                out = sess.run_turn("Set X to 2 in a.py")
            self.assertTrue(any(e.get("type") == "hotfix_strategist_fallback" for e in events))
            fallback_ev = next(e for e in events if e.get("type") == "hotfix_strategist_fallback")
            self.assertEqual(fallback_ev.get("reason"), "no_dispatch")
            fp_mock.assert_called()
            self.assertTrue(sess._turn_fallback_used)
            self.assertEqual(out["execution_route"], "hop0_eval_led")

    def test_mutating_delegate_forces_verified_even_when_flag_false_on_call(self):
        """Eval enforcement upgrades verified_workflow for mutating roles."""
        with tempfile.TemporaryDirectory() as tmp:
            events = []
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_LED),
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                emit_event=events.append,
            )
            seen = []

            def _fake_verified(gateway, items, **kwargs):
                seen.append(items)
                return [{"quarantined_text": "ok"}]

            tools = sess.build_strategist_tools()
            delegate = next(t for t in tools if t.name == "delegate_task")
            with mock.patch(
                "hotfix_harness.roles.strategist.run_verified_multi_contract_workflow",
                side_effect=_fake_verified,
            ):
                delegate.fn(
                    [{
                        "task_id": "B1",
                        "role": "builder",
                        "objective": "edit",
                        "allowed_paths": ["a.py"],
                    }],
                    verified_workflow=False,
                )
            self.assertTrue(seen)

    def test_waves_reach_verified_dispatch_contracts_path(self):
        """Wave plans from delegate_task survive into verified multi-contract dispatch."""
        with tempfile.TemporaryDirectory() as tmp:
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_LED),
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
            )
            wave_plan = [["S1"], ["B1"]]
            captured = []

            def _fake_verified(gateway, items, **kwargs):
                captured.append(kwargs.get("waves"))
                return [{"quarantined_text": "ok"}]

            tools = sess.build_strategist_tools()
            delegate = next(t for t in tools if t.name == "delegate_task")
            with mock.patch(
                "hotfix_harness.roles.strategist.run_verified_multi_contract_workflow",
                side_effect=_fake_verified,
            ):
                delegate.fn(
                    [
                        {"task_id": "S1", "role": "scout", "objective": "map"},
                        {"task_id": "B1", "role": "builder", "objective": "fix", "allowed_paths": ["a.py"]},
                    ],
                    verified_workflow=True,
                    waves=wave_plan,
                )
            self.assertEqual(captured, [wave_plan])

    def test_zone2_unchanged_when_strategist_led_off(self):
        """Workspace Shape is omitted unless strategist-led eval is active."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp, {"api/a.py": "X=1\n", "core/b.py": "Y=2\n"})
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_BASE),
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
            )
            baseline = sess._build_zone2_strategist_context("single_specialist")
            self.assertNotIn("## Workspace Shape", baseline)
            led_cfg = dict(_EVAL_BASE)
            led_cfg["eval_strategist_led"] = True
            sess.config = led_cfg
            shaped = sess._build_zone2_strategist_context("single_specialist")
            self.assertIn("## Workspace Shape", shaped)
            self.assertIn("Source areas", shaped)

    def test_verified_workflow_records_tier1_so_completion_gate_settles(self):
        """After a verified mutating delegation, Tier-1 on the work graph satisfies the gate."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp, {"a.py": "X = 1\n"})
            llm = _StrategistScriptLLM([
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "d1",
                        "name": "delegate_task",
                        "arguments": {
                            "verified_workflow": True,
                            "assignments": [{
                                "task_id": "B1",
                                "role": "builder",
                                "objective": "noop",
                                "allowed_paths": ["a.py"],
                            }],
                        },
                    }],
                    "finish_reason": "tool_calls",
                },
                {
                    "role": "assistant",
                    "content": "Verified.",
                    "tool_calls": [],
                    "finish_reason": "stop",
                },
            ])
            events = []
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_LED),
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                emit_event=events.append,
            )

            def _fake_verified(gateway, items, **kwargs):
                gateway.work_graph.record_tier1_verification(
                    "B1", passed=True, summary="tier1 ok", evidence=["check ok"]
                )
                with open(os.path.join(tmp, "a.py"), "w", encoding="utf-8") as handle:
                    handle.write("X = 2\n")
                return [{
                    "quarantined_text": "ok",
                    "role": "builder",
                    "mutated_paths": ["a.py"],
                    "task_id": "B1",
                }]

            with mock.patch(
                "hotfix_harness.roles.strategist.classify_turn_routing",
                return_value="planned_dag",
            ), mock.patch(
                "hotfix_harness.roles.strategist.run_verified_multi_contract_workflow",
                side_effect=_fake_verified,
            ):
                out = sess.run_turn("Change a.py")
            tier1_runs = [
                r for r in (sess.work_graph.state.get("runs") or [])
                if r.get("role") == "verifier_tier1" and r.get("status") == "passed"
            ]
            self.assertTrue(tier1_runs)
            self.assertEqual(out.get("unverified_tasks"), [])

    def test_time_ledger_emitted_with_required_fields_on_fast_path(self):
        """Each eval turn emits one hotfix_time_ledger immediately before agent_settled."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp, {"a.py": "X = 1\n"})
            events = []
            sess = StrategistSession(
                cwd=tmp,
                config=dict(_EVAL_BASE),
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                emit_event=events.append,
            )
            with mock.patch(
                "hotfix_harness.roles.strategist.classify_turn_routing",
                return_value="single_specialist",
            ), mock.patch.object(
                sess,
                "_try_single_specialist_fast_path",
                return_value={"handled": True, "reply": "done", "verifier_tier": "tier1"},
            ):
                sess.run_turn("Fix a.py")
            ledger_events = [e for e in events if e.get("type") == "hotfix_time_ledger"]
            self.assertEqual(len(ledger_events), 1)
            settled_idx = next(i for i, e in enumerate(events) if e.get("type") == "agent_settled")
            ledger_idx = next(i for i, e in enumerate(events) if e.get("type") == "hotfix_time_ledger")
            self.assertLess(ledger_idx, settled_idx)
            ledger = ledger_events[0]
            for key in LEDGER_FIELD_NAMES:
                self.assertIn(key, ledger)

    def test_build_time_ledger_overlap_sweep(self):
        """Overlapping specialist intervals yield positive overlap and max concurrency 2."""
        overlapping = build_time_ledger(
            runs=[
                {"role": "scout", "start_monotonic": 100.0, "end_monotonic": 110.0, "duration_s": 10.0},
                {"role": "builder", "start_monotonic": 105.0, "end_monotonic": 115.0, "duration_s": 10.0},
            ],
            execution_route="hop0_eval_led",
            wall_s=20.0,
            strategist_llm_s=1.0,
            tier1_gate_s=0.5,
            dispatch_batches=1,
            wave_count=0,
            recon_splits=0,
            parallel_builder_batches=0,
            fallback_used=False,
        )
        self.assertGreater(overlapping["overlapped_specialist_seconds"], 0.0)
        self.assertEqual(overlapping["max_concurrent_specialists"], 2)

        separate = build_time_ledger(
            runs=[
                {"role": "scout", "start_monotonic": 100.0, "end_monotonic": 105.0, "duration_s": 5.0},
                {"role": "builder", "start_monotonic": 106.0, "end_monotonic": 111.0, "duration_s": 5.0},
            ],
            execution_route="fast_path",
            wall_s=12.0,
            strategist_llm_s=0.0,
            tier1_gate_s=0.0,
            dispatch_batches=1,
            wave_count=0,
            recon_splits=0,
            parallel_builder_batches=0,
            fallback_used=False,
        )
        self.assertEqual(separate["overlapped_specialist_seconds"], 0.0)
        self.assertEqual(separate["max_concurrent_specialists"], 1)


if __name__ == "__main__":
    unittest.main()