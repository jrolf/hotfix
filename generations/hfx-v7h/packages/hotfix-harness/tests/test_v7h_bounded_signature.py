"""V7h signature events: proof from a trial's JSONL that bounded execution was wired and ran.

``hotfix_bounded_exec`` fires only when a mechanism fires, so a quiet trial leaves no mark.
These tests pin the always-on pair that closes that gap:

- ``hotfix_bounded_exec_summary``: once per turn that saw at least one shell call.
- ``hotfix_bounded_exec_fallback``: only when a shell call met a runtime without the bounded
  plumbing; absent in a healthy trial and absent with the kill switch off.

The end-to-end cases drive a real ``StrategistSession`` (eval profile) through a
``SessionEngine``, the same event path the headless ``--mode json`` run prints to stdout, with
a scripted fake model. No network, no real model, temp directories only.
"""

import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools.bash_scoped import bounded_turn_events, make_bash_scoped_tool

EXEC = "hotfix_harness.tools.bash_scoped._execute_scrubbed_shell"
SUMMARY = "hotfix_bounded_exec_summary"
FALLBACK = "hotfix_bounded_exec_fallback"
MECHANISM = "hotfix_bounded_exec"


def _config(tmp, **overrides):
    """Return a bare eval config for tool-level tests, with the recon governor off."""
    from hotfix_harness.config import load_config

    base = {"bare": True, "profile": "eval", "eval_enforcement": True, "bash_recon_max_consecutive": 0}
    base.update(overrides)
    return load_config(cwd=tmp, overrides=base)


def _bare_ctx(tmp, **overrides):
    """Return a tool context the specialist runtime did NOT build (no stats seed, no emitter)."""
    return {"cwd": tmp, "config": _config(tmp, **overrides), "allowed_paths": ["**"], "mutated_paths": []}


def _seeded_ctx(tmp, events, **overrides):
    """Return a tool context shaped like the specialist runtime's: seeded stats plus an emitter."""
    ctx = _bare_ctx(tmp, **overrides)
    ctx["_bounded_stats"] = {}
    ctx["emit_event"] = events.append
    ctx["role"] = "builder"
    ctx["run_id"] = "builder_t1"
    return ctx


def _types(events):
    """Return the ``type`` of every event, in order."""
    return [event.get("type") for event in events]


class SignatureUnitTests(unittest.TestCase):
    """``bounded_turn_events`` and the tool-level counting."""

    def test_no_shell_use_has_no_signature(self):
        """A turn whose specialists never ran a shell command emits nothing."""
        self.assertEqual(bounded_turn_events([{}, {}]), [])
        self.assertEqual(bounded_turn_events([]), [])

    def test_summary_folds_every_specialist(self):
        """Counters from several specialists add up; absent intents read as zero."""
        first = {"commands": 3, "by_intent": {"explore": 2, "check": 1}, "memo_hit": 1, "timeout": 1}
        second = {"commands": 1, "by_intent": {"other": 1}, "rewrite": 1, "replay": 2}
        events = bounded_turn_events([first, second], {})
        self.assertEqual(
            events,
            [{
                "type": SUMMARY,
                "enabled": True,
                "commands": 4,
                "by_intent": {"explore": 2, "check": 1, "other": 1},
                "memo_hits": 1,
                "rewrites": 1,
                "replays": 2,
                "timeouts": 1,
            }],
        )

    def test_healthy_runtime_counts_a_quiet_command(self):
        """A plain command with no mechanism firing still lands in ``commands`` and ``by_intent``."""
        with tempfile.TemporaryDirectory() as tmp:
            events = []
            ctx = _seeded_ctx(tmp, events)
            bash = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(0, "ok")):
                bash.fn(command="python3 s.py")
                bash.fn(command="pytest -x")
            self.assertEqual(events, [])
            summary = bounded_turn_events([ctx["_bounded_stats"]], ctx["config"])
            self.assertEqual(_types(summary), [SUMMARY])
            self.assertEqual(summary[0]["commands"], 2)
            self.assertEqual(summary[0]["by_intent"], {"explore": 0, "check": 1, "other": 1})
            self.assertEqual(summary[0]["memo_hits"], 0)

    def test_fallback_when_the_context_was_not_built_by_the_specialist_runtime(self):
        """No pre-seeded stats means the turn summary cannot see this tool: one event, once."""
        with tempfile.TemporaryDirectory() as tmp:
            events = []
            ctx = _bare_ctx(tmp)
            ctx["emit_event"] = events.append
            ctx["role"] = "builder"
            ctx["run_id"] = "monolithic"
            bash = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(0, "ok")):
                bash.fn(command="python3 s.py")
                bash.fn(command="python3 s.py")
            fallbacks = [e for e in events if e["type"] == FALLBACK]
            self.assertEqual(
                fallbacks,
                [{"type": FALLBACK, "reason": "no_stats_sink", "role": "builder", "run_id": "monolithic"}],
            )
            # Already emitted by the tool, so the turn-end flush must not repeat it.
            self.assertEqual(_types(bounded_turn_events([ctx["_bounded_stats"]], ctx["config"])), [SUMMARY])

    def test_fallback_when_the_context_has_no_emitter(self):
        """Seeded stats but no ``emit_event``: the tool cannot speak, the turn-end flush does, once."""
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _bare_ctx(tmp)
            ctx["_bounded_stats"] = {}
            ctx["role"] = "builder"
            ctx["run_id"] = "builder_t2"
            bash = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(0, "ok")):
                bash.fn(command="python3 s.py")
                bash.fn(command="python3 s.py")
            flushed = bounded_turn_events([ctx["_bounded_stats"]], ctx["config"])
            self.assertEqual(_types(flushed), [FALLBACK, SUMMARY])
            self.assertEqual(flushed[0]["reason"], "no_emitter")
            self.assertEqual(flushed[0]["run_id"], "builder_t2")
            again = bounded_turn_events([ctx["_bounded_stats"]], ctx["config"])
            self.assertEqual(_types(again), [SUMMARY])

    def test_both_reasons_are_reported_for_a_bare_context(self):
        """A context with neither the seed nor an emitter reports both reasons."""
        with tempfile.TemporaryDirectory() as tmp:
            ctx = _bare_ctx(tmp)
            bash = make_bash_scoped_tool(ctx)
            with mock.patch(EXEC, return_value=(0, "ok")):
                bash.fn(command="python3 s.py")
            reasons = [e["reason"] for e in bounded_turn_events([ctx["_bounded_stats"]], ctx["config"]) if e["type"] == FALLBACK]
            self.assertEqual(reasons, ["no_stats_sink", "no_emitter"])

    def test_kill_switch_off_leaves_no_signature_and_no_fallback(self):
        """With ``enable_bounded_execution`` off even a bare context stays silent."""
        with tempfile.TemporaryDirectory() as tmp:
            events = []
            bare = _bare_ctx(tmp, enable_bounded_execution=False)
            seeded = _seeded_ctx(tmp, events, enable_bounded_execution=False)
            with mock.patch(EXEC, return_value=(0, "ok")):
                make_bash_scoped_tool(bare).fn(command="ls")
                make_bash_scoped_tool(seeded).fn(command="ls")
                make_bash_scoped_tool(seeded).fn(command="ls")
            self.assertEqual(events, [])
            self.assertNotIn("_bounded_stats", bare)
            self.assertEqual(seeded["_bounded_stats"], {})
            self.assertEqual(bounded_turn_events([seeded["_bounded_stats"]], seeded["config"]), [])


def _init_repo(path):
    """Create a one-file git repo whose unittest passes only after ``double`` is fixed."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    os.makedirs(os.path.join(path, "tests"), exist_ok=True)
    with open(os.path.join(path, "calc.py"), "w", encoding="utf-8") as handle:
        handle.write("def double(x):\n    return x + 1\n")
    with open(os.path.join(path, "tests", "test_calc.py"), "w", encoding="utf-8") as handle:
        handle.write(
            "import unittest\nfrom calc import double\n"
            "class T(unittest.TestCase):\n"
            "    def test_d(self):\n        self.assertEqual(double(5), 10)\n"
        )
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class _ScriptedLLM:
    """A fake model that plays a fixed list of replies, one per ``chat`` call."""

    service = "openai"
    model = "v7h-signature"

    def __init__(self, replies):
        self.replies = list(replies)

    def chat(self, messages, tools=None, params=None, stream_fn=None, **kwargs):
        """Return the next scripted reply; a spent script ends the run with a plain stop."""
        if self.replies:
            return self.replies.pop(0)
        return {"role": "assistant", "content": '{"status": "completed", "summary": "done"}', "tool_calls": []}


def _tool_call(call_id, name, arguments):
    """Return a scripted assistant reply that makes one tool call."""
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": call_id, "name": name, "arguments": arguments}],
        "finish_reason": "tool_calls",
        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
    }


def _final(text):
    """Return a scripted assistant reply that stops with ``text``."""
    return {
        "role": "assistant",
        "content": text,
        "tool_calls": [],
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
    }


def _builder_script():
    """Return a builder that reads calc.py twice (memo hit), fixes it, and reports done."""
    return [
        _tool_call("c1", "bash_scoped", {"command": "cat calc.py"}),
        _tool_call("c2", "bash_scoped", {"command": "cat calc.py"}),
        _tool_call(
            "e1",
            "edit",
            {"path": "calc.py", "edits": [{"oldText": "return x + 1", "newText": "return x * 2"}]},
        ),
        _final('Fixed calc.py.\n{"status": "completed", "summary": "Fixed calc.py", "artifacts_written": ["calc.py"], "uncertainties": []}'),
    ]


def _run_headless(session):
    """Run one turn through a ``SessionEngine`` and return (result, stdout JSONL, parsed events).

    The listener mirrors ``__main__._json_emit`` (``json.dumps(..., sort_keys=True)`` per
    line), so a record that reaches ``stdout`` here would reach the SAGE harness's parser.
    """
    stdout = io.StringIO()

    def _json_emit(event):
        stdout.write(json.dumps(event, sort_keys=True) + "\n")

    engine = SessionEngine(session)
    engine.add_listener(_json_emit)
    result = engine.run_turn_sync("Fix double(x) in calc.py so tests/test_calc.py passes.")
    lines = [line for line in stdout.getvalue().splitlines() if line.strip()]
    return result, lines, [json.loads(line) for line in lines]


class EndToEndSignatureTests(unittest.TestCase):
    """Scripted eval-profile turns: the signature reaches the headless JSONL on every route."""

    def _eval_config(self, **overrides):
        """Return an eval-profile config with the V7h switches at their defaults plus ``overrides``."""
        base = {"profile": "eval", "eval_enforcement": True}
        base.update(overrides)
        return merge_config(DEFAULT_CONFIG, base)

    def test_fast_path_builder_signature_reaches_stdout(self):
        """A builder's quiet-then-memoized shell use leaves a memo_hit event and one summary before settle."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _init_repo(tmp)
            builder = _ScriptedLLM(_builder_script())

            def _llm_builder(role=None):
                if role == "strategist":
                    return _ScriptedLLM([]), {"model": "stub", "cost": {}}
                return builder, {"model": "stub", "cost": {}}

            session = StrategistSession(cwd=tmp, llm_builder=_llm_builder, config=self._eval_config(), home_dir=home)
            result, lines, events = _run_headless(session)

            self.assertEqual(result["execution_route"], "fast_path")
            types = _types(events)
            self.assertEqual(types.count(SUMMARY), 1)
            self.assertNotIn(FALLBACK, types)
            mechanism = [e for e in events if e["type"] == MECHANISM and not e.get("_legacy_alias")]
            self.assertEqual([(e["kind"], e["intent"]) for e in mechanism], [("memo_hit", "explore")])
            summary = next(e for e in events if e["type"] == SUMMARY and not e.get("_legacy_alias"))
            self.assertTrue(summary["enabled"])
            self.assertEqual(summary["commands"], 2)
            self.assertEqual(summary["by_intent"], {"explore": 2, "check": 0, "other": 0})
            self.assertEqual(summary["memo_hits"], 1)
            self.assertEqual((summary["rewrites"], summary["replays"], summary["timeouts"]), (0, 0, 0))
            # The summary lands in the same ordered stream as the turn end it belongs to.
            self.assertLess(types.index(SUMMARY), types.index("agent_settled"))
            # And it is a real stdout line, not only an in-memory dict.
            self.assertTrue(any('"type": "%s"' % SUMMARY in line for line in lines))

    def test_delegated_builder_signature_reaches_stdout(self):
        """Hop 0 -> architect -> builder: the nested builder's shell use shows in the turn's one summary."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _init_repo(tmp)

            def _llm_builder(role=None):
                if role == "strategist":
                    return _ScriptedLLM([
                        _tool_call(
                            "d0",
                            "delegate_task",
                            {
                                "verified_workflow": True,
                                "assignments": [{
                                    "task_id": "T_arch",
                                    "role": "architect",
                                    "objective": "Fix double in calc.py.",
                                    "allowed_paths": ["calc.py"],
                                }],
                            },
                        ),
                        _final("Fixed double in calc.py."),
                    ]), {"model": "stub", "cost": {}}
                if role == "architect":
                    return _ScriptedLLM([
                        _tool_call(
                            "d1",
                            "delegate_task",
                            {"assignments": [{
                                "task_id": "T_build",
                                "role": "builder",
                                "objective": "Fix double in calc.py to return x * 2.",
                                "allowed_paths": ["calc.py"],
                            }]},
                        ),
                        _final('Delegated.\n{"status": "completed", "summary": "builder fixed calc.py", "artifacts_written": ["calc.py"], "uncertainties": []}'),
                    ]), {"model": "stub", "cost": {}}
                if role == "builder":
                    return _ScriptedLLM(_builder_script()), {"model": "stub", "cost": {}}
                return _ScriptedLLM([
                    _final('Checked.\n{"passed": true, "reason": "calc.py doubles", "next_action": ""}'),
                ]), {"model": "stub", "cost": {}}

            session = StrategistSession(
                cwd=tmp,
                llm_builder=_llm_builder,
                config=self._eval_config(enable_fast_path=False),
                home_dir=home,
            )
            result, _lines, events = _run_headless(session)

            self.assertEqual(result["execution_route"], "hop0")
            self.assertIn("builder", [run["role"] for run in session.gateway.completed_runs])
            types = _types(events)
            self.assertEqual([e["kind"] for e in events if e["type"] == MECHANISM and not e.get("_legacy_alias")], ["memo_hit"])
            self.assertNotIn(FALLBACK, types)
            summaries = [e for e in events if e["type"] == SUMMARY and not e.get("_legacy_alias")]
            self.assertEqual(len(summaries), 1)
            self.assertEqual(summaries[0]["commands"], 2)
            self.assertEqual(summaries[0]["memo_hits"], 1)
            self.assertLess(types.index(SUMMARY), types.index("agent_settled"))

    def test_kill_switch_off_end_to_end_has_no_bounded_events(self):
        """With the switch off the same turn prints no mechanism event, no summary, and no fallback."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            _init_repo(tmp)
            builder = _ScriptedLLM(_builder_script())

            def _llm_builder(role=None):
                if role == "strategist":
                    return _ScriptedLLM([]), {"model": "stub", "cost": {}}
                return builder, {"model": "stub", "cost": {}}

            session = StrategistSession(
                cwd=tmp,
                llm_builder=_llm_builder,
                config=self._eval_config(enable_bounded_execution=False),
                home_dir=home,
            )
            result, _lines, events = _run_headless(session)

            self.assertEqual(result["execution_route"], "fast_path")
            leaked = [e for e in events if str(e.get("type") or "").startswith(MECHANISM)]
            self.assertEqual(leaked, [])


if __name__ == "__main__":
    unittest.main()
