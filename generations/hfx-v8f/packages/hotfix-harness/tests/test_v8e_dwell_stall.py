"""V8E Latch A: a stall is breadth without dwell, after a time floor."""

import unittest

from hotfix_harness.config import load_config
from hotfix_harness.roles.mmu_agent import MMUAgent


class DwellStallTests(unittest.TestCase):
    """The latch fires once, only when the builder keeps opening new files."""

    def _agent(self, **overrides):
        cfg = load_config(overrides=dict({
            "bare": True,
            "enable_v8d_adaptive_spine": True,
            "escalation_posture": "auto",
            "v8d_tracked_file_count": 40,
            "scout_preloc_min_files": 25,
        }, **overrides))
        calls = []

        def _stall(read_paths=None):
            calls.append(list(read_paths or []))
            return "- pkg/target.py:1-4"

        cfg["on_localization_stall"] = _stall
        agent = MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        # Past the time floor. A None fraction is treated as satisfied, so set a real span.
        agent.session_start_monotonic = 0.0
        agent.stage_deadline_monotonic = 100.0
        agent._stage_elapsed_fraction = lambda: 0.20
        return agent, calls

    def _read_distinct(self, agent, count):
        for index in range(count):
            agent.consecutive_readonly_steps = index + 1
            agent.read_path_counts["f%d.py" % index] = 1
        agent._maybe_fire_localization_stall()

    def test_eight_distinct_files_past_the_floor_fires_once(self):
        agent, calls = self._agent()
        self._read_distinct(agent, 8)
        agent._maybe_fire_localization_stall()
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0]), 8)

    def test_a_file_opened_twice_does_not_fire(self):
        agent, calls = self._agent()
        agent.consecutive_readonly_steps = 8
        for index in range(8):
            agent.read_path_counts["f%d.py" % index] = 1
        agent.read_path_counts["f0.py"] = 2
        agent._maybe_fire_localization_stall()
        self.assertEqual(calls, [])

    def test_seven_turns_do_not_fire(self):
        agent, calls = self._agent()
        self._read_distinct(agent, 7)
        self.assertEqual(calls, [])

    def test_before_the_time_floor_does_not_fire(self):
        agent, calls = self._agent()
        agent._stage_elapsed_fraction = lambda: 0.10
        self._read_distinct(agent, 8)
        self.assertEqual(calls, [])

    def test_fast_posture_never_fires(self):
        agent, calls = self._agent(escalation_posture="fast")
        self._read_distinct(agent, 10)
        self.assertEqual(calls, [])

    def test_switch_off_uses_the_five_turn_rule(self):
        agent, calls = self._agent(enable_v8e_dwell_stall=False)
        agent.consecutive_readonly_steps = 5
        agent._maybe_fire_localization_stall()
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
