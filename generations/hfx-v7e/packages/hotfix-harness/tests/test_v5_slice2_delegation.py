"""V5 Slice 2 spot-checks: 3-level delegation, architect->parallel worktree builders, and Depth 0 repo_outline."""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.strategist import StrategistSession


def _init_git_repo(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)


class V5Slice2DelegationTests(unittest.TestCase):
    """Validate 3-level Depth 0->1->2 delegation, orthogonal authority, and parallel worktrees."""

    def test_depth0_interactive_strategist_holds_lookups_and_no_recon_or_mutation(self):
        """Interactive Strategist holds bounded lookups plus repo_outline, and no recon or mutation tools.

        V7a S1 mounts the single-call read-only lookups at Depth 0 (read_slice, web_search,
        web_fetch, mcp_call) so a one-step question no longer needs a specialist spawn. What
        stays out is anything multi-file, mutating, or shell-shaped: those still belong to
        specialists, and the bounded repo_outline still answers orientation in under 1,500
        tokens.
        """
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            for idx in range(25):
                with open(os.path.join(tmp, "mod_%02d.py" % idx), "w", encoding="utf-8") as h:
                    h.write("CONST_%d = %d\ndef fn_%d(x):\n    return x + %d\n" % (idx, idx, idx, idx))
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            sess = StrategistSession(
                cwd=tmp,
                config=dict(INTERACTIVE_CONFIG),
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
            )
            tools = sess.build_strategist_tools()
            names = [t.name for t in tools]
            self.assertIn("repo_outline", names)
            for lookup in ("read_slice", "web_search", "web_fetch", "mcp_call"):
                self.assertIn(lookup, names)
            for forbidden in ("grep", "find", "ls", "repo_map", "edit", "write", "bash_scoped"):
                self.assertNotIn(forbidden, names)

            outline_tool = [t for t in tools if t.name == "repo_outline"][0]
            output = outline_tool.fn(path=".")
            self.assertIn("[Repository Outline:", output)
            self.assertLessEqual(sess.calibrator.estimate_text(output), 1500)

    def test_architect_spawns_parallel_scouts_then_disjoint_parallel_worktree_builders_at_depth2(self):
        """Depth 0 strategist -> Depth 1 architect -> 2 parallel scouts + 2 parallel worktree builders at Depth 2."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            os.makedirs(os.path.join(tmp, "pkg_alpha"), exist_ok=True)
            os.makedirs(os.path.join(tmp, "pkg_beta"), exist_ok=True)
            with open(os.path.join(tmp, "pkg_alpha", "alpha.py"), "w", encoding="utf-8") as h:
                h.write("def alpha():\n    return 'old_a'\n")
            with open(os.path.join(tmp, "pkg_beta", "beta.py"), "w", encoding="utf-8") as h:
                h.write("def beta():\n    return 'old_b'\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            depth2_builder_tools = []
            depth1_delegate_schema = []

            class _ThreeLevelLLM:
                service = "openai"
                model = "stub/3level"

                def __init__(self):
                    self.arch_step = 0
                    self.strat_step = 0

                def chat(self, messages, tools=None, **kwargs):
                    sys_txt = str(messages[0].get("content") or "")
                    blob = json.dumps(messages)
                    has_tool = any(m.get("role") == "tool" for m in messages)

                    if sys_txt.startswith("You are Specialist **verifier**") or "you are the **verifier**" in sys_txt.lower():
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "passed": True,
                                "status": "passed",
                                "missing_callers": [],
                                "spec_deviations": [],
                                "scratch_files": [],
                                "reason": "Both pkg_alpha and pkg_beta updated cleanly.",
                                "next_action": "",
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 30},
                        }

                    if "you are the **architect**" in sys_txt.lower():
                        for t in tools or []:
                            if (t.get("function") or {}).get("name") == "delegate_task":
                                depth1_delegate_schema.append(t["function"]["parameters"])
                        self.arch_step += 1
                        if self.arch_step == 1:
                            # Wave 1: 2 parallel leaf scouts at Depth 2.
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "a_scouts",
                                    "name": "delegate_task",
                                    "arguments": {
                                        "concurrency": "parallel",
                                        "assignments": [
                                            {"task_id": "S_alpha", "role": "scout", "objective": "Inspect pkg_alpha/alpha.py"},
                                            {"task_id": "S_beta", "role": "scout", "objective": "Inspect pkg_beta/beta.py"},
                                        ],
                                    },
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 250, "completion_tokens": 40},
                            }
                        if self.arch_step == 2:
                            # Wave 2: 2 parallel leaf builders across disjoint paths (no locked_contracts needed!).
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "a_builders",
                                    "name": "delegate_task",
                                    "arguments": {
                                        "concurrency": "worktree_parallel",
                                        "assignments": [
                                            {
                                                "task_id": "B_alpha",
                                                "role": "builder",
                                                "objective": "Update pkg_alpha/alpha.py to return 'new_a'",
                                                "allowed_paths": ["pkg_alpha/**"],
                                            },
                                            {
                                                "task_id": "B_beta",
                                                "role": "builder",
                                                "objective": "Update pkg_beta/beta.py to return 'new_b'",
                                                "allowed_paths": ["pkg_beta/**"],
                                            },
                                        ],
                                    },
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 300, "completion_tokens": 50},
                            }
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "status": "completed",
                                "summary": "Coordinated parallel scout & worktree builder waves.",
                                "artifacts_written": ["pkg_alpha/alpha.py", "pkg_beta/beta.py"],
                                "uncertainties": [],
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 350, "completion_tokens": 30},
                        }

                    if "you are the **scout**" in sys_txt.lower():
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "status": "completed",
                                "summary": "Inspected target module.",
                                "artifacts_written": [],
                                "uncertainties": [],
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 120, "completion_tokens": 20},
                        }

                    if "you are the **builder**" in sys_txt.lower():
                        depth2_builder_tools.append([t["function"]["name"] for t in (tools or [])])
                        if not has_tool and "pkg_alpha" in blob:
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "ed_a",
                                    "name": "edit",
                                    "arguments": {
                                        "path": "pkg_alpha/alpha.py",
                                        "edits": [{"oldText": "'old_a'", "newText": "'new_a'"}],
                                    },
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 180, "completion_tokens": 25},
                            }
                        if not has_tool and "pkg_beta" in blob:
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "ed_b",
                                    "name": "edit",
                                    "arguments": {
                                        "path": "pkg_beta/beta.py",
                                        "edits": [{"oldText": "'old_b'", "newText": "'new_b'"}],
                                    },
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 180, "completion_tokens": 25},
                            }
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "status": "completed",
                                "summary": "Edited module cleanly.",
                                "artifacts_written": [],
                                "uncertainties": [],
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 20},
                        }

                    # Strategist (Depth 0) delegates to architect with verified_workflow=True!
                    self.strat_step += 1
                    if self.strat_step == 1:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "s_arch",
                                "name": "delegate_task",
                                "arguments": {
                                    "verified_workflow": True,
                                    "assignments": [{
                                        "task_id": "T_arch",
                                        "role": "architect",
                                        "objective": "Update both pkg_alpha and pkg_beta via coordinated leaf workers.",
                                    }],
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 35},
                        }
                    return {
                        "role": "assistant",
                        "content": "Updated pkg_alpha and pkg_beta in parallel worktrees and verified.",
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 260, "completion_tokens": 20},
                    }

            llm = _ThreeLevelLLM()
            cfg = merge_config(
                DEFAULT_CONFIG,
                {"enable_fast_path": False, "require_green_closure": False, "harness_route": "staged"},
            )
            sess = StrategistSession(
                cwd=tmp,
                config=cfg,
                llm_builder=lambda role=None: (llm, {"model": "stub/3level", "cost": {}}),
            )
            res = sess.run_turn("Coordinate parallel updates across pkg_alpha and pkg_beta.")

            # Verify both disjoint worktrees merged cleanly into main checkout!
            with open(os.path.join(tmp, "pkg_alpha", "alpha.py"), "r", encoding="utf-8") as ha:
                self.assertIn("'new_a'", ha.read())
            with open(os.path.join(tmp, "pkg_beta", "beta.py"), "r", encoding="utf-8") as hb:
                self.assertIn("'new_b'", hb.read())

            # Depth 1 delegate_task schema is fully typed with CONTRACT_ITEM_JSON_SCHEMA + worktree_parallel!
            self.assertTrue(depth1_delegate_schema)
            item_props = depth1_delegate_schema[0]["properties"]["assignments"]["items"]["properties"]
            for key in ("task_id", "role", "objective", "allowed_paths", "acceptance_checks"):
                self.assertIn(key, item_props)
            self.assertIn("worktree_parallel", depth1_delegate_schema[0]["properties"]["concurrency"]["enum"])

            # Depth 2 leaf builders NEVER receive delegate_task across all 4 LLM calls (2 builders x 2 turns), and max_hop_used == 2!
            self.assertEqual(len(depth2_builder_tools), 4)
            for tlist in depth2_builder_tools:
                self.assertNotIn("delegate_task", tlist)
            self.assertEqual(res["metrics"]["max_hop_used"], 2)
            # Multi-contract / architect verified_workflow triggered the Completion Critic ('verifier')!
            self.assertIn("verifier", res["metrics"]["roles_invoked"])

    def test_overlapping_worktree_leases_and_readonly_authority_escalation_rejected(self):
        """Overlapping worktrees are rejected, and readonly parents cannot spawn mutating children."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            with open(os.path.join(tmp, "x.py"), "w", encoding="utf-8") as h:
                h.write("X = 1\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                artifact_store=ArtifactStore(os.path.join(tmp, ".hotfix")),
                work_graph=WorkGraph(cwd=tmp),
            )
            # Overlapping worktree_parallel via dispatch_contracts -> rejected cleanly!
            overlap = gw.dispatch_contracts(
                raw_contracts=[
                    {"task_id": "B1", "role": "builder", "objective": "Edit x.py", "allowed_paths": ["x.py"]},
                    {"task_id": "B2", "role": "builder", "objective": "Also edit x.py", "allowed_paths": ["*.py"]},
                ],
                parent_hop=1,
                parent_role="architect",
                concurrency="worktree_parallel",
            )
            self.assertFalse(overlap[0]["ok"])
            self.assertIn("Overlapping", overlap[0]["verdict"]["summary"])

            # Debugger has delegation_authority='readonly' (only scout, researcher), not builder.
            esc = gw.run_ephemeral_specialist(
                {"task_id": "E1", "role": "builder", "objective": "Try spawning builder"},
                parent_hop=1,
                parent_role="debugger",
            )
            self.assertFalse(esc["ok"])


if __name__ == "__main__":
    unittest.main()
