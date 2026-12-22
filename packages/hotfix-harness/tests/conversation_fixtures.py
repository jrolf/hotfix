"""Shared scripted-conversation fixtures for harness and coder tests.

These helpers used to live in ``test_v4b_conversation.py``. They stay here so
remaining unit tests can build a tiny repo, a scripted fake model, and an
interactive session without importing a conversation suite.
"""

import io
import json
import os
import subprocess
import threading
import time

from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.roles.strategist import StrategistSession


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
        if text.startswith("<epoch_context>") or text.startswith("<live_tail>") or text.startswith(CONTROL_PREFIX):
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
    """Build an interactive-profile ``StrategistSession`` bound to the fake model.

    ``home_dir`` prefers the test's ``HOTFIX_HOME`` when one is set, otherwise
    the temporary workspace. Scripted sessions must not inherit
    ``~/.hotfix/agents`` or any other personal Hotfix home.
    """
    config = dict(INTERACTIVE_CONFIG)
    config.update(extra_config or {})
    home_dir = os.environ.get("HOTFIX_HOME") or tmp
    return StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (llm, {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}}),
        config=config,
        home_dir=home_dir,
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

    def wait_settled(self, before, timeout=120.0):
        # The timeout only bounds a hung turn; a passing turn returns as soon as
        # it settles, so a generous bound costs nothing and survives a loaded machine.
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
        _call("s1", "repo_outline", {"path": "."}),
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


PLAN_SCRIPT = [
    ("Plan the RATE change", [
        _call("p1", "repo_outline", {"path": "."}),
        _call("p2", "propose_plan", {
            "title": "Set RATE to 2",
            "overview": "One constant in calc.py changes.",
            "steps": ["Change RATE = 1 to RATE = 2 in calc.py", "Verify the module still imports"],
            "risks": "None known.",
        }),
        _final("(not reached while the plan awaits approval)"),
    ]),
    ("Build this plan", [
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
