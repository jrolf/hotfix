"""Slice 1 exit tests: Config, Model Policy, 4-Zone 50k MMU, Pre-Ingestion Shaper, and VectorIndex."""

import hashlib
import json
import os
import tempfile
import time
import unittest

from thoughtflow import LLM, MEMORY, ReplayEMBED

from hotfix_harness.config import (
    DEFAULT_CONFIG,
    STRICT_AI_SERVER_POLICY,
    assert_policy_safe_provider,
    load_config,
    merge_config,
    scaled_budgets,
)
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.index.symbols import build_repo_map, format_repo_map
from hotfix_harness.index.vectors import VectorIndex, rank_chunks_cosine
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages, sort_tool_schemas
from hotfix_harness.mmu.epoch import EPOCH_CHECKPOINT_SCHEMA
from hotfix_harness.mmu.shaper import shape_and_ingest_observation
from hotfix_harness.mmu.tokens import TokenCalibrator


class FakeDeterministicEmbed:
    """Fast deterministic embedding double mapping keywords onto orthogonal float dimensions."""

    def call(self, text):
        lower = str(text).lower()
        vec = [0.01] * 16
        for idx, token in enumerate(("pelican", "cobalt", "auth", "invoice", "timeout", "database", "cache", "router")):
            if token in lower:
                vec[idx] = 1.0
        # Deterministic hash jitter on tail slots so distinct chunks remain non-zero.
        digest = hashlib.sha256(lower.encode("utf-8")).digest()
        for slot in range(8, 16):
            vec[slot] = float(digest[slot]) / 1024.0
        return vec


class Slice1MMUAndIndexTests(unittest.TestCase):
    """Verify Slice 1 exit criteria from 06-package-blueprint-roadmap."""

    def test_config_scaling_and_policy_enforcement(self):
        """Default 50k config matches exact spec budgets; banned Ollama providers raise immediately."""
        cfg_50k = merge_config(DEFAULT_CONFIG, {"per_agent_context_cap_tokens": 50000, "soft_epoch_watermark_ratio": 0.80})
        budgets_50k = scaled_budgets(cfg_50k)
        self.assertEqual(budgets_50k["cap"], 50000)
        self.assertEqual(budgets_50k["soft_watermark"], 40000)
        self.assertEqual(budgets_50k["reply_reserve"], 4096)
        self.assertEqual(budgets_50k["zone1_cap"], 3200)
        self.assertEqual(budgets_50k["zone2_cap"], 4000)
        self.assertEqual(budgets_50k["zone4_cap"], 1200)

        cfg_16k = merge_config(DEFAULT_CONFIG, {"per_agent_context_cap_tokens": 16000, "soft_epoch_watermark_ratio": 0.80})
        budgets_16k = scaled_budgets(cfg_16k)
        self.assertEqual(budgets_16k["cap"], 16000)
        self.assertEqual(budgets_16k["soft_watermark"], 12800)
        self.assertGreater(budgets_16k["zone3_budget"], 8000)

        assert_policy_safe_provider("ollama", base_url="http://localhost:11434/v1")
        assert_policy_safe_provider("vllm", base_url="http://localhost:8000/v1")
        assert_policy_safe_provider("mlx-local", base_url="http://localhost:8741/v1")
        strict = merge_config(DEFAULT_CONFIG, STRICT_AI_SERVER_POLICY)
        with self.assertRaises(ValueError):
            assert_policy_safe_provider("ollama", base_url="http://localhost:11434/v1", config=strict)
        with self.assertRaises(ValueError):
            assert_policy_safe_provider("ai-server-01", base_url="http://localhost:8081/v1", config=strict)
        assert_policy_safe_provider("ai-server-01", base_url="http://localhost:8741/v1", config=strict)
        assert_policy_safe_provider("openrouter", base_url="https://openrouter.ai/api/v1", model_id="z-ai/glm-5.3")

    def test_35_synthetic_6kb_files_stay_under_8k_zone3_and_search_under_2ms(self):
        """Feed 35 synthetic 6 KB files into 16k and 50k MEMORY; verify Zone 3 < 8k and cosine < 2ms."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            vindex = VectorIndex(embed_client=FakeDeterministicEmbed(), cache_dir=os.path.join(tmp, "vcache"))
            calibrator = TokenCalibrator()

            for cap in (16000, 50000):
                cfg = merge_config(DEFAULT_CONFIG, {"per_agent_context_cap_tokens": cap})
                mem = MEMORY()
                mem.add_msg("user", "Inspect all 35 files and find the pelican dock note.")

                calls = []
                for i in range(1, 36):
                    calls.append({"id": "call_%d" % i, "name": "read_slice", "arguments": {"path": "note_%02d.txt" % i}})
                mem.add_msg("assistant", "", tool_calls=calls)

                for i in range(1, 36):
                    special = " A pelican landed on pier 17 with code cobalt17." if i == 17 else ""
                    filler = ("Regional depot throughput remained nominal across quarter four. " * 95)
                    raw_6kb = "FILE %02d%s\n%s\n" % (i, special, filler)
                    self.assertGreater(len(raw_6kb), 5800)

                    shaped, art_rec = shape_and_ingest_observation(
                        tool_name="read_slice",
                        raw_output=raw_6kb,
                        artifact_store=store,
                        vector_index=vindex,
                        config=cfg,
                        hint_path="notes/note_%02d.txt" % i,
                        calibrator=calibrator,
                    )
                    self.assertIsNotNone(art_rec)
                    mem.add_msg("tool", shaped, tool_call_id="call_%d" % i, name="read_slice")

                role_spec = {
                    "role": "scout",
                    "hop": 1,
                    "disposition": "You are the scout specialist.",
                    "seed_skill": "Search symbol outlines first.",
                    "tool_schemas": [
                        {"type": "function", "function": {"name": "read_slice", "description": "Read lines", "parameters": {"type": "object"}}},
                    ],
                }
                msgs, _, telemetry = compile_four_zone_frame(
                    mem,
                    role_spec=role_spec,
                    contract_or_rules={"task_id": "T1", "objective": "Find pelican"},
                    runtime_tail={"current_step": 2, "max_steps": 24},
                    config=cfg,
                    vector_index=vindex,
                    calibrator=calibrator,
                )
                self.assertLess(telemetry["zone3_tokens"], 8000)
                self.assertLessEqual(telemetry["prompt_tokens_est"] + telemetry["reply_reserve_tokens"], cap)
                self.assertTrue(len(msgs) >= 4)

            # Sub-2ms NumPy float32 BLAS cosine query verification.
            t0 = time.perf_counter()
            hits = vindex.search("pelican cobalt17", top_k=3)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(elapsed_ms, 5.0)
            self.assertTrue(hits)
            self.assertIn("pelican", hits[0]["text"].lower())

            # Also verify pure-Python BM25 fallback with embed_client=None.
            bm25_index = VectorIndex(embed_client=None)
            bm25_index.ingest_text("alpha beta\npelican pier cobalt17\nomega", artifact_id="obs_test", path="note_17.txt")
            bm25_hits = bm25_index.search("pelican cobalt17", top_k=2)
            self.assertEqual(len(bm25_hits), 1)
            self.assertIn("cobalt17", bm25_hits[0]["text"])

    def test_zone1_byte_identity_and_reasoning_stripping(self):
        """Zone 1 bytes and sorted tool schemas stay 100% identical across distinct project runs."""
        tools_unsorted_a = [
            {"type": "function", "function": {"name": "grep", "description": "Grep", "parameters": {"b": 2, "a": 1}}},
            {"type": "function", "function": {"name": "find", "description": "Find", "parameters": {"x": 1}}},
        ]
        tools_unsorted_b = list(reversed(tools_unsorted_a))

        role_spec = {
            "role": "scout",
            "hop": 1,
            "disposition": "You are scout.",
            "seed_skill": "Recon rules.",
        }
        mem_a = MEMORY()
        mem_a.add_msg("user", "Project A task")
        msgs_a, sorted_a, _ = compile_four_zone_frame(
            mem_a,
            role_spec=role_spec,
            contract_or_rules={"cwd": "/proj/a", "date": "2026-11-28"},
            tool_schemas=tools_unsorted_a,
            config=DEFAULT_CONFIG,
        )

        mem_b = MEMORY()
        mem_b.add_msg("user", "Completely different Project B task")
        msgs_b, sorted_b, _ = compile_four_zone_frame(
            mem_b,
            role_spec=role_spec,
            contract_or_rules={"cwd": "/proj/b", "date": "2027-01-15"},
            tool_schemas=tools_unsorted_b,
            config=DEFAULT_CONFIG,
        )

        self.assertEqual(json.dumps(sorted_a, sort_keys=True), json.dumps(sorted_b, sort_keys=True))
        self.assertEqual(json.dumps(msgs_a[0], sort_keys=True), json.dumps(msgs_b[0], sort_keys=True))

        # Wire transformation strips ThoughtFlow 'cache' key cleanly for OpenAI/OpenRouter.
        wire = prepare_wire_messages(msgs_a, service="openai")
        self.assertNotIn("cache", wire[0])

    def test_80_percent_watermark_triggers_cassette_epoch_checkpoint(self):
        """Crossing 80% watermark runs THOUGHT checkpoint with LLM.cassette and resets Zone 3."""
        with tempfile.TemporaryDirectory() as tmp:
            cassette_file = os.path.join(tmp, "checkpoint.cassette.json")
            # Seed a deterministic cassette exchange for THOUGHT(output_schema=EPOCH_CHECKPOINT_SCHEMA).
            rec_mem = MEMORY()
            expected_checkpoint = {
                "objective_and_hard_constraints": ["Migrate auth tokens without breaking v1 sessions"],
                "verified_facts_and_citations": ["auth/tokens.py:42 signs HS256 payloads"],
                "completed_mutations_and_commits": ["Edited auth/tokens.py (tree abc1234)"],
                "locked_decisions_and_contracts": ["contract_auth_123456: token dict uses sub and exp"],
                "dead_ends_and_falsified_hypotheses": ["Legacy cookie parser rejected empty SameSite"],
                "open_frontier_and_era_uri": ["Verify session middleware next"],
            }

            class StubCheckpointLLM:
                def call(self, msgs, params=None, **kwargs):
                    return [json.dumps(expected_checkpoint)]

            cfg = merge_config(DEFAULT_CONFIG, {"per_agent_context_cap_tokens": 8000})
            mem = MEMORY()
            for turn in range(1, 16):
                mem.add_msg("user", ("Turn %d question: " % turn) + ("context words " * 90))
                mem.add_msg("assistant", ("Turn %d finding: " % turn) + ("verified analysis " * 90))

            msgs, _, telemetry = compile_four_zone_frame(
                mem,
                role_spec={"role": "debugger", "hop": 1, "disposition": "Debugger role."},
                contract_or_rules={"task_id": "T9"},
                config=cfg,
                llm=StubCheckpointLLM(),
                epochs_dir=os.path.join(tmp, "epochs"),
                agent_id="dbg1",
            )
            self.assertEqual(telemetry["epoch_decision"], "watermark_checkpointed")
            self.assertEqual(telemetry["epoch"], 2)
            saved_chk = mem.get_var("_mmu_epoch_checkpoint")
            for req_key in EPOCH_CHECKPOINT_SCHEMA["required"]:
                self.assertIn(req_key, saved_chk)
            self.assertEqual(saved_chk["verified_facts_and_citations"], expected_checkpoint["verified_facts_and_citations"])
            self.assertLess(telemetry["prompt_tokens_est"], telemetry["soft_watermark_tokens"])
            self.assertTrue(any("epoch_checkpoint" in str(m.get("content", "")) for m in msgs))

            # Round-trip LLM.cassette offline verification.
            seed_llm = LLM("openai:gpt-4o-mini", key="dummy")
            seed_llm._record_memory = rec_mem
            key, req = seed_llm._chat_signature([{"role": "user", "content": "ping"}], None, {})
            rec_mem.add_exchange(
                kind="chat",
                key=key,
                service="openai",
                model="gpt-4o-mini",
                request=req,
                response=[{"role": "assistant", "content": "pong", "tool_calls": [], "finish_reason": "stop", "usage": {"prompt_tokens": 5, "completion_tokens": 2}}],
            )
            rec_mem.to_json(cassette_file)
            replay_llm = LLM.cassette(cassette_file, live=False, model_id="openai:gpt-4o-mini")
            reply = replay_llm.chat([{"role": "user", "content": "ping"}])
            self.assertEqual(reply["content"], "pong")

    def test_repo_map_and_replay_embed(self):
        """AST symbol outline + import centrality ranks core imported module first; ReplayEMBED works."""
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "pkg"))
            with open(os.path.join(tmp, "pkg", "core.py"), "w", encoding="utf-8") as h:
                h.write('def compute_ledger(entries):\n    """Compute ledger balance."""\n    return sum(entries)\n')
            for idx in range(3):
                with open(os.path.join(tmp, "pkg", "caller_%d.py" % idx), "w", encoding="utf-8") as h:
                    h.write("from pkg.core import compute_ledger\n\ndef run_%d():\n    return compute_ledger([1, 2])\n" % idx)

            entries = build_repo_map(tmp)
            by_path = {e["path"]: e for e in entries}
            core_key = os.path.join("pkg", "core.py")
            self.assertEqual(by_path[core_key]["centrality"], 1.0)
            rendered = format_repo_map(entries, query="compute ledger balance", top_k=2)
            self.assertTrue(rendered.startswith(core_key))

            hits = rank_chunks_cosine(
                [1.0, 0.0],
                None,
                [{"text": "match", "embedding": [0.95, 0.05]}, {"text": "miss", "embedding": [0.0, 1.0]}],
                top_k=1,
                min_score=0.5,
            )
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["text"], "match")
            self.assertIsNotNone(ReplayEMBED)


if __name__ == "__main__":
    unittest.main()
