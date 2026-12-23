"""Comprehensive V2a test suite verifying P1-P6 optimizations, invariants, and escalations."""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.llm_factory import ResilientTimeoutLLM, default_call_params, resolve_model_spec
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages
from hotfix_harness.roles.specialists import _build_zone2_specialist_brief, execute_specialist_loop, strip_trailing_verdict_json
from hotfix_harness.roles.strategist import StrategistSession, run_tier1_deterministic_checks
from hotfix_harness.tools import build_monolithic_workspace_tools, build_specialist_tools


def _init_git_repo(folder):
    """Initialize a temporary git repository for undo and Tier 1 check tests."""
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=folder, check=True)


class V2aOptimizationsTests(unittest.TestCase):
    """Verify P1-P6 architectural upgrades in ThoughtFlow Coder V2a."""

    def test_p1_read_slice_zero_double_numbering_unpack_context_and_rung4_edit(self):
        """135-line slices return inline in 1 turn; 380-line slices store raw un-numbered Plane B text; Rung 4 strips gutters."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            ctx = {
                "cwd": tmp,
                "config": DEFAULT_CONFIG,
                "allowed_paths": ["**"],
                "artifact_store": store,
                "mutated_paths": [],
            }
            spec_tools = {t.name: t for t in build_specialist_tools("builder", ctx)}
            mono_tools = {t.name: t for t in build_monolithic_workspace_tools(ctx)}
            self.assertIn("unpack_context", mono_tools)

            # 1) 135-line Python module stays <= 2,200 tokens and returns clean single-numbered code in 1 turn.
            medium_lines = ['def fn_%03d(x):\n    """Compute %d."""\n    return x + %d\n' % (i, i, i) for i in range(45)]
            with open(os.path.join(tmp, "medium_mod.py"), "w", encoding="utf-8") as handle:
                handle.write("".join(medium_lines))

            inline_out = spec_tools["read_slice"]({"path": "medium_mod.py", "start_line": 1, "limit": 140})
            self.assertIn("def fn_044(x):", inline_out)
            self.assertNotIn("snipped -> artifact_id=", inline_out)
            self.assertEqual(len(store.list_records()), 0)

            # 2) Oversized 380-line dense module offloads RAW UN-NUMBERED text and never double-numbers on unpack.
            dense_lines = [
                'def dense_handler_%03d(payload):\n    """Process payload %03d with long descriptive context padding %s."""\n    return payload.get("key_%03d", %d)\n'
                % (i, i, "alpha_beta_gamma_" * 4, i, i)
                for i in range(130)
            ]
            with open(os.path.join(tmp, "dense_mod.py"), "w", encoding="utf-8") as handle:
                handle.write("".join(dense_lines))

            snipped_out = spec_tools["read_slice"]({"path": "dense_mod.py", "start_line": 1, "limit": 390})
            self.assertIn("snipped -> artifact_id=", snipped_out)
            records = store.list_records()
            self.assertEqual(len(records), 1)
            art_id = records[0]["artifact_id"]

            raw_stored = store.get_text(art_id)
            self.assertTrue(raw_stored.startswith("def dense_handler_000"))
            self.assertNotIn("     1|", raw_stored)

            unpacked = mono_tools["unpack_context"]({"id": art_id, "start_line": 61, "end_line": 70})
            self.assertIn("    61|", unpacked)
            self.assertNotIn("    61|    ", unpacked.replace("    61|    \"", "").replace("    61|    return", ""))
            # Ensure zero double line numbering like "    61|    61|".
            self.assertNotRegex(unpacked, r"\d+\|\s*\d+\|")

            # 3) Rung 4 edit recovery strips accidental '%6d|' gutters copied from read_slice.
            edit_res = spec_tools["edit"]({
                "path": "medium_mod.py",
                "edits": [{
                    "oldText": "     1|def fn_000(x):\n     2|    \"\"\"Compute 0.\"\"\"\n     3|    return x + 0",
                    "newText": "     1|def fn_000(x):\n     2|    \"\"\"Compute 0.\"\"\"\n     3|    return x + 1000",
                }],
            })
            self.assertIn("Edited medium_mod.py", edit_res)
            self.assertIn("forgiving match", edit_res)
            with open(os.path.join(tmp, "medium_mod.py"), "r", encoding="utf-8") as handle:
                updated_body = handle.read()
            self.assertIn("return x + 1000", updated_body)
            self.assertNotIn("1|def fn_000", updated_body)

    def test_p1_stage2_batched_zone3_snipping_and_p5_immutable_prefix_lazy_zone4(self):
        """Aged user/assistant/tool messages snip in 6-msg batches into msg_*; Zone 3 bytes stay immutable; Zone 4 is lazy."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            mem = MEMORY()
            role_spec = {"role": "builder", "hop": 1, "disposition": "Builder role."}

            # Step 1 (low usage, plenty of steps remaining): Zone 4 <live_tail> is omitted completely!
            mem.add_msg("user", "Initial short prompt")
            msgs_step1, _, tel_step1 = compile_four_zone_frame(
                mem,
                role_spec=role_spec,
                contract_or_rules={"task_id": "T1"},
                runtime_tail={"current_step": 1, "max_steps": 24},
                config=DEFAULT_CONFIG,
                artifact_store=store,
            )
            self.assertEqual(tel_step1["zone4_tokens"], 0)
            self.assertFalse(any("<live_tail>" in str(m.get("content", "")) for m in msgs_step1))

            # Add 15 bulky messages (>600 tokens each) across user, assistant, and tool roles.
            for idx in range(15):
                long_blob = ("Line %03d_%03d: detailed diagnostic payload segment for verification.\n" % (idx, idx)) * 55
                if idx % 3 == 0:
                    mem.add_msg("assistant", long_blob)
                elif idx % 3 == 1:
                    mem.add_msg("user", long_blob)
                else:
                    mem.add_msg("tool", long_blob, tool_call_id="tc_%d" % idx, name="grep")

            legacy_cfg = merge_config(DEFAULT_CONFIG, {"append_only_zone3": False})
            # Total active messages = 16; keep_recent = 8 -> raw_cutoff = 8 -> batch(6) frontier = 6.
            msgs_a, _, tel_a = compile_four_zone_frame(
                mem,
                role_spec=role_spec,
                contract_or_rules={"task_id": "T1"},
                runtime_tail={"current_step": 10, "max_steps": 24},
                config=legacy_cfg,
                artifact_store=store,
            )
            self.assertGreater(tel_a["zone3_snipped_messages"], 0)
            archived_msgs = store.list_records(kind="message_archive")
            self.assertTrue(len(archived_msgs) >= 4)
            self.assertTrue(archived_msgs[0]["artifact_id"].startswith("msg_"))

            # Append 1 more short message (active = 17 -> raw_cutoff = 9 -> frontier STILL 6!):
            # Prefix wire bytes for messages 0..len(msgs_a)-1 must stay 100% byte-identical!
            mem.add_msg("user", "Short follow-up step within same 6-message batch")
            msgs_b, _, _ = compile_four_zone_frame(
                mem,
                role_spec=role_spec,
                contract_or_rules={"task_id": "T1"},
                runtime_tail={"current_step": 11, "max_steps": 24},
                config=legacy_cfg,
                artifact_store=store,
            )
            wire_a = prepare_wire_messages(msgs_a, service="openai")
            wire_b = prepare_wire_messages(msgs_b, service="openai")
            self.assertEqual(
                json.dumps(wire_a, sort_keys=True),
                json.dumps(wire_b[:len(wire_a)], sort_keys=True),
            )

            # Force Zone 4 emission via remaining_steps <= 5: verify standalone user message, ZERO mutation of wire_b[-1]!
            msgs_with_tail, _, tel_tail = compile_four_zone_frame(
                mem,
                role_spec=role_spec,
                contract_or_rules={"task_id": "T1"},
                runtime_tail={"current_step": 21, "max_steps": 24},
                config=legacy_cfg,
                artifact_store=store,
            )
            self.assertGreater(tel_tail["zone4_tokens"], 0)
            self.assertEqual(len(msgs_with_tail), len(msgs_b) + 1)
            self.assertEqual(msgs_with_tail[-2]["content"], msgs_b[-1]["content"])
            self.assertIn("<live_tail>", msgs_with_tail[-1]["content"])

    def test_p3_role_reasoning_effort_max_tokens_400_fallback_and_thought_usage_tracking(self):
        """Roles default to reasoning={'effort': 'low'} + role max_tokens; --thinking high overrides; THOUGHT usage is tracked."""
        scout_spec = resolve_model_spec(DEFAULT_CONFIG, role="scout", provider="openrouter", model="z-ai/glm-5.3")
        scout_params = default_call_params(scout_spec)
        self.assertEqual(scout_params["max_tokens"], DEFAULT_CONFIG["role_max_output_tokens"]["scout"])
        self.assertEqual(scout_params.get("reasoning"), {"effort": "low"})

        builder_spec = resolve_model_spec(DEFAULT_CONFIG, role="builder", provider="openrouter", model="z-ai/glm-5.3")
        self.assertEqual(default_call_params(builder_spec)["max_tokens"], DEFAULT_CONFIG["role_max_output_tokens"]["builder"])

        # Explicit --thinking high overrides role default 'low'.
        high_spec = resolve_model_spec(DEFAULT_CONFIG, role="scout", provider="openrouter", model="z-ai/glm-5.3", thinking="high")
        self.assertEqual(default_call_params(high_spec).get("reasoning"), {"effort": "high"})

        # Local AI-SERVER-01 binary Qwen template stays False unless thinking is explicitly requested.
        local_spec = resolve_model_spec(DEFAULT_CONFIG, role="scout", provider="ai-server-01", model="default")
        self.assertEqual(default_call_params(local_spec).get("chat_template_kwargs"), {"enable_thinking": False})

        # ResilientTimeoutLLM wraps call() AND strips unsupported reasoning on HTTP 400.
        class FlakyReasoningLLM:
            service = "openai"
            model = "z-ai/glm-5.3"

            def __init__(self):
                self.default_params = {"max_tokens": 1536, "reasoning": {"effort": "low"}}
                self.calls = 0
                self.last_usage = None

            def chat(self, messages, tools=None, params=None, **kwargs):
                self.calls += 1
                if "reasoning" in self.default_params or (params and "reasoning" in params):
                    raise RuntimeError("HTTP 400 Bad Request: Unsupported parameter: reasoning")
                return {
                    "role": "assistant",
                    "content": "Plain prose without inline JSON.",
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 200, "completion_tokens": 40, "cached_tokens": 100},
                }

            def call(self, msg_list, params=None, **kwargs):
                self.last_usage = {"prompt_tokens": 150, "completion_tokens": 30, "cached_tokens": 50}
                return [json.dumps({
                    "status": "completed",
                    "summary": "Extracted via fallback THOUGHT.",
                    "artifacts_written": [],
                    "evidence": [],
                    "locked_micro_decisions": [],
                    "uncertainties": [],
                    "recommended_next": "",
                })]

        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"), auto_flush=False)
            wrapped = ResilientTimeoutLLM(FlakyReasoningLLM(), wall_timeout_s=20, max_retries=2)
            out = execute_specialist_loop(
                contract={
                    "task_id": "T_usage",
                    "role": "scout",
                    "objective": "Summarize module",
                    "non_goals": [],
                    "locked_contracts": [],
                    "evidence_pointers": [],
                    "allowed_paths": [],
                    "acceptance_checks": [],
                },
                hop=1,
                run_id="r001_h1_scout",
                llm=wrapped,
                model_spec={"model": "z-ai/glm-5.3", "cost": {"input": 0.0608, "output": 4.4, "cacheRead": 0.0565}},
                config=merge_config(DEFAULT_CONFIG, {"deterministic_fast_path_verdict": False}),
                cwd=tmp,
                artifact_store=store,
            )
            # Both chat() (200 prompt, 40 completion) AND fallback THOUGHT.call() (150 prompt, 30 completion) are metered!
            self.assertEqual(out["stats"]["calls"], 2)
            self.assertEqual(out["stats"]["prompt_tokens"], 350)
            self.assertEqual(out["stats"]["completion_tokens"], 70)
            self.assertGreater(out["stats"]["cost_usd"], 0.0)

    def test_p6_evidence_hydration_and_debounced_artifact_index_flush(self):
        """Zone 2 hydrates path:start-end slices up to cap; auto_flush=False writes index.json only on flush()."""
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "billing"), exist_ok=True)
            with open(os.path.join(tmp, "billing", "calc.py"), "w", encoding="utf-8") as handle:
                for i in range(1, 31):
                    handle.write("LINE_%02d = %d\n" % (i, i * 10))

            brief = _build_zone2_specialist_brief(
                contract={
                    "task_id": "T_ev",
                    "role": "builder",
                    "objective": "Update LINE_12",
                    "evidence_pointers": ["billing/calc.py:10-15"],
                },
                cwd=tmp,
                config=DEFAULT_CONFIG,
            )
            self.assertIn("<pinned_evidence>", brief)
            self.assertIn("LINE_12 = 120", brief)
            self.assertNotIn("LINE_28 = 280", brief)

            store = ArtifactStore(os.path.join(tmp, ".tfc"), auto_flush=False)
            rec = store.put("payload alpha", prefix="obs")
            self.assertFalse(os.path.exists(store.index_path))
            store.flush()
            self.assertTrue(os.path.exists(store.index_path))
            reloaded = ArtifactStore(os.path.join(tmp, ".tfc"))
            self.assertIsNotNone(reloaded.get_meta(rec["artifact_id"]))

    # V8A default replaces the V7C Lane A critic close; this test pins the V7C path (kill switch off).
    @mock.patch.dict(DEFAULT_CONFIG, {"enable_v8a_lane_a_spine": False, "enable_v8d_adaptive_spine": False})
    def test_p2_p4_fast_path_clean_reply_tier1_repair_and_tier2_escalation(self):
        """Fast-path repairs a Tier-1 failure (warm builder, then debugger), then the verifier confirms; >2 files are Tier-1 ineligible."""
        self.assertEqual(
            strip_trailing_verdict_json('Answer is 55.\n\n{"status": "completed", "summary": "55", "artifacts_written": [], "uncertainties": []}'),
            "Answer is 55.",
        )

        # Case A: Localized 1-file bugfix where builder's first edit fails unittest -> Tier 1 catches it -> debugger fixes -> Tier 1 passes!
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            os.makedirs(os.path.join(tmp, "tests"), exist_ok=True)
            with open(os.path.join(tmp, "calc.py"), "w", encoding="utf-8") as h:
                h.write("def double(x):\n    return x + 1\n")
            with open(os.path.join(tmp, "tests", "test_calc.py"), "w", encoding="utf-8") as h:
                h.write(
                    "import unittest\nfrom calc import double\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_d(self):\n        self.assertEqual(double(5), 10)\n"
                )
            subprocess.run(["git", "add", "."], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)

            class FastPathRepairLLM:
                service = "openai"
                model = "fp-repair"

                def chat(self, messages, tools=None, **kwargs):
                    sys_txt = (messages[0]["content"] if messages else "").lower()
                    has_tool = any(m.get("role") == "tool" for m in messages)
                    if "**builder**" in sys_txt:
                        if not has_tool:
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "b1",
                                    "name": "edit",
                                    "arguments": {"path": "calc.py", "edits": [{"oldText": "return x + 1", "newText": "return x * 3"}]},
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 180, "completion_tokens": 25},
                            }
                        return {
                            "role": "assistant",
                            "content": 'Updated calc.py.\n{"status": "completed", "summary": "Updated calc.py", "artifacts_written": ["calc.py"], "uncertainties": []}',
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 200, "completion_tokens": 25},
                        }
                    if "**debugger**" in sys_txt:
                        if not has_tool:
                            return {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "d1",
                                    "name": "edit",
                                    "arguments": {"path": "calc.py", "edits": [{"oldText": "return x * 3", "newText": "return x * 2"}]},
                                }],
                                "finish_reason": "tool_calls",
                                "usage": {"prompt_tokens": 200, "completion_tokens": 25},
                            }
                        return {
                            "role": "assistant",
                            "content": 'Fixed double(x) in calc.py to return x * 2; tests pass.\n{"status": "completed", "summary": "Fixed calc.py", "artifacts_written": ["calc.py"], "uncertainties": []}',
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 210, "completion_tokens": 25},
                        }
                    if "**verifier**" in sys_txt:
                        return {
                            "role": "assistant",
                            "content": 'unittest passes; double(5) == 10.\n{"passed": true, "reason": "tests/test_calc.py passes", "next_action": ""}',
                            "tool_calls": [],
                            "finish_reason": "stop",
                            "usage": {"prompt_tokens": 150, "completion_tokens": 20},
                        }
                    raise AssertionError("Hop 0 Strategist should not be invoked on the V4a fast path!")

            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (FastPathRepairLLM(), {"model": "fp-repair", "cost": {}}),
            )
            res = sess.run_turn("Fix double(x) in calc.py so tests/test_calc.py passes.")
            self.assertEqual(res["execution_route"], "fast_path")
            # V4a: Tier-1 failure -> warm builder repair -> debugger -> round 2 clean-room verifier.
            self.assertEqual(res["verifier_tier"], "tier2_after_repair")
            self.assertEqual(res["unverified_tasks"], [])
            self.assertNotIn('"status":', res["reply"])
            self.assertIn("Fixed double(x)", res["reply"])
            self.assertEqual(res["metrics"]["strategist_stats"]["calls"], 0)
            self.assertEqual(res["metrics"]["roles_invoked"], ["builder", "builder", "debugger", "verifier"])
            # Multi-turn memory continuity + 30ms git undo work seamlessly!
            self.assertEqual(len(sess.memory.get_llm_msgs()), 2)
            self.assertTrue(sess.work_graph.undo_task("T1")["ok"])

        # Case B: Mutating 3 files (> tier1_max_mutated_files=2) automatically escalates to Tier 2 Clean-Room Verifier!
        with tempfile.TemporaryDirectory() as tmp2:
            _init_git_repo(tmp2)
            for fn in ("a.py", "b.py", "c.py"):
                with open(os.path.join(tmp2, fn), "w", encoding="utf-8") as h:
                    h.write("V = 1\n")
            subprocess.run(["git", "add", "."], cwd=tmp2, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp2, check=True)

            t1_multi = run_tier1_deterministic_checks(tmp2, {"allowed_paths": ["**"]}, ["a.py", "b.py", "c.py"], max_files=2)
            self.assertFalse(t1_multi["eligible"])


if __name__ == "__main__":
    unittest.main()
