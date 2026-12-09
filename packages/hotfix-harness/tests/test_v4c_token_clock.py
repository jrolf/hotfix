"""Unit tests for V4c Slice D: the token axis of the Stage Clock."""

import unittest

from hotfix_harness.config import token_budget_exhausted, trial_tokens_used
from hotfix_harness.roles.phase_governor import evaluate_phase_governor


def _cfg(total, **extra):
    cfg = {
        "eval_enforcement": True,
        "profile": "eval",
        "trial_token_budget": 900000,
        "trial_token_ledger": {"total": total},
    }
    cfg.update(extra)
    return cfg


class TokenClockTests(unittest.TestCase):
    def test_budget_exhausted_only_past_the_finish_ratio(self):
        # Default token_finish_ratio in V5 is 0.96 -> 864000 on 900000 trial_token_budget.
        self.assertFalse(token_budget_exhausted(_cfg(850000)))
        self.assertTrue(token_budget_exhausted(_cfg(865000)))
        # Per-stage token limit clips build stage before overall ceiling so verify keeps 12%.
        self.assertTrue(token_budget_exhausted(_cfg(765000), stage_token_limit=760000))
        self.assertFalse(token_budget_exhausted(_cfg(750000), stage_token_limit=760000))

    def test_ratio_is_configurable(self):
        self.assertTrue(token_budget_exhausted(_cfg(500000, token_finish_ratio=0.5)))

    def test_inert_without_enforcement_budget_or_ledger(self):
        self.assertFalse(token_budget_exhausted(_cfg(10**9, profile="interactive")))
        self.assertFalse(token_budget_exhausted(_cfg(10**9, eval_enforcement=False)))
        self.assertFalse(token_budget_exhausted(_cfg(10**9, trial_token_budget=None)))
        cfg = _cfg(10**9)
        del cfg["trial_token_ledger"]
        self.assertFalse(token_budget_exhausted(cfg))

    def test_ledger_total_beats_a_smaller_per_agent_total(self):
        self.assertEqual(trial_tokens_used(_cfg(700000), own_total=50000), 700000)
        self.assertEqual(trial_tokens_used(_cfg(1000), own_total=50000), 50000)

    def test_governor_sees_trial_wide_tokens_through_the_state(self):
        state = {"turn": 2, "elapsed_s": 5.0, "total_tokens": 600000, "mutated_files": 0, "emitted_cues": []}
        decision = evaluate_phase_governor(state, _cfg(0, trial_wall_budget_seconds=570))
        self.assertTrue(decision, "token pressure of 0.67 with no draft should fire a draft cue")


if __name__ == "__main__":
    unittest.main()
