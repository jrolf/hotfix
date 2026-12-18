"""Unit tests for V7E Lean Warm Spine (``roles/spine.py`` and its hooks).

Everything here is hermetic: a fake gateway stands in for the specialist loop, a stub
object stands in for the model, and no network or local model server is used. The fake
gateway raises if the strategist-side ``llm_builder`` is touched, which is how the tests
prove that the spine runs no critic, no scout, and no debugger (each of those would build
a model through that hook or dispatch another role).
"""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles import strategist as strategist_module
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.spine import (
    SPINE_ARTIFACT_FLOOR_NOTICE,
    SPINE_NO_ARTIFACT_TIER,
    run_spine_build,
    spine_enabled,
    spine_objective,
    spine_overlay,
)
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools import bash_scoped as bash_scoped_module
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool


def _init_git_repo(path):
    """Initialize a git repo with one committed file so Tier-1 checks and tree snapshots run."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=path, check=True)
    with open(os.path.join(path, "seed.py"), "w", encoding="utf-8") as handle:
        handle.write("SEED = 1\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


def _record(role, paths, prose="done"):
    """Return the run-record shape ``AdmissionGateway`` returns for one specialist call."""
    return {
        "verdict": {"status": "completed", "summary": prose},
        "mutated_paths": list(paths),
        "prose_reply": prose,
        "quarantined_text": "[%s] %s" % (role, prose),
        "role": role,
    }


class _FakeSpineGateway:
    """Gateway stub with a scripted builder write and a scripted warm continuation.

    ``builder_writes`` maps a relative path to the text the first builder call writes
    (empty dict means the builder leaves the workspace unchanged). ``warm_writes`` is the
    same for each warm continuation, consumed in order. ``llm_builder`` raises: the spine
    must never build a critic or any other model through the strategist-side hook.
    """

    def __init__(self, cwd, config, builder_writes=None, warm_writes=None, work_graph=None):
        self.cwd = cwd
        self.config = config
        self.work_graph = work_graph
        self.agent_registry = None
        self.builder_writes = dict(builder_writes or {})
        self.warm_writes = list(warm_writes or [])
        self.dispatched_roles = []
        self.config_seen_by_builder = None
        self.warm_prompts = []
        self.events = []

    def llm_builder(self, role=None):
        """Raise when called: the spine must not build a critic or any other model."""
        raise AssertionError("spine called llm_builder (critic or other model)")

    def _write(self, writes):
        for rel, text in writes.items():
            with open(os.path.join(self.cwd, rel), "w", encoding="utf-8") as handle:
                handle.write(text)

    def run_ephemeral_specialist(self, contract, **kwargs):
        self.dispatched_roles.append(contract["role"])
        self.config_seen_by_builder = self.config
        self._write(self.builder_writes)
        out = _record(contract["role"], self.builder_writes.keys(), "builder done")
        out["_warm_handle"] = {"warm": True}
        out["_kwargs"] = kwargs
        return out

    def continue_warm_specialist(self, warm_handle, prompt, **kwargs):
        self.warm_prompts.append(prompt)
        writes = self.warm_writes.pop(0) if self.warm_writes else {}
        self._write(writes)
        return _record("builder", writes.keys(), "warm done")

    def _emit(self, payload):
        self.events.append(payload)


def _builder_contract():
    return {
        "task_id": "T1",
        "role": "builder",
        "objective": "make the thing",
        "allowed_paths": ["src/**"],
    }


class SpineOverlayTests(unittest.TestCase):
    """``spine_enabled`` and ``spine_overlay`` are pure functions over config dicts."""

    def test_overlay_values_and_input_is_not_mutated(self):
        cfg = merge_config(DEFAULT_CONFIG, {"trial_token_ledger": {"total": 7}})
        before_tokens = dict(cfg["role_max_output_tokens"])
        before_hops = list(cfg["hop_max_iterations"])

        out = spine_overlay(cfg)

        self.assertFalse(out["enable_executor_draft_gate"])
        self.assertEqual(out["bash_recon_max_consecutive"], 0)
        self.assertFalse(out["enable_scout_prelocalization"])
        self.assertFalse(out["enable_lane_c_multi_contract"])
        self.assertFalse(out["use_completion_critic"])
        self.assertEqual(out["max_verify_rounds"], 1)
        self.assertEqual(out["builder_max_scout_delegations"], 0)
        self.assertEqual(out["builder_max_debugger_delegations"], 0)
        self.assertEqual(out["role_max_output_tokens"]["builder"], 8192)
        self.assertEqual(out["ceiling_retry_max_tokens"], 8192)
        self.assertEqual(out["hop_max_iterations"][1], 56)
        self.assertTrue(out["_spine_active"])

        # The input keeps V7A's pins and has no spine flag.
        self.assertEqual(cfg["role_max_output_tokens"], before_tokens)
        self.assertEqual(cfg["hop_max_iterations"], before_hops)
        self.assertTrue(cfg["enable_executor_draft_gate"])
        self.assertNotIn("_spine_active", cfg)

        # Nested dicts the overlay changes are copies; everything else is shared.
        self.assertIsNot(out["role_max_output_tokens"], cfg["role_max_output_tokens"])
        self.assertIs(out["trial_token_ledger"], cfg["trial_token_ledger"])

    def test_spine_enabled_by_default_and_off_for_staged(self):
        self.assertTrue(spine_enabled(DEFAULT_CONFIG))
        self.assertTrue(spine_enabled({}))
        self.assertFalse(spine_enabled({"harness_route": "staged"}))

    def test_objective_leads_with_the_task_and_stays_short(self):
        text = spine_objective("Add a clamp() helper.")
        self.assertTrue(text.startswith("## Task (verbatim)\nAdd a clamp() helper."))
        how_to_work = text.split("## How to work\n", 1)[1]
        self.assertLessEqual(len(how_to_work.split()), 120)


class RunSpineBuildTests(unittest.TestCase):
    """``run_spine_build`` with a fake gateway and a real git workspace."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cwd = self._tmp.name
        _init_git_repo(self.cwd)
        self.cfg = merge_config(DEFAULT_CONFIG, {})

    def test_passing_build_runs_one_builder_and_no_other_role(self):
        gateway = _FakeSpineGateway(self.cwd, self.cfg, builder_writes={"app.py": "VALUE = 2\n"})

        result = run_spine_build(gateway, _builder_contract(), user_task="make VALUE equal 2")

        self.assertEqual(gateway.dispatched_roles, ["builder"])
        self.assertTrue(result["passed"])
        self.assertEqual(result["tier"], "tier1")
        self.assertIn("app.py", result["mutated_paths"])
        self.assertIn("builder done", result["quarantined_text"])
        # The builder ran under the overlay; the original config is back afterwards.
        self.assertTrue(gateway.config_seen_by_builder["_spine_active"])
        self.assertIs(gateway.config, self.cfg)
        self.assertNotIn("_spine_active", gateway.config)
        close_events = [e for e in gateway.events if e["type"] == "hotfix_spine_close"]
        self.assertEqual(len(close_events), 1)
        self.assertEqual(close_events[0]["tier"], "tier1")

    def test_contract_is_forced_to_a_whole_workspace_builder_lease(self):
        gateway = _FakeSpineGateway(self.cwd, self.cfg, builder_writes={"app.py": "VALUE = 2\n"})
        seen = {}
        original = gateway.run_ephemeral_specialist

        def capture(contract, **kwargs):
            seen["contract"] = contract
            seen["kwargs"] = kwargs
            return original(contract, **kwargs)

        gateway.run_ephemeral_specialist = capture
        run_spine_build(gateway, dict(_builder_contract(), role="debugger"), user_task="make VALUE equal 2")

        self.assertEqual(seen["contract"]["role"], "builder")
        self.assertEqual(seen["contract"]["allowed_paths"], ["**"])
        self.assertTrue(seen["kwargs"]["retain_warm_handle"])
        self.assertEqual(seen["kwargs"]["stage"], "build")

    def test_empty_diff_gets_exactly_one_warm_reentry_then_no_artifact(self):
        gateway = _FakeSpineGateway(self.cwd, self.cfg)

        result = run_spine_build(gateway, _builder_contract(), user_task="make VALUE equal 2")

        self.assertEqual(len(gateway.warm_prompts), 1)
        self.assertIn("No file has changed", gateway.warm_prompts[0])
        self.assertEqual(result["tier"], SPINE_NO_ARTIFACT_TIER)
        self.assertFalse(result["passed"])
        self.assertEqual(result["mutated_paths"], [])
        self.assertIs(gateway.config, self.cfg)

    def test_empty_diff_reentry_that_writes_a_file_goes_on_to_tier1(self):
        gateway = _FakeSpineGateway(self.cwd, self.cfg, warm_writes=[{"late.py": "X = 1\n"}])

        result = run_spine_build(gateway, _builder_contract(), user_task="make X")

        self.assertEqual(len(gateway.warm_prompts), 1)
        self.assertEqual(result["tier"], "tier1")
        self.assertTrue(result["passed"])
        self.assertEqual(gateway.dispatched_roles, ["builder"])

    def test_failing_tier1_gets_one_warm_repair_and_no_debugger(self):
        gateway = _FakeSpineGateway(
            self.cwd,
            self.cfg,
            builder_writes={"broken.py": "def broken(:\n"},
            warm_writes=[{"broken.py": "def broken():\n    return 1\n"}],
        )

        result = run_spine_build(gateway, _builder_contract(), user_task="add broken()")

        # One warm repair (the Tier-1 syntax failure is the prompt), still only the builder dispatched.
        self.assertEqual(len(gateway.warm_prompts), 1)
        self.assertIn("Verification failed", gateway.warm_prompts[0])
        self.assertEqual(gateway.dispatched_roles, ["builder"])
        self.assertEqual(result["tier"], "repaired_tier1")
        self.assertTrue(result["passed"])

    def test_config_is_restored_when_the_builder_raises(self):
        gateway = _FakeSpineGateway(self.cwd, self.cfg)

        def boom(contract, **kwargs):
            raise RuntimeError("builder crashed")

        gateway.run_ephemeral_specialist = boom
        with self.assertRaises(RuntimeError):
            run_spine_build(gateway, _builder_contract(), user_task="x")
        self.assertIs(gateway.config, self.cfg)


class _StubLLM:
    """Minimal model stand-in; ``_native_messages`` never calls it."""

    service = "openai"
    model = "stub"

    def chat(self, messages, tools=None, params=None, **kwargs):
        raise AssertionError("the model must not be called in this test")


def _floor_agent(extra_config, events):
    """Build an ``MMUAgent`` that is 80 percent of the way through a 100 second stage."""
    agent = MMUAgent(
        llm=_StubLLM(),
        tools=[],
        role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
        config=merge_config(DEFAULT_CONFIG, extra_config),
        emit_event=events.append,
    )
    import time

    now = time.monotonic()
    agent.session_start_monotonic = now - 80.0
    agent.stage_deadline_monotonic = now + 20.0
    return agent


def _frame_text(agent):
    memory = MEMORY()
    memory.add_msg("user", "Build it.")
    messages = agent._native_messages(memory)
    return "\n".join(str(m.get("content", "")) for m in messages)


class ArtifactFloorTests(unittest.TestCase):
    """The artifact floor is a one-time Zone 4 notice for spine builders with no draft."""

    def test_notice_appears_once_past_the_ratio_with_no_draft(self):
        events = []
        agent = _floor_agent({"_spine_active": True}, events)

        first = _frame_text(agent)
        second = _frame_text(agent)

        self.assertIn(SPINE_ARTIFACT_FLOOR_NOTICE, first)
        self.assertNotIn(SPINE_ARTIFACT_FLOOR_NOTICE, second)
        floor_events = [e for e in events if e["type"] == "hotfix_spine_artifact_floor"]
        self.assertEqual(len(floor_events), 1)

    def test_notice_is_absent_without_spine_active(self):
        events = []
        agent = _floor_agent({}, events)
        self.assertNotIn(SPINE_ARTIFACT_FLOOR_NOTICE, _frame_text(agent))
        self.assertEqual([e for e in events if e["type"] == "hotfix_spine_artifact_floor"], [])

    def test_notice_is_absent_once_a_file_has_been_written(self):
        events = []
        agent = _floor_agent({"_spine_active": True}, events)
        agent.mutated_files.add("app.py")
        self.assertNotIn(SPINE_ARTIFACT_FLOOR_NOTICE, _frame_text(agent))

    def test_notice_is_absent_before_the_ratio(self):
        events = []
        agent = _floor_agent({"_spine_active": True, "spine_artifact_floor_ratio": 0.95}, events)
        self.assertNotIn(SPINE_ARTIFACT_FLOOR_NOTICE, _frame_text(agent))


class ShellClampTests(unittest.TestCase):
    """``bash_scoped`` clamps the timeout only while a spine run is active."""

    def _run(self, config, requested=None):
        seen = {}

        def fake_shell(**kwargs):
            seen.update(kwargs)
            return 0, "ok"

        with tempfile.TemporaryDirectory() as tmp:
            tool = make_bash_scoped_tool({"cwd": tmp, "config": config})
            with mock.patch.object(bash_scoped_module, "_execute_scrubbed_shell", side_effect=fake_shell):
                if requested is None:
                    tool.fn(command="echo hi")
                else:
                    tool.fn(command="echo hi", timeout=requested)
        return seen["timeout"]

    def test_spine_clamps_the_timeout_to_the_cap(self):
        cfg = merge_config(DEFAULT_CONFIG, {"_spine_active": True})
        self.assertEqual(self._run(cfg, requested=300), 60)
        self.assertEqual(self._run(cfg), 60)
        self.assertEqual(self._run(cfg, requested=20), 20)

    def test_timeout_passes_through_without_spine(self):
        cfg = merge_config(DEFAULT_CONFIG, {})
        self.assertEqual(self._run(cfg, requested=300), 300)
        self.assertEqual(self._run(cfg), 120)


def _session(cwd, config=None):
    """Return a ``StrategistSession`` whose model builder fails loudly if it is ever used."""

    def builder(role=None):
        raise AssertionError("no model should be built in this test")

    return StrategistSession(cwd=cwd, llm_builder=builder, config=dict(config or {}))


class RoutingTests(unittest.TestCase):
    """``run_turn`` and ``_delegate_task`` pick the spine only when ``harness_route`` says so."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cwd = self._tmp.name
        _init_git_repo(self.cwd)

    def test_eval_run_turn_goes_to_the_spine_by_default(self):
        session = _session(self._tmp.name)
        with mock.patch.object(StrategistSession, "_run_spine_turn", return_value={"route": "spine"}) as spine:
            out = session.run_turn("do something")
        self.assertEqual(out, {"route": "spine"})
        spine.assert_called_once_with("do something")

    def test_staged_route_never_calls_the_spine(self):
        session = _session(self._tmp.name, {"harness_route": "staged"})
        fast = {"handled": True, "reply": "fast reply", "verifier_tier": "tier1"}
        with mock.patch.object(StrategistSession, "_run_spine_turn") as spine, \
                mock.patch.object(strategist_module, "classify_turn_routing", return_value="single_specialist"), \
                mock.patch.object(session, "llm_builder", lambda role=None: (_StubLLM(), {"model": "stub"})), \
                mock.patch.object(StrategistSession, "_try_single_specialist_fast_path", return_value=fast):
            out = session.run_turn("do something")
        spine.assert_not_called()
        self.assertEqual(out["execution_route"], "fast_path")

    def test_run_spine_turn_returns_the_fast_path_shape(self):
        session = _session(self._tmp.name)
        build = {
            "tier": "tier1",
            "passed": True,
            "latest_prose": "Added helper.",
            "quarantined_text": "",
            "runs": [],
            "mutated_paths": [],
        }
        with mock.patch.object(strategist_module, "run_spine_build", return_value=build) as run:
            out = session.run_turn("add a helper")

        self.assertEqual(out["route"], "spine")
        self.assertEqual(out["execution_route"], "spine")
        self.assertEqual(out["verifier_tier"], "tier1")
        self.assertEqual(out["reply"], "Added helper.")
        contract = run.call_args.args[1]
        self.assertEqual(contract["role"], "builder")
        self.assertEqual(contract["allowed_paths"], ["**"])
        self.assertTrue(contract["objective"].startswith("## Task (verbatim)\nadd a helper"))

    def test_interactive_delegate_runs_mutating_items_as_spine_builds(self):
        session = _session(self._tmp.name, {"profile": "interactive"})
        session._turn_user_task = "add a helper"
        delegate = [t for t in session.build_strategist_tools() if t.name == "delegate_task"][0]
        build = {"quarantined_text": "SPINE VERDICT", "tier": "tier1", "passed": True}
        item = {"task_id": "T1", "role": "builder", "objective": "add a helper", "allowed_paths": ["**"]}

        with mock.patch.object(strategist_module, "run_spine_build", return_value=build) as run:
            text = delegate.fn(assignments=[item])

        run.assert_called_once()
        self.assertIn("SPINE VERDICT", text)

    def test_interactive_delegate_uses_the_old_path_when_staged(self):
        session = _session(self._tmp.name, {"profile": "interactive", "harness_route": "staged"})
        session._turn_user_task = "add a helper"
        delegate = [t for t in session.build_strategist_tools() if t.name == "delegate_task"][0]
        item = {"task_id": "T1", "role": "builder", "objective": "add a helper", "allowed_paths": ["**"]}
        outcome = {"quarantined_text": "OLD PATH"}

        with mock.patch.object(strategist_module, "run_spine_build") as run, \
                mock.patch.object(session.gateway, "dispatch_contracts", return_value=[outcome]):
            text = delegate.fn(assignments=[item])

        run.assert_not_called()
        self.assertIn("OLD PATH", text)

    def test_spine_build_records_the_tier1_gate_the_interactive_completion_gate_reads(self):
        """A passing spine build leaves a passed ``verifier_tier1`` run in the work graph.

        The interactive completion gate (``_verified_this_turn``) accepts exactly that record,
        so a spine build does not trigger the "dispatch a verifier" retry loop.
        """
        session = _session(self._tmp.name, {"profile": "interactive"})
        gateway = _FakeSpineGateway(
            self.cwd,
            merge_config(DEFAULT_CONFIG, {}),
            builder_writes={"app.py": "VALUE = 2\n"},
            work_graph=session.work_graph,
        )

        result = run_spine_build(gateway, _builder_contract(), user_task="make VALUE equal 2")

        self.assertTrue(result["passed"])
        tier1_runs = [
            r for r in session.work_graph.state.get("runs") or []
            if r.get("role") == "verifier_tier1" and r.get("status") == "passed"
        ]
        self.assertEqual(len(tier1_runs), 1)


class _ScriptedBuilderLLM:
    """Model stand-in for one real builder: edit a file, then stop with a summary.

    It records the ``max_tokens`` the builder was offered is not observable here, so it
    records the system prompt role instead; any role other than builder fails the test.
    """

    service = "openai"
    model = "scripted-spine-builder"

    def __init__(self):
        self.roles_seen = []
        self.turn = 0

    def chat(self, messages, tools=None, params=None, **kwargs):
        system_text = (messages[0]["content"] if messages else "").lower()
        role = "builder" if "**builder**" in system_text else "other"
        self.roles_seen.append(role)
        self.turn += 1
        if self.turn == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "edit_1",
                    "name": "edit",
                    "arguments": {
                        "path": "math_ops.py",
                        "edits": [{"oldText": "return a + b", "newText": "return a * b"}],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 300, "completion_tokens": 30},
            }
        return {
            "role": "assistant",
            "content": "Changed compute() to multiply.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 320, "completion_tokens": 20},
        }

    def call(self, msgs, params=None, **kwargs):
        return ["{}"]


class SpineEndToEndTests(unittest.TestCase):
    """One real ``StrategistSession`` turn through the real gateway, tools, and MMU agent."""

    def test_eval_turn_edits_a_file_with_a_single_builder_and_records_tier1(self):
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            with open(os.path.join(tmp, "math_ops.py"), "w", encoding="utf-8") as handle:
                handle.write("def compute(a, b):\n    return a + b\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "math"], cwd=tmp, check=True)

            llm = _ScriptedBuilderLLM()
            events = []
            session = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                emit_event=events.append,
            )

            out = session.run_turn("Make compute(a, b) in math_ops.py multiply a by b.")

            with open(os.path.join(tmp, "math_ops.py"), encoding="utf-8") as handle:
                self.assertIn("return a * b", handle.read())
            self.assertEqual(out["execution_route"], "spine")
            self.assertEqual(out["verifier_tier"], "tier1")
            self.assertEqual(out["metrics"]["roles_invoked"], ["builder"])
            self.assertEqual(set(llm.roles_seen), {"builder"})
            self.assertIn("Changed compute()", out["reply"])
            self.assertEqual([e["tier"] for e in events if e.get("type") == "hotfix_spine_close"], ["tier1"])
            # The overlay never leaks into the session config.
            self.assertNotIn("_spine_active", session.gateway.config)


class SpineConfigTests(unittest.TestCase):
    """The V7E keys exist with their documented defaults."""

    def test_defaults(self):
        self.assertEqual(DEFAULT_CONFIG["harness_route"], "spine")
        self.assertTrue(DEFAULT_CONFIG["spine_interactive_builds"])
        self.assertEqual(DEFAULT_CONFIG["spine_builder_max_output_tokens"], 8192)
        self.assertEqual(DEFAULT_CONFIG["spine_max_iterations"], 56)
        self.assertEqual(DEFAULT_CONFIG["spine_artifact_floor_ratio"], 0.70)
        self.assertEqual(DEFAULT_CONFIG["spine_shell_timeout_cap_s"], 60)
        self.assertEqual(DEFAULT_CONFIG["spine_empty_diff_reentry_iters"], 4)

    def test_v7a_pins_stay_in_the_default_config(self):
        self.assertTrue(DEFAULT_CONFIG["enable_executor_draft_gate"])
        self.assertEqual(DEFAULT_CONFIG["bash_recon_max_consecutive"], 2)
        self.assertEqual(DEFAULT_CONFIG["role_max_output_tokens"]["builder"], 10240)


if __name__ == "__main__":
    unittest.main()
