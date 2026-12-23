"""V8E draft nudge and rate-based output ceiling."""

import unittest

from hotfix_harness.config import load_config
from hotfix_harness.llm_factory import v8e_output_ceiling
from hotfix_harness.roles.mmu_agent import MMUAgent


class DraftNudgeTests(unittest.TestCase):
    """At 40 percent with no draft, one notice names the most-read file."""

    def _agent(self):
        cfg = load_config(overrides={"bare": True})
        return MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )

    def test_nudge_names_the_most_read_file_once(self):
        agent = self._agent()
        agent.read_path_counts = {"a.py": 1, "b.py": 4}
        agent._maybe_queue_draft_nudge(0.45)
        agent._maybe_queue_draft_nudge(0.50)
        self.assertEqual(len(agent._pending_notices), 1)
        self.assertIn("b.py", agent._pending_notices[0])

    def test_a_draft_does_not_nudge(self):
        agent = self._agent()
        agent.mutated_files.add("a.py")
        agent.read_path_counts = {"a.py": 3}
        agent._maybe_queue_draft_nudge(0.50)
        self.assertEqual(agent._pending_notices, [])


class OutputCeilingTests(unittest.TestCase):
    """The ceiling follows the measured rate and stays at the role cap with no deadline."""

    def test_rate_math(self):
        self.assertEqual(v8e_output_ceiling(32768, 100, 100, 2, 2, share=0.25), 2048)
        self.assertEqual(v8e_output_ceiling(32768, 400, 400, 2, 2, share=0.25), 20000)
        self.assertEqual(v8e_output_ceiling(32768, None, 400, 2, 2, share=0.25), 32768)
        self.assertEqual(v8e_output_ceiling(32768, 400, 400, 2, 1, share=0.25), 32768)

    def test_agent_leaves_the_role_cap_when_there_is_no_deadline(self):
        cfg = load_config(overrides={"bare": True})
        agent = MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        agent._output_calls = 3
        agent._output_tokens_seen = 400
        agent._output_seconds_seen = 2.0
        params = agent._apply_output_budget({"max_tokens": 32768})
        self.assertEqual(params["max_tokens"], 32768)
        self.assertFalse(agent._output_budget_cut)


if __name__ == "__main__":
    unittest.main()
