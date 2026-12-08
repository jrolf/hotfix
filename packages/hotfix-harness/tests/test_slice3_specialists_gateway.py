"""Slice 3 exit tests: 7-Part Contracts, <=1.2k Verdicts, 6 Specialists, and 3-Hop Gateway."""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.index.vectors import VectorIndex
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.roles.contracts import validate_and_cap_verdict, validate_task_contract
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.tools import SPECIALIST_ROLES


class ScriptedChatAndThoughtLLM:
    """Deterministic ThoughtFlow-compatible LLM double supporting ``chat()`` and ``call()``."""

    service = "openai"
    model = "scripted-local-coder"

    def __init__(self, chat_steps_by_role=None, verdict_by_role=None):
        self.chat_steps_by_role = chat_steps_by_role or {}
        self.verdict_by_role = verdict_by_role or {}
        self.seen_system_prompts = []
        self.seen_user_histories = []
        self._call_counts = {}

    def chat(self, messages, tools=None, params=None, **kwargs):
        self.seen_system_prompts.append(messages[0]["content"] if messages else "")
        self.seen_user_histories.append(list(messages))

        # Infer active role from system prompt text.
        sys_lower = (messages[0]["content"] if messages else "").lower()
        role = "scout"
        for candidate in SPECIALIST_ROLES:
            if "**%s**" % candidate in sys_lower or ("the %s" % candidate) in sys_lower:
                role = candidate
                break

        idx = self._call_counts.get(role, 0)
        self._call_counts[role] = idx + 1
        script = self.chat_steps_by_role.get(role) or []
        if idx < len(script):
            step = script[idx]
            if callable(step):
                return step(messages, tools)
            return dict(step)
        return {
            "role": "assistant",
            "content": "Completed %s investigation cleanly." % role,
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 420, "completion_tokens": 45, "cached_tokens": 350},
        }

    def call(self, msgs, params=None, **kwargs):
        prompt_text = json.dumps(msgs)
        for role, vdict in self.verdict_by_role.items():
            if ('"role": "%s"' % role) in prompt_text:
                return [json.dumps(vdict)]
        default_verdict = {
            "status": "passed" if '"role": "verifier"' in prompt_text else "completed",
            "summary": "Verified findings at app.py:1-3.",
            "artifacts_written": [],
            "evidence": ["All checks green"],
            "locked_micro_decisions": [],
            "uncertainties": [],
            "recommended_next": "Proceed",
        }
        return [json.dumps(default_verdict)]


class Slice3SpecialistsAndGatewayTests(unittest.TestCase):
    """Verify Slice 3 exit criteria from 06-package-blueprint-roadmap."""

    def test_all_six_specialists_run_clean_room_save_traces_and_cap_verdicts(self):
        """Dispatch all 6 Specialists; verify zero cross-run memory bleed, trace files, and <=1200 cap."""
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)
            with open(os.path.join(tmp, "app.py"), "w", encoding="utf-8") as h:
                h.write("def calc():\n    return 42\n")
            subprocess.run(["git", "add", "app.py"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            vindex = VectorIndex()
            llm = ScriptedChatAndThoughtLLM()

            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                artifact_store=store,
                vector_index=vindex,
                session_id="sess_s3",
            )

            for idx, role in enumerate(SPECIALIST_ROLES, start=1):
                contract = validate_task_contract({
                    "task_id": "T%d" % idx,
                    "role": role,
                    "objective": "Execute %s check on app.py (secret marker RUN_%d)" % (role, idx),
                    "allowed_paths": ["app.py"],
                })
                out = gw.run_ephemeral_specialist(contract, parent_hop=0, parent_role="strategist")
                self.assertTrue(out["ok"])
                self.assertEqual(out["hop"], 1)
                self.assertTrue(os.path.isfile(out["trace_path"]))
                self.assertLessEqual(len(out["tool_names"]), 6)
                self.assertGreaterEqual(len(out["tool_names"]), 4)
                self.assertIn("<specialist_data", out["quarantined_text"])

            # Zero cross-run memory bleed: Run 6's message history must NOT contain Run 1's 'RUN_1' marker!
            last_history_dump = json.dumps(llm.seen_user_histories[-1])
            self.assertNotIn("RUN_1", last_history_dump)

            # Verify <=1200-token upward verdict compression + disk claim check.
            giant_verdict = validate_and_cap_verdict(
                {
                    "status": "completed",
                    "summary": "word " * 2500,
                    "artifacts_written": ["app.py", "nonexistent_ghost_file.py"],
                    "evidence": ["ev " * 200 for _ in range(15)],
                    "locked_micro_decisions": [],
                    "uncertainties": [],
                    "recommended_next": "next " * 300,
                },
                artifact_store=store,
                cwd=tmp,
                cap_tokens=1200,
            )
            tokens_est = default_calibrator().estimate_text(json.dumps(giant_verdict))
            self.assertLessEqual(tokens_est, 1200)
            self.assertIn("app.py", giant_verdict["artifacts_written"])
            self.assertNotIn("nonexistent_ghost_file.py", giant_verdict["artifacts_written"])
            self.assertTrue(any("nonexistent_ghost_file.py" in u for u in giant_verdict["uncertainties"]))

    def test_3_hop_chain_strips_delegate_at_hop3_and_blocks_hop4_or_escalation(self):
        """Verify Hop 1 builder -> Hop 2 debugger -> Hop 3 leaf scout (delegate_task stripped!)."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            hop3_tools_seen = []

            def builder_step(messages, tools):
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "c_h1",
                        "name": "delegate_task",
                        "arguments": {
                            "assignments": [{
                                "task_id": "T_dbg",
                                "role": "debugger",
                                "objective": "Isolate failing edge case",
                                "allowed_paths": ["src/allowed.py"],
                            }]
                        },
                    }],
                    "finish_reason": "tool_calls",
                    "usage": {"prompt_tokens": 200, "completion_tokens": 30},
                }

            def debugger_step(messages, tools):
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "c_h2",
                        "name": "delegate_task",
                        "arguments": {
                            "assignments": [{
                                "task_id": "T_leaf",
                                "role": "scout",
                                "objective": "Map callers of helper",
                            }]
                        },
                    }],
                    "finish_reason": "tool_calls",
                    "usage": {"prompt_tokens": 200, "completion_tokens": 30},
                }

            def leaf_scout_step(messages, tools):
                hop3_tools_seen.extend(t["function"]["name"] for t in (tools or []))
                return {
                    "role": "assistant",
                    "content": "Found helper at src/allowed.py:10.",
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 180, "completion_tokens": 20},
                }

            llm = ScriptedChatAndThoughtLLM(
                chat_steps_by_role={
                    "builder": [builder_step],
                    "debugger": [debugger_step],
                    "scout": [leaf_scout_step],
                }
            )
            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (llm, {"model": "scripted", "cost": {}}),
                artifact_store=store,
            )

            res = gw.run_ephemeral_specialist(
                {
                    "task_id": "T_root",
                    "role": "builder",
                    "objective": "Implement feature in src/allowed.py",
                    "allowed_paths": ["src/**"],
                },
                parent_hop=0,
                parent_role="strategist",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(hop3_tools_seen)
            self.assertNotIn("delegate_task", hop3_tools_seen)

            # Hop 4 directly rejected.
            rejected_hop4 = gw.run_ephemeral_specialist(
                {"task_id": "T4", "role": "scout", "objective": "Too deep"},
                parent_hop=3,
                parent_role="scout",
            )
            self.assertFalse(rejected_hop4["ok"])
            self.assertEqual(rejected_hop4["verdict"]["status"], "blocked")

            # Read-only parent (scout) attempting to spawn mutating child (builder) is rejected!
            rejected_priv = gw.run_ephemeral_specialist(
                {"task_id": "T_esc", "role": "builder", "objective": "Sneaky edit"},
                parent_hop=1,
                parent_role="scout",
            )
            self.assertFalse(rejected_priv["ok"])
            self.assertIn("not permitted", rejected_priv["verdict"]["summary"])


if __name__ == "__main__":
    unittest.main()
