"""V4b conversation suite: the harness owns the conversation, every client is a thin view.

These tests drive the JSONL RPC server (and the terminal REPL) with a scripted fake model
through the conversational behaviors V4b promises:

- a repository question answered by the Strategist itself (read-only tools, no diff),
- a dependent follow-up that relies on memory of the previous turn,
- an edit that is delegated, verified, and then summarized by the Strategist,
- a "why" question that changes nothing,
- a clarifying question answered through ``extension_ui_response``,
- an ask-mode request that is refused by the policy engine,
- a save and resume that restores the transcript and the mode,
- a completion-gate notice that stays out of the visible transcript.

The fake model never calls a network. The Strategist's steps are scripted per user
message: the fake finds the latest real user message in the wire messages (skipping the
pinned ``<epoch_context>`` block and harness control records) and plays the next step of
the matching script entry. Specialists are recognized by the bold role name in their
system prompt, exactly as the inherited slice tests do.
"""

import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest

from tfc.conversation import INTERACTIVE_CONFIG, SessionEngine
from tfc.conversation.terminal import run_repl
from tfc.roles.strategist import StrategistSession
from tfc.studio.rpc_server import StudioRPCServer


CONTROL_PREFIX = "[Harness control"


def _last_real_user_index(messages):
    """Return the index of the latest message the person actually wrote, or -1.

    Skips the MMU's pinned ``<epoch_context>`` block and harness control records, so a
    completion-gate notice does not restart the scripted step counter.
    """
    for idx in range(len(messages) - 1, -1, -1):
        msg = messages[idx]
        if msg.get("role") != "user":
            continue
        text = str(msg.get("content") or "")
        if text.startswith("<epoch_context>") or text.startswith(CONTROL_PREFIX):
            continue
        return idx
    return -1


def _final(text):
    """Build a plain assistant reply in the ``LLM.chat`` return shape."""
    return {
        "role": "assistant",
        "content": text,
        "tool_calls": [],
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 120, "completion_tokens": 20},
    }


def _call(call_id, name, arguments):
    """Build an assistant tool-call message in the ``LLM.chat`` return shape."""
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": call_id, "name": name, "arguments": arguments}],
        "finish_reason": "tool_calls",
        "usage": {"prompt_tokens": 120, "completion_tokens": 20},
    }


def _verdict(status, summary):
    """Build a specialist verdict reply."""
    return _final(json.dumps({
        "status": status,
        "summary": summary,
        "artifacts_written": [],
        "evidence": ["calc.py:4"],
        "locked_micro_decisions": [],
        "uncertainties": [],
        "recommended_next": "Done",
    }))


class ScriptedConversationLLM:
    """Deterministic fake model for multi-turn conversations.

    ``script`` is a list of ``(match_text, steps)`` pairs. When the Strategist is called,
    the first pair whose ``match_text`` appears in the latest real user message supplies
    the steps; the step index is the number of assistant messages already written after
    that user message in this turn. A step is either a finished message (from ``_final``)
    or a tool call (from ``_call``).

    ``builder_edit`` is the ``(old, new)`` replacement the builder applies to ``calc.py``.

    The fake records what it saw so tests can assert on memory and on the briefs that
    specialists receive:

    - ``strategist_calls``: one dict per Strategist call with the anchor text, the wire
      messages, and the offered tool names.
    - ``specialist_tasks``: role name to the list of task prompts that role received.
    """

    service = "openai"
    model = "scripted-conversation"

    def __init__(self, script, builder_edit=("RATE = 1", "RATE = 2")):
        self.script = list(script)
        self.builder_edit = builder_edit
        self.strategist_calls = []
        self.specialist_tasks = {}
        self.lock = threading.Lock()

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None, **kwargs):
        """Return the scripted reply; as a generator of stream events when ``stream``."""
        with self.lock:
            message = self._reply(messages, tools)
        if not stream:
            return message
        return self._stream(message)

    def _stream(self, message):
        """Yield ``text_delta`` events word by word, then the ``done`` event."""
        text = message.get("content") or ""
        if text and not message.get("tool_calls"):
            for word in text.split(" "):
                yield {"type": "text_delta", "delta": word + " "}
        yield {"type": "done", "message": message}

    def _role(self, messages):
        """Name the agent being called from the bold role name in its system prompt."""
        system_text = str(messages[0].get("content") or "") if messages else ""
        lowered = system_text.lower()
        for role in ("builder", "verifier", "debugger", "scout", "researcher", "architect"):
            if "**%s**" % role in lowered:
                return role
        return "strategist"

    def _reply(self, messages, tools):
        role = self._role(messages)
        if role != "strategist":
            return self._specialist_reply(role, messages)

        anchor_idx = _last_real_user_index(messages)
        anchor = str(messages[anchor_idx].get("content") or "") if anchor_idx >= 0 else ""
        tool_names = [((t.get("function") or {}).get("name") or t.get("name")) for t in (tools or [])]
        self.strategist_calls.append({"anchor": anchor, "messages": list(messages), "tools": tool_names})

        steps = None
        for match_text, candidate in self.script:
            if match_text in anchor:
                steps = candidate
                break
        if steps is None:
            return _final("No script for: %s" % anchor)

        written = 0
        for msg in messages[anchor_idx + 1:]:
            if msg.get("role") == "assistant":
                written += 1
        if written >= len(steps):
            return steps[-1]
        return steps[written]

    def _specialist_reply(self, role, messages):
        has_tool_result = any(m.get("role") == "tool" for m in messages)
        if not has_tool_result:
            first_task = ""
            for msg in messages[1:]:
                text = str(msg.get("content") or "")
                if msg.get("role") == "user" and not text.startswith("<epoch_context>"):
                    first_task = text
                    break
            self.specialist_tasks.setdefault(role, []).append(first_task)

        if role == "builder":
            if not has_tool_result:
                old_text, new_text = self.builder_edit
                return _call("b1", "edit", {
                    "path": "calc.py",
                    "edits": [{"oldText": old_text, "newText": new_text}],
                })
            return _verdict("completed", "Applied the edit to calc.py.")
        if role == "verifier":
            return _verdict("passed", "The change is present and the module imports.")
        return _verdict("completed", "Recon done.")


def _make_repo(tmp):
    """Create a tiny committed git repository with ``calc.py``."""
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)
    with open(os.path.join(tmp, "calc.py"), "w", encoding="utf-8") as handle:
        handle.write("def add(a, b):\n    return a + b\n\n\nRATE = 1\n")
    subprocess.run(["git", "add", "calc.py"], cwd=tmp, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)


def _read(tmp, rel):
    with open(os.path.join(tmp, rel), "r", encoding="utf-8") as handle:
        return handle.read()


def _make_session(tmp, llm, extra_config=None):
    """Build an interactive-profile ``StrategistSession`` bound to the fake model."""
    config = dict(INTERACTIVE_CONFIG)
    config.update(extra_config or {})
    return StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (llm, {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}}),
        config=config,
        cancel_event=threading.Event(),
        stream_events=True,
    )


class RPCClient:
    """Drive a ``StudioRPCServer`` the way the IDE does: commands in, JSONL records out."""

    def __init__(self, server, out_buf):
        self.server = server
        self.out_buf = out_buf
        self.counter = 0

    def records(self):
        lines = self.out_buf.getvalue().splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def send(self, command):
        """Send one command and return its ``response`` record."""
        self.counter += 1
        cmd_id = "c%d" % self.counter
        payload = dict(command)
        payload["id"] = cmd_id
        self.server.handle_command(payload)
        deadline = time.time() + 5.0
        while time.time() < deadline:
            for rec in self.records():
                if rec.get("type") == "response" and rec.get("id") == cmd_id:
                    return rec
            time.sleep(0.01)
        raise AssertionError("No response for %r" % command)

    def settled_count(self):
        return sum(1 for r in self.records() if r.get("type") == "agent_settled")

    def wait_settled(self, before, timeout=15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.settled_count() > before:
                return
            time.sleep(0.02)
        raise AssertionError("Turn did not settle in time.")

    def turn(self, text):
        """Send a prompt and wait until the turn settles; return the records it produced."""
        start = len(self.records())
        before = self.settled_count()
        self.send({"type": "prompt", "message": text})
        self.wait_settled(before)
        return self.records()[start:]

    def answer(self, request_id, value):
        """Answer a pending question card and wait for the resulting turn to settle."""
        start = len(self.records())
        before = self.settled_count()
        self.send({"type": "extension_ui_response", "id": request_id, "value": value})
        self.wait_settled(before)
        return self.records()[start:]


def _final_reply(records):
    """Return the assistant text of the last ``message_end`` in ``records``."""
    reply = None
    for rec in records:
        if rec.get("type") == "message_end" and (rec.get("message") or {}).get("role") == "assistant":
            parts = rec["message"].get("content") or []
            reply = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return reply


def _streamed_text(records):
    """Join the Strategist's streamed text deltas in ``records``."""
    chunks = []
    for rec in records:
        if rec.get("type") == "message_update":
            event = rec.get("assistantMessageEvent") or {}
            if event.get("type") == "text_delta":
                chunks.append(event.get("delta") or "")
    return "".join(chunks)


CONVERSATION_SCRIPT = [
    ("What does calc.py do?", [
        _call("s1", "read_slice", {"path": "calc.py"}),
        _final("calc.py defines add(a, b), which returns a + b, and a module constant RATE = 1."),
    ]),
    ("Does it handle floats?", [
        _final("Yes. add(a, b) just uses +, so floats work the same way integers do."),
    ]),
    ("Set RATE to 2 in calc.py", [
        _call("s2", "delegate_task", {
            "verified_workflow": True,
            "assignments": [{
                "task_id": "T_rate",
                "role": "builder",
                "objective": "Change the RATE constant to 2.",
                "allowed_paths": ["calc.py"],
            }],
        }),
        _final("Done: RATE is now 2 in calc.py, and a fresh verifier confirmed the change."),
    ]),
    ("Why did you change only that line?", [
        _final("Because you asked only for RATE; add(a, b) did not need to change."),
    ]),
    ("Rename the helper", [
        _call("s3", "ask_user", {"question": "Which name should change: add or RATE?", "choices": ["add", "RATE"]}),
        _final("(should not be reached while suspended)"),
    ]),
    ("add", [
        _final("Understood, you mean add. Tell me the new name and I will rename it."),
    ]),
    ("Set RATE to 3 in calc.py", [
        _call("s4", "delegate_task", {
            "assignments": [{
                "task_id": "T_rate3",
                "role": "builder",
                "objective": "Change the RATE constant to 3.",
                "allowed_paths": ["calc.py"],
            }],
        }),
        _final("I am in ask mode, so I did not change calc.py. Switch to agent mode and I will make the edit."),
    ]),
    ("Remind me what we changed", [
        _final("Earlier we set RATE to 2 in calc.py and verified it."),
    ]),
]


class V4bConversationTests(unittest.TestCase):
    """The scripted conversation, driven end to end through the JSONL RPC server."""

    def test_scripted_conversation_over_rpc(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as sessions_dir:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
            sess = _make_session(tmp, llm)
            out_buf = io.StringIO()
            rpc = RPCClient(StudioRPCServer(session=sess, out_stream=out_buf, sessions_dir=sessions_dir), out_buf)

            state = rpc.send({"type": "get_state"})["data"]
            self.assertEqual(state["profile"], "interactive")
            self.assertEqual(state["mode"], "agent")
            self.assertTrue(state["sessionId"])

            # 1. A repository question: the Strategist reads the file itself and answers.
            recs = rpc.turn("What does calc.py do?")
            self.assertIn("defines add(a, b)", _final_reply(recs))
            self.assertIn("defines add(a, b)", _streamed_text(recs))
            tool_starts = [r for r in recs if r.get("type") == "tool_execution_start"]
            self.assertEqual([r["toolName"] for r in tool_starts], ["read_slice"])
            self.assertEqual(tool_starts[0]["hop"], 0)
            self.assertFalse([r for r in recs if r.get("type") == "tfc_delegation_node"])
            self.assertIn("RATE = 1", _read(tmp, "calc.py"))
            offered = llm.strategist_calls[0]["tools"]
            for name in ("read_slice", "grep", "find", "ls", "repo_map", "delegate_task", "ask_user"):
                self.assertIn(name, offered)
            self.assertNotIn("edit", offered)

            # 2. A dependent follow-up: the previous answer is in the Strategist's memory.
            recs = rpc.turn("Does it handle floats?")
            self.assertIn("floats work", _final_reply(recs))
            follow_up_wire = json.dumps(llm.strategist_calls[-1]["messages"])
            self.assertIn("defines add(a, b)", follow_up_wire)

            # 3. An edit: delegated with a harness-built brief, verified, summarized by the Strategist.
            recs = rpc.turn("Set RATE to 2 in calc.py")
            self.assertIn("RATE = 2", _read(tmp, "calc.py"))
            self.assertEqual(
                _final_reply(recs),
                "Done: RATE is now 2 in calc.py, and a fresh verifier confirmed the change.",
            )
            builder_task = llm.specialist_tasks["builder"][0]
            self.assertIn("## Conversation Brief", builder_task)
            self.assertIn("What does calc.py do?", builder_task)
            self.assertIn("verifier", llm.specialist_tasks)

            # 4. "Why": prose only, the file does not change again.
            before = _read(tmp, "calc.py")
            recs = rpc.turn("Why did you change only that line?")
            self.assertIn("Because you asked only for RATE", _final_reply(recs))
            self.assertEqual(_read(tmp, "calc.py"), before)
            self.assertFalse([r for r in recs if r.get("type") == "tfc_delegation_node"])

            # 5. A clarifying question becomes an answerable card, then the next turn.
            recs = rpc.turn("Rename the helper")
            questions = [r for r in recs if r.get("type") == "extension_ui_request"]
            self.assertEqual(len(questions), 1)
            self.assertEqual(questions[0]["options"], ["add", "RATE"])
            self.assertTrue(questions[0].get("id"))
            settled = [r for r in recs if r.get("type") == "agent_settled"][-1]
            self.assertTrue(settled["suspended"])
            self.assertIn("Which name should change", _final_reply(recs))
            # The loop stops at the question: no extra model call writes a reply nobody asked for.
            self.assertNotIn("should not be reached", json.dumps(sess.memory.get_msgs()))

            recs = rpc.answer(questions[0]["id"], "add")
            self.assertIn("you mean add", _final_reply(recs))
            self.assertFalse(sess.memory.is_suspended())
            answer_anchor = llm.strategist_calls[-1]["anchor"]
            self.assertEqual(answer_anchor, "add")

            # 6. Ask mode: the delegation is refused and the file stays unchanged.
            mode_resp = rpc.send({"type": "set_mode", "mode": "ask"})
            self.assertTrue(mode_resp["success"])
            self.assertTrue([r for r in rpc.records() if r.get("type") == "mode_changed" and r.get("mode") == "ask"])
            recs = rpc.turn("Set RATE to 3 in calc.py")
            self.assertIn("ask mode", _final_reply(recs))
            self.assertIn("RATE = 2", _read(tmp, "calc.py"))
            self.assertEqual(len(llm.specialist_tasks["builder"]), 1)
            refusal_wire = json.dumps(llm.strategist_calls[-1]["messages"])
            self.assertIn("ask mode", refusal_wire)

            # The visible transcript holds only what the person and the Strategist said.
            messages = rpc.send({"type": "get_messages"})["data"]["messages"]
            roles = [m["role"] for m in messages]
            self.assertEqual(roles, ["user", "assistant"] * 7)
            self.assertNotIn(CONTROL_PREFIX, json.dumps(messages))

            # 7. Save and resume in a brand new server: transcript, mode, and memory return.
            session_id = rpc.send({"type": "get_state"})["data"]["sessionId"]
            listed = rpc.send({"type": "list_sessions"})["data"]["sessions"]
            self.assertEqual(listed[0]["sessionId"], session_id)
            self.assertEqual(listed[0]["title"], "What does calc.py do?")

            llm2 = ScriptedConversationLLM(CONVERSATION_SCRIPT)
            sess2 = _make_session(tmp, llm2)
            out2 = io.StringIO()
            rpc2 = RPCClient(StudioRPCServer(session=sess2, out_stream=out2, sessions_dir=sessions_dir), out2)
            loaded = rpc2.send({"type": "load_session", "sessionId": session_id})
            self.assertTrue(loaded["success"])
            self.assertEqual(len(loaded["data"]["messages"]), 14)
            self.assertEqual(rpc2.send({"type": "get_state"})["data"]["mode"], "ask")

            recs = rpc2.turn("Remind me what we changed")
            self.assertIn("set RATE to 2", _final_reply(recs))
            resumed_wire = json.dumps(llm2.strategist_calls[-1]["messages"])
            self.assertIn("Set RATE to 2 in calc.py", resumed_wire)


class V4bEngineGuaranteeTests(unittest.TestCase):
    """Smaller guarantees behind the conversation: policy, control records, profiles."""

    def test_ask_mode_denies_mutation_even_when_bare(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            sess = _make_session(tmp, ScriptedConversationLLM([]), extra_config={"bare": True})
            sess.set_mode("ask")
            for tool_name in ("edit", "write", "bash_scoped", "run_checks"):
                self.assertEqual(sess.policy_engine.evaluate(tool_name, {})["decision"], "deny")
            self.assertEqual(sess.policy_engine.evaluate("read_slice", {})["decision"], "allow")
            sess.set_mode("agent")
            self.assertEqual(sess.policy_engine.evaluate("edit", {})["decision"], "allow")
            with self.assertRaises(ValueError):
                sess.set_mode("yolo")

    def test_gate_notice_is_a_control_record(self):
        # The Strategist tries to finish right after an unverified build; the completion
        # gate must step in through a control record, then the Strategist verifies.
        script = [
            ("Bump RATE", [
                _call("g1", "delegate_task", {
                    "assignments": [{
                        "task_id": "T_bump",
                        "role": "builder",
                        "objective": "Change RATE to 2.",
                        "allowed_paths": ["calc.py"],
                    }],
                }),
                _final("RATE is 2."),
                _call("g2", "delegate_task", {
                    "assignments": [{
                        "task_id": "T_check",
                        "role": "verifier",
                        "objective": "Verify RATE is 2 in calc.py.",
                    }],
                }),
                _final("RATE is 2 and the verifier passed."),
            ]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(script)
            sess = _make_session(tmp, llm)
            engine = SessionEngine(sess)
            result = engine.run_turn_sync("Bump RATE")
            self.assertEqual(result["reply"], "RATE is 2 and the verifier passed.")
            self.assertIn("RATE = 2", _read(tmp, "calc.py"))

            self.assertIn("verifier", llm.specialist_tasks)

            control = sess.memory.get_msgs(metadata_filter={"internal": True})
            self.assertEqual(len(control), 1)
            self.assertTrue(str(control[0]["content"]).startswith(CONTROL_PREFIX))
            self.assertIn("completion_gate", control[0]["content"])

            # The transcript keeps one reply per turn (the final one); the gate notice is
            # visible only to the model.
            visible = engine.visible_messages()
            self.assertEqual([m["role"] for m in visible], ["user", "assistant"])
            self.assertEqual(visible[1]["content"], "RATE is 2 and the verifier passed.")
            self.assertNotIn(CONTROL_PREFIX, json.dumps(visible))

    def test_profiles_default_to_eval_for_library_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (ScriptedConversationLLM([]), {"model": "scripted", "cost": {}}),
                config={"enable_fast_path": False},
            )
            self.assertEqual(sess.profile, "eval")
            names = [t.name for t in sess.build_strategist_tools()]
            self.assertEqual(
                names,
                ["delegate_task", "update_work_graph", "inspect_artifact_meta", "ask_user", "propose_capability"],
            )


class V4bTerminalParityTests(unittest.TestCase):
    """The REPL drives the same engine: streamed text, tool steps, slash commands."""

    def test_repl_streams_text_and_handles_mode_and_sessions(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as sessions_dir:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
            sess = _make_session(tmp, llm)
            engine = SessionEngine(sess, sessions_dir=sessions_dir)
            lines = ["What does calc.py do?", "/ask", "/sessions", "/quit"]

            def scripted_input(prompt=""):
                if not lines:
                    raise EOFError()
                return lines.pop(0)

            out = io.StringIO()
            run_repl(engine, input_fn=scripted_input, out=out)
            text = out.getvalue()
            self.assertIn("calc.py defines add(a, b)", text)
            self.assertIn("read_slice", text)
            self.assertIn("Mode: ask", text)
            self.assertIn("What does calc.py do?", text)
            self.assertEqual(sess.mode, "ask")

    def test_rich_repl_draws_markdown_steps_diffs_and_cost(self):
        # The rich client over the same scripted turns: the reply, every tool step
        # (including the builder's), the edit as a diff panel, the specialist trees, and
        # the footer. Glyphs are compared through rich_terminal.GLYPHS.
        from tfc.conversation.rich_terminal import GLYPHS

        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
            engine = SessionEngine(_make_session(tmp, llm))
            lines = ["What does calc.py do?", "Does it handle floats?", "Set RATE to 2 in calc.py", "/quit"]

            def scripted_input(prompt=""):
                return lines.pop(0)

            out = io.StringIO()
            run_repl(engine, input_fn=scripted_input, out=out, rich_ui=True)
            text = out.getvalue()
            self.assertIn("ThoughtFlow Coder", text)
            self.assertIn(" AGENT ", text)
            self.assertIn("calc.py defines add(a, b)", text)
            self.assertIn("%s read_slice calc.py" % GLYPHS["dot"], text)
            self.assertIn("%s builder  Change the RATE constant to 2." % GLYPHS["tree_open"], text)
            self.assertIn("%s  %s edited calc.py" % (GLYPHS["tree_rail"], GLYPHS["edit"]), text)
            self.assertIn("- RATE = 1", text)
            self.assertIn("+ RATE = 2", text)
            self.assertIn("%s %s verifier passed" % (GLYPHS["tree_close"], GLYPHS["ok"]), text)
            self.assertIn("$0.0000 turn", text)
            self.assertIn("changed calc.py", text)

    def test_rich_repl_plan_panel_and_notice_during_live_turn(self):
        from tfc.conversation.rich_terminal import make_rich_renderer
        from rich.console import Console
        from tfc.conversation.rich_terminal import THEME

        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            engine = SessionEngine(_make_session(tmp, ScriptedConversationLLM(PLAN_SCRIPT)))
            buf = io.StringIO()
            console = Console(file=buf, width=100, theme=THEME, force_terminal=False)
            listener, view = make_rich_renderer(engine, console=console)
            engine.add_listener(listener)
            engine.set_mode("plan")
            listener({"type": "tfc_user_message", "text": "x"})
            view["notice"]("(stopping the turn...)")
            listener({"type": "tfc_turn_result", "reply": "", "turn_cost_usd": 0.0})
            engine.submit("Plan the RATE change to 2")
            engine.wait_idle(30)
            view["close"]()
            text = buf.getvalue()
            self.assertIn("(stopping the turn...)", text)
            self.assertIn("Plan approval", text)
            self.assertIn("# Plan: Set RATE to 2", _read(tmp, engine.plan_pending()))
            self.assertIn("Plan: Set RATE to 2", text)
            self.assertIn("1  Build it", text)
            self.assertEqual(view["options"], ["Build it", "Keep planning"])
            self.assertIn(" PLAN ", view["prompt"]() + buf.getvalue())

    def test_edit_diff_lines_and_multiline_input(self):
        from tfc.conversation.rich_terminal import contract_label, edit_diff_lines
        from tfc.conversation.terminal import read_message

        self.assertEqual(contract_label("## Task (verbatim)\nBuild it\n\n## Strategist Plan\nChange RATE to 2."), "Change RATE to 2.")
        self.assertEqual(
            contract_label("## Task (verbatim)\nBuild it\n\n## Verification Failure\ntest_scaled fails\n\n## Next Action\nFix it"),
            "test_scaled fails",
        )
        self.assertEqual(contract_label("Map the parser module"), "Map the parser module")

        diff = edit_diff_lines({"path": "a.py", "edits": [
            {"oldText": "x = 1", "newText": "x = 2"},
            {"oldText": "y = 1", "newText": "y = 3"},
        ]})
        self.assertEqual(diff, [
            ("remove", "- x = 1"), ("add", "+ x = 2"),
            ("gap", "..."),
            ("remove", "- y = 1"), ("add", "+ y = 3"),
        ])
        capped = edit_diff_lines({"edits": [{"oldText": "", "newText": "\n".join("l%d" % i for i in range(50))}]}, max_lines=5)
        self.assertEqual(capped[-1], ("gap", "... 45 more lines"))

        typed = ["Rename these: \\", "parse_row to read_row,\\", "dump_row to write_row"]
        self.assertEqual(
            read_message(lambda prompt: typed.pop(0), "> "),
            "Rename these:\nparse_row to read_row,\ndump_row to write_row",
        )


PLAN_SCRIPT = [
    ("Plan the RATE change", [
        _call("p1", "read_slice", {"path": "calc.py"}),
        _call("p2", "propose_plan", {
            "title": "Set RATE to 2",
            "overview": "One constant in calc.py changes.",
            "steps": ["Change RATE = 1 to RATE = 2 in calc.py", "Verify the module still imports"],
            "risks": "None known.",
        }),
        _final("(not reached while the plan awaits approval)"),
    ]),
    ("Build it", [
        _call("b1", "delegate_task", {
            "verified_workflow": True,
            "assignments": [{
                "task_id": "T_plan",
                "role": "builder",
                "objective": "Implement step 1 of the approved plan.",
                "allowed_paths": ["calc.py"],
            }],
        }),
        _final("Built the plan: RATE is now 2 in calc.py and the verifier passed."),
    ]),
]


class V4bYoloAndPlanModeTests(unittest.TestCase):
    """Interactive sessions are YOLO by default; plan mode researches, proposes, then builds."""

    def _policy_ask_turn(self, extra_config=None):
        """Run one read-only turn with a policy rule that says ``ask`` for ``read_slice``."""
        tmp = tempfile.mkdtemp()
        _make_repo(tmp)
        sess = _make_session(tmp, ScriptedConversationLLM(CONVERSATION_SCRIPT), extra_config)
        sess.policy_engine.inline_policy = {"ask": [{"tool": "read_slice", "reason": "review reads"}]}
        sess.policy_engine.reload()
        engine = SessionEngine(sess)
        events = []
        engine.add_listener(events.append)
        engine.run_turn_sync("What does calc.py do?")
        # A refused call returns before tool events are emitted, so read the tool result
        # the model saw from memory.
        tool_results = [str(m.get("content") or "") for m in sess.memory.get_msgs() if m.get("role") == "tool"]
        return sess, tool_results[0]

    def test_interactive_defaults_to_agent_and_policy_ask_proceeds(self):
        sess, result = self._policy_ask_turn()
        self.assertEqual(sess.mode, "agent")
        self.assertNotIn("explicit user approval", result)
        self.assertIn("RATE", result)
        _, refused = self._policy_ask_turn({"policy_ask_as_allow": False})
        self.assertIn("Policy requires explicit user approval", refused)

    def test_plan_mode_proposes_then_build_it_switches_to_agent_and_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp)
            llm = ScriptedConversationLLM(PLAN_SCRIPT)
            sess = _make_session(tmp, llm)
            engine = SessionEngine(sess)
            events = []
            engine.add_listener(events.append)

            self.assertEqual(engine.handle_slash("/plan")["output"], "Mode: plan")
            self.assertEqual(sess.policy_engine.evaluate("edit")["decision"], "deny")
            self.assertIn("No plan is waiting", engine.handle_slash("/build")["output"])

            # 1. Plan turn: read, propose, stop on the approval question. Nothing changes.
            engine.submit("Plan the RATE change to 2")
            engine.wait_idle(30)
            self.assertIn("RATE = 1", _read(tmp, "calc.py"))
            self.assertIn("propose_plan", llm.strategist_calls[0]["tools"])
            plan_path = engine.plan_pending()
            self.assertTrue(plan_path.startswith(os.path.join(".tfc", "plans")))
            self.assertIn("# Plan: Set RATE to 2", _read(tmp, plan_path))
            self.assertIn("1. Change RATE = 1 to RATE = 2 in calc.py", _read(tmp, plan_path))
            plan_events = [e for e in events if e.get("type") == "tfc_plan"]
            self.assertEqual(plan_events[0]["path"], plan_path)
            question = [e for e in events if e.get("type") == "extension_ui_request"][0]
            self.assertEqual(question["kind"], "plan_approval")
            self.assertEqual(question["options"], ["Build it", "Keep planning"])
            first_result = [e for e in events if e.get("type") == "tfc_turn_result"][0]
            self.assertTrue(first_result["reply"].startswith("Plan ready: Set RATE to 2"))
            self.assertEqual(first_result["changed_files"], [])

            # 2. "/build" approves: agent mode, the visible message is "Build it", and it builds.
            self.assertIsNone(engine.handle_slash("/build"))
            engine.submit("/build")
            engine.wait_idle(30)
            self.assertEqual(sess.mode, "agent")
            self.assertEqual(engine.plan_pending(), "")
            self.assertIn("RATE = 2", _read(tmp, "calc.py"))
            self.assertNotIn("propose_plan", llm.strategist_calls[-1]["tools"])
            visible = engine.visible_messages()
            self.assertEqual(visible[-2], {"role": "user", "content": "Build it"})
            self.assertIn("Built the plan", visible[-1]["content"])


if __name__ == "__main__":
    unittest.main()
