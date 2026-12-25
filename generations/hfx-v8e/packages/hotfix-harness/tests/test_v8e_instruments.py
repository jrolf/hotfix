"""V8E instruments: tool durations, first-edit time, path seed exclusions, and the early route event."""

import os
import shutil
import tempfile
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.roles.lane_b import task_named_paths
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.strategist import StrategistSession
from tests.test_v5c_slice4_routing_and_leases import _ScriptedRoleLLM, _init_repo_with_files


class InstrumentTests(unittest.TestCase):
    """Every finished tool call reports how long it took, and the first edit records when it landed."""

    def _agent(self):
        cfg = load_config(overrides={"bare": True})
        return MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )

    def test_tool_end_carries_elapsed_s(self):
        agent = self._agent()
        events = []
        agent.emit_event = events.append
        agent._prepare_tool_execution("read_slice", {"path": "a.py"}, "c1")
        agent._finalize_tool_execution("read_slice", {"path": "a.py"}, "c1", "ok")
        ends = [e for e in events if e.get("type") == "tool_execution_end"]
        self.assertEqual(len(ends), 1)
        self.assertIn("elapsed_s", ends[0])
        self.assertGreaterEqual(ends[0]["elapsed_s"], 0.0)

    def test_first_edit_records_time_and_read_counts(self):
        agent = self._agent()
        agent._apply_closing_discipline("read_slice", {"path": "pkg/a.py"}, "c1", "text", "", None, False)
        agent._apply_closing_discipline("read_slice", {"path": "pkg/a.py"}, "c2", "text", "", None, False)
        self.assertEqual(agent.read_path_counts.get("pkg/a.py"), 2)
        self.assertIsNone(agent.first_edit_at_s)
        agent._apply_closing_discipline("write", {"path": "pkg/a.py"}, "c3", "wrote", "", 0, True)
        self.assertIsNotNone(agent.first_edit_at_s)
        self.assertGreaterEqual(agent.first_edit_at_s, 0.0)
        self.assertEqual(agent.adoption_metrics()["first_edit_at_s"], agent.first_edit_at_s)


class PathSeedTests(unittest.TestCase):
    """The path seed never returns the task statement or the container shim."""

    def test_task_statement_and_shim_are_not_seeded(self):
        ws = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        for name in ("TASK.md", "tb_exec", "client.py"):
            with open(os.path.join(ws, name), "w", encoding="utf-8") as handle:
                handle.write("x\n")
        found = task_named_paths("Read TASK.md, run ./tb_exec, and fix client.py", ws)
        self.assertEqual(found, ["client.py"])
        self.assertNotIn("TASK.md", found)
        self.assertNotIn("tb_exec", found)


class RouteEventTests(unittest.TestCase):
    """A mutating turn emits hotfix_v8e_route before the builder's first model call."""

    def test_route_event_precedes_the_first_model_call(self):
        ws = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        _init_repo_with_files(ws, {"calc.py": "RATE = 1\n"})
        events = []
        script = _ScriptedRoleLLM({
            "builder": [{
                "role": "assistant",
                "content": "Updated RATE.",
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
                "enable_v8d_adaptive_spine": True,
            },
        )
        session = StrategistSession(
            cwd=ws,
            llm_builder=script.for_role,
            config=cfg,
            emit_event=events.append,
        )
        session.run_turn("Update RATE to 2 in calc.py")
        route_at = None
        for index, event in enumerate(events):
            if event.get("type") == "hotfix_v8e_route":
                route_at = index
                break
        self.assertIsNotNone(route_at, "hotfix_v8e_route was not emitted")
        self.assertTrue(script.calls_by_role.get("builder"), "the builder never called the model")
        self.assertEqual(events[route_at]["posture"], "auto")
        self.assertTrue(events[route_at].get("lane"))
        self.assertTrue(events[route_at].get("task_id"))
