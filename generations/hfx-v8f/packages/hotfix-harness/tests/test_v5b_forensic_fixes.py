"""Regression suite for Hotfix V5b (v0.7.0) forensic fixes across all five slices.

Covers:
  1. Prefix-immutable Zone 3 projection across mid-run user nudges, cross-epoch Zone 2
     freeze, and sticky ``user`` replica routing with HTTP-400 strip fallback.
  2. Non-mutating executor-level ``DRAFT_GATE_LOCKED`` (keeping Zone 1 schemas byte-frozen,
     rejecting scratch draft gaming, and unlocking immediately upon first real edit).
  3. Compound ``sed``/``grep`` shell recon governor redirecting 3+ consecutive pure-recon
     shell pipelines to parallel structured tools while never blocking ``./tb_exec`` or tests.
  4. Bounded Hop-1 ``Scout`` pre-localization + Zone 2 pointer hydration on >25-file repos
     (skipping <=25-file workspaces), host import probe, and PLY ``parser.out``/``parsetab.py`` cleanup.
  5. 2-Turn Executable ``Completion Critic`` catching runtime edge cases via ``run_checks``
     in ``$TMPDIR`` + 14% eval verify reservation + 75s/150s asymmetric call ceilings.
"""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from thoughtflow import LLM, MEMORY, TOOL

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.llm_factory import ResilientTimeoutLLM, ceiling_policy_from_config
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.specialists import execute_specialist_loop, probe_workspace_environment
from hotfix_harness.roles.strategist import (
    StrategistSession,
    clean_untracked_scratch_files,
    find_untracked_scratch_files,
    plan_turn_stages,
)
from hotfix_harness.tools.bash_scoped import is_pure_recon_shell_command, make_bash_scoped_tool
from hotfix_harness.tools.read_slice import make_read_slice_tool


def _init_git_repo(root):
    """Initialize a scratch git repo with deterministic local author config."""
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)


class TestV5bForensicFixes(unittest.TestCase):
    """End-to-end deterministic unit tests for Hotfix V5b (0.7.0) mechanisms."""

    def test_slice1_zone3_prefix_immutable_across_midrun_user_nudge_and_sticky_routing(self):
        """Mid-run user nudges must NEVER mutate prior Zone 3 assistant bytes, and sticky user falls back on 400."""
        mem = MEMORY()
        mem.add_msg("user", "Fix BoundaryNorm index handling.")
        mem.add_msg(
            "assistant",
            "",
            tool_calls=[{"id": "c1", "function": {"name": "read_slice", "arguments": '{"path": "colors.py"}'}}],
        )
        mem.add_msg("tool", "1|class BoundaryNorm:\n2|    pass", tool_call_id="c1", name="read_slice")
        mem.add_msg(
            "assistant",
            "",
            tool_calls=[{"id": "c2", "function": {"name": "edit", "arguments": '{"path": "colors.py"}'}}],
        )
        mem.add_msg("tool", "Edited colors.py", tool_call_id="c2", name="edit")

        orig_get_llm_msgs = mem.get_llm_msgs

        def _msgs_with_reasoning(**kw):
            rows = orig_get_llm_msgs(**kw)
            enriched = []
            for row in rows:
                copied = dict(row)
                if copied.get("role") == "assistant":
                    copied["reasoning"] = "Deep chain-of-thought that must never retroactively toggle."
                enriched.append(copied)
            return enriched

        mem.get_llm_msgs = _msgs_with_reasoning

        role_spec = {"role": "builder", "hop": 1, "disposition": "Builder role."}
        before_msgs, _, _ = compile_four_zone_frame(
            mem,
            role_spec=role_spec,
            contract_or_rules={"task_id": "T1"},
            config=DEFAULT_CONFIG,
        )
        wire_before = prepare_wire_messages(before_msgs, service="openai")

        # Append a mid-run green-closure / warm-repair user nudge and re-compile.
        mem.add_msg("user", "Handoff Check: run a quick executable check now.")
        after_msgs, _, _ = compile_four_zone_frame(
            mem,
            role_spec=role_spec,
            contract_or_rules={"task_id": "T1"},
            config=DEFAULT_CONFIG,
        )
        wire_after = prepare_wire_messages(after_msgs, service="openai")

        self.assertEqual(len(wire_after), len(wire_before) + 1)
        for idx, prev_msg in enumerate(wire_before):
            self.assertEqual(
                json.dumps(wire_after[idx], sort_keys=True),
                json.dumps(prev_msg, sort_keys=True),
                "Historical prefix message %d mutated after mid-run user nudge!" % idx,
            )

        # Sticky user key binds onto real OpenAI/OpenRouter LLM default_params and strips cleanly on HTTP 400.
        base_llm = LLM("openrouter:qwen/qwen4-35b-a3b", key="dummy")
        wrapped = ResilientTimeoutLLM(base_llm, wall_timeout_s=30, max_retries=1)
        wrapped.bind_sticky_user("hfx-abc123:fast_builder")
        self.assertEqual(base_llm.default_params.get("user"), "hfx-abc123:fast_builder")

        calls_seen = []

        def _flaky_400_on_user(active_params):
            merged = dict(base_llm.default_params)
            if active_params:
                merged.update(active_params)
            calls_seen.append(merged)
            if "user" in merged:
                raise RuntimeError("HTTP 400 Bad Request: unknown field 'user'")
            return {"role": "assistant", "content": "ok", "tool_calls": [], "finish_reason": "stop"}

        resp = wrapped._run_with_deadline("chat", _flaky_400_on_user, params={"user": "hfx-abc123:fast_builder"})
        self.assertEqual(resp["content"], "ok")
        self.assertEqual(len(calls_seen), 2)
        self.assertIn("user", calls_seen[0])
        self.assertNotIn("user", calls_seen[1])

        # Online TokenCalibrator EMA updates across Builder turns must NEVER re-slice Zone 1 (m[0]).
        class _CapBuilderLLM:
            service = "openrouter"
            model = "qwen/qwen4-35b-a3b"
            default_params = {}

            def __init__(self):
                self.msgs = []
                self.step = 0

            def chat(self, messages, tools=None, params=None, **kw):
                self.msgs.append(json.loads(json.dumps(messages)))
                self.step += 1
                if self.step < 3:
                    return {
                        "role": "assistant",
                        "content": "",
                        "reasoning": "step %d" % self.step,
                        "tool_calls": [{"id": "c%d" % self.step, "function": {"name": "ls", "arguments": "{}"}}],
                        "finish_reason": "tool_calls",
                        "usage": {"prompt_tokens": 5000 + self.step * 700, "completion_tokens": 120},
                    }
                return {
                    "role": "assistant",
                    "content": '{"status":"completed","summary":"done"}',
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 7000, "completion_tokens": 40},
                }

        with tempfile.TemporaryDirectory() as tmp:
            cap_llm = _CapBuilderLLM()
            execute_specialist_loop(
                contract={"task_id": "T1", "role": "builder", "objective": "Fix bug", "allowed_paths": ["**"]},
                hop=1,
                run_id="r002_h1_builder",
                llm=cap_llm,
                model_spec={"model": "qwen/qwen4-35b-a3b"},
                config=merge_config(DEFAULT_CONFIG, {"eval_enforcement": True}),
                cwd=tmp,
                artifact_store=None,
            )
            self.assertEqual(cap_llm.msgs[1][:len(cap_llm.msgs[0])], cap_llm.msgs[0])
            self.assertEqual(cap_llm.msgs[2][:len(cap_llm.msgs[1])], cap_llm.msgs[1])

    def test_slice2_executor_draft_gate_locks_reads_keeps_schemas_frozen_and_unlocks_on_edit(self):
        """DRAFT_GATE_LOCKED intercepts pre-draft read spirals, ignores scratch files, and unlocks on real edit."""
        def _mk_tool(name):
            t = TOOL(
                name=name,
                description=name,
                parameters={"type": "object", "properties": {"path": {"type": "string"}, "command": {"type": "string"}}},
                fn=lambda path="", command="": "ok:%s:%s" % (name, path or command),
            )
            if name in ("read_slice", "grep"):
                t.concurrent_safe = True
            return t

        tools = [_mk_tool("read_slice"), _mk_tool("grep"), _mk_tool("edit"), _mk_tool("write"), _mk_tool("bash_scoped")]

        class _GateSequenceLLM:
            service = "openai"
            model = "stub/gate"

            def __init__(self):
                self.turn = 0
                self.schemas = []

            def chat(self, messages, tools=None, **kwargs):
                self.turn += 1
                self.schemas.append(json.dumps(tools or [], sort_keys=True))
                plan = {
                    1: ("read_slice", {"path": "a.py"}),
                    2: ("grep", {"path": "b.py"}),
                    # Turn 3: read_slice blocked by hard_draft_max_turns=2!
                    3: ("read_slice", {"path": "c.py"}),
                    # Turn 4: writing a scratch file must NOT unlock has_draft()!
                    4: ("write", {"path": "scratch_probe.py"}),
                    # Turn 5: read_slice still locked!
                    5: ("read_slice", {"path": "c.py"}),
                    # Turn 6: real edit unlocks all read tools immediately!
                    6: ("edit", {"path": "solver.py"}),
                    7: ("read_slice", {"path": "c.py"}),
                }
                if self.turn in plan:
                    t_name, t_args = plan[self.turn]
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": "tc_%d" % self.turn, "function": {"name": t_name, "arguments": json.dumps(t_args)}}],
                        "finish_reason": "tool_calls",
                        "usage": {"prompt_tokens": 1000, "completion_tokens": 40},
                    }
                return {"role": "assistant", "content": "Done.", "tool_calls": [], "finish_reason": "stop", "usage": {"prompt_tokens": 1000, "completion_tokens": 10}}

        cfg = merge_config(
            DEFAULT_CONFIG,
            {
                "profile": "eval",
                "eval_enforcement": True,
                "enable_executor_draft_gate": True,
                "hard_draft_max_turns": 2,
                "require_green_closure": False,
            },
        )
        llm = _GateSequenceLLM()
        agent = MMUAgent(
            llm=llm,
            tools=tools,
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )
        mem = MEMORY()
        mem.add_msg("user", "Fix solver.py")
        agent(mem)

        # Zone 1 schemas remain 100% byte-identical across all 8 turns.
        self.assertEqual(len(set(llm.schemas)), 1)
        tool_outputs = [m["content"] for m in mem.get_msgs() if m.get("role") == "tool"]
        self.assertEqual(tool_outputs[0], "ok:read_slice:a.py")
        self.assertEqual(tool_outputs[1], "ok:grep:b.py")
        self.assertIn("DRAFT_GATE_LOCKED", tool_outputs[2])
        self.assertEqual(tool_outputs[3], "ok:write:scratch_probe.py")
        self.assertIn("DRAFT_GATE_LOCKED", tool_outputs[4])
        self.assertEqual(tool_outputs[5], "ok:edit:solver.py")
        self.assertEqual(tool_outputs[6], "ok:read_slice:c.py")

    def test_slice2_bash_recon_governor_redirects_3rd_sed_grep_but_never_blocks_tests_or_tb_exec(self):
        """Pure sed/grep shell pipelines redirect on call 3+, reset on structured tools, and spare tests/tb_exec."""
        self.assertTrue(is_pure_recon_shell_command("cd /tmp && sed -n '1,40p' a.py | head -n 20"))
        self.assertTrue(is_pure_recon_shell_command("grep -rn 'BoundaryNorm' lib/"))
        self.assertFalse(is_pure_recon_shell_command("./tb_exec grep -rn 'foo' ."))
        self.assertFalse(is_pure_recon_shell_command("python3 -m unittest"))
        self.assertFalse(is_pure_recon_shell_command("git diff"))
        self.assertFalse(is_pure_recon_shell_command("cat a.py > b.py"))

        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "mod.py")
            with open(sample, "w", encoding="utf-8") as h:
                h.write("x = 1\ny = 2\n")
            ctx = {
                "cwd": tmp,
                "config": merge_config(
                    DEFAULT_CONFIG,
                    {
                        "profile": "eval",
                        "eval_enforcement": True,
                        "bash_recon_max_consecutive": 2,
                        "enable_v8f_recon_translation": False,
                    },
                ),
            }
            bash_tool = make_bash_scoped_tool(ctx)
            read_tool = make_read_slice_tool(ctx)

            out1 = bash_tool.fn(command="sed -n '1,2p' mod.py")
            out2 = bash_tool.fn(command="grep -n 'x' mod.py")
            out3 = bash_tool.fn(command="head -n 2 mod.py")
            self.assertIn("[exit_code=0]", out1)
            self.assertIn("[exit_code=0]", out2)
            self.assertIn("RECON_REDIRECT", out3)

            # Calling a structured tool resets consecutive bash recon counter.
            _ = read_tool.fn(path="mod.py", start_line=1, end_line=2)
            out4 = bash_tool.fn(command="tail -n 1 mod.py")
            self.assertIn("[exit_code=0]", out4)

    def test_slice3_scout_prelocalization_hydrates_zone2_on_large_repo_and_cleans_ply_artifacts(self):
        """Repos >25 files run bounded Hop-1 Scout and hydrate slices into Builder Zone 2; PLY files are swept."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            os.makedirs(os.path.join(tmp, "pkg"), exist_ok=True)
            for idx in range(28):
                rel_p = os.path.join(tmp, "pkg", "mod_%02d.py" % idx)
                with open(rel_p, "w", encoding="utf-8") as h:
                    h.write("def fn_%02d(v):\n    return v + %d\n" % (idx, idx))
            with open(os.path.join(tmp, "pkg", "__init__.py"), "w", encoding="utf-8") as h:
                h.write("from .mod_01 import fn_01\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "seed 29 files"], cwd=tmp, check=True)

            env_info = probe_workspace_environment(tmp)
            self.assertGreater(env_info["tracked_file_count"], 25)

            # Create stray PLY artifacts (parser.out and unreferenced parsetab.py).
            for ply_name in ("parser.out", "parsetab.py"):
                with open(os.path.join(tmp, ply_name), "w", encoding="utf-8") as h:
                    h.write("# auto-generated ply artifact\n")
            found_ply = find_untracked_scratch_files(tmp, user_prompt="Update fn_01")
            self.assertIn("parser.out", found_ply)
            self.assertIn("parsetab.py", found_ply)
            cleaned_ply = clean_untracked_scratch_files(tmp, user_prompt="Update fn_01")
            self.assertEqual(sorted(cleaned_ply), ["parser.out", "parsetab.py"])

            seen_roles = []
            builder_zone2_texts = []

            class _ScoutThenBuilderLLM:
                service = "openai"
                model = "stub/v5b-scout"

                def __init__(self):
                    self.builder_step = 0

                def chat(self, messages, tools=None, **kwargs):
                    sys_txt = str(messages[0].get("content") or "")
                    if "Fresh-Context Completion Critic" in sys_txt:
                        return {
                            "role": "assistant",
                            "content": '{"passed": true, "status": "passed", "missing_callers": [], "spec_deviations": [], "scratch_files": [], "reason": "ok", "next_action": ""}',
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 500, "completion_tokens": 40},
                        }
                    if "**Scout**" in sys_txt or "Role: scout" in sys_txt or any("Task T1_scout (scout)" in str(m.get("content", "")) for m in messages):
                        seen_roles.append("scout")
                        return {
                            "role": "assistant",
                            "content": (
                                "Target is pkg/mod_01.py:1-2 and re-export in pkg/__init__.py:1-1.\n"
                                '{"status": "completed", "summary": "Edit pkg/mod_01.py:1-2 and check pkg/__init__.py:1-1", '
                                '"evidence": ["pkg/mod_01.py:1-2", "pkg/__init__.py:1-1"], "artifacts_written": [], "uncertainties": []}'
                            ),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 800, "completion_tokens": 60},
                        }
                    seen_roles.append("builder")
                    builder_zone2_texts.append("\n".join(str(m.get("content", "")) for m in messages[:3]))
                    self.builder_step += 1
                    if self.builder_step == 1:
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "ed1",
                                "name": "edit",
                                "arguments": {
                                    "path": "pkg/mod_01.py",
                                    "edits": [{"oldText": "return v + 1", "newText": "return v + 100"}],
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 1200, "completion_tokens": 50},
                        }
                    return {
                        "role": "assistant",
                        "content": 'Updated.\n{"status": "completed", "summary": "Updated fn_01", "artifacts_written": ["pkg/mod_01.py"], "uncertainties": []}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 1300, "completion_tokens": 30},
                    }

            cfg = merge_config(
                DEFAULT_CONFIG,
                {
                    "profile": "eval",
                    "eval_enforcement": True,
                    "trial_wall_budget_seconds": 300,
                    "trial_token_budget": 500000,
                    "require_green_closure": False,
                    "enable_v8d_adaptive_spine": False,
                },
            )
            sess = StrategistSession(
                cwd=tmp,
                config=cfg,
                llm_builder=lambda role=None: (_ScoutThenBuilderLLM(), {"model": "stub/v5b-scout", "cost": {}}),
            )
            res = sess.run_turn("Change fn_01 in pkg/mod_01.py to add 100 instead of 1.")
            self.assertEqual(seen_roles[0], "scout")
            self.assertIn("builder", seen_roles)
            self.assertTrue(any("Pinned pkg/mod_01.py" in z2 for z2 in builder_zone2_texts))
            self.assertIn("tier2", res["verifier_tier"])

    # V8A default replaces the V7C Lane A critic close; this test pins the V7C path (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_lane_a_spine": False, "enable_v8d_adaptive_spine": False})
    def test_slice4_executable_critic_catches_runtime_edge_case_and_asymmetric_ceilings(self):
        """Asymmetric 75s/150s ceilings, 14% eval verify reserve, and 2-turn Executable Critic catching bug via run_checks."""
        pol = ceiling_policy_from_config(DEFAULT_CONFIG)
        self.assertEqual(pol["draft_s"], 75.0)
        self.assertEqual(pol["working_s"], 150.0)

        eval_cfg = merge_config(
            DEFAULT_CONFIG,
            {
                "profile": "eval",
                "eval_enforcement": True,
                "trial_wall_budget_seconds": 600,
                "trial_token_budget": 1000000,
            },
        )
        plan = plan_turn_stages(eval_cfg, start_monotonic=0.0)
        # 14% of 960,000 effective tokens = 134,400 reserved for verify + warm_repair.
        self.assertEqual(plan["stages"][1]["tokens"], 134400)

        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            with open(os.path.join(tmp, "clamp.py"), "w", encoding="utf-8") as h:
                h.write("def nonneg(x):\n    return x\n")
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            class _ExecCriticLLM:
                service = "openai"
                model = "stub/v5b-exec-critic"

                def __init__(self):
                    self.builder_turn = 0
                    self.critic_turn = 0

                def chat(self, messages, tools=None, **kwargs):
                    sys_txt = str(messages[0].get("content") or "")
                    if "Fresh-Context Completion Critic" in sys_txt:
                        self.critic_turn += 1
                        if self.critic_turn == 1:
                            # Turn 1 of Critic: run adversarial negative-input check via run_checks!
                            self.assertIsNotNone_tools = bool(tools)
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "rc_1",
                                    "name": "run_checks",
                                    "arguments": {
                                        "command": "python3 -c \"import clamp; assert clamp.nonneg(-5) == 0, clamp.nonneg(-5)\"",
                                    },
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 1000, "completion_tokens": 60},
                            }
                        if self.critic_turn == 2:
                            # Turn 2 of Critic sees AssertionError: -5 and fails with exact repair action!
                            tool_blob = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "tool")
                            assert "AssertionError" in tool_blob
                            return {
                                "role": "assistant",
                                "content": json.dumps({
                                    "passed": False,
                                    "status": "failed",
                                    "missing_callers": [],
                                    "spec_deviations": ["clamp.nonneg(-5) returned -5 instead of 0"],
                                    "scratch_files": [],
                                    "reason": "Adversarial probe failed: nonneg(-5) == -5",
                                    "next_action": "Use `max(0, x)` in clamp.nonneg(x).",
                                }),
                                "tool_calls": [],
                                "finish_reason": "stop",
                                "usage": {"prompt_tokens": 1200, "completion_tokens": 80},
                            }
                        return {
                            "role": "assistant",
                            "content": json.dumps({
                                "passed": True,
                                "status": "passed",
                                "missing_callers": [],
                                "spec_deviations": [],
                                "scratch_files": [],
                                "reason": "Probe verified max(0, x) handles negative inputs.",
                                "next_action": "",
                            }),
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 1100, "completion_tokens": 40},
                        }

                    self.builder_turn += 1
                    if self.builder_turn == 1:
                        # Buggy first draft: forgets negative numbers!
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "b1",
                                "name": "write",
                                "arguments": {
                                    "path": "clamp.py",
                                    "content": "def nonneg(x):\n    return x if x != 0 else 0\n",
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 900, "completion_tokens": 40},
                        }
                    if self.builder_turn == 2:
                        return {
                            "role": "assistant",
                            "content": 'Drafted.\n{"status": "completed", "summary": "Wrote nonneg", "artifacts_written": ["clamp.py"], "uncertainties": []}',
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 1000, "completion_tokens": 30},
                        }
                    if self.builder_turn == 3:
                        # Warm repair fixes bug!
                        return {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "b3",
                                "name": "write",
                                "arguments": {
                                    "path": "clamp.py",
                                    "content": "def nonneg(x):\n    return max(0, x)\n",
                                },
                            }],
                            "finish_reason": "tool_calls",
                            "usage": {"prompt_tokens": 1200, "completion_tokens": 40},
                        }
                    return {
                        "role": "assistant",
                        "content": 'Fixed.\n{"status": "completed", "summary": "Fixed nonneg", "artifacts_written": ["clamp.py"], "uncertainties": []}',
                        "tool_calls": [],
                        "finish_reason": "stop",
                        "usage": {"prompt_tokens": 1300, "completion_tokens": 30},
                    }

            cfg = merge_config(
                eval_cfg,
                {
                    "trial_token_ledger": {"prompt": 0, "completion": 0, "total": 0},
                    "require_green_closure": False,
                },
            )
            shared_llm = _ExecCriticLLM()
            sess = StrategistSession(
                cwd=tmp,
                config=cfg,
                llm_builder=lambda role=None: (shared_llm, {"model": "stub/v5b-exec-critic", "cost": {}}),
            )
            res = sess.run_turn("Update nonneg(x) in clamp.py so negative inputs return 0 and non-negative inputs return x.")
            self.assertEqual(res["verifier_tier"], "tier2_after_repair")
            with open(os.path.join(tmp, "clamp.py"), "r", encoding="utf-8") as h:
                self.assertIn("max(0, x)", h.read())


if __name__ == "__main__":
    unittest.main()
