"""V7E route signature: a headless trial must prove which route it took.

The SAGE eval harness runs ``hotfix-harness --mode json`` and reads the stdout JSONL event
stream. A trial where V7E silently ran the staged V7A pipeline cannot be scored, so the
stream carries a positive signature for the spine (``hotfix_spine_route`` at the start,
``hotfix_spine_close`` at the end of each build) and an explicit ``hotfix_spine_fallback``
whenever the spine was wanted but the staged pipeline ran.

The first test class drives a real turn through ``SessionEngine`` and writes every event
through the same ``json.dumps(..., sort_keys=True)`` round trip ``__main__`` uses for
``--mode json``, so it checks what the eval harness would actually parse. Everything is
hermetic: a scripted model stands in for the provider, and no network or local server is used.
"""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.roles import strategist as strategist_module
from hotfix_harness.roles.spine import (
    SPINE_FALLBACK_EVENT,
    SPINE_ROUTE_EVENT,
    SPINE_SIGNATURE_EVENTS,
    spine_skip_reason,
)
from hotfix_harness.roles.strategist import StrategistSession
from tests.test_v7e_spine import _init_git_repo, _ScriptedBuilderLLM, _StubLLM


def _stdout_lines(events):
    """Return ``events`` after the JSON round trip the headless emitter applies to each one."""
    lines = [json.dumps(event, sort_keys=True) for event in events]
    return [json.loads(line) for line in lines]


def _types(events):
    """Return the ``type`` of every event that is not a legacy ``tfc_*`` alias."""
    return [e["type"] for e in events if not e.get("_legacy_alias")]


class SpineSignatureEndToEndTests(unittest.TestCase):
    """A spine turn through ``SessionEngine`` leaves the full signature in the JSONL stream."""

    def test_spine_turn_stream_has_route_floor_and_close_and_no_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _init_git_repo(tmp)
            with open(os.path.join(tmp, "math_ops.py"), "w", encoding="utf-8") as handle:
                handle.write("def compute(a, b):\n    return a + b\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "math"], cwd=tmp, check=True)

            llm = _ScriptedBuilderLLM()
            session = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                # A tiny floor ratio and a wall budget make the artifact floor fire at once,
                # so the test can prove that event also reaches the stream.
                config={"trial_wall_budget_seconds": 1000, "spine_artifact_floor_ratio": 1e-9},
                home_dir=home,
            )
            engine = SessionEngine(session, sessions_dir=os.path.join(home, "sessions"))
            streamed = []
            engine.add_listener(streamed.append)

            out = engine.run_turn_sync("Make compute(a, b) in math_ops.py multiply a by b.")

            self.assertEqual(out["execution_route"], "spine")
            events = _stdout_lines(streamed)
            types = _types(events)

            for signature_type in SPINE_SIGNATURE_EVENTS:
                self.assertIn(signature_type, types)
            self.assertEqual(types.count("hotfix_spine_route"), 1)
            self.assertEqual(types.count("hotfix_spine_close"), 1)
            self.assertEqual(types.count("hotfix_spine_artifact_floor"), 1)
            self.assertNotIn(SPINE_FALLBACK_EVENT, types)
            self.assertNotIn("tfc_spine_fallback", [e["type"] for e in events])

            # The route event opens the turn: before the build ran and before it closed.
            self.assertLess(types.index("hotfix_spine_route"), types.index("hotfix_spine_close"))
            self.assertLess(types.index("hotfix_spine_route"), types.index("hotfix_stage_start"))

            route = [e for e in events if e["type"] == "hotfix_spine_route"][0]
            self.assertEqual(route["route"], "spine")
            self.assertEqual(route["lane"], "spine")
            self.assertEqual(route["entry"], "eval_turn")
            self.assertEqual(route["profile"], "eval")


def _plain_session(cwd, config, events):
    """Return a session that records every event and fails loudly if a model is built."""

    def builder(role=None):
        raise AssertionError("no model should be built in this test")

    return StrategistSession(cwd=cwd, llm_builder=builder, config=dict(config), emit_event=events.append)


class SpineRoutingEventTests(unittest.TestCase):
    """Route and fallback events for every way a turn can leave the spine."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cwd = self._tmp.name
        _init_git_repo(self.cwd)
        self.events = []

    def _run_staged_eval_turn(self, session):
        """Run one eval turn with the staged fast path scripted, so no model is called."""
        fast = {"handled": True, "reply": "fast reply", "verifier_tier": "tier1"}
        with mock.patch.object(strategist_module, "classify_turn_routing", return_value="single_specialist"), \
                mock.patch.object(session, "llm_builder", lambda role=None: (_StubLLM(), {"model": "stub"})), \
                mock.patch.object(StrategistSession, "_try_single_specialist_fast_path", return_value=fast):
            return session.run_turn("do something")

    def _of_type(self, event_type):
        return [e for e in self.events if e.get("type") == event_type]

    def test_kill_switch_emits_neither_route_nor_fallback(self):
        session = _plain_session(self.cwd, {"harness_route": "staged"}, self.events)

        out = self._run_staged_eval_turn(session)

        self.assertEqual(out["execution_route"], "fast_path")
        self.assertEqual(self._of_type(SPINE_ROUTE_EVENT), [])
        self.assertEqual(self._of_type(SPINE_FALLBACK_EVENT), [])

    def test_missing_builder_role_falls_back_once_with_a_reason(self):
        session = _plain_session(self.cwd, {}, self.events)
        original_has = session.agent_registry.has

        def has_without_builder(role):
            return False if role == "builder" else original_has(role)

        with mock.patch.object(session.agent_registry, "has", side_effect=has_without_builder):
            out = self._run_staged_eval_turn(session)

        self.assertEqual(out["execution_route"], "fast_path")
        fallbacks = self._of_type(SPINE_FALLBACK_EVENT)
        self.assertEqual(len(fallbacks), 1)
        self.assertEqual(fallbacks[0]["reason"], "no_builder_role")
        self.assertEqual(fallbacks[0]["route"], "staged")
        self.assertEqual(fallbacks[0]["entry"], "eval_turn")
        self.assertEqual(self._of_type(SPINE_ROUTE_EVENT), [])

    def test_misspelled_route_is_a_fallback_not_a_silent_kill_switch(self):
        session = _plain_session(self.cwd, {"harness_route": "spnie"}, self.events)

        self._run_staged_eval_turn(session)

        fallbacks = self._of_type(SPINE_FALLBACK_EVENT)
        self.assertEqual([f["reason"] for f in fallbacks], ["unknown_route"])
        self.assertEqual(self._of_type(SPINE_ROUTE_EVENT), [])

    def test_the_fallback_guard_resets_on_each_turn(self):
        session = _plain_session(self.cwd, {"harness_route": "spnie"}, self.events)

        self._run_staged_eval_turn(session)
        self._run_staged_eval_turn(session)

        self.assertEqual(len(self._of_type(SPINE_FALLBACK_EVENT)), 2)

    def test_interactive_builds_off_falls_back_once_per_turn(self):
        config = {"profile": "interactive", "spine_interactive_builds": False}
        session = _plain_session(self.cwd, config, self.events)
        session._turn_user_task = "add a helper"
        delegate = [t for t in session.build_strategist_tools() if t.name == "delegate_task"][0]
        item = {"task_id": "T1", "role": "builder", "objective": "add a helper", "allowed_paths": ["**"]}
        outcome = {"quarantined_text": "OLD PATH"}

        with mock.patch.object(strategist_module, "run_spine_build") as run, \
                mock.patch.object(session.gateway, "dispatch_contracts", return_value=[outcome]):
            delegate.fn(assignments=[item])
            delegate.fn(assignments=[item])

        run.assert_not_called()
        fallbacks = self._of_type(SPINE_FALLBACK_EVENT)
        self.assertEqual(len(fallbacks), 1)
        self.assertEqual(fallbacks[0]["reason"], "interactive_builds_off")
        self.assertEqual(fallbacks[0]["entry"], "delegate_task")
        self.assertEqual(fallbacks[0]["profile"], "interactive")
        self.assertEqual(self._of_type(SPINE_ROUTE_EVENT), [])

    def test_interactive_read_only_delegation_is_not_a_fallback(self):
        config = {"profile": "interactive", "spine_interactive_builds": False}
        session = _plain_session(self.cwd, config, self.events)
        session._turn_user_task = "look around"
        delegate = [t for t in session.build_strategist_tools() if t.name == "delegate_task"][0]
        item = {"task_id": "T1", "role": "scout", "objective": "look around", "allowed_paths": []}
        outcome = {"quarantined_text": "SCOUT"}

        with mock.patch.object(session.gateway, "dispatch_contracts", return_value=[outcome]):
            delegate.fn(assignments=[item])

        self.assertEqual(self._of_type(SPINE_FALLBACK_EVENT), [])

    def test_interactive_spine_turn_emits_one_route_for_several_builds(self):
        session = _plain_session(self.cwd, {"profile": "interactive"}, self.events)
        session._turn_user_task = "add two helpers"
        delegate = [t for t in session.build_strategist_tools() if t.name == "delegate_task"][0]
        items = [
            {"task_id": "T1", "role": "builder", "objective": "first", "allowed_paths": ["**"]},
            {"task_id": "T2", "role": "builder", "objective": "second", "allowed_paths": ["**"]},
        ]
        build = {"quarantined_text": "SPINE VERDICT", "tier": "tier1", "passed": True}

        with mock.patch.object(strategist_module, "run_spine_build", return_value=build) as run:
            delegate.fn(assignments=items)

        self.assertEqual(run.call_count, 2)
        routes = self._of_type(SPINE_ROUTE_EVENT)
        self.assertEqual(len(routes), 1)
        self.assertEqual(routes[0]["entry"], "delegate_task")
        self.assertEqual(self._of_type(SPINE_FALLBACK_EVENT), [])

    def test_interactive_kill_switch_emits_nothing(self):
        config = {"profile": "interactive", "harness_route": "staged"}
        session = _plain_session(self.cwd, config, self.events)
        session._turn_user_task = "add a helper"
        delegate = [t for t in session.build_strategist_tools() if t.name == "delegate_task"][0]
        item = {"task_id": "T1", "role": "builder", "objective": "add a helper", "allowed_paths": ["**"]}

        with mock.patch.object(session.gateway, "dispatch_contracts", return_value=[{"quarantined_text": "OLD"}]):
            delegate.fn(assignments=[item])

        self.assertEqual(self._of_type(SPINE_FALLBACK_EVENT), [])
        self.assertEqual(self._of_type(SPINE_ROUTE_EVENT), [])


class SpineSkipReasonTests(unittest.TestCase):
    """``spine_skip_reason`` is the single source of truth for the route decision."""

    def test_spine_runs_by_default(self):
        self.assertIsNone(spine_skip_reason({}))
        self.assertIsNone(spine_skip_reason({}, interactive=True))

    def test_kill_switch_is_not_a_fallback_reason(self):
        self.assertEqual(spine_skip_reason({"harness_route": "staged"}), "staged")

    def test_each_fallback_reason(self):
        self.assertEqual(spine_skip_reason({"harness_route": "other"}), "unknown_route")
        self.assertEqual(spine_skip_reason({}, has_builder=False), "no_builder_role")
        self.assertEqual(
            spine_skip_reason({"spine_interactive_builds": False}, interactive=True),
            "interactive_builds_off",
        )

    def test_interactive_builds_switch_does_not_affect_eval_turns(self):
        self.assertIsNone(spine_skip_reason({"spine_interactive_builds": False}))


if __name__ == "__main__":
    unittest.main()
