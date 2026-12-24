"""V8A floors: artifact floor notice and the empty-stop re-entry hold in both profiles."""

import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.draft_gate import artifact_floor_due, v8a_floors_enabled
from tests.test_v4c_draft_gate import _TwentyTurnExplorerLLM, _tools


class ArtifactFloorTests(unittest.TestCase):
    def test_fires_once_past_ratio_without_a_file(self):
        cfg = dict(DEFAULT_CONFIG)
        self.assertTrue(artifact_floor_due(cfg, "builder", False, 0.72))
        self.assertFalse(artifact_floor_due(cfg, "builder", False, 0.50))
        self.assertFalse(artifact_floor_due(cfg, "builder", True, 0.90))
        self.assertFalse(artifact_floor_due(cfg, "builder", False, 0.90, already_emitted=True))
        self.assertFalse(artifact_floor_due(cfg, "builder", False, None))
        self.assertFalse(artifact_floor_due(cfg, "scout", False, 0.90))

    def test_holds_in_interactive_profile(self):
        cfg = dict(DEFAULT_CONFIG, profile="interactive", eval_enforcement=False)
        self.assertTrue(artifact_floor_due(cfg, "builder", False, 0.80))

    def test_read_only_sessions_never_trigger(self):
        for mode in ("plan", "ask"):
            cfg = dict(DEFAULT_CONFIG, session_mode=mode)
            self.assertFalse(v8a_floors_enabled(cfg))
            self.assertFalse(artifact_floor_due(cfg, "builder", False, 0.95))

    def test_kill_switch(self):
        cfg = dict(DEFAULT_CONFIG, enable_v8a_artifact_floor=False)
        self.assertFalse(artifact_floor_due(cfg, "builder", False, 0.95))


class EmptyStopReentryTests(unittest.TestCase):
    def _run(self, config):
        llm = _TwentyTurnExplorerLLM(stop_at=1)
        agent = MMUAgent(
            llm=llm,
            tools=_tools(),
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=config,
        )
        mem = MEMORY()
        mem.add_msg("user", "Implement solver.py")
        agent(mem)
        return agent, llm

    def test_interactive_builder_reenters_once(self):
        cfg = merge_config(DEFAULT_CONFIG, {"profile": "interactive", "eval_enforcement": False})
        agent, llm = self._run(cfg)
        self.assertEqual(agent.no_draft_reentries, 1)
        self.assertEqual(llm.turn, 2)

    def test_plan_session_never_reenters(self):
        cfg = merge_config(DEFAULT_CONFIG, {"profile": "interactive", "session_mode": "plan"})
        agent, llm = self._run(cfg)
        self.assertEqual(agent.no_draft_reentries, 0)
        self.assertEqual(llm.turn, 1)


if __name__ == "__main__":
    unittest.main()
