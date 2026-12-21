"""Unit tests for V4a Slice A: Stage Clock, turn planning, and verbatim task injection."""

import unittest
from unittest.mock import patch

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.roles.registry import _parse_budget_share
from hotfix_harness.roles.stage_clock import plan_stages, remaining_after, stage_deadline, stage_seconds
from hotfix_harness.roles.strategist import plan_turn_stages, with_verbatim_task


class _FakeRegistryShare:
    """Tiny registry stub so we can prove plan_turn_stages honors agent budget_share overrides."""

    def __init__(self, share):
        self._share = share

    def budget_share(self, name):
        if name == "verifier":
            return self._share
        return None


class V4aStageClockTests(unittest.TestCase):
    """Exercise cooperative stage planning, deadline floor semantics, and verbatim objectives."""

    def test_harness_570s_example_matches_docstring(self):
        """The documented 570s build/verify split and deadline helpers stay numerically exact."""
        plan = plan_stages(
            570,
            [
                {"name": "build", "role": "builder"},
                {"name": "verify", "role": "verifier", "share": 0.20},
            ],
            start_monotonic=0.0,
        )
        seconds = [s["seconds"] for s in plan["stages"]]
        self.assertEqual(seconds, [456.0, 114.0])
        self.assertEqual(stage_deadline(plan, "build", now=5.0), 456.0)
        self.assertEqual(stage_deadline(plan, "verify", now=200.0), 314.0)
        self.assertEqual(remaining_after(plan, now=314.0), 256.0)

    def test_floor_semantics_clip_build_and_roll_time_to_verify(self):
        """A late build start is clipped so verify keeps its reservation; early build donates slack."""
        plan = plan_stages(
            570,
            [
                {"name": "build", "role": "builder"},
                {"name": "verify", "role": "verifier", "share": 0.20},
            ],
            start_monotonic=0.0,
        )
        # Build absolute cap is 570 - 114 = 456 even if it "starts" at 400.
        self.assertEqual(stage_deadline(plan, "build", now=400.0), 456.0)
        # Verify still gets a full 114s window after build ends at 456.
        self.assertEqual(stage_deadline(plan, "verify", now=456.0), 570.0)
        self.assertEqual(stage_seconds(plan, "verify"), 114.0)

    def test_unbounded_plan_and_invalid_shares(self):
        """No budget means None deadlines; out-of-range shares become flexible split stages."""
        unbounded = plan_stages(None, [{"name": "build"}, {"name": "verify", "share": 0.2}])
        self.assertIsNone(unbounded.get("end"))
        self.assertIsNone(stage_deadline(unbounded, "build", now=1.0))

        bad_shares = plan_stages(
            100,
            [
                {"name": "a", "share": 0},
                {"name": "b", "share": 1.5},
                {"name": "c", "share": None},
            ],
            start_monotonic=0.0,
        )
        for stage in bad_shares["stages"]:
            self.assertIsNone(stage["share"])
        self.assertAlmostEqual(sum(s["seconds"] for s in bad_shares["stages"]), 100.0, places=2)

    def test_reserved_shares_clamp_when_sum_exceeds_budget(self):
        """Reserved fractions cannot consume more than the whole cooperative budget."""
        plan = plan_stages(
            100,
            [
                {"name": "verify", "share": 0.60},
                {"name": "also", "share": 0.60},
            ],
            start_monotonic=0.0,
        )
        total_reserved = sum(s["seconds"] for s in plan["stages"])
        self.assertLessEqual(total_reserved, 100.0)
        self.assertEqual(plan["stages"][0]["seconds"], 60.0)
        self.assertEqual(plan["stages"][1]["seconds"], 40.0)

    def test_plan_turn_stages_config_and_registry_override(self):
        """Default verifier share comes from config (0.12 = 68.4s on 570s); registry frontmatter wins when present."""
        cfg = merge_config(DEFAULT_CONFIG, {"trial_wall_budget_seconds": 570, "trial_token_budget": 1000000})
        from_config = plan_turn_stages(cfg, start_monotonic=0.0)
        self.assertEqual(from_config["stages"][1]["seconds"], 68.4)
        self.assertEqual(from_config["stages"][0]["seconds"], 501.6)
        self.assertEqual(from_config["token_end"], 960000)
        self.assertEqual(from_config["stages"][0]["tokens"], 844800)
        self.assertEqual(from_config["stages"][1]["tokens"], 115200)

        from_registry = plan_turn_stages(
            cfg,
            agent_registry=_FakeRegistryShare(0.30),
            start_monotonic=0.0,
        )
        self.assertEqual(from_registry["stages"][1]["seconds"], 171.0)
        self.assertEqual(from_registry["stages"][0]["seconds"], 399.0)

    def test_parse_budget_share_edge_cases(self):
        """Frontmatter budget_share parsing accepts only open-interval (0, 1) floats."""
        self.assertIsNone(_parse_budget_share(None))
        self.assertIsNone(_parse_budget_share(""))
        self.assertIsNone(_parse_budget_share(0))
        self.assertIsNone(_parse_budget_share(1))
        self.assertIsNone(_parse_budget_share(1.5))
        self.assertIsNone(_parse_budget_share("not-a-number"))
        self.assertAlmostEqual(_parse_budget_share("0.3"), 0.3)

    def test_with_verbatim_task_injects_and_skips_correctly(self):
        """Builder/debugger objectives lead with verbatim task text unless already present or non-mutating."""
        raw = {"role": "builder", "objective": "Implement foo", "task_id": "T1"}
        task = "Return 2 not 1"
        updated = with_verbatim_task(raw, task)
        self.assertIn("## Task (verbatim)", updated["objective"])
        self.assertIn(task, updated["objective"])
        self.assertIn("## Strategist Plan", updated["objective"])

        unchanged_role = with_verbatim_task({"role": "verifier", "objective": "Audit"}, task)
        self.assertEqual(unchanged_role["objective"], "Audit")

        unchanged_empty = with_verbatim_task(raw, "")
        self.assertEqual(unchanged_empty["objective"], raw["objective"])

        already_there = with_verbatim_task({"role": "debugger", "objective": "Do %s now" % task}, task)
        self.assertEqual(already_there["objective"], "Do %s now" % task)


if __name__ == "__main__":
    unittest.main()