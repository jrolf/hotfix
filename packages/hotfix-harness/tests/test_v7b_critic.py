"""Unit tests for Hotfix V7b Slice S1 (Completion Critic limits and failing-probe repair routing)."""

import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.strategist import (
    _critic_synthesis_params,
    _probe_evidence_shows_failure,
    run_completion_critic,
)


def _init_git_repo(path):
    """Initialize a clean git repo with ``solution.py`` committed."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=path, check=True)
    with open(os.path.join(path, "solution.py"), "w", encoding="utf-8") as handle:
        handle.write("def double(x):\n    return x * 2\n")
    subprocess.run(["git", "add", "solution.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class _ScriptedCriticLLM:
    """Deterministic fake LLM capturing calls and returning scripted responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, tools=None, params=None, stream_fn=None):
        idx = min(len(self.calls), len(self.responses) - 1)
        self.calls.append({"messages": list(messages), "tools": tools, "params": dict(params or {})})
        return self.responses[idx]


class TestV7bSlice1Critic(unittest.TestCase):
    """Verify V7b critic token ceilings and failing-probe recovery."""

    def test_synthesis_params_and_verifier_role_ceiling(self):
        """Critic synthesis defaults to 8192 max_tokens and DEFAULT_CONFIG verifier cap is 8192."""
        self.assertEqual(DEFAULT_CONFIG["role_max_output_tokens"]["verifier"], 8192)
        self.assertEqual(_critic_synthesis_params({})["max_tokens"], 8192)

    def test_probe_evidence_shows_failure_helper(self):
        """Helper detects nonzero non-124 exit codes and tracebacks, ignoring clean/timeout runs."""
        self.assertEqual(_probe_evidence_shows_failure([]), "")
        self.assertEqual(_probe_evidence_shows_failure(["[exit_code=0]\nALL OK"]), "")
        self.assertEqual(_probe_evidence_shows_failure(["[exit_code=124]\nTimed out"]), "")
        bad_exit = "[exit_code=1]\nAssertionError: wrong"
        self.assertEqual(_probe_evidence_shows_failure(["[exit_code=0]\nfirst", bad_exit]), bad_exit)
        tb_text = "[exit_code=0]\nTraceback (most recent call last):\n  File x.py\nValueError: empty"
        self.assertEqual(_probe_evidence_shows_failure([tb_text]), tb_text)

    def test_verdictless_critic_with_failing_probe_routes_to_repair(self):
        """A critic that runs a failing probe and never emits JSON returns failed (not inconclusive)."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_repo(ws)
            with open(os.path.join(ws, "solution.py"), "w", encoding="utf-8") as handle:
                handle.write("def double(x):\n    raise ValueError('empty')\n")

            fake_llm = _ScriptedCriticLLM(
                [
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "run_checks",
                                    "arguments": '{"command": "python3 -c \\"import solution; solution.double(1)\\""}',
                                },
                            }
                        ],
                        "finish_reason": "tool_calls",
                    },
                    {"content": "still thinking without json", "tool_calls": [], "finish_reason": "length"},
                    {"content": "truncated again", "tool_calls": [], "finish_reason": "length"},
                ]
            )
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            cfg["scratch_root"] = scratch
            wg = WorkGraph(os.path.join(scratch, "wg.json"))
            gateway = AdmissionGateway(
                cwd=ws,
                config=cfg,
                work_graph=wg,
                artifact_store=ArtifactStore(os.path.join(scratch, "art")),
                llm_builder=lambda role="verifier", **_kw: (fake_llm, {"reasoning": False}),
            )
            res = run_completion_critic(
                gateway=gateway,
                build_contract={"task_id": "T1", "objective": "Implement double(x)."},
                mutated_paths=["solution.py"],
                t1_result={"passed": True, "evidence": ["syntax ok"]},
                user_task="Implement double(x).",
            )
            self.assertFalse(res["outcome"]["inconclusive"])
            self.assertFalse(res["outcome"]["passed"])
            self.assertTrue(res["outcome"]["has_behavioral_gap"])
            self.assertEqual(res["run_record"]["verdict"]["status"], "failed")
            self.assertIn("Critic probe failed before a verdict was written", res["outcome"]["reason"])

    def test_verdictless_critic_with_clean_probe_stays_inconclusive(self):
        """A critic whose probe exited 0 and emitted no JSON remains inconclusive."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_repo(ws)
            with open(os.path.join(ws, "solution.py"), "w", encoding="utf-8") as handle:
                handle.write("def double(x):\n    return x * 2\n")

            fake_llm = _ScriptedCriticLLM(
                [
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "run_checks",
                                    "arguments": '{"command": "python3 -c \\"import solution; assert solution.double(2) == 4\\""}',
                                },
                            }
                        ],
                        "finish_reason": "tool_calls",
                    },
                    {"content": "no json", "tool_calls": [], "finish_reason": "length"},
                    {"content": "still no json", "tool_calls": [], "finish_reason": "length"},
                ]
            )
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            cfg["scratch_root"] = scratch
            wg = WorkGraph(os.path.join(scratch, "wg.json"))
            gateway = AdmissionGateway(
                cwd=ws,
                config=cfg,
                work_graph=wg,
                artifact_store=ArtifactStore(os.path.join(scratch, "art")),
                llm_builder=lambda role="verifier", **_kw: (fake_llm, {"reasoning": False}),
            )
            res = run_completion_critic(
                gateway=gateway,
                build_contract={"task_id": "T1", "objective": "Implement double(x)."},
                mutated_paths=["solution.py"],
                t1_result={"passed": True, "evidence": ["syntax ok"]},
                user_task="Implement double(x).",
            )
            self.assertTrue(res["outcome"]["inconclusive"])
            self.assertFalse(res["outcome"]["passed"])
            self.assertEqual(res["run_record"]["verdict"]["status"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
