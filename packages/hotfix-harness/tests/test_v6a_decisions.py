"""V6a decision spine: routing slot, doctrine beats, repair policy, and the prefix line."""

import json
import os
import tempfile
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.mmu.compiler import compile_four_zone_frame
from hotfix_harness.roles.beats import legal_choices, plan_beat, repair_policy, run_decide
from hotfix_harness.roles.handoffs import load_ledger
from hotfix_harness.roles.specialists import execute_specialist_loop
from hotfix_harness.roles.strategist import _emit_repair_disposition, classify_turn_routing


def _contract(role, objective, paths=None):
    """Return a minimal task contract for a specialist loop."""
    return {
        "task_id": "T_v6a",
        "role": role,
        "objective": objective,
        "non_goals": [],
        "locked_contracts": [],
        "evidence_pointers": [],
        "allowed_paths": list(paths or ["**"]),
        "acceptance_checks": [],
    }


class _ChatStub:
    """Assistant turns with no tool calls, plus an optional closing ``call()`` body."""

    def __init__(self, call_body=None, call_raises=False):
        self.model = "stub/qwen"
        self.service = "openai"
        self.chat_calls = 0
        self.call_calls = 0
        self.call_body = call_body
        self.call_raises = call_raises
        self.last_usage = {"prompt_tokens": 12, "completion_tokens": 4, "cached_tokens": 0}

    def chat(self, messages, tools=None, params=None, **kwargs):
        self.chat_calls += 1
        return {
            "role": "assistant",
            "content": "Looked at the file and left the verdict for the closer.",
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 20, "completion_tokens": 8, "cached_tokens": 0},
        }

    def call(self, msgs, params=None, **kwargs):
        self.call_calls += 1
        self.invoked_msgs = msgs
        if self.call_raises:
            raise RuntimeError("closing thought down")
        if self.call_body is None:
            return ["{}"]
        return [self.call_body]


class _FakeDecisionClient:
    """A decision model whose ``call`` records the invocation and then fails."""

    is_decision_model = True

    def __init__(self):
        self.calls = 0

    def call(self, state, questions, params=None):
        self.calls += 1
        raise RuntimeError("decision model down")


class _RaisingBuilder:
    """Gateway stand-in that must not be asked for a model on a policy disposition."""

    def __init__(self):
        self.events = []

    def llm_builder(self, role=None):
        raise AssertionError("verifier_blocked must not call a model")

    def _emit(self, payload):
        self.events.append(payload)


class _PhaseReplay:
    """Replay one builder-phase choice the way ``DM.from_llm`` expects it."""

    def __init__(self, choice):
        self.choice = choice
        self.calls = []
        self.service = "openai"
        self.model = "replay"

    def call(self, msgs, params=None, **kwargs):
        self.calls.append(msgs)
        text = ""
        if isinstance(msgs, list) and msgs:
            text = str(msgs[0].get("content") or "")
        marker = "QUESTIONS:\n"
        questions = json.loads(text.split(marker, 1)[1])
        qid = next(iter(questions))
        body = {qid: {"type": "choice", "choice": self.choice}}
        return [json.dumps(body)]


class V6aDecisionTests(unittest.TestCase):
    """Cover the S1 slot, doctrine, repair, the closing handoff, and the prefix line."""

    def test_decision_client_is_the_object_invoked_and_failure_stays_single_specialist(self):
        """``dm`` is passed as ``llm``. A failed call does not fall through to ``planned_dag``."""
        client = _FakeDecisionClient()
        picked = classify_turn_routing(
            "multi-module refactor of the billing package",
            dm=client,
        )
        self.assertEqual(picked, "single_specialist")
        self.assertEqual(client.calls, 1)
        self.assertEqual(
            classify_turn_routing("multi-module refactor of the billing package"),
            "planned_dag",
        )

    def test_first_builder_beat_is_doctrine_with_zero_phase_calls(self):
        """Lane A style first beat edits, does not call DECIDE, and continues once on an empty turn."""
        events = []
        llm = _ChatStub()
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"), auto_flush=False)
            out = execute_specialist_loop(
                contract=_contract("builder", "Fix the rate in rate.py", ["rate.py"]),
                hop=1,
                run_id="r_v6a_builder",
                llm=llm,
                model_spec={"model": "stub/qwen"},
                config=dict(DEFAULT_CONFIG, lane="A"),
                cwd=tmp,
                artifact_store=store,
                emit_event=events.append,
            )
        decisions = [ev for ev in events if ev.get("type") == "hotfix_decision"]
        self.assertGreaterEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["source"], "doctrine")
        self.assertEqual(decisions[0]["choice"], "edit")
        self.assertIn("edit", decisions[0]["allow"])
        self.assertNotIn("bash_scoped", decisions[0]["allow"])
        self.assertEqual(out["stats"].get("phase_calls") or 0, 0)
        self.assertEqual(llm.chat_calls, 2)
        log = out["memory"].get_var("decision_log") or []
        self.assertEqual(log[0]["source"], "doctrine")
        self.assertEqual(log[-1]["reason"], "empty_tool_turn")

    def test_commit_draft_rebinds_allow_to_edit(self):
        """A draft cue with no draft is doctrine and the allow set is the edit class."""
        preview = plan_beat(
            {
                "role": "builder",
                "beat": 2,
                "has_draft": False,
                "last_observation": "still reading",
                "governor_cue": "COMMIT_DRAFT",
                "lease_valid": True,
                "named_paths": True,
            },
            ["edit", "write", "read_slice", "grep", "bash_scoped", "delegate_task"],
        )
        self.assertFalse(preview["needs_model"])
        self.assertEqual(preview["record"]["choice"], "edit")
        self.assertEqual(preview["record"]["reason"], "commit_draft")
        self.assertEqual(preview["record"]["allow"], ["edit", "write", "read_slice"])

    def test_delegate_is_removed_by_lease_and_by_caps(self):
        """A covered lease, two scouts, or one debugger each drop ``delegate``."""
        base = {"role": "builder", "lease_valid": True, "out_of_lease": False, "scout_calls": 0, "debugger_calls": 0}
        self.assertNotIn("delegate", legal_choices(base))
        uncovered = dict(base, lease_valid=False, out_of_lease=True)
        self.assertIn("delegate", legal_choices(uncovered))
        capped = dict(uncovered, scout_calls=2)
        self.assertNotIn("delegate", legal_choices(capped))
        debug_cap = dict(uncovered, debugger_calls=1)
        self.assertNotIn("delegate", legal_choices(debug_cap))

    def test_verifier_blocked_is_policy_and_makes_no_model_call(self):
        """The ladder blocks without asking the decision client."""
        outcome = {"passed": False, "verification_level": "verifier_blocked", "inconclusive": False}
        policy = repair_policy(outcome, {"eligible": True, "passed": True})
        self.assertFalse(policy["model_needed"])
        self.assertEqual(policy["source"], "policy")
        self.assertEqual(policy["choice"], "blocked")
        gateway = _RaisingBuilder()
        choice = _emit_repair_disposition(gateway, outcome, {"eligible": True, "passed": True}, 1)
        self.assertEqual(choice, "blocked")
        self.assertEqual(gateway.events[0]["source"], "policy")
        self.assertEqual(gateway.events[0]["type"], "hotfix_decision")

    def test_scout_closing_thought_persists_a_capped_handoff(self):
        """A successful close writes the ledger. A failed close still returns a verdict."""
        spans = []
        for index in range(10):
            spans.append({
                "path": "mod_%d.py" % index,
                "lines": "1-4",
                "tag": "target",
                "reason": "symbol",
            })
        body = json.dumps({
            "status": "completed",
            "summary": "Localized the rate helper.",
            "spans": spans,
            "evidence": ["rate.py:1-4"],
            "artifacts_written": [],
            "uncertainties": [],
        })
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(os.path.join(tmp, ".tfc"), auto_flush=False)
            out = execute_specialist_loop(
                contract=_contract("scout", "Find load_rate", []),
                hop=1,
                run_id="r_v6a_scout",
                llm=_ChatStub(call_body=body),
                model_spec={"model": "stub/qwen"},
                config=DEFAULT_CONFIG,
                cwd=tmp,
                artifact_store=store,
            )
            self.assertEqual(out["verdict"]["summary"], "Localized the rate helper.")
            self.assertEqual(len(out["verdict"].get("spans") or []), 8)
            rows = load_ledger(tmp)
            self.assertTrue(rows)
            self.assertIn("Localized the rate helper.", rows[-1].get("summary") or "")

            rescued = execute_specialist_loop(
                contract=_contract("scout", "Find load_rate", []),
                hop=1,
                run_id="r_v6a_scout_rescue",
                llm=_ChatStub(call_raises=True),
                model_spec={"model": "stub/qwen"},
                config=DEFAULT_CONFIG,
                cwd=tmp,
                artifact_store=store,
            )
            self.assertTrue(rescued["verdict"].get("summary"))

    def test_builder_phase_cassette_replays_verify(self):
        """A recorded phase answer is the choice ``run_decide`` applies."""
        replay = _PhaseReplay("verify")
        cassette = {
            "name": "builder_phase",
            "choice": "verify",
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "builder_phase.cassette.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(cassette, handle)
            with open(path, "r", encoding="utf-8") as handle:
                recorded = json.load(handle)
        self.assertEqual(recorded["choice"], "verify")
        picked, source, _usage, _margin, _confidence = run_decide(
            "builder_phase",
            replay,
            "Choose the next move class for the builder.",
            ["read", "edit", "verify", "stop"],
            "edit",
            {"task": "check the edit", "last_observation": "draft written"},
        )
        self.assertEqual(picked, "verify")
        self.assertEqual(source, "model")
        self.assertEqual(len(replay.calls), 1)

    def test_decision_line_does_not_change_zone1_or_zone2(self):
        """Two beats that differ only in the decision line keep the same prefix bytes."""
        mem = MEMORY()
        mem.add_msg("user", "Fix the rate helper.")
        mem.add_msg("assistant", "I will edit rate.py.")
        role = {"role": "builder", "hop": 1, "disposition": "Builder edits the leased files."}
        contract = {"task_id": "T1", "objective": "Set the rate."}
        first, _tools_a, _tel_a = compile_four_zone_frame(
            mem,
            role_spec=role,
            contract_or_rules=contract,
            runtime_tail={"decision_line": "Decision beat 1: edit (source=doctrine, cue=lane_a_or_named_paths). Tools: edit."},
            config=DEFAULT_CONFIG,
        )
        second, _tools_b, _tel_b = compile_four_zone_frame(
            mem,
            role_spec=role,
            contract_or_rules=contract,
            runtime_tail={"decision_line": "Decision beat 2: verify (source=doctrine, cue=check_after_edit). Tools: bash_scoped."},
            config=DEFAULT_CONFIG,
        )

        def _prefix(messages):
            kept = []
            for msg in messages:
                text = str(msg.get("content") or "")
                if text.startswith("Decision beat "):
                    continue
                kept.append(msg)
            return kept

        self.assertEqual(
            json.dumps(_prefix(first), sort_keys=True),
            json.dumps(_prefix(second), sort_keys=True),
        )
        self.assertTrue(str(first[-1].get("content") or "").startswith("Decision beat 1:"))
        self.assertTrue(str(second[-1].get("content") or "").startswith("Decision beat 2:"))
        self.assertNotIn("spec_accumulator", json.dumps(first))


if __name__ == "__main__":
    unittest.main()
