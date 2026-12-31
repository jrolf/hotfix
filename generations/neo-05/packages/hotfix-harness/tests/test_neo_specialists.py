"""Built-in specialists load, run as named agents, and refuse a name outside the roster."""

import unittest

from hotfix_harness.neo.agent import delegate, new_agent
from hotfix_harness.neo.policy import policy_for
from hotfix_harness.plays.specialists import load_specialists, roster_agents


class SpecialistTests(unittest.TestCase):
    """Each specialist can be loaded, and the roster is enforced."""

    def test_each_specialist_file_loads(self):
        found = load_specialists()
        for name in ("planner", "scout", "reviewer", "debugger", "judge"):
            self.assertIn(name, found)
            self.assertTrue(found[name]["prompt"])

    def test_roster_filters_the_loaded_specialists(self):
        flame = roster_agents(["scout", "reviewer"])
        self.assertEqual(sorted(flame), ["reviewer", "scout"])
        spark = roster_agents([])
        self.assertEqual(spark, {})

    def test_a_specialist_outside_the_roster_is_refused(self):
        owner = new_agent("owner", "owner", "You are Hotfix.")
        events = []
        rt = {
            "policy": policy_for({"profile": "eval", "neo_profile": "neo-05a"}),
            "custom_agents": load_specialists(),
            "clones": {},
            "emit": events.append,
            "jobs": None,
        }
        result = delegate(owner, rt, {"goal": "map the parser", "specialist": "scout"})
        self.assertTrue(result["is_error"])
        self.assertIn("roster", result["text"])
        self.assertIn("none", result["text"])


if __name__ == "__main__":
    unittest.main()
