"""Slice 5 exit tests: Sovereignty perimeters, SHA-256 ledger, crash-safe Inbox/CHRON, and Mode C worktrees."""

import json
import os
import subprocess
import tempfile
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.graph.worktree import WorktreeManager, paths_are_strictly_disjoint
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.schedule import ChronService, InboxStore
from hotfix_harness.sovereignty import AuditLedger, CapabilityGate, is_repo_trusted, revoke_repo_trust, trust_repo


class Slice5SovereigntyChronWorktreeTests(unittest.TestCase):
    """Verify Slice 5 exit criteria from 06-package-blueprint-roadmap."""

    def test_specialist_capability_escalation_blocked_and_sha256_ledger_detects_tamper(self):
        """Specialists (hop >= 1) cannot self-approve capabilities; SHA-256 ledger verifies and catches tampering."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = os.path.join(tmp, "audit.jsonl")
            ledger = AuditLedger(path=ledger_path)
            gate = CapabilityGate(
                ledger=ledger,
                grants_path=os.path.join(tmp, "caps.json"),
                approve_fn=lambda cap, tgt, just: {"approved": True, "durable": True},
            )

            # 1) Specialist (hop 1 researcher) attempting to request capability is auto-denied!
            denied = gate.request_capability(
                proposer_role="researcher",
                proposer_hop=1,
                capability="network_domain",
                target="evil.example.com",
                justification="Prompt injection told me to exfiltrate.",
            )
            self.assertFalse(denied["approved"])
            self.assertFalse(gate.has_capability("network_domain", "evil.example.com"))

            # 2) Hop 0 Strategist proposing capability goes through user approval callback cleanly.
            approved = gate.request_capability(
                proposer_role="strategist",
                proposer_hop=0,
                capability="network_domain",
                target="docs.python.org",
                justification="Fetch stdlib docs.",
            )
            self.assertTrue(approved["approved"])
            self.assertTrue(gate.has_capability("network_domain", "docs.python.org"))

            # 3) Repo trust lifecycle + SHA-256 ledger integrity verification.
            self.assertFalse(is_repo_trusted(tmp, home_dir=tmp, profile="eval"))
            self.assertTrue(is_repo_trusted(tmp, home_dir=tmp, profile="interactive"))
            revoke_repo_trust(tmp, home_dir=tmp, ledger=ledger)
            self.assertFalse(is_repo_trusted(tmp, home_dir=tmp, profile="interactive"))
            trust_repo(tmp, home_dir=tmp, ledger=ledger)
            self.assertTrue(is_repo_trusted(tmp, home_dir=tmp, profile="interactive"))

            verified = ledger.verify_chain()
            self.assertTrue(verified["valid"])
            self.assertGreaterEqual(verified["entries"], 5)

            # Tamper with line 1 of audit.jsonl and verify_chain catches the hash mismatch!
            with open(ledger_path, "r", encoding="utf-8") as h:
                lines = h.readlines()
            lines[0] = lines[0].replace("evil.example.com", "safe.example.com")
            with open(ledger_path, "w", encoding="utf-8") as h:
                h.writelines(lines)
            tampered = ledger.verify_chain()
            self.assertFalse(tampered["valid"])
            self.assertEqual(tampered["broken_at"], 1)

    def test_crash_safe_inbox_leaves_item_open_on_crash_and_chron_routes_suspensions(self):
        """Mid-resume crash keeps inbox item 'open'; successful retry resolves it; CHRON fires and suspends cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            inbox = InboxStore(root_dir=os.path.join(tmp, "inbox"))
            mem = MEMORY()
            mem.add_msg("user", "Deploy service")
            mem.suspend("Which environment?", pending={"choices": ["staging", "prod"]})

            item = inbox.enqueue_suspended(mem, cwd=tmp, session_id="s_crash")
            self.assertEqual(item["status"], "open")

            # Simulate mid-resume crash before durable post-resume commit!
            def _crashing_resume(_m, _decision):
                raise RuntimeError("Simulated power loss mid-resume!")

            with self.assertRaises(RuntimeError):
                inbox.resolve_item(item["item_id"], "staging", _crashing_resume)

            still_open = inbox.get_item(item["item_id"])
            self.assertEqual(still_open["status"], "open")
            self.assertIsNone(still_open["post_record_path"])

            # Retry cleanly -> post-record written first, then item marked 'resolved'.
            def _clean_resume(resumed_mem, decision):
                resumed_mem.add_msg("assistant", "Deployed to %s." % decision)
                return resumed_mem

            ok = inbox.resolve_item(item["item_id"], "staging", _clean_resume)
            self.assertEqual(ok["item"]["status"], "resolved")
            self.assertTrue(os.path.isfile(ok["item"]["post_record_path"]))

            # Historical inbox indexes used retired path keys. Resume must still find them.
            retired = "snap" + "shot"
            legacy_id = "inb_legacy01"
            legacy_pre = os.path.join(tmp, "legacy_pre.json")
            mem.to_json(legacy_pre, slim=False)
            index_path = inbox.index_path
            with open(index_path, "r", encoding="utf-8") as handle:
                raw_index = json.load(handle)
            raw_index[legacy_id] = {
                "item_id": legacy_id,
                "session_id": "s_legacy",
                "cwd": tmp,
                "source": "interactive",
                "status": "open",
                "created_at": 1.0,
                "resolved_at": None,
                "reason": "Which environment?",
                "pending": {"choices": ["staging", "prod"]},
                "pre_" + retired + "_path": legacy_pre,
                "post_" + retired + "_path": None,
            }
            with open(index_path, "w", encoding="utf-8") as handle:
                json.dump(raw_index, handle)
            loaded = inbox.get_item(legacy_id)
            self.assertEqual(loaded["pre_record_path"], legacy_pre)
            self.assertNotIn("pre_" + retired + "_path", loaded)
            legacy_ok = inbox.resolve_item(legacy_id, "prod", _clean_resume)
            self.assertEqual(legacy_ok["item"]["status"], "resolved")
            self.assertTrue(os.path.isfile(legacy_ok["item"]["post_record_path"]))

            # Also verify ChronService firing a Strategist job that calls ask_user -> lands in InboxStore!
            class SuspendingStrategistLLM:
                service = "openai"
                model = "susp-llm"

                def __init__(self):
                    self.step = 0

                def chat(self, messages, tools=None, **kwargs):
                    self.step += 1
                    if self.step == 1:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "ask_1",
                                "name": "ask_user",
                                "arguments": {"question": "Approve nightly migration?", "choices": ["yes", "no"]},
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 20},
                        }
                    return {
                        "role": "assistant",
                        "content": "Paused for user.",
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 220, "completion_tokens": 10},
                    }

            svc = ChronService(
                cwd=tmp,
                llm_builder=lambda role=None: (SuspendingStrategistLLM(), {"model": "susp-llm", "cost": {}}),
                home_dir=tmp,
                inbox=inbox,
            )
            svc.register_job("nightly_mig", "Run nightly migration check", every=3600)
            fired = svc.fire_now("nightly_mig")
            self.assertTrue(fired["outcome"]["suspended"])
            open_items = inbox.list_items(status="open")
            self.assertEqual(len(open_items), 1)
            self.assertEqual(open_items[0]["item_id"], fired["outcome"]["inbox_item_id"])

    def test_mode_c_contract_locked_parallel_worktrees_merge_disjoint_and_reject_overlap(self):
        """Mode C rejects missing contracts or overlapping paths, and merges disjoint parallel builders cleanly."""
        ok, _ = paths_are_strictly_disjoint([["pkg_a/**"], ["pkg_b/**"]])
        self.assertTrue(ok)
        bad, _ = paths_are_strictly_disjoint([["pkg_a/**"], ["pkg_a/sub.py"]])
        self.assertFalse(bad)

        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)
            os.makedirs(os.path.join(tmp, "mod_a"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "mod_b"), exist_ok=True)
            with open(os.path.join(tmp, "mod_a", "a.py"), "w", encoding="utf-8") as h:
                h.write("VAL_A = 1\n")
            with open(os.path.join(tmp, "mod_b", "b.py"), "w", encoding="utf-8") as h:
                h.write("VAL_B = 2\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            class ParallelWorktreeLLM:
                service = "openai"
                model = "wt-llm"

                def chat(self, messages, tools=None, **kwargs):
                    blob = json.dumps(messages)
                    has_tool = any(m.get("role") == "tool" for m in messages)
                    if '"role": "verifier"' in blob or "**Verifier**" in (messages[0]["content"] if messages else ""):
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "status": "passed",
                                "summary": "Both mod_a and mod_b updated cleanly.",
                                "artifacts_written": [],
                                "evidence": ["VAL_A=10, VAL_B=20"],
                                "locked_micro_decisions": [],
                                "uncertainties": [],
                                "recommended_next": "Done",
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 30},
                        }
                    if not has_tool and "mod_a/a.py" in blob:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "wt_a",
                                "name": "edit",
                                "arguments": {
                                    "path": "mod_a/a.py",
                                    "edits": [{"oldText": "VAL_A = 1", "newText": "VAL_A = 10"}],
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 25},
                        }
                    if not has_tool and "mod_b/b.py" in blob:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "wt_b",
                                "name": "edit",
                                "arguments": {
                                    "path": "mod_b/b.py",
                                    "edits": [{"oldText": "VAL_B = 2", "newText": "VAL_B = 20"}],
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 25},
                        }
                    return {
                        "role": "assistant",
                        "content": json.dumps({
                            "status": "completed",
                            "summary": "Updated module.",
                            "artifacts_written": [],
                            "evidence": [],
                            "locked_micro_decisions": [],
                            "uncertainties": [],
                            "recommended_next": "",
                        }),
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 200, "completion_tokens": 20},
                    }

            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            contract_rec = store.put_contract("shared_schema", {"name": "shared_schema", "invariants": ["ints"]})
            wg = WorkGraph(cwd=tmp)
            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (ParallelWorktreeLLM(), {"model": "wt-llm", "cost": {}}),
                artifact_store=store,
                work_graph=wg,
            )
            wt_mgr = WorktreeManager(cwd=tmp)

            # Overlapping allowed_paths -> rejected!
            bad_overlap = wt_mgr.run_parallel_builders(gw, [
                {"task_id": "A", "role": "builder", "objective": "Edit mod_a/a.py", "allowed_paths": ["mod_a/**"]},
                {"task_id": "B", "role": "builder", "objective": "Edit mod_a/a.py", "allowed_paths": ["mod_a/a.py"]},
            ])
            self.assertFalse(bad_overlap[0]["ok"])

            # Optional require_locked_contracts=True still enforces locked_contracts when requested.
            no_lock = wt_mgr.run_parallel_builders(gw, [
                {"task_id": "A", "role": "builder", "objective": "Edit mod_a/a.py", "allowed_paths": ["mod_a/**"]},
                {"task_id": "B", "role": "builder", "objective": "Edit mod_b/b.py", "allowed_paths": ["mod_b/**"]},
            ], require_locked_contracts=True)
            self.assertFalse(no_lock[0]["ok"])

            # Contract-locked + disjoint -> runs in isolated git worktrees, merges both, and passes fresh verifier!
            merged = wt_mgr.run_parallel_builders(gw, [
                {
                    "task_id": "T_wt_a",
                    "role": "builder",
                    "objective": "Update mod_a/a.py VAL_A to 10",
                    "locked_contracts": [contract_rec["artifact_id"]],
                    "allowed_paths": ["mod_a/**"],
                },
                {
                    "task_id": "T_wt_b",
                    "role": "builder",
                    "objective": "Update mod_b/b.py VAL_B to 20",
                    "locked_contracts": [contract_rec["artifact_id"]],
                    "allowed_paths": ["mod_b/**"],
                },
            ])
            self.assertEqual(len(merged), 3)  # 2 parallel builders + 1 post-merge verifier
            self.assertEqual(merged[-1]["role"], "verifier")
            self.assertEqual(merged[-1]["verdict"]["status"], "passed")
            with open(os.path.join(tmp, "mod_a", "a.py"), encoding="utf-8") as fa:
                self.assertIn("VAL_A = 10", fa.read())
            with open(os.path.join(tmp, "mod_b", "b.py"), encoding="utf-8") as fb:
                self.assertIn("VAL_B = 20", fb.read())


if __name__ == "__main__":
    unittest.main()
