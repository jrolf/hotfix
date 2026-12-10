"""V5d seam tests: handoffs, ladder, acceptance-author profile, and spill."""

import json
import os
import tempfile
import unittest

from hotfix_harness.config import eval_enforced
from hotfix_harness.roles.contracts import validate_and_cap_verdict, validate_task_contract
from hotfix_harness.roles.handoffs import (
    acceptance_author_enabled,
    enrich_handoff,
    infer_verification_level,
    load_ledger,
    persist_handoff,
    spill_long_text,
    synthesize_failure_handoff,
)


class TestV5dSeams(unittest.TestCase):
    def test_verdict_gains_handoff_fields_when_the_model_omits_them(self):
        verdict = validate_and_cap_verdict({
            "status": "completed",
            "summary": "Edited calc.py and ran the unit check.",
            "artifacts_written": [],
            "evidence": ["calc.py:1-4"],
            "uncertainties": [],
            "recommended_next": "",
        })
        self.assertEqual(verdict["handoff_status"], "success")
        self.assertTrue(verdict["what_changed_or_found"])
        self.assertEqual(verdict["notes_concerns_deviations"], "(none)")

    def test_contract_keeps_verify_recipe(self):
        contract = validate_task_contract({
            "task_id": "B1",
            "role": "builder",
            "objective": "Change RATE.",
            "verify_recipe": "Automated: python -m unittest test_rate",
        })
        self.assertIn("unittest", contract["verify_recipe"])

    def test_ladder_separates_blocked_from_failed(self):
        failed = infer_verification_level({"passed": False, "inconclusive": False})
        blocked = infer_verification_level({"passed": False}, env_blocked=True)
        green = infer_verification_level(
            {"passed": True},
            acceptance_probe={"ran": True, "passed": True},
        )
        self.assertEqual(failed, "verifier_failed")
        self.assertEqual(blocked, "verifier_blocked")
        self.assertEqual(green, "behavior_verified")

    def test_acceptance_author_profile_split(self):
        self.assertFalse(acceptance_author_enabled({"eval_enforcement": True, "profile": "eval"}, eval_enforced))
        self.assertTrue(acceptance_author_enabled(
            {"eval_enforcement": True, "profile": "eval", "enable_acceptance_author": True},
            eval_enforced,
        ))
        self.assertTrue(acceptance_author_enabled({"profile": "interactive", "enable_acceptance_author": False}, eval_enforced))
        self.assertFalse(acceptance_author_enabled(
            {"profile": "interactive", "disable_acceptance_author": True},
            eval_enforced,
        ))

    def test_ledger_and_synthetic_failure(self):
        scratch = tempfile.mkdtemp(prefix="v5d-handoff-")
        failure = synthesize_failure_handoff("scout", "no-handoff", "Scout stopped on a tool turn.")
        path = persist_handoff(failure, cwd=scratch, scratch_root=scratch, stage="scout")
        self.assertTrue(os.path.isfile(path))
        rows = load_ledger(scratch, scratch_root=scratch)
        self.assertEqual(rows[-1]["verification_level"], "inconclusive")
        self.assertIn("no-handoff", rows[-1]["evidence"][0])

    def test_spill_writes_a_pointer(self):
        folder = tempfile.mkdtemp(prefix="v5d-spill-")
        body = "x" * 50
        short = spill_long_text(body, folder, limit_chars=80)
        self.assertEqual(short, body)
        long_body = "y" * 200
        pointer = spill_long_text(long_body, folder, stem="obs", limit_chars=80)
        self.assertIn("spilled", pointer)
        self.assertTrue(os.path.isfile(os.path.join(folder, "obs.txt")))

    def test_finalize_tool_output_spills_when_scratch_is_set(self):
        from hotfix_harness.config import DEFAULT_CONFIG
        from hotfix_harness.tools.common import finalize_tool_output
        scratch = tempfile.mkdtemp(prefix="v5d-tool-spill-")
        cfg = dict(DEFAULT_CONFIG)
        cfg["long_result_spill_chars"] = 40
        text = "z" * 120
        shown = finalize_tool_output(
            "bash_scoped",
            text,
            {"scratch_root": scratch, "config": cfg},
        )
        self.assertIn("spills", shown)
        self.assertTrue(os.path.isdir(os.path.join(scratch, "spills")))

    def test_enrich_keeps_brief_feedback(self):
        handoff = enrich_handoff({
            "status": "partial",
            "summary": "Lease was too narrow.",
            "brief_feedback": "The scout map missed the caller.",
        })
        self.assertIn("caller", handoff["brief_feedback"])
        dumped = json.dumps(handoff)
        self.assertIn("handoff_status", dumped)
