"""Slice 2 unit tests for Hotfix V5c Completion Critic repairs:

  1. Critic prompt states exact Workspace Root (`cwd`) and Private Scratch Directory (`$TMPDIR`).
  2. `run_checks` allows temporary file writes and cleanup under `/tmp` / `$TMPDIR` while still
     rejecting workspace file mutations and git history commands.
  3. Guaranteed JSON verdict: when Turn 1 runs `run_checks` or emits non-JSON prose, the final
     synthesis call executes with `tools=None` and minimal reasoning (`effort: 'low'`), and a
     missing verdict is labeled `"inconclusive"` (never `"partial"`).
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.strategist import run_completion_critic
from hotfix_harness.tools.bash_scoped import _is_forbidden_verifier_command, make_run_checks_tool


def _init_git_repo(path):
    """Initialize a clean git repo with `solution.py` committed."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=path, check=True)
    with open(os.path.join(path, "solution.py"), "w", encoding="utf-8") as handle:
        handle.write("def double(x):\n    return x * 2\n")
    subprocess.run(["git", "add", "solution.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class _ScriptedCriticLLM:
    """Deterministic fake LLM capturing messages, tools, and call params per critic turn."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, tools=None, params=None, stream_fn=None):
        idx = min(len(self.calls), len(self.responses) - 1)
        self.calls.append({"messages": list(messages), "tools": tools, "params": dict(params or {})})
        return self.responses[idx]


class TestV5cSlice2CriticRepairs(unittest.TestCase):
    """Verify critic workspace location clarity, scratch probe writes, and guaranteed JSON verdicts."""

    def test_run_checks_allows_tmp_scratch_writes_and_cleanup_but_blocks_workspace_rm(self):
        """`run_checks` permits `/tmp` probe files and `rm -f /tmp/...` while blocking workspace `rm` / `git reset`."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_repo(ws)
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            ctx = {"cwd": ws, "scratch_root": scratch, "config": cfg}
            rc_tool = make_run_checks_tool(ctx)

            # Probe writing a temp script to /tmp and cleaning it up with `rm -f /tmp/...` succeeds!
            probe_cmd = (
                "cat << 'EOF' > /tmp/critic_probe.py\n"
                "from solution import double\n"
                "assert double(21) == 42\n"
                "print('PROBE_OK')\n"
                "EOF\n"
                "python3 /tmp/critic_probe.py && rm -f /tmp/critic_probe.py"
            )
            out = rc_tool.fn(command=probe_cmd)
            self.assertIn("[exit_code=0]", out)
            self.assertIn("PROBE_OK", out)

            # Workspace `rm` and `git reset` remain strictly forbidden!
            self.assertTrue(_is_forbidden_verifier_command("rm -rf solution.py", scratch_dir=scratch))
            self.assertTrue(_is_forbidden_verifier_command("git reset --hard HEAD", scratch_dir=scratch))
            err_out = rc_tool.fn(command="rm -f solution.py")
            self.assertIn("forbids mutating", err_out)

    def test_critic_prompt_includes_cwd_and_guarantees_low_reasoning_json_synthesis(self):
        """Critic receives exact `cwd`, runs `run_checks` there, and uses low-reasoning `tools=None` synthesis."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_repo(ws)
            with open(os.path.join(ws, "solution.py"), "w", encoding="utf-8") as handle:
                handle.write("def double(x):\n    return x * 2\n")

            fake_llm = _ScriptedCriticLLM(
                [
                    # Turn 1: critic runs `run_checks` in relative cwd + writes `/tmp/p.py`
                    {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "chk1",
                                "name": "run_checks",
                                "arguments": {
                                    "command": "python3 -c 'import os, solution; open(\"/tmp/p.txt\",\"w\").write(os.getcwd()); print(solution.double(5))'"
                                },
                            }
                        ],
                    },
                    # Turn 2 inside MMUAgent: simulate prose truncation without JSON `{...}`
                    {
                        "content": "Let me analyze the probe output carefully before deciding...",
                        "tool_calls": [],
                    },
                    # Final guaranteed synthesis call (`tools=None`, `reasoning={'effort': 'low'}`)
                    {
                        "content": json.dumps(
                            {
                                "passed": True,
                                "status": "passed",
                                "missing_callers": [],
                                "spec_deviations": [],
                                "scratch_files": [],
                                "reason": "Probe returned 10 cleanly.",
                                "next_action": "",
                            }
                        ),
                        "tool_calls": [],
                    },
                ]
            )

            events = []
            cfg = load_config(
                cwd=ws,
                overrides={"bare": True, "profile": "eval", "eval_enforcement": True, "scratch_root": scratch},
            )
            wg = WorkGraph(ws, path=os.path.join(scratch, "work_graph.json"))
            model_spec = {
                "provider": "openrouter",
                "model": "qwen/qwen4-35b-a3b",
                "base_url": "https://openrouter.ai/api/v1",
                "reasoning": True,
                "max_tokens": 8192,
            }
            gw = AdmissionGateway(
                cwd=ws,
                config=cfg,
                llm_builder=lambda role=None: (fake_llm, model_spec),
                artifact_store=ArtifactStore(os.path.join(scratch, ".tfc")),
                work_graph=wg,
                emit_event=events.append,
            )
            res = run_completion_critic(
                gateway=gw,
                build_contract={"task_id": "T1", "objective": "Implement double(x)"},
                mutated_paths=["solution.py"],
                t1_result={"passed": True, "evidence": ["solution.py: ast.parse ok"]},
                user_task="Implement double(x) returning 2*x.",
            )

            self.assertTrue(res["outcome"]["passed"])
            self.assertFalse(res["outcome"]["inconclusive"])
            # First call prompt explicitly names `ws` and `scratch`.
            first_user_text = fake_llm.calls[0]["messages"][1]["content"]
            self.assertIn(ws, first_user_text)
            self.assertIn(scratch, first_user_text)
            # Final synthesis call had tools=None and low reasoning effort!
            synth_call = fake_llm.calls[-1]
            self.assertIsNone(synth_call["tools"])
            self.assertEqual(synth_call["params"].get("reasoning"), {"effort": "low"})

    def test_missing_verdict_is_marked_inconclusive_never_partial(self):
        """If even the synthesis call fails to emit JSON, status is `inconclusive` (not `partial`)."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_repo(ws)
            fake_llm = _ScriptedCriticLLM(
                [
                    {"content": "Non-JSON response 1", "tool_calls": []},
                    {"content": "Still non-JSON response 2", "tool_calls": []},
                ]
            )
            events = []
            cfg = load_config(
                cwd=ws,
                overrides={
                    "bare": True,
                    "profile": "eval",
                    "eval_enforcement": True,
                    "enable_executable_critic": False,
                    "scratch_root": scratch,
                },
            )
            wg = WorkGraph(ws, path=os.path.join(scratch, "work_graph.json"))
            gw = AdmissionGateway(
                cwd=ws,
                config=cfg,
                llm_builder=lambda role=None: (fake_llm, {"provider": "openrouter", "reasoning": True}),
                artifact_store=ArtifactStore(os.path.join(scratch, ".tfc")),
                work_graph=wg,
                emit_event=events.append,
            )
            res = run_completion_critic(
                gateway=gw,
                build_contract={"task_id": "T1", "objective": "Implement double(x)"},
                mutated_paths=["solution.py"],
                t1_result={"passed": True, "evidence": ["ok"]},
                user_task="Implement double(x).",
            )
            self.assertTrue(res["outcome"]["inconclusive"])
            self.assertEqual(res["run_record"]["verdict"]["status"], "inconclusive")
            gate = next(e for e in events if e.get("type") == "hotfix_verifier_gate")
            self.assertEqual(gate["status"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
