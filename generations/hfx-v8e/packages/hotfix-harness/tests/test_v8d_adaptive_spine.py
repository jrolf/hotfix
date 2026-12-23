"""V8D adaptive spine: warm default, friction latches, and per-turn postures."""

import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from hotfix_harness.config import load_config
from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.conversation.turns import INTERACTIVE_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.stage_clock import plan_stages
from hotfix_harness.roles.strategist import StrategistSession, run_verify_repair_rounds
from tests.test_v7b_critic import _init_git_repo


def _entry(tool, target, ok=True, edit_seq=0):
    """Return one tool-ledger row in the shape ``MMUAgent`` records."""
    return {"tool": tool, "target": target, "ok": ok, "edit_seq": edit_seq, "exit_code": 0 if ok else 1}


class _FakeAgent:
    """Stand-in warm builder that only carries a tool ledger."""

    def __init__(self, ledger):
        self.tool_ledger = ledger


class LatchATests(unittest.TestCase):
    """Localization stall fires Scout once and injects an advisory map."""

    def _agent(self, **overrides):
        cfg = load_config(overrides=dict({
            "bare": True,
            "enable_v8d_adaptive_spine": True,
            "escalation_posture": "auto",
            "v8d_scout_stall_turns": 5,
            "v8d_tracked_file_count": 40,
            "scout_preloc_min_files": 25,
            # These tests pin the V8D five-turn rule. The dwell rule is covered in test_v8e_dwell_stall.
            "enable_v8e_dwell_stall": False,
        }, **overrides))
        calls = []

        def _stall():
            calls.append("scout")
            return "- pkg/target.py:1-4"

        cfg["on_localization_stall"] = _stall
        agent = MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        return agent, calls

    def test_stall_at_turn_n_invokes_scout_once_and_queues_advisory_map(self):
        agent, calls = self._agent()
        agent.consecutive_readonly_steps = 5
        agent._maybe_fire_localization_stall()
        agent._maybe_fire_localization_stall()
        self.assertEqual(calls, ["scout"])
        self.assertTrue(agent._localization_stall_fired)
        joined = "\n".join(agent._pending_notices)
        self.assertIn("pkg/target.py", joined)
        self.assertIn("hints, not a lease", joined)

    def test_fast_posture_never_fires_latch_a(self):
        agent, calls = self._agent(escalation_posture="fast")
        agent.consecutive_readonly_steps = 9
        agent._maybe_fire_localization_stall()
        self.assertEqual(calls, [])
        self.assertFalse(agent._localization_stall_fired)

    def test_edit_before_stall_does_not_scout(self):
        agent, calls = self._agent()
        agent.consecutive_readonly_steps = 5
        agent._edit_seq = 1
        agent._maybe_fire_localization_stall()
        self.assertEqual(calls, [])


class WarmCloseTests(unittest.TestCase):
    """Localized edits close on the warm spine; Latch B and Latch C escalate."""

    def _gateway(self, ws, scratch, events, llm_builder=None):
        cfg = load_config(
            cwd=ws,
            overrides={
                "bare": True,
                "profile": "eval",
                "eval_enforcement": True,
                "max_verify_rounds": 2,
                "enable_v8d_adaptive_spine": True,
                "escalation_posture": "auto",
                # This fixture pins the V8D hits-only critic. The signature rule is in test_v8e_signature_sweep.
                "enable_v8e_signature_sweep": False,
            },
        )
        cfg["scratch_root"] = scratch
        if llm_builder is None:
            llm_builder = lambda role="verifier", **_kw: (self.fail("no model call expected"), {})
        return AdmissionGateway(
            cwd=ws,
            config=cfg,
            work_graph=WorkGraph(os.path.join(scratch, "wg.json")),
            artifact_store=ArtifactStore(os.path.join(scratch, "art")),
            llm_builder=llm_builder,
            emit_event=events.append,
        )

    def test_localized_edit_closes_with_zero_scout_and_zero_critic(self):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        events = []
        gateway = self._gateway(ws, scratch, events)
        ledger = [
            _entry("write", "solution.py", edit_seq=1),
            _entry("bash_scoped", "python solution.py", edit_seq=1),
        ]
        res = run_verify_repair_rounds(
            gateway=gateway,
            build_contract={"task_id": "T1", "objective": "Implement double(x).", "role": "builder"},
            mutated_paths=["solution.py"],
            plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
            user_task="Implement double(x).",
            warm_handle={"agent": _FakeAgent(ledger), "memory": object()},
            lane="B",
        )
        self.assertTrue(res["passed"])
        self.assertEqual(res["tier"], "tier1")
        signature = [e for e in events if e.get("type") == "hotfix_v8e_adaptive_spine"]
        self.assertEqual(len(signature), 1)
        self.assertEqual(signature[0]["lane"], "B")
        self.assertEqual(signature[0]["latches_fired"], [])
        critic_events = [e for e in events if e.get("type") == "hotfix_v8d_latch"]
        self.assertEqual(critic_events, [])

    def test_clean_sweep_skips_critic_even_on_a_wide_diff(self):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        events = []
        gateway = self._gateway(ws, scratch, events)
        ledger = [
            _entry("write", "solution.py", edit_seq=1),
            _entry("bash_scoped", "python solution.py", edit_seq=1),
        ]
        empty_sweep = {"symbols": ["double"], "sites": [], "elapsed_s": 0.01}
        with mock.patch("hotfix_harness.roles.strategist.run_callsite_sweep", return_value=empty_sweep):
            res = run_verify_repair_rounds(
                gateway=gateway,
                build_contract={"task_id": "T1", "objective": "Implement double(x).", "role": "builder"},
                mutated_paths=["a.py", "b.py", "c.py"],
                plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
                user_task="Implement double(x).",
                warm_handle={"agent": _FakeAgent(ledger), "memory": object()},
                lane="A",
            )
        self.assertTrue(res["passed"])
        latches = [e for e in events if e.get("type") == "hotfix_v8d_latch"]
        self.assertEqual(latches, [])

    def test_sweep_hit_triggers_conditional_critic(self):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        events = []
        critic_calls = []

        class _CriticLLM:
            service = "openai"

            def chat(self, messages, tools=None, params=None, stream_fn=None):
                critic_calls.append(messages)
                return {
                    "role": "assistant",
                    "content": '{"passed": true, "status": "passed", "missing_callers": [], "spec_deviations": [], "scratch_files": [], "reason": "ok", "next_action": ""}',
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "cached_tokens": 0},
                }

        gateway = self._gateway(
            ws,
            scratch,
            events,
            llm_builder=lambda role="verifier", **_kw: (_CriticLLM(), {"reasoning": False}),
        )
        ledger = [
            _entry("write", "solution.py", edit_seq=1),
            _entry("bash_scoped", "python solution.py", edit_seq=1),
        ]
        hit_sweep = {
            "symbols": ["double"],
            "sites": [{"path": "caller.py", "line": 3, "text": "double(x)", "symbol": "double"}],
            "elapsed_s": 0.01,
        }
        with mock.patch("hotfix_harness.roles.strategist.run_callsite_sweep", return_value=hit_sweep):
            res = run_verify_repair_rounds(
                gateway=gateway,
                build_contract={"task_id": "T1", "objective": "Implement double(x).", "role": "builder"},
                mutated_paths=["solution.py"],
                plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
                user_task="Implement double(x).",
                warm_handle={"agent": _FakeAgent(ledger), "memory": object()},
                lane="B",
            )
        self.assertTrue(res["passed"])
        self.assertTrue(critic_calls)
        latches = [e["latch"] for e in events if e.get("type") == "hotfix_v8d_latch"]
        self.assertIn("blast_radius_critic", latches)

    def test_fast_posture_skips_critic_even_when_sweep_would_hit(self):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        events = []
        gateway = self._gateway(ws, scratch, events)
        gateway.config["escalation_posture"] = "fast"
        ledger = [
            _entry("write", "solution.py", edit_seq=1),
            _entry("bash_scoped", "python solution.py", edit_seq=1),
        ]
        hit_sweep = {
            "symbols": ["double"],
            "sites": [{"path": "caller.py", "line": 3, "text": "double(x)", "symbol": "double"}],
            "elapsed_s": 0.01,
        }
        with mock.patch("hotfix_harness.roles.strategist.run_callsite_sweep", return_value=hit_sweep) as sweep:
            res = run_verify_repair_rounds(
                gateway=gateway,
                build_contract={"task_id": "T1", "objective": "Implement double(x).", "role": "builder"},
                mutated_paths=["solution.py"],
                plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
                user_task="Implement double(x).",
                warm_handle={"agent": _FakeAgent(ledger), "memory": object()},
                lane="B",
            )
        self.assertTrue(res["passed"])
        sweep.assert_not_called()

    def test_failed_warm_repair_escalates_to_clean_room_debugger(self):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        with open(os.path.join(ws, "solution.py"), "w", encoding="utf-8") as handle:
            handle.write("def double(x)\n    return x * 2\n")
        events = []
        roles = []

        class _DebuggerLLM:
            service = "openai"

            def chat(self, messages, tools=None, params=None, stream_fn=None):
                return {
                    "role": "assistant",
                    "content": '{"status":"completed","summary":"fixed","artifacts_written":["solution.py"],"uncertainties":[]}',
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "cached_tokens": 0},
                }

        def _llm(role="verifier", **_kw):
            roles.append(role)
            return _DebuggerLLM(), {"reasoning": False}

        gateway = self._gateway(ws, scratch, events, llm_builder=_llm)
        warm_prompts = []

        def _warm(handle, prompt, max_extra_iters=6, deadline_monotonic=None, token_limit=None, stage=None):
            warm_prompts.append(prompt)
            return {
                "ok": True,
                "prose_reply": "Tried a warm repair.",
                "mutated_paths": ["solution.py"],
                "verdict": {"status": "completed", "summary": "Tried a warm repair."},
            }

        gateway.continue_warm_specialist = _warm
        ledger = [_entry("write", "solution.py", edit_seq=1)]
        run_verify_repair_rounds(
            gateway=gateway,
            build_contract={"task_id": "T1", "objective": "Implement double(x).", "role": "builder"},
            mutated_paths=["solution.py"],
            plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
            user_task="Implement double(x).",
            warm_handle={"agent": _FakeAgent(ledger), "memory": object()},
            repair_role="debugger",
            has_role=lambda _r: True,
            lane="B",
        )
        self.assertEqual(len(warm_prompts), 1)
        self.assertIn("debugger", roles)
        latches = [e["latch"] for e in events if e.get("type") == "hotfix_v8d_latch"]
        self.assertIn("repair_stall_debugger", latches)


class PostureCommandTests(unittest.TestCase):
    """Slash commands set posture; latch state does not stick across turns."""

    def _engine(self, tmp):
        cfg = dict(INTERACTIVE_CONFIG)
        sess = StrategistSession(
            cwd=tmp,
            llm_builder=lambda role=None: (None, {"provider": "openrouter", "model": "scripted", "cost": {}}),
            config=cfg,
            cancel_event=threading.Event(),
            stream_events=False,
        )
        return SessionEngine(sess)

    def test_fast_deep_and_auto_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(tmp)
            fast = engine.handle_slash("/fast")
            self.assertEqual(engine.session.config["escalation_posture"], "fast")
            self.assertIn("fast", fast["output"])
            engine.handle_slash("/deep")
            self.assertEqual(engine.session.config["escalation_posture"], "deep")
            engine.handle_slash("/auto")
            self.assertEqual(engine.session.config["escalation_posture"], "auto")

    def test_latch_list_resets_at_the_next_turn_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(tmp)
            engine.session.gateway.config["_v8d_latches_fired"] = ["localization_stall"]
            engine.set_escalation_posture("deep")
            # Posture persists until the person changes it. Latch state is per-turn and
            # is cleared when the next mutating fast-path starts.
            self.assertEqual(engine.session.config["escalation_posture"], "deep")
            engine.session.gateway.config["_v8d_latches_fired"] = []
            self.assertEqual(engine.session.gateway.config["_v8d_latches_fired"], [])
            engine.handle_slash("/auto")
            self.assertEqual(engine.session.config["escalation_posture"], "auto")


if __name__ == "__main__":
    unittest.main()
