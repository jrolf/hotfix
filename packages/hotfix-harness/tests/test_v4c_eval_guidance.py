"""Unit tests for V4c Slice C: contract-aware builder and verifier guidance.

The guidance is appended to specialist contract objectives only under ``eval_enforcement`` in an
eval profile. The strategist wiring is checked through ``run_verified_build_workflow``'s helpers:
the build contract gains the checkpoint, and the verifier contract gains probes but not the
builder-only checkpoint.
"""

import unittest

from hotfix_harness.roles.eval_guidance import (
    CONTRACT_CHECKPOINT_TEXT,
    VERIFIER_PROBES_TEXT,
    with_contract_checkpoint,
    with_verifier_probes,
)
from hotfix_harness.roles.strategist import _make_clean_room_verifier_contract, with_verbatim_task

EVAL_ON = {"eval_enforcement": True, "profile": "eval"}


def _builder_contract():
    return {
        "task_id": "T1",
        "role": "builder",
        "objective": "Implement f",
        "non_goals": [],
        "locked_contracts": [],
        "evidence_pointers": [],
        "allowed_paths": ["**"],
        "acceptance_checks": [],
    }


class ContractCheckpointTests(unittest.TestCase):
    def test_builder_and_debugger_get_the_checkpoint_after_the_task(self):
        for role in ("builder", "debugger"):
            contract = dict(_builder_contract(), role=role)
            guided = with_contract_checkpoint(with_verbatim_task(contract, "Do the thing"), EVAL_ON)
            self.assertTrue(guided["objective"].startswith("## Task (verbatim)\nDo the thing"))
            self.assertIn(CONTRACT_CHECKPOINT_TEXT, guided["objective"])

    def test_other_roles_and_repeat_calls_are_unchanged(self):
        scout = dict(_builder_contract(), role="scout")
        self.assertEqual(with_contract_checkpoint(scout, EVAL_ON), scout)
        once = with_contract_checkpoint(_builder_contract(), EVAL_ON)
        self.assertEqual(with_contract_checkpoint(once, EVAL_ON)["objective"].count("Contract Checkpoint"), 1)

    def test_not_applied_without_enforcement_or_in_interactive_sessions(self):
        base = _builder_contract()
        self.assertEqual(with_contract_checkpoint(base, {"profile": "eval"}), base)
        self.assertEqual(with_contract_checkpoint(base, {"eval_enforcement": True, "profile": "interactive"}), base)


class VerifierProbesTests(unittest.TestCase):
    def test_verifier_gets_probes_but_not_the_builder_checkpoint(self):
        build = with_contract_checkpoint(_builder_contract(), EVAL_ON)
        verifier = _make_clean_room_verifier_contract(build, mutated_paths=["solution.py"])
        guided = with_verifier_probes(verifier, EVAL_ON)
        self.assertIn(VERIFIER_PROBES_TEXT, guided["objective"])
        self.assertNotIn("Contract Checkpoint", guided["objective"])
        self.assertIn("Implement f", guided["objective"])

    def test_not_applied_without_enforcement(self):
        verifier = _make_clean_room_verifier_contract(_builder_contract())
        self.assertEqual(with_verifier_probes(verifier, {"profile": "eval"}), verifier)
        interactive = {"eval_enforcement": True, "profile": "interactive"}
        self.assertEqual(with_verifier_probes(verifier, interactive), verifier)


if __name__ == "__main__":
    unittest.main()
