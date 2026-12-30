"""Shared fixtures for the NEO kernel tests: a scripted chat model and a temp workspace.

Not a ``test_*`` module, so the unittest runner never collects it. Nothing here
touches a network or a real model.
"""

import json
import os
import shutil
import tempfile
import threading

from hotfix_harness.neo.agent import new_agent
from hotfix_harness.neo.jobs import JobTable
from hotfix_harness.neo.policy import policy_for


CLONE_MARKER = "You are a clone"


def reply(content="", calls=None, usage=None, finish=None, raw_arguments=None):
    """Return one scripted model reply.

    ``calls`` is a list of ``(name, arguments_dict)`` tuples. ``finish`` overrides
    the finish reason (for example ``"length"`` for a cut-off reply).
    ``raw_arguments`` replaces the first call's wire JSON, so a test can inject
    truncated arguments the way a length-cut provider reply does.

    Example::

        reply(calls=[("file_read", {"path": "a.py"})])
        reply("All done.")
        reply("partial solution...", finish="length")
        reply(calls=[("file_write", {"path": "solution.py"})], finish="length",
              raw_arguments='{"path": "solution.py", "content": "unterminated')
    """
    return {
        "content": content,
        "calls": list(calls or []),
        "usage": usage,
        "finish": finish,
        "raw_arguments": raw_arguments,
    }


class ScriptedChat:
    """A chat client that plays back scripted replies and records every request.

    ``script`` is a list of ``reply(...)`` dicts (or callables taking the
    message list and returning one) for the owner; ``clone_script`` is used for
    any request whose user messages contain a clone brief (``CLONE_MARKER``).
    Warm clones inherit the parent spine, so the brief is not always among the
    first three messages. When a script runs out the model answers "done." with
    no tool calls.

    ``chat`` has ThoughtFlow's streaming signature and yields ``text_delta``
    events and a final ``done`` event, so it exercises the same path as a live
    ``LLM``.
    """

    def __init__(self, script=None, clone_script=None, delay_s=0.0):
        self.script = list(script or [])
        self.clone_script = list(clone_script or [])
        self.delay_s = delay_s
        self.requests = []
        self._lock = threading.Lock()
        self._ids = 0

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
        is_clone = any(m.get("role") == "user" and CLONE_MARKER in str(m.get("content")) for m in messages)
        with self._lock:
            self.requests.append({
                "messages": json.loads(json.dumps(messages)),
                "tools": [t["function"]["name"] for t in (tools or [])],
                "clone": is_clone,
                "params": dict(params or {}),
            })
            queue = self.clone_script if is_clone else self.script
            entry = queue.pop(0) if queue else reply("done.")
        if callable(entry):
            entry = entry(messages)
        if self.delay_s:
            if cancel is not None:
                cancel.wait(self.delay_s)
            else:
                threading.Event().wait(self.delay_s)
        return self._stream(entry, cancel)

    def _stream(self, entry, cancel):
        if entry["content"]:
            yield {"type": "text_delta", "delta": entry["content"]}
        calls = []
        for index, (name, arguments) in enumerate(entry["calls"]):
            with self._lock:
                self._ids += 1
                call_id = "call_%d" % self._ids
            raw = json.dumps(arguments)
            error = None
            if index == 0 and entry.get("raw_arguments") is not None:
                raw = entry["raw_arguments"]
                try:
                    loaded = json.loads(raw)
                    if not isinstance(loaded, dict):
                        error = "Arguments are not a JSON object"
                        arguments = {}
                    else:
                        arguments = loaded
                except ValueError as exc:
                    error = "Arguments are not valid JSON: %s" % exc
                    arguments = {}
            calls.append({
                "id": call_id,
                "name": name,
                "arguments": arguments,
                "raw_arguments": raw,
                "arguments_error": error,
            })
        finish = entry.get("finish") or ("tool_calls" if calls else "stop")
        if cancel is not None and cancel.is_set():
            finish = "aborted"
        usage = entry.get("usage") or {"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.001}
        yield {
            "type": "done",
            "message": {
                "role": "assistant",
                "content": entry["content"],
                "tool_calls": calls,
                "finish_reason": finish,
                "usage": usage,
            },
        }


def builder_for(chat):
    """Return an ``llm_builder(role=...)`` that always hands out ``chat``."""
    def _builder(role=None):
        return chat, {"base_url": "https://example.invalid/v1"}

    return _builder


class RoutedChat:
    """Send primary, attempt, and referee calls to separate scripted chats."""

    def __init__(self, primary, attempt=None, referee=None):
        self.primary = primary
        self.attempt = attempt or ScriptedChat([reply("attempt done.")])
        self.referee = referee or ScriptedChat([reply("VERDICT: unsure\nREASON: no referee script.")])
        self.requests = primary.requests

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
        system = ""
        if messages:
            system = str((messages[0] or {}).get("content") or "")
        if system.startswith("You compare two finished"):
            return self.referee.chat(messages, tools=tools, params=params, stream=stream, cancel=cancel)
        if threading.current_thread() is not threading.main_thread():
            return self.attempt.chat(messages, tools=tools, params=params, stream=stream, cancel=cancel)
        return self.primary.chat(messages, tools=tools, params=params, stream=stream, cancel=cancel)


def make_session(root, script=None, clone_script=None, profile="interactive", chat=None, attempt_script=None, referee_script=None, **config):
    """Return ``(session, chat, events)``: a ``NeoSession`` on a scripted model, recording events.

    Extra keyword arguments become config keys (for example ``neo_max_steps=2``).
    """
    from hotfix_harness.neo.session import NeoSession

    primary = chat or ScriptedChat(script, clone_script)
    if attempt_script is not None or referee_script is not None:
        chat = RoutedChat(
            primary,
            ScriptedChat(attempt_script or [reply("attempt done.")]),
            ScriptedChat(referee_script or [reply("VERDICT: unsure\nREASON: no referee script.")]),
        )
    else:
        chat = primary
    events = []
    settings = {"profile": profile, "per_agent_context_cap_tokens": 128000, "neo_profile": "neo-06"}
    settings.update(config)
    from hotfix_harness.plays.branch import attach
    from hotfix_harness.plays.reconcile import finish

    session = NeoSession(
        root,
        settings,
        builder_for(chat),
        session_id="t1",
        emit_event=events.append,
        extras={"branch_attach": attach, "branch_finish": finish},
    )
    return session, chat, events


def events_of(events, kind):
    """Return the recorded events of one ``type``."""
    return [event for event in events if event.get("type") == kind]


def make_workspace(files=None):
    """Create a temp workspace with ``{relative_path: text}`` files; return its real path."""
    root = os.path.realpath(tempfile.mkdtemp(prefix="neo-test-ws-"))
    for rel, text in (files or {}).items():
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text)
    return root


def remove_workspace(root):
    """Delete a temp workspace."""
    shutil.rmtree(root, ignore_errors=True)


def tool_ctx(root, profile="eval", denied=(), protected=None):
    """Return a tool context dict and its job table for direct tool tests."""
    policy = policy_for({"profile": profile})
    jobs = JobTable(tempfile.mkdtemp(prefix="neo-test-jobs-"), policy)
    agent = new_agent("owner", "owner", "system")
    ctx = {
        "cwd": root,
        "policy": policy,
        "jobs": jobs,
        "agent": agent,
        "env": dict(os.environ),
        "redact": None,
        "protected": dict(protected or {}),
        "changed": set(),
        "denied": list(denied),
        "cancel": agent["cancel"],
    }
    return ctx
