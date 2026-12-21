"""Unit tests for V4a Slice D/E: verifier verdict normalization and verify/repair rounds."""

import os
import subprocess
import tempfile
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.roles.contracts import validate_task_contract
from hotfix_harness.roles.specialists import (
    _extract_specialist_verdict,
    _try_parse_inline_verdict,
    normalize_verifier_verdict,
    verifier_outcome,
)
from hotfix_harness.roles.stage_clock import plan_stages
from hotfix_harness.roles.strategist import run_verify_repair_rounds


def _init_git_repo(path):
    """Initialize a minimal git repo so Tier-1 deterministic checks can run hermetically."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=path, check=True)


class _FakeVerifyGateway:
    """Plain gateway stub with scripted verifier outcomes and warm-repair prompt capture."""

    def __init__(self, cwd, config):
        self.cwd = cwd
        self.config = config
        self.work_graph = None
        self.agent_registry = None
        self.verifier_invocations = 0
        self.warm_prompt = None

    def run_ephemeral_specialist(self, contract, **kwargs):
        role = str(contract.get("role") or "").lower()
        if role == "verifier":
            self.verifier_invocations += 1
            if self.verifier_invocations == 1:
                verdict = {
                    "status": "failed",
                    "summary": "wrong output",
                    "recommended_next": "return 2 not 1",
                    "artifacts_written": [],
                    "evidence": [],
                    "uncertainties": ["wrong output"],
                }
            else:
                verdict = {
                    "status": "passed",
                    "summary": "output matches task",
                    "recommended_next": "",
                    "artifacts_written": [],
                    "evidence": ["checked app.py"],
                    "uncertainties": [],
                }
            return {
                "verdict": verdict,
                "mutated_paths": [],
                "prose_reply": verdict["summary"],
                "quarantined_text": "",
            }
        return {
            "verdict": {"status": "completed", "summary": "ok"},
            "mutated_paths": [],
            "prose_reply": "",
            "quarantined_text": "",
        }

    def continue_warm_specialist(self, warm_handle, prompt, **kwargs):
        self.warm_prompt = prompt
        return {
            "verdict": {"status": "completed", "summary": "warm repair done"},
            "mutated_paths": [],
            "prose_reply": "warm repair done",
            "quarantined_text": "",
        }

    def _emit(self, payload):
        pass


class V4aVerifierVerdictTests(unittest.TestCase):
    """Cover V4a verifier JSON normalization, partial defaults, and warm verify/repair."""

    def test_normalize_verifier_verdict_v4a_and_legacy_shapes(self):
        """V4a passed/reason/next_action maps onto status fields; legacy status dicts pass through."""
        mapped = normalize_verifier_verdict(
            {"passed": False, "reason": "bad slug", "next_action": "collapse hyphens"}
        )
        self.assertEqual(mapped["status"], "failed")
        self.assertEqual(mapped["summary"], "bad slug")
        self.assertEqual(mapped["recommended_next"], "collapse hyphens")
        self.assertEqual(mapped["uncertainties"], ["bad slug"])

        string_pass = normalize_verifier_verdict({"passed": "true", "reason": "ok", "next_action": ""})
        self.assertEqual(string_pass["status"], "passed")
        self.assertEqual(string_pass["recommended_next"], "")

        legacy = {"status": "passed", "summary": "already normalized"}
        self.assertIs(normalize_verifier_verdict(legacy), legacy)

    def test_verifier_outcome_and_inline_parse(self):
        """verifier_outcome and trailing JSON extraction stay aligned with normalize_verifier_verdict."""
        outcome = verifier_outcome({"status": "failed", "summary": "x", "recommended_next": "fix x"})
        self.assertFalse(outcome["passed"])
        self.assertEqual(outcome["reason"], "x")
        self.assertEqual(outcome["next_action"], "fix x")
        self.assertFalse(outcome["inconclusive"])

        inline = 'Reviewed diff.\n{"passed": false, "reason": "off by one", "next_action": "return 2"}'
        parsed = _try_parse_inline_verdict(inline)
        self.assertEqual(parsed["status"], "failed")
        self.assertEqual(parsed["recommended_next"], "return 2")

    def test_extract_specialist_verdict_partial_when_verifier_has_no_json(self):
        """A verifier with only prose and no fail/defect keywords must not implicitly pass."""
        mem = MEMORY()
        mem.add_msg("assistant", "I read the file and it looks reasonable.")
        contract = {
            "role": "verifier",
            "task_id": "T1",
            "objective": "audit output",
            "allowed_paths": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            verdict, thought_usage = _extract_specialist_verdict(
                ephemeral_memory=mem,
                contract=contract,
                llm=None,
                mutated_paths=[],
                contracts_written=[],
                artifact_store=None,
                cwd=tmp,
                config=DEFAULT_CONFIG,
            )
        self.assertEqual(verdict["status"], "partial")
        self.assertIsNone(thought_usage)
        inconclusive = verifier_outcome(verdict)
        self.assertTrue(inconclusive["inconclusive"])

    def test_run_verify_repair_rounds_warm_repair_then_passes_verifier(self):
        """Tier-1 passes on one .py file, failed verifier triggers warm repair, second verifier passes."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            app_path = os.path.join(tmp, "app.py")
            with open(app_path, "w", encoding="utf-8") as handle:
                handle.write("def val():\n    return 1\n")
            subprocess.run(["git", "add", "app.py"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            build_contract = validate_task_contract(
                {
                    "task_id": "T1",
                    "role": "builder",
                    "objective": "Return 2 from val()",
                    "allowed_paths": ["**"],
                }
            )
            gateway = _FakeVerifyGateway(tmp, dict(DEFAULT_CONFIG, enable_v8d_adaptive_spine=False))
            plan = plan_stages(None, [])
            warm_handle = object()

            result = run_verify_repair_rounds(
                gateway,
                build_contract,
                mutated_paths=["app.py"],
                plan=plan,
                user_task="Return 2 from val()",
                warm_handle=warm_handle,
                base_tree=None,
            )

            self.assertTrue(result["passed"])
            self.assertEqual(result["tier"], "tier2_after_repair")
            self.assertIsNotNone(gateway.warm_prompt)
            self.assertIn("wrong output", gateway.warm_prompt)
            self.assertIn("return 2 not 1", gateway.warm_prompt)


if __name__ == "__main__":
    unittest.main()