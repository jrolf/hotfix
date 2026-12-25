"""A tiny scripted model for playtests that must run without a network.

The question-card proof scenario uses this so the driver, the affordance
click, and the debrief can be exercised with no model server mounted. It is
not a stand-in for a live persona. Live scenarios call a real model.

The wire shape matches what ``StrategistSession`` already expects from
``LLM.chat``: a dict with ``content`` and ``tool_calls``, or a generator of
``text_delta`` / ``done`` events when ``stream`` is set.
"""

import threading
import time


def final_message(text):
    """Build a finished assistant message in the harness chat shape.

    ``text`` is the prose the person will see. There are no tool calls.
    """
    return {
        "role": "assistant",
        "content": text,
        "tool_calls": [],
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 40, "completion_tokens": 20},
    }


def tool_message(name, arguments, call_id="c1"):
    """Build an assistant tool-call message.

    ``name`` is the tool (``ask_user`` in the proof scenario). ``arguments``
    is the dict the harness passes straight to the tool.
    """
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": call_id, "name": name, "arguments": arguments}],
        "finish_reason": "tool_calls",
        "usage": {"prompt_tokens": 40, "completion_tokens": 20},
    }


def compile_replies(replies):
    """Turn a scenario's ``agent.replies`` list into ``(match, steps)`` pairs.

    Each reply has ``match`` (a substring of the person's latest message) and
    ``steps``. A step with ``tool`` becomes a tool call. A step with ``text``
    becomes a finished message. The first matching pair wins, which is the
    same rule the conversation tests use.
    """
    compiled = []
    for item in replies or []:
        steps = []
        for index, step in enumerate(item.get("steps") or [], start=1):
            if step.get("tool"):
                steps.append(tool_message(
                    step["tool"],
                    step.get("arguments") or {},
                    call_id=step.get("id") or ("c%d" % index),
                ))
            else:
                steps.append(final_message(step.get("text") or ""))
        compiled.append((str(item.get("match") or ""), steps))
    return compiled


class ScriptedConversationLLM:
    """Play the compiled script back, one assistant step per call.

    ``delay_s`` sleeps before the first call so a proof scenario can put a
    real wait into the fact sheet. Later calls are immediate. The lock keeps
    the step counter sane if the harness ever called in from two threads.
    """

    service = "openai"
    model = "scripted-playtest"

    def __init__(self, script, delay_s=0.0):
        self.script = list(script)
        self.delay_s = float(delay_s or 0.0)
        self._delayed = False
        self._lock = threading.Lock()

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None, **kwargs):
        """Return the next scripted message, streaming it when asked."""
        with self._lock:
            if self.delay_s and not self._delayed:
                time.sleep(self.delay_s)
                self._delayed = True
            message = self._reply(messages)
        if not stream:
            return message
        return self._stream(message)

    def _stream(self, message):
        """Yield one delta per word, then the ``done`` event the harness expects."""
        text = message.get("content") or ""
        if text and not message.get("tool_calls"):
            for word in text.split(" "):
                yield {"type": "text_delta", "delta": word + " "}
        yield {"type": "done", "message": message}

    def _reply(self, messages):
        """Pick the script entry for the latest real user message and the next step."""
        anchor = _latest_user_text(messages)
        steps = None
        for match_text, candidate in self.script:
            if match_text and match_text in anchor:
                steps = candidate
                break
        if not steps:
            return final_message("No script for: %s" % anchor)
        written = 0
        anchor_at = _latest_user_index(messages)
        for msg in messages[anchor_at + 1:]:
            if msg.get("role") == "assistant":
                written += 1
        if written >= len(steps):
            return steps[-1]
        return steps[written]


def _latest_user_index(messages):
    """Return the index of the latest person message, skipping harness control text.

    The Zone 4 runtime tail (``<live_tail>``, which carries the session mode
    notice on interactive turns) arrives as a user-role message after the
    person's words, so it is skipped like the epoch and control records.
    """
    for index in range(len(messages) - 1, -1, -1):
        msg = messages[index]
        if msg.get("role") != "user":
            continue
        text = str(msg.get("content") or "")
        if text.startswith("<epoch_context>") or text.startswith("<live_tail>"):
            continue
        if text.startswith("[Harness control"):
            continue
        if text.startswith("Decision beat "):
            continue
        return index
    return -1


def _latest_user_text(messages):
    """Return the text of the latest person message, or an empty string."""
    index = _latest_user_index(messages)
    if index < 0:
        return ""
    return str(messages[index].get("content") or "")
