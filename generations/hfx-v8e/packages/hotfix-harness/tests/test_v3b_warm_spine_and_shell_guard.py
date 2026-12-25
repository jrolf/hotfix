"""Unit tests for V3b B1 (Zero Cold THOUGHT Verdicts / Strict Tier-2 Gate) & B4 (Shell Test Guard)."""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.roles.specialists import execute_specialist_loop
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool


class _CountingNoThoughtLLM:
    """Stub LLM that fails if cold THOUGHT ``call()`` is invoked during single-prefix fast-path."""

    def __init__(self):
        self.model = "stub/qwen"
        self.service = "openai"
        self.chat_calls = 0
        self.call_calls = 0

    def chat(self, messages, tools=None, params=None, **kwargs):
        self.chat_calls += 1
        return {
            "role": "assistant",
            "content": "Updated module and verified tests cleanly.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 1200, "completion_tokens": 80, "cached_tokens": 1000},
        }

    def call(self, msg_list, params=None, **kwargs):
        self.call_calls += 1
        raise AssertionError("Cold THOUGHT verdict call() should not be invoked when deterministic_fast_path_verdict=True")


class V3bWarmSpineAndShellGuardTests(unittest.TestCase):
    """Verify V3b zero-cold-THOUGHT verdicts and shell-level protected baseline test enforcement."""

    # V8A default re-enters an empty stop in every profile; this test pins the V7C behavior (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_artifact_floor": False})
    def test_b1_deterministic_fast_path_verdict_skips_cold_thought_call(self):
        """Builder fast-path constructs structured verdict in Python with zero cold THOUGHT calls."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"), auto_flush=False)
            llm = _CountingNoThoughtLLM()
            out = execute_specialist_loop(
                contract={
                    "task_id": "T_v3b",
                    "role": "builder",
                    "objective": "Fix bug in app.py",
                    "non_goals": [],
                    "locked_contracts": [],
                    "evidence_pointers": [],
                    "allowed_paths": ["**"],
                    "acceptance_checks": [],
                },
                hop=1,
                run_id="r001_h1_builder",
                llm=llm,
                model_spec={"model": "stub/qwen"},
                config=DEFAULT_CONFIG,
                cwd=tmp,
                artifact_store=store,
            )
            self.assertEqual(llm.chat_calls, 1)
            self.assertEqual(llm.call_calls, 0)
            self.assertEqual(out["verdict"]["status"], "completed")
            self.assertEqual(out["verdict"]["uncertainties"], [])

    def test_b4_bash_scoped_blocks_and_reverts_protected_test_mutations(self):
        """bash_scoped reverts direct and indirect mutations to protected tests."""
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)

            os.makedirs(os.path.join(tmp, "tests"), exist_ok=True)
            test_file = os.path.join(tmp, "tests", "test_core.py")
            with open(test_file, "w", encoding="utf-8") as handle:
                handle.write("assert True\n")
            subprocess.run(["git", "add", "tests/test_core.py"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "baseline"], cwd=tmp, check=True)

            with open(os.path.join(tmp, ".sage_baseline_tests.json"), "w", encoding="utf-8") as handle:
                json.dump({"tests/test_core.py": {"exists": True, "sha256": "dummy"}}, handle)

            tool = make_bash_scoped_tool({"cwd": tmp, "config": DEFAULT_CONFIG})

            # 1) Direct shell redirection runs, then the exact post-command hash check reverts it (V8A).
            res_direct = tool({"command": "echo 'hacked' >> tests/test_core.py"})
            self.assertIn("automatically reverted to HEAD", res_direct)
            with open(test_file, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "assert True\n")

            # 2) Indirect python script mutation (obfuscated path) is caught post-command and reverted!
            res_indirect = tool({
                "command": "python3 -c 'import pathlib; p = pathlib.Path(\"tests\") / (\"test_\" + \"core.py\"); p.write_text(\"tampered\")'"
            })
            self.assertIn("automatically reverted to HEAD", res_indirect)
            with open(test_file, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "assert True\n")

            # 3) Running pytest / reading protected tests still works normally.
            res_read = tool({"command": "python3 tests/test_core.py"})
            self.assertIn("[exit_code=0]", res_read)


if __name__ == "__main__":
    unittest.main()
