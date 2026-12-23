"""V7c Part C: stop paying for work that produces nothing.

Covers the per-call mechanisms in ``MMUAgent._apply_closing_discipline`` and the gateway's
empty-handoff re-ask (docs/HOTFIX_V7C_MASTER_PLAN.md C1-C4, B4, Measurement). The agents
here run without a model: each test calls ``_execute_tool`` the way the loop would, with
plain ``TOOL`` objects whose functions count their invocations.
"""

import os
import tempfile
import unittest
from unittest import mock

from thoughtflow import TOOL

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.roles import gateway as gateway_mod
from hotfix_harness.roles.gateway import AdmissionGateway, handoff_is_empty
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.specialists import _build_zone2_specialist_brief


def _tool(name, answers, calls):
    """Build a TOOL named ``name`` that returns ``answers(args)`` and logs each call."""
    def _fn(**kwargs):
        calls.append((name, kwargs))
        return answers(kwargs)
    return TOOL(name=name, description=name, parameters={"type": "object", "properties": {}}, fn=_fn)


def _agent(role, tools, config, events=None, agent_id=None):
    """Build a model-less MMUAgent for ``role`` sharing ``config``."""
    return MMUAgent(
        llm=None,
        tools=tools,
        role_spec={"role": role, "hop": 1, "disposition": role},
        config=config,
        agent_id=agent_id or role,
        emit_event=(events.append if events is not None else None),
    )


def _shared_config(**overrides):
    """Return a config carrying one shared turn memo, as the strategist builds it."""
    cfg = dict(DEFAULT_CONFIG)
    cfg["turn_search_memo"] = {}
    cfg.update(overrides)
    return cfg


class V7cSearchMemoTests(unittest.TestCase):
    """C2: exact repeats within a turn are answered from the shared memo."""

    def test_repeat_across_agents_is_answered_without_rerunning(self):
        """A builder repeating the scout's grep gets the scout's answer, labeled."""
        calls = []
        grep = _tool("grep", lambda a: "src/app.py:3:TARGET", calls)
        cfg = _shared_config()
        events = []
        scout = _agent("scout", [grep], cfg, events, agent_id="scout_1")
        builder = _agent("builder", [grep], cfg, events, agent_id="builder_1")

        first = scout._execute_tool("grep", {"pattern": "TARGET", "path": "."}, {"call_id": "a"})
        second = builder._execute_tool("grep", {"path": ".", "pattern": "TARGET"}, {"call_id": "b"})

        self.assertEqual(first, "src/app.py:3:TARGET")
        self.assertEqual(len(calls), 1)
        self.assertIn("[Already located earlier this turn by scout (scout_1)", second)
        self.assertIn("src/app.py:3:TARGET", second)
        self.assertEqual(builder.memo_hits, 1)
        self.assertTrue(any(e.get("type") == "hotfix_search_memo_hit" for e in events))

    def test_edit_clears_the_memo(self):
        """After a successful write, the same lookup runs again."""
        calls = []
        grep = _tool("grep", lambda a: "a.py:1:x", calls)
        write = _tool("write", lambda a: "Wrote a.py", calls)
        cfg = _shared_config()
        builder = _agent("builder", [grep, write], cfg)

        builder._execute_tool("grep", {"pattern": "x"}, {"call_id": "1"})
        builder._execute_tool("write", {"path": "a.py", "content": "y"}, {"call_id": "2"})
        builder._execute_tool("grep", {"pattern": "x"}, {"call_id": "3"})
        grep_calls = [c for c in calls if c[0] == "grep"]
        self.assertEqual(len(grep_calls), 2)

    def test_errors_are_not_cached(self):
        """A failed lookup is retried for real."""
        calls = []
        grep = _tool("grep", lambda a: "Error: path not found: nope", calls)
        builder = _agent("builder", [grep], _shared_config())
        builder._execute_tool("grep", {"pattern": "x", "path": "nope"}, {"call_id": "1"})
        builder._execute_tool("grep", {"pattern": "x", "path": "nope"}, {"call_id": "2"})
        self.assertEqual(len(calls), 2)


class V7cStopRuleTests(unittest.TestCase):
    """C3: scout saturation and the post-green fuse each fire once."""

    def test_scout_saturation_after_calls_with_no_new_path(self):
        """Four calls that surface only already-seen paths queue the close notice."""
        calls = []
        grep = _tool("grep", lambda a: "src/app.py:3:hit", calls)
        events = []
        scout = _agent("scout", [grep], _shared_config(enable_search_memo=False), events)
        for idx in range(5):
            scout._execute_tool("grep", {"pattern": "p%d" % idx}, {"call_id": str(idx)})
        self.assertTrue(any("Scout saturation" in n for n in scout._pending_notices))
        self.assertEqual(sum(1 for e in events if e.get("type") == "hotfix_scout_saturation"), 1)

    def test_post_green_fuse_counts_rerun_checks(self):
        """Edit, a green check, then three more non-mutating calls (including a re-run) trip the fuse."""
        calls = []
        write = _tool("write", lambda a: "Wrote a.py", calls)
        shell = _tool("bash_scoped", lambda a: "[exit_code=0]\nok", calls)
        read = _tool("read_slice", lambda a: "1|x", calls)
        builder = _agent("builder", [write, shell, read], _shared_config(enable_v8f_verification_brief=False))
        builder._execute_tool("write", {"path": "a.py", "content": "x"}, {"call_id": "1"})
        builder._execute_tool("bash_scoped", {"command": "python -m pytest -q"}, {"call_id": "2"})
        self.assertFalse(builder._pending_notices)
        builder._execute_tool("bash_scoped", {"command": "python -m pytest -q"}, {"call_id": "3"})
        builder._execute_tool("read_slice", {"path": "a.py"}, {"call_id": "4"})
        builder._execute_tool("read_slice", {"path": "b.py"}, {"call_id": "5"})
        self.assertTrue(any("Post-green fuse" in n for n in builder._pending_notices))

    def test_notices_reach_zone4_gate_notice_once(self):
        """Queued notices drain into the next frame's gate_notice and are not repeated."""
        builder = _agent("builder", [], _shared_config())
        builder._queue_notice_once("post_green_fuse", "NOTICE_TEXT")
        builder._queue_notice_once("post_green_fuse", "NOTICE_TEXT")
        self.assertEqual(builder._pending_notices, ["NOTICE_TEXT"])


class V7cRefusalAndParallelismTests(unittest.TestCase):
    """C4 repeat-refusal escalation and the B4 missed-parallelism note."""

    def test_second_identical_refusal_names_a_closed_route(self):
        """The same refusal code on the same path twice appends the closed-route sentence."""
        calls = []
        edit = _tool(
            "edit",
            lambda a: "Error [PROTECTED_TEST_DENIED]: tests/test_a.py is a protected baseline test file.",
            calls,
        )
        builder = _agent("builder", [edit], _shared_config())
        first = builder._execute_tool("edit", {"path": "tests/test_a.py"}, {"call_id": "1"})
        second = builder._execute_tool("edit", {"path": "tests/test_a.py"}, {"call_id": "2"})
        self.assertNotIn("Closed route", first)
        self.assertIn("[Closed route: this is refusal #2 of PROTECTED_TEST_DENIED", second)
        self.assertEqual(builder.refusal_retries, 1)

    def test_two_serial_single_read_only_delegations_queue_the_note(self):
        """Back-to-back single-scout delegations on consecutive turns queue the note once."""
        calls = []
        delegate = _tool("delegate_task", lambda a: "<specialist_data/>", calls)
        strategist = _agent("strategist", [delegate], _shared_config())
        one_scout = {"assignments": [{"task_id": "S1", "role": "scout", "objective": "find X"}]}
        strategist.tool_turns = 1
        strategist._execute_tool("delegate_task", one_scout, {"call_id": "1"})
        strategist.tool_turns = 2
        strategist._execute_tool("delegate_task", one_scout, {"call_id": "2"})
        self.assertTrue(any("Missed parallelism" in n for n in strategist._pending_notices))

    def test_adoption_metrics_shape(self):
        """adoption_metrics reports the certification counters as plain data."""
        metrics = _agent("builder", [], _shared_config()).adoption_metrics()
        for key in ("parallelism_ratio", "memo_hits", "refusal_retries", "broad_search_answers", "calls_before_first_edit"):
            self.assertIn(key, metrics)


class V7cHandoffTests(unittest.TestCase):
    """C1: empty scout handoffs get one re-ask; pinned spans are labeled as already read."""

    def test_handoff_is_empty(self):
        """Placeholder summaries are empty; spans, evidence, or a failure report are not."""
        self.assertTrue(handoff_is_empty("scout", {"status": "completed", "summary": "Completed scout task T1_scout."}))
        self.assertTrue(handoff_is_empty("scout", {"status": "partial", "summary": ""}))
        self.assertFalse(handoff_is_empty("scout", {"status": "completed", "summary": "", "evidence": ["a.py:1-5"]}))
        self.assertFalse(handoff_is_empty("scout", {"status": "blocked", "summary": "no repo"}))
        self.assertFalse(handoff_is_empty("builder", {"status": "completed", "summary": ""}))

    def test_reask_replaces_verdict_and_folds_stats(self):
        """The re-ask's verdict replaces the empty one and its token stats are added."""
        events = []

        class _FakeGateway:
            config = dict(DEFAULT_CONFIG)
            artifact_store = None
            calibrator = None

            def _emit(self, payload):
                events.append(payload)

        recovered = {"status": "completed", "summary": "Mapped.", "evidence": ["src/a.py:1-20"]}
        fake_loop = mock.Mock(return_value={
            "verdict": recovered,
            "prose_reply": "Mapped.",
            "memory": "MEM2",
            "stats": {"calls": 1, "prompt_tokens": 100, "completion_tokens": 20, "peak_tokens": 120, "cost_usd": 0.0},
        })
        exec_out = {
            "agent": object(),
            "memory": "MEM1",
            "verdict": {"status": "completed", "summary": "Completed scout task T1_scout."},
            "mutated_paths": [],
            "contracts_written": [],
            "stats": {"calls": 5, "prompt_tokens": 1000, "completion_tokens": 100, "peak_tokens": 400, "cost_usd": 0.0},
        }
        contract = {"task_id": "T1_scout", "role": "scout", "objective": "localize"}
        with mock.patch.object(gateway_mod, "continue_warm_specialist_loop", fake_loop):
            merged = AdmissionGateway._reask_empty_handoff(
                _FakeGateway(), exec_out, contract, None, {}, "/tmp", "run_1", None, None
            )
        self.assertEqual(merged["verdict"], recovered)
        self.assertEqual(merged["stats"]["calls"], 6)
        self.assertEqual(merged["stats"]["peak_tokens"], 400)
        self.assertEqual(fake_loop.call_args.kwargs["max_extra_iters"], 2)
        self.assertTrue(any(e.get("type") == "hotfix_handoff_reask" and e.get("recovered") for e in events))

    def test_pinned_spans_are_labeled_as_already_read(self):
        """The Zone 2 brief tells the consumer the spans are already in hand."""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "mod.py"), "w", encoding="utf-8") as handle:
                handle.write("def f():\n    return 1\n")
            contract = {
                "task_id": "B1",
                "role": "builder",
                "objective": "fix f",
                "evidence_pointers": ["mod.py:1-2"],
                "allowed_paths": ["**"],
            }
            brief = _build_zone2_specialist_brief(contract, tmp, config={"bare": True})
            self.assertIn("already read for you", brief)
            self.assertIn("Do not grep or find for them again", brief)


class AdoptionSummaryTests(unittest.TestCase):
    """``summarize_adoption_metrics`` folds specialist events into one row per model."""

    def test_rates_per_model(self):
        from hotfix_harness.roles.adoption import summarize_adoption_metrics

        events = [
            {"type": "hotfix_adoption_metrics", "model": "weak", "tool_turns": 4, "multi_call_turns": 1,
             "search_calls": 4, "memo_hits": 2, "broad_search_answers": 1, "refusals": 2,
             "refusal_retries": 1, "calls_before_first_edit": 6, "empty_handoff": True},
            {"type": "hotfix_adoption_metrics", "model": "weak", "tool_turns": 4, "multi_call_turns": 3,
             "search_calls": 4, "calls_before_first_edit": 2},
            {"type": "tfc_adoption_metrics", "model": "weak", "tool_turns": 99},
            {"type": "hotfix_adoption_metrics", "model": "strong", "tool_turns": 2, "multi_call_turns": 2},
        ]
        rows = summarize_adoption_metrics(events)
        weak = rows["weak"]
        self.assertEqual(weak["runs"], 2)
        self.assertEqual(weak["parallelism_ratio"], 0.5)
        self.assertEqual(weak["duplicate_search_rate"], 0.25)
        self.assertEqual(weak["empty_handoff_rate"], 0.5)
        self.assertEqual(weak["refusal_retry_rate"], 0.5)
        self.assertEqual(weak["broad_search_rate"], 0.125)
        self.assertEqual(weak["median_calls_before_first_edit"], 4.0)
        self.assertEqual(rows["strong"]["parallelism_ratio"], 1.0)
        self.assertIsNone(rows["strong"]["median_calls_before_first_edit"])


if __name__ == "__main__":
    unittest.main()
