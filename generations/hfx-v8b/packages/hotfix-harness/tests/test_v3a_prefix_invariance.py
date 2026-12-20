"""Unit tests for V3a W1: Byte-Immutable Append-Only Zone 3 & Single-Prefix Spine."""

import hashlib
import json
import tempfile
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.mmu.compiler import compile_four_zone_frame, prepare_wire_messages
from hotfix_harness.roles.strategist import _infer_fast_path_role, classify_turn_routing


def _wire_hash(msgs):
    """Return a deterministic SHA-256 digest of compiled OpenAI wire messages."""
    return hashlib.sha256(json.dumps(msgs, sort_keys=True).encode("utf-8")).hexdigest()


class V3aPrefixInvarianceTests(unittest.TestCase):
    """Verify V3a append-only Zone 3 prefix byte invariance and single-prefix routing."""

    def test_append_only_zone3_prefix_stays_byte_identical_across_20_turns(self):
        """Prefix sha256(messages[0..k]) must never drift across turns 1..20 within an epoch."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(tmp)
            mem = MEMORY()
            role_spec = {"role": "builder", "hop": 1, "disposition": "Single-prefix builder."}
            mem.add_msg("user", "Solve the issue in pkg/core.py cleanly.")

            prev_wire = None
            for step in range(1, 21):
                if step > 1:
                    # Append bulky tool + assistant turns that previously triggered 6-msg snipping.
                    blob = ("Diagnostic output line %02d for verification check.\n" % step) * 45
                    mem.add_msg("assistant", "Checking step %d." % step)
                    mem.add_msg("tool", blob, tool_call_id="tc_%d" % step, name="bash_scoped")

                compiled, _, tel = compile_four_zone_frame(
                    mem,
                    role_spec=role_spec,
                    contract_or_rules={"task_id": "T_V3A"},
                    runtime_tail={"current_step": step, "max_steps": 40},
                    config=DEFAULT_CONFIG,
                    artifact_store=store,
                )
                self.assertEqual(tel["zone3_snipped_messages"], 0)
                self.assertEqual(tel["zone4_tokens"], 0)

                wire = prepare_wire_messages(compiled, service="openai")
                if prev_wire is not None:
                    self.assertEqual(
                        _wire_hash(prev_wire),
                        _wire_hash(wire[:len(prev_wire)]),
                        "KV-cache prefix mutated at step %d!" % step,
                    )
                prev_wire = wire

    def test_single_prefix_routing_keeps_swe_and_container_prompts_on_builder(self):
        """Typical SWE-bench/SciCode/Terminal-Bench prompts stay on single_specialist builder."""
        swe_prompt = (
            "The authentication subsystem fails when migrating sessions across the proxy layer. "
            "Investigate and resolve the regression in auth/session.py."
        )
        self.assertEqual(classify_turn_routing(swe_prompt, config=DEFAULT_CONFIG), "single_specialist")
        self.assertEqual(_infer_fast_path_role(swe_prompt, config=DEFAULT_CONFIG), "builder")

        readonly_prompt = "Summarize what tfc/ext/policy.py does."
        self.assertEqual(classify_turn_routing(readonly_prompt, config=DEFAULT_CONFIG), "single_specialist")
        self.assertEqual(_infer_fast_path_role(readonly_prompt, config=DEFAULT_CONFIG), "scout")

        huge_refactor = "Perform a multi-module refactor across all modules touching six files."
        self.assertEqual(classify_turn_routing(huge_refactor, config=DEFAULT_CONFIG), "planned_dag")


if __name__ == "__main__":
    unittest.main()
