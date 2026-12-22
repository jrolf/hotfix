"""V8E budget ceiling and green close."""

import unittest

from hotfix_harness.config import load_config
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.tools.bash_scoped import v8a_timeout, v8e_timeout


class BudgetCeilingTests(unittest.TestCase):
    """The ceiling is a share of the stage time left, never below the intent floor."""

    def test_formula_table(self):
        cfg = load_config()
        self.assertEqual(v8e_timeout("check", 600, cfg, 500), 175)
        self.assertEqual(v8e_timeout("check", 600, cfg, 100), 60)
        self.assertEqual(v8e_timeout("other", 45, cfg, 500), 45)
        self.assertEqual(v8e_timeout("explore", 120, cfg, 500), 30)
        self.assertEqual(v8e_timeout("check", 30, cfg, 500), 30)
        self.assertEqual(v8e_timeout("check", 600, cfg, None), v8a_timeout("check", 600, cfg))
        off = load_config(overrides={"enable_v8e_budget_ceiling": False})
        self.assertEqual(v8e_timeout("check", 600, off, 100), v8a_timeout("check", 600, off))


class GreenCloseTests(unittest.TestCase):
    """Five non-mutating calls after a behavioral green close the build. An edit resets it."""

    def _agent(self, **overrides):
        cfg = load_config(overrides=dict({"bare": True}, **overrides))
        agent = MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        agent.mutated_files.add("solution.py")
        return agent

    def _green_then_idle(self, agent, idle_calls):
        agent._apply_closing_discipline("write", {"path": "solution.py"}, "e1", "wrote", "", 0, True)
        agent._apply_closing_discipline(
            "bash_scoped", {"command": "pytest -q"}, "g1", "[exit_code=0]\nok", "", 0, False
        )
        for index in range(idle_calls):
            agent._apply_closing_discipline(
                "read_slice", {"path": "solution.py"}, "r%d" % index, "text", "", None, False
            )

    def test_idle_after_green_closes_after_five_calls(self):
        agent = self._agent()
        self._green_then_idle(agent, 4)
        self.assertFalse(agent._green_close_due)
        agent._apply_closing_discipline(
            "read_slice", {"path": "solution.py"}, "r4", "text", "", None, False
        )
        self.assertTrue(agent._green_close_due)
        self.assertEqual(agent.last_abort, "")

    def test_an_edit_resets_the_close(self):
        agent = self._agent()
        self._green_then_idle(agent, 4)
        agent._apply_closing_discipline("write", {"path": "solution.py"}, "e2", "wrote", "", 0, True)
        self.assertFalse(agent._green_close_due)
        self.assertFalse(agent.green_since_last_edit)

    def test_switch_off_does_not_close(self):
        agent = self._agent(enable_v8e_green_close=False)
        self._green_then_idle(agent, 6)
        self.assertFalse(agent._green_close_due)

    def test_compile_only_green_does_not_close(self):
        agent = self._agent()
        agent._apply_closing_discipline("write", {"path": "solution.py"}, "e1", "wrote", "", 0, True)
        agent._apply_closing_discipline(
            "bash_scoped",
            {"command": "python -m py_compile solution.py"},
            "g1",
            "[exit_code=0]\n",
            "",
            0,
            False,
        )
        for index in range(6):
            agent._apply_closing_discipline(
                "read_slice", {"path": "solution.py"}, "r%d" % index, "text", "", None, False
            )
        self.assertFalse(agent._green_close_due)


if __name__ == "__main__":
    unittest.main()
