"""Slice 4 exit tests: Tool-deprived Hop 0 Strategist, WorkGraph, and Fresh-Verifier Gate."""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.roles.strategist import StrategistSession


class MultiFileRefactorReplayLLM:
    """Deterministic multi-role LLM driving:
    1) Strategist -> parallel Scouts -> Builder (deliberate bug!) -> premature stop attempt!
    2) Root Completion Gate blocks stop -> Strategist spawns Fresh Verifier (fails!) -> Debugger (fixes!) -> Fresh Verifier (passes!).
    """

    service = "openai"
    model = "scripted-v2-orchestrator"

    def __init__(self):
        self.counts = {}
        self.verifier_histories = []

    def chat(self, messages, tools=None, params=None, **kwargs):
        sys_txt = (messages[0]["content"] if messages else "").lower()
        role = "strategist"
        for cand in ("scout", "researcher", "architect", "builder", "debugger", "verifier"):
            if ("**%s**" % cand) in sys_txt:
                role = cand
                break

        idx = self.counts.get(role, 0)
        self.counts[role] = idx + 1

        if role == "strategist":
            return self._strategist_step(idx, messages)
        if role == "scout":
            return {
                "role": "assistant",
                "content": "Mapped math_ops.py:1-4 and caller.py:1-4.",
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 300, "completion_tokens": 30, "cached_tokens": 220},
            }
        if role == "builder" and idx == 0:
            # Deliberately introduce a buggy constant (+ 999) so the fresh Verifier catches it!
            return {
                "role": "assistant",
                "content": "BUILDER_PRIVATE_RATIONALIZATION_TOKEN: skipping caller check for speed.",
                "tool_calls": [{
                    "id": "b_edit_1",
                    "name": "edit",
                    "arguments": {
                        "path": "math_ops.py",
                        "edits": [{"oldText": "return a + b", "newText": "return a + b + 999"}],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 350, "completion_tokens": 40},
            }
        if role == "verifier":
            self.verifier_histories.append(json.dumps(messages))
            # Run unit tests via run_checks on even call of each verifier instance.
            has_tool_output = any(m.get("role") == "tool" for m in messages)
            if not has_tool_output:
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "v_chk_%d" % idx,
                        "name": "run_checks",
                        "arguments": {"command": "python3 -m unittest test_math.py"},
                    }],
                    "finish_reason": "tool_calls",
                    "usage": {"prompt_tokens": 320, "completion_tokens": 25},
                }
            last_tool = [m["content"] for m in messages if m.get("role") == "tool"][-1]
            passed = "[exit_code=0]" in last_tool
            return {
                "role": "assistant",
                "content": json.dumps({
                    "status": "passed" if passed else "failed",
                    "summary": "All unit checks passed." if passed else "test_math failed: math_ops.py adds +999.",
                    "artifacts_written": [],
                    "evidence": [last_tool[:160]],
                    "locked_micro_decisions": [],
                    "uncertainties": [] if passed else ["math_ops.py:2 returns a + b + 999 instead of a * b"],
                    "recommended_next": "Done" if passed else "Fix math_ops.py:2 to return a * b",
                }),
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 380, "completion_tokens": 50},
            }
        if role == "debugger" and idx == 0:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "d_fix_1",
                    "name": "edit",
                    "arguments": {
                        "path": "math_ops.py",
                        "edits": [{"oldText": "return a + b + 999", "newText": "return a * b"}],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 360, "completion_tokens": 35},
            }

        return {
            "role": "assistant",
            "content": "Step completed.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 250, "completion_tokens": 20},
        }

    def _strategist_step(self, idx, messages):
        if idx == 0:
            # 1) Parallel scout fan-out via Mode A DELEGATE.dispatch_many.
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "s_scouts",
                    "name": "delegate_task",
                    "arguments": {
                        "concurrency": "parallel",
                        "assignments": [
                            {"task_id": "S1", "role": "scout", "objective": "Inspect math_ops.py"},
                            {"task_id": "S2", "role": "scout", "objective": "Inspect test_math.py"},
                        ],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 450, "completion_tokens": 60, "cached_tokens": 320},
            }
        if idx == 1:
            # 2) Dispatch builder WITHOUT verifier, then try to stop early on idx == 2!
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "s_build",
                    "name": "delegate_task",
                    "arguments": {
                        "assignments": [{
                            "task_id": "T_mul",
                            "role": "builder",
                            "objective": "Change compute(a, b) in math_ops.py to multiply a * b",
                            "allowed_paths": ["math_ops.py"],
                            "acceptance_checks": ["python3 -m unittest test_math.py"],
                        }],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 520, "completion_tokens": 55, "cached_tokens": 380},
            }
        if idx == 2:
            # Premature completion attempt -> MUST be blocked by Deterministic Root Completion Gate!
            return {
                "role": "assistant",
                "content": "All done! Updated math_ops.py.",
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 560, "completion_tokens": 20, "cached_tokens": 420},
            }
        if idx == 3:
            # Gate blocked stop! Now Strategist dispatches fresh verifier (which will catch +999).
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "s_ver_1",
                    "name": "delegate_task",
                    "arguments": {
                        "assignments": [{
                            "task_id": "T_mul",
                            "role": "verifier",
                            "objective": "Verify math_ops.py compute(a, b) == a * b",
                            "acceptance_checks": ["python3 -m unittest test_math.py"],
                        }],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 620, "completion_tokens": 50, "cached_tokens": 450},
            }
        if idx == 4:
            # Verifier failed -> Strategist dispatches debugger!
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "s_dbg_1",
                    "name": "delegate_task",
                    "arguments": {
                        "assignments": [{
                            "task_id": "T_mul",
                            "role": "debugger",
                            "objective": "Fix math_ops.py to return a * b",
                            "allowed_paths": ["math_ops.py"],
                        }],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 690, "completion_tokens": 50, "cached_tokens": 500},
            }
        if idx == 5:
            # Re-verify with fresh Verifier after debugger!
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "s_ver_2",
                    "name": "delegate_task",
                    "arguments": {
                        "assignments": [{
                            "task_id": "T_mul",
                            "role": "verifier",
                            "objective": "Re-verify math_ops.py compute(a, b) == a * b",
                            "acceptance_checks": ["python3 -m unittest test_math.py"],
                        }],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 760, "completion_tokens": 50, "cached_tokens": 550},
            }
        return {
            "role": "assistant",
            "content": "Verified and completed: math_ops.py:2 now multiplies a * b and test_math.py passes.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 820, "completion_tokens": 30, "cached_tokens": 610},
        }

    def call(self, msgs, params=None, **kwargs):
        """Echo a verdict the transcript already stated, which is what the close reads."""
        raw = ""
        if isinstance(msgs, list):
            for msg in reversed(msgs):
                raw += "\n" + str(msg.get("content") if isinstance(msg, dict) else msg)
        start = raw.rfind("{")
        while start >= 0:
            depth = 0
            end = None
            for index in range(start, len(raw)):
                char = raw[index]
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        end = index + 1
                        break
            if end:
                try:
                    parsed = json.loads(raw[start:end])
                except Exception:
                    parsed = None
                if isinstance(parsed, dict) and ("passed" in parsed or "status" in parsed):
                    return [json.dumps(parsed)]
            start = raw.rfind("{", 0, start)
        return [json.dumps({
            "status": "completed",
            "summary": "Completed specialist step cleanly.",
            "artifacts_written": [],
            "evidence": [],
            "locked_micro_decisions": [],
            "uncertainties": [],
            "recommended_next": "",
        })]


class Slice4StrategistAndGraphTests(unittest.TestCase):
    """Verify Slice 4 exit criteria from 06-package-blueprint-roadmap."""

    def test_thin_strategist_5_tools_completion_gate_zero_cot_leak_and_undo(self):
        """Strategist holds ONLY 5 tools, blocks unverified build, catches bug via fresh verifier, and supports undo."""
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)

            with open(os.path.join(tmp, "math_ops.py"), "w", encoding="utf-8") as h:
                h.write("def compute(a, b):\n    return a + b\n")
            with open(os.path.join(tmp, "test_math.py"), "w", encoding="utf-8") as h:
                h.write(
                    "import unittest\nfrom math_ops import compute\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_mul(self):\n        self.assertEqual(compute(6, 7), 42)\n"
                )
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            llm = MultiFileRefactorReplayLLM()
            events = []
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                config={"enable_fast_path": False, "enable_phase_decide": False},
                emit_event=events.append,
            )

            out = sess.run_turn("Update compute(a, b) in math_ops.py to multiply a * b so test_math.py passes.")

            # 1) Thin Strategist strictly holds the 5 control tools (zero file/bash/edit tools).
            self.assertEqual(
                sorted(out["strategist_tools"]),
                ["ask_user", "delegate_task", "inspect_artifact_meta", "propose_capability", "update_work_graph"],
            )
            # 2) Completion gate intercepted premature idx==2 stop, ran verifier -> debugger -> verifier, and settled verified!
            self.assertEqual(out["unverified_tasks"], [])
            with open(os.path.join(tmp, "math_ops.py"), encoding="utf-8") as mf:
                self.assertIn("return a * b", mf.read())
            self.assertEqual(
                out["metrics"]["roles_invoked"],
                ["scout", "scout", "builder", "verifier", "debugger", "verifier"],
            )
            self.assertTrue(out["metrics"]["cap_compliant"])
            self.assertLess(sess.strategist_stats["peak_tokens"], 8000)

            # 3) Fresh Verifier received ZERO producer chain-of-thought ('BUILDER_PRIVATE_RATIONALIZATION_TOKEN').
            self.assertTrue(llm.verifier_histories)
            for v_hist in llm.verifier_histories:
                self.assertNotIn("BUILDER_PRIVATE_RATIONALIZATION_TOKEN", v_hist)

            # 4) WorkGraph persisted atomically and supports per-task undo back to pre-mutation git tree!
            self.assertTrue(os.path.isfile(os.path.join(tmp, ".tfc", "work_graph.json")))
            undo_res = sess.work_graph.undo_task("T_mul")
            self.assertTrue(undo_res["ok"])
            with open(os.path.join(tmp, "math_ops.py"), encoding="utf-8") as mf2:
                self.assertIn("return a + b", mf2.read())


if __name__ == "__main__":
    unittest.main()
