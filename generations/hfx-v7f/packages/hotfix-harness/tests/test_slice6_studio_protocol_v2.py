"""Slice 6 exit tests (TFC V2 side): Studio Protocol v2 Layer 1 + Layer 2 JSONL RPC bridge."""

import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest

from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.rpc.rpc_server import StudioRPCServer


class StudioReplayLLM:
    """Deterministic LLM driving Strategist -> Builder -> Verifier for Studio Protocol v2 testing."""

    service = "openai"
    model = "studio-v2-replay"

    def __init__(self):
        self.step = 0

    def chat(self, messages, tools=None, **kwargs):
        sys_txt = (messages[0]["content"] if messages else "").lower()
        if "**builder**" in sys_txt:
            has_tool = any(m.get("role") == "tool" for m in messages)
            if not has_tool:
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "b1",
                        "name": "edit",
                        "arguments": {
                            "path": "hello.py",
                            "edits": [{"oldText": "X = 1", "newText": "X = 2"}],
                        },
                    }],
                    "finish_reason": "tool_calls",
                    "usage": {"prompt_tokens": 220, "completion_tokens": 25},
                }
            return {
                "role": "assistant",
                "content": json.dumps({
                    "status": "completed",
                    "summary": "Updated X = 2 in hello.py:1.",
                    "artifacts_written": ["hello.py"],
                    "evidence": ["hello.py:1"],
                    "locked_micro_decisions": [],
                    "uncertainties": [],
                    "recommended_next": "Verify",
                }),
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 240, "completion_tokens": 30},
            }
        if "**verifier**" in sys_txt:
            return {
                "role": "assistant",
                "content": json.dumps({
                    "status": "passed",
                    "summary": "Verified X = 2.",
                    "artifacts_written": [],
                    "evidence": ["git_diff clean"],
                    "locked_micro_decisions": [],
                    "uncertainties": [],
                    "recommended_next": "Done",
                }),
                "tool_calls": [],
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 210, "completion_tokens": 25},
            }

        self.step += 1
        if self.step == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "s_wf",
                    "name": "delegate_task",
                    "arguments": {
                        "verified_workflow": True,
                        "assignments": [{
                            "task_id": "T_hello",
                            "role": "builder",
                            "objective": "Set X = 2 in hello.py",
                            "allowed_paths": ["hello.py"],
                        }],
                    },
                }],
                "finish_reason": "tool_calls",
                "usage": {"prompt_tokens": 310, "completion_tokens": 40, "cached_tokens": 200},
            }
        return {
            "role": "assistant",
            "content": "Updated and verified hello.py (X = 2).",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 390, "completion_tokens": 20, "cached_tokens": 280},
        }


class Slice6StudioProtocolV2Tests(unittest.TestCase):
    """Verify Layer 1 Pi compatibility + all 5 Layer 2 Studio v2 RPC commands and events."""

    def test_studio_rpc_v2_events_trace_artifact_config_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)
            with open(os.path.join(tmp, "hello.py"), "w", encoding="utf-8") as h:
                h.write("X = 1\n")
            subprocess.run(["git", "add", "hello.py"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            out_buf = io.StringIO()
            llm = StudioReplayLLM()
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (llm, {"provider": "ai-server-01", "model": "default", "name": "Local", "cost": {}}),
                # V7f: the scripted replay models the V7A event stream, so the behavior contract stays off.
                config={"enable_fast_path": False, "enable_behavior_contract": False},
                cancel_event=threading.Event(),
                stream_events=True,
            )
            art = sess.artifact_store.put("line1\nline2\nline3\n", kind="log", summary="test log")
            rpc = StudioRPCServer(session=sess, out_stream=out_buf, session_name="demo-v2")

            rpc.handle_command({"id": "r1", "type": "get_state"})
            rpc.handle_command({"id": "r2", "type": "prompt", "message": "Set X = 2 in hello.py"})

            deadline = time.time() + 8.0
            while time.time() < deadline:
                if '"type":"agent_settled"' in out_buf.getvalue():
                    break
                time.sleep(0.03)

            rpc.handle_command({"id": "r3", "type": "get_work_graph"})
            run_id = sess.gateway.completed_runs[0]["run_id"]
            rpc.handle_command({"id": "r4", "type": "get_specialist_trace", "run_id": run_id})
            rpc.handle_command({"id": "r5", "type": "get_artifact", "artifact_id": art["artifact_id"]})
            rpc.handle_command({"id": "r6", "type": "update_config", "patch": {"per_agent_context_cap_tokens": 32000}})
            rpc.handle_command({"id": "r7", "type": "undo_task", "task_id": "T_hello"})
            # Verify trace jail blocks tampered out-of-jail trace_path values.
            sess.gateway.completed_runs[0]["trace_path"] = os.path.join(tmp, "hello.py")
            rpc.handle_command({"id": "r8", "type": "get_specialist_trace", "run_id": run_id})

            records = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
            types = {r["type"] for r in records}
            for expected in ("agent_start", "message_end", "tfc_delegation_node", "tfc_mmu_telemetry", "tfc_work_graph", "tfc_verifier_gate", "agent_settled"):
                self.assertIn(expected, types)

            responses = {r["id"]: r for r in records if r.get("type") == "response"}
            self.assertEqual(responses["r1"]["data"]["engine"], "tfc-v3")
            self.assertIn("T_hello", responses["r3"]["data"]["graph"]["tasks"])
            self.assertEqual(responses["r4"]["data"]["run_id"], run_id)
            self.assertIn("line2", responses["r5"]["data"]["slice"]["text"])
            self.assertEqual(responses["r6"]["data"]["config"]["per_agent_context_cap_tokens"], 32000)
            self.assertTrue(responses["r7"]["success"])
            self.assertFalse(responses["r8"]["success"])
            with open(os.path.join(tmp, "hello.py"), encoding="utf-8") as hf:
                self.assertEqual(hf.read(), "X = 1\n")


if __name__ == "__main__":
    unittest.main()
