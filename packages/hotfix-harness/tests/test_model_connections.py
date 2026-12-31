"""Model connections: native Anthropic and Gemini adapters, the catalog, and model switching.

Every test is offline. The native adapters are driven with hand-written SSE and JSON
fixtures through a fake ``open_chat_request``, so no key, recording, or network is involved.

Covers:

- ``AnthropicChatLLM``: OpenAI-shape messages and tools to the Messages API and back,
  streamed text, thinking, and tool-call argument assembly into one ``done`` message,
  the signed-thinking round trip on the next request, cache-aware usage, the
  adaptive/budget thinking flip after a 400, retryable stream errors, and Stop mid-stream.
- ``GeminiChatLLM``: roles, ``systemInstruction``, ``functionResponse`` names, the
  ``thoughtSignature`` round trip (and the skip signature when none is known), usage with
  thought tokens, and the retry without ``thinkingConfig``.
- ``OpenAIResponsesLLM``: ``instructions``, flat function tools, ``store: false`` with
  encrypted reasoning replayed before the matching ``function_call``, cache-aware usage,
  the retry without reasoning fields, truncation as ``length``, and Stop mid-stream.
- Catalog: per-model merge across layers, ``save_model_connection`` idempotence and policy
  refusal, and the policy-filtered rich ``list_catalog_models`` rows.
- Engine: ``current_model``, ``parse_model_target`` precedence, ``set_model`` running the
  port rule on the resolved base URL, and the ``model_changed`` payload.
- Onboarding: per-provider verification with live model lists, the ``GEMINI_API_KEY`` to
  ``GOOGLE_API_KEY`` alias, the 401-plus-``/health`` local probe, and custom endpoint ids.
"""

import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from thoughtflow.llm_chat import ChatError

from hotfix_harness import native_chat
from hotfix_harness import onboarding
from hotfix_harness.config import DEFAULT_CONFIG, STRICT_LOCAL_POLICY, merge_config
from hotfix_harness.llm_factory import (
    build_raw_llm,
    complete_saved_providers,
    list_catalog_models,
    load_models_catalog,
    save_model_connection,
)
from hotfix_harness.native_chat import GEMINI_SKIP_SIGNATURE, AnthropicChatLLM, GeminiChatLLM, OpenAIResponsesLLM
from hotfix_harness.sovereignty.secrets import resolve_secret_with_source, set_secret


# ---------------------------------------------------------------------------
# Fake transport
# ---------------------------------------------------------------------------


class _FakeResponse:
    """Stands in for ``http.client.HTTPResponse``: iterates SSE lines or returns a JSON body.

    ``on_line`` (optional) runs after each line is handed out; the cancel test uses it to
    press Stop part-way through a stream.
    """

    def __init__(self, lines=None, body="", on_line=None):
        self._lines = [line if isinstance(line, bytes) else line.encode("utf-8") for line in (lines or [])]
        self._body = body
        self._on_line = on_line

    def __iter__(self):
        for index, line in enumerate(self._lines):
            yield line
            if self._on_line is not None:
                self._on_line(index)

    def read(self):
        return self._body.encode("utf-8")


class _FakeConnection:
    """Enough of ``http.client.HTTPConnection`` for ``shutdown_connection``."""

    sock = None

    def close(self):
        pass


def _sse(*events):
    """Encode dicts as SSE ``data:`` lines (with the blank separator lines a server sends)."""
    lines = []
    for event in events:
        if isinstance(event, str):
            lines.append(event + "\n")
            continue
        lines.append("data: " + json.dumps(event) + "\n")
        lines.append("\n")
    return lines


class _Transport:
    """Fake ``open_chat_request``: records each request body and replays queued responses.

    Queue items are ``_FakeResponse`` objects or ``ChatError`` instances (raised as if the
    server answered with that HTTP error).
    """

    def __init__(self, *responses):
        self.queue = list(responses)
        self.requests = []

    def __call__(self, url, headers, body, timeout, cancel):
        self.requests.append({"url": url, "headers": dict(headers), "payload": json.loads(body.decode("utf-8"))})
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return _FakeConnection(), item, threading.Event()


def _drain(events):
    """Collect a ``chat(stream=True)`` generator into ``(events, final_message)``."""
    seen = list(events)
    done = [event for event in seen if event["type"] == "done"]
    return seen, done[-1]["message"]


def _openai_calls(message):
    """Turn a result message's parsed tool calls back into OpenAI history entries."""
    calls = []
    for call in message["tool_calls"]:
        function = {"name": call["name"], "arguments": json.dumps(call["arguments"])}
        calls.append({"id": call["id"], "type": "function", "function": function})
    return calls


READ_TOOL = {
    "type": "function",
    "function": {
        "name": "read_slice",
        "description": "Read part of a file.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
}


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------


ANTHROPIC_TOOL_STREAM = _sse(
    "event: message_start",
    {"type": "message_start", "message": {"model": "claude-sonnet-5-5", "usage": {"input_tokens": 40, "cache_read_input_tokens": 500, "cache_creation_input_tokens": 10}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Need the file."}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig-abc"}},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Reading "}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "calc.py."}},
    {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read_slice", "input": {}}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": "{\"path\": "}},
    {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": "\"calc.py\"}"}},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 25}},
    {"type": "message_stop"},
)


class AnthropicAdapterTests(unittest.TestCase):
    def _llm(self):
        return AnthropicChatLLM("claude-sonnet-5-5", key="test-key", default_params={"max_tokens": 4096})

    def test_request_translation_lifts_system_and_maps_tools_and_results(self):
        llm = self._llm()
        transport = _Transport(_FakeResponse(lines=ANTHROPIC_TOOL_STREAM))
        messages = [
            {"role": "system", "content": "You are Hotfix."},
            {"role": "user", "content": "What does calc.py do?"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "toolu_0", "type": "function", "function": {"name": "read_slice", "arguments": "{\"path\": \"a.py\"}"}}]},
            {"role": "tool", "tool_call_id": "toolu_0", "content": "print(1)"},
            {"role": "system", "content": "Budget note."},
        ]
        with mock.patch.object(native_chat, "open_chat_request", transport):
            _drain(llm.chat(messages, tools=[READ_TOOL], params={"reasoning": {"effort": "high"}}, stream=True))

        request = transport.requests[0]
        payload = request["payload"]
        self.assertTrue(request["url"].endswith("/v1/messages"))
        self.assertEqual(request["headers"]["x-api-key"], "test-key")
        self.assertEqual(payload["system"][0]["text"], "You are Hotfix.")
        self.assertEqual(payload["system"][-1]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(payload["tools"][0]["input_schema"]["required"], ["path"])
        self.assertEqual(payload["tools"][-1]["cache_control"], {"type": "ephemeral"})
        self.assertEqual([turn["role"] for turn in payload["messages"]], ["user", "assistant", "user"])
        self.assertEqual(payload["messages"][1]["content"][0], {"type": "tool_use", "id": "toolu_0", "name": "read_slice", "input": {"path": "a.py"}})
        # The tool result and the later system note merge into one user turn.
        last_user = payload["messages"][2]["content"]
        self.assertEqual(last_user[0]["type"], "tool_result")
        self.assertEqual(last_user[0]["tool_use_id"], "toolu_0")
        self.assertIn("[System note]", last_user[1]["text"])
        self.assertEqual(last_user[-1]["cache_control"], {"type": "ephemeral"})
        # Claude 5.x thinking: adaptive with a readable summary and the effort level.
        self.assertEqual(payload["thinking"], {"type": "adaptive", "display": "summarized"})
        self.assertEqual(payload["output_config"], {"effort": "high"})
        self.assertTrue(payload["stream"])

    def test_stream_assembles_text_thinking_tool_call_and_usage(self):
        llm = self._llm()
        transport = _Transport(_FakeResponse(lines=ANTHROPIC_TOOL_STREAM))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            events, message = _drain(llm.chat([{"role": "user", "content": "hi"}], tools=[READ_TOOL], stream=True))

        kinds = [event["type"] for event in events]
        self.assertIn("reasoning_delta", kinds)
        self.assertIn("text_delta", kinds)
        self.assertIn("tool_call_delta", kinds)
        self.assertEqual(kinds[-1], "done")
        self.assertEqual(message["content"], "Reading calc.py.")
        self.assertEqual(message["reasoning"], "Need the file.")
        self.assertEqual(message["finish_reason"], "tool_calls")
        self.assertEqual(len(message["tool_calls"]), 1)
        call = message["tool_calls"][0]
        self.assertEqual(call["id"], "toolu_1")
        self.assertEqual(call["name"], "read_slice")
        self.assertEqual(call["arguments"], {"path": "calc.py"})
        # Prompt tokens count fresh input plus cache reads and writes.
        self.assertEqual(message["usage"]["prompt_tokens"], 550)
        self.assertEqual(message["usage"]["cached_tokens"], 500)
        self.assertEqual(message["usage"]["completion_tokens"], 25)

    def test_signed_thinking_is_replayed_on_the_next_request(self):
        llm = self._llm()
        final_stream = _sse(
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "It adds."}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
        )
        transport = _Transport(_FakeResponse(lines=ANTHROPIC_TOOL_STREAM), _FakeResponse(lines=final_stream))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            _events, first = _drain(llm.chat([{"role": "user", "content": "hi"}], tools=[READ_TOOL], stream=True))
            # The harness keeps only OpenAI keys on the message; the signature lives in the adapter.
            history = [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": first["content"], "tool_calls": _openai_calls(first)},
                {"role": "tool", "tool_call_id": "toolu_1", "content": "def add(a, b): return a + b"},
            ]
            _events, second = _drain(llm.chat(history, tools=[READ_TOOL], stream=True))

        self.assertEqual(second["content"], "It adds.")
        self.assertEqual(second["finish_reason"], "stop")
        assistant_blocks = transport.requests[1]["payload"]["messages"][1]["content"]
        self.assertEqual(assistant_blocks[0], {"type": "thinking", "thinking": "Need the file.", "signature": "sig-abc"})
        self.assertEqual(assistant_blocks[-1]["type"], "tool_use")

    def test_adaptive_rejection_flips_to_budget_thinking_once(self):
        llm = AnthropicChatLLM("claude-sonnet-4-5", key="test-key", default_params={"max_tokens": 32000})
        rejection = ChatError("HTTP 400", status=400, body="thinking.type.adaptive is not supported for this model")
        body = json.dumps({"model": "claude-sonnet-4-5", "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": {"input_tokens": 5, "output_tokens": 1}})
        transport = _Transport(rejection, _FakeResponse(body=body))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            message = llm.chat([{"role": "user", "content": "hi"}], params={"reasoning": {"effort": "medium"}})

        self.assertEqual(message["content"], "ok")
        self.assertEqual(llm.thinking_mode, "enabled")
        retried = transport.requests[1]["payload"]
        self.assertEqual(retried["thinking"]["type"], "enabled")
        self.assertEqual(retried["thinking"]["budget_tokens"], native_chat.THINKING_BUDGETS["medium"])
        self.assertNotIn("output_config", retried)

    def test_overloaded_stream_error_is_retryable(self):
        llm = self._llm()
        stream = _sse({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
        transport = _Transport(_FakeResponse(lines=stream))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            with self.assertRaises(ChatError) as caught:
                _drain(llm.chat([{"role": "user", "content": "hi"}], stream=True))
        self.assertTrue(caught.exception.retryable)

    def test_stop_mid_stream_resolves_to_an_aborted_message(self):
        llm = self._llm()
        cancel = threading.Event()

        def press_stop(index):
            if index >= 3:
                cancel.set()

        transport = _Transport(_FakeResponse(lines=ANTHROPIC_TOOL_STREAM, on_line=press_stop))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            _events, message = _drain(llm.chat([{"role": "user", "content": "hi"}], stream=True, cancel=cancel))
        self.assertEqual(message["finish_reason"], "aborted")
        self.assertEqual(message["tool_calls"], [])


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------


class GeminiAdapterTests(unittest.TestCase):
    def _llm(self, model="gemini-4-carbon"):
        return GeminiChatLLM(model, key="test-key", default_params={"max_tokens": 2048})

    def test_tool_turn_signature_round_trip_and_usage(self):
        llm = self._llm()
        first_stream = _sse(
            {"candidates": [{"content": {"role": "model", "parts": [{"text": "Looking.", "thought": True}]}}], "modelVersion": "gemini-4-carbon"},
            {
                "candidates": [{"content": {"role": "model", "parts": [
                    {"functionCall": {"id": "fc_1", "name": "read_slice", "args": {"path": "calc.py"}}, "thoughtSignature": "gsig-1"},
                ]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 8, "thoughtsTokenCount": 12},
            },
        )
        final_stream = _sse(
            {"candidates": [{"content": {"role": "model", "parts": [{"text": "It adds."}]}, "finishReason": "STOP"}]},
        )
        transport = _Transport(_FakeResponse(lines=first_stream), _FakeResponse(lines=final_stream))
        messages = [{"role": "system", "content": "You are Hotfix."}, {"role": "user", "content": "What does calc.py do?"}]
        with mock.patch.object(native_chat, "open_chat_request", transport):
            _events, first = _drain(llm.chat(messages, tools=[READ_TOOL], params={"reasoning": {"effort": "low"}}, stream=True))
            history = messages + [
                {"role": "assistant", "content": "", "tool_calls": _openai_calls(first)},
                {"role": "tool", "tool_call_id": "fc_1", "content": "def add(a, b): return a + b"},
            ]
            _events, second = _drain(llm.chat(history, tools=[READ_TOOL], stream=True))

        request = transport.requests[0]
        self.assertIn(":streamGenerateContent?alt=sse", request["url"])
        self.assertEqual(request["headers"]["x-goog-api-key"], "test-key")
        payload = request["payload"]
        self.assertEqual(payload["systemInstruction"], {"parts": [{"text": "You are Hotfix."}]})
        self.assertEqual(payload["tools"][0]["functionDeclarations"][0]["parametersJsonSchema"]["required"], ["path"])
        self.assertEqual(payload["generationConfig"]["thinkingConfig"], {"thinkingLevel": "low", "includeThoughts": True})
        self.assertEqual(payload["generationConfig"]["maxOutputTokens"], 2048)

        self.assertEqual(first["reasoning"], "Looking.")
        self.assertEqual(first["finish_reason"], "tool_calls")
        self.assertEqual(first["tool_calls"][0]["id"], "fc_1")
        self.assertEqual(first["usage"]["prompt_tokens"], 30)
        self.assertEqual(first["usage"]["completion_tokens"], 20)
        self.assertEqual(second["content"], "It adds.")

        contents = transport.requests[1]["payload"]["contents"]
        self.assertEqual([turn["role"] for turn in contents], ["user", "model", "user"])
        self.assertEqual(contents[1]["parts"][0]["thoughtSignature"], "gsig-1")
        self.assertEqual(contents[2]["parts"][0]["functionResponse"]["name"], "read_slice")

    def test_unknown_call_gets_the_skip_signature_and_gemini2_uses_a_budget(self):
        llm = self._llm(model="gemini-2.5-flash")
        body = json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}]})
        transport = _Transport(_FakeResponse(body=body))
        history = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "lost", "type": "function", "function": {"name": "read_slice", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "lost", "content": "x"},
        ]
        with mock.patch.object(native_chat, "open_chat_request", transport):
            message = llm.chat(history, tools=[READ_TOOL], params={"reasoning": {"effort": "high"}})
        self.assertEqual(message["content"], "ok")
        payload = transport.requests[0]["payload"]
        self.assertEqual(payload["contents"][1]["parts"][0]["thoughtSignature"], GEMINI_SKIP_SIGNATURE)
        self.assertEqual(payload["generationConfig"]["thinkingConfig"]["thinkingBudget"], native_chat.THINKING_BUDGETS["high"])

    def test_thinking_rejection_retries_without_thinking_config(self):
        llm = self._llm()
        rejection = ChatError("HTTP 400", status=400, body="Thinking is not supported for this model.")
        body = json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}]})
        transport = _Transport(rejection, _FakeResponse(body=body))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            message = llm.chat([{"role": "user", "content": "hi"}], params={"reasoning": {"effort": "medium"}})
        self.assertEqual(message["content"], "ok")
        self.assertNotIn("thinkingConfig", transport.requests[1]["payload"]["generationConfig"])


# ---------------------------------------------------------------------------
# OpenAI Responses
# ---------------------------------------------------------------------------


OPENAI_TOOL_STREAM = _sse(
    {"type": "response.created", "response": {"model": "gpt-6.2-sol"}},
    {"type": "response.output_item.added", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1"}},
    {"type": "response.reasoning_summary_text.delta", "output_index": 0, "delta": "Check the file."},
    {"type": "response.output_item.done", "output_index": 0, "item": {
        "type": "reasoning", "id": "rs_1", "encrypted_content": "enc-1",
        "summary": [{"type": "summary_text", "text": "Check the file."}],
    }},
    {"type": "response.output_item.added", "output_index": 1, "item": {"type": "function_call", "call_id": "call_1", "name": "read_slice", "arguments": ""}},
    {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": "{\"path\": "},
    {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": "\"calc.py\"}"},
    {"type": "response.output_item.done", "output_index": 1, "item": {"type": "function_call", "call_id": "call_1", "name": "read_slice", "arguments": "{\"path\": \"calc.py\"}"}},
    {"type": "response.completed", "response": {"model": "gpt-6.2-sol", "status": "completed", "usage": {
        "input_tokens": 90, "output_tokens": 40,
        "input_tokens_details": {"cached_tokens": 64}, "output_tokens_details": {"reasoning_tokens": 30},
    }}},
)


class OpenAIResponsesAdapterTests(unittest.TestCase):
    def _llm(self):
        return OpenAIResponsesLLM("gpt-6.2-sol", key="test-key", default_params={"max_tokens": 4096})

    def test_tool_turn_request_shape_stream_and_reasoning_replay(self):
        llm = self._llm()
        final_stream = _sse(
            {"type": "response.output_text.delta", "output_index": 0, "delta": "It adds."},
            {"type": "response.output_item.done", "output_index": 0, "item": {"type": "message", "content": [{"type": "output_text", "text": "It adds."}]}},
            {"type": "response.completed", "response": {"status": "completed"}},
        )
        transport = _Transport(_FakeResponse(lines=OPENAI_TOOL_STREAM), _FakeResponse(lines=final_stream))
        messages = [{"role": "system", "content": "You are Hotfix."}, {"role": "user", "content": "What does calc.py do?"}]
        with mock.patch.object(native_chat, "open_chat_request", transport):
            events, first = _drain(llm.chat(messages, tools=[READ_TOOL], params={"reasoning": {"effort": "high"}}, stream=True))
            history = messages + [
                {"role": "assistant", "content": "", "tool_calls": _openai_calls(first)},
                {"role": "tool", "tool_call_id": "call_1", "content": "def add(a, b): return a + b"},
            ]
            _events, second = _drain(llm.chat(history, tools=[READ_TOOL], params={"reasoning": {"effort": "high"}}, stream=True))

        request = transport.requests[0]
        self.assertTrue(request["url"].endswith("/v1/responses"))
        self.assertEqual(request["headers"]["Authorization"], "Bearer test-key")
        payload = request["payload"]
        self.assertEqual(payload["instructions"], "You are Hotfix.")
        self.assertFalse(payload["store"])
        self.assertEqual(payload["reasoning"], {"effort": "high", "summary": "auto"})
        self.assertEqual(payload["include"], ["reasoning.encrypted_content"])
        self.assertEqual(payload["max_output_tokens"], 4096)
        self.assertEqual(payload["tools"][0]["name"], "read_slice")
        self.assertEqual(payload["tools"][0]["parameters"]["required"], ["path"])

        self.assertIn("tool_call_delta", [event["type"] for event in events])
        self.assertEqual(first["reasoning"], "Check the file.")
        self.assertEqual(first["finish_reason"], "tool_calls")
        self.assertEqual(first["tool_calls"][0]["arguments"], {"path": "calc.py"})
        self.assertEqual(first["usage"]["prompt_tokens"], 90)
        self.assertEqual(first["usage"]["cached_tokens"], 64)
        self.assertEqual(second["content"], "It adds.")
        self.assertEqual(second["finish_reason"], "stop")

        replayed = transport.requests[1]["payload"]["input"]
        kinds = [item.get("type") or item.get("role") for item in replayed]
        self.assertEqual(kinds, ["user", "reasoning", "function_call", "function_call_output"])
        self.assertEqual(replayed[1]["encrypted_content"], "enc-1")
        self.assertEqual(replayed[2]["call_id"], "call_1")
        self.assertEqual(replayed[3]["output"], "def add(a, b): return a + b")

    def test_reasoning_rejection_retries_without_reasoning_and_truncation_maps_to_length(self):
        llm = self._llm()
        rejection = ChatError("HTTP 400", status=400, body="Unsupported parameter: 'reasoning.effort' is not supported with this model.")
        body = json.dumps({
            "model": "gpt-4.1", "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "partial"}]}],
        })
        transport = _Transport(rejection, _FakeResponse(body=body))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            message = llm.chat([{"role": "user", "content": "hi"}], params={"reasoning": {"effort": "low"}})
        self.assertEqual(message["content"], "partial")
        self.assertEqual(message["finish_reason"], "length")
        retried = transport.requests[1]["payload"]
        self.assertNotIn("reasoning", retried)
        self.assertNotIn("include", retried)

    def test_stop_mid_stream_keeps_streamed_text_and_aborts(self):
        llm = self._llm()
        cancel = threading.Event()
        stream = _sse(
            {"type": "response.output_text.delta", "output_index": 0, "delta": "1\n2\n"},
            {"type": "response.output_text.delta", "output_index": 0, "delta": "3\n"},
            {"type": "response.output_text.delta", "output_index": 0, "delta": "4\n"},
            {"type": "response.completed", "response": {"status": "completed"}},
        )

        # The hook fires when the adapter pulls the line after the first delta, so the
        # second delta is the last one read before the adapter notices Stop.
        def press_stop(index):
            if index == 0:
                cancel.set()

        transport = _Transport(_FakeResponse(lines=stream, on_line=press_stop))
        with mock.patch.object(native_chat, "open_chat_request", transport):
            _events, message = _drain(llm.chat([{"role": "user", "content": "count"}], stream=True, cancel=cancel))
        self.assertEqual(message["finish_reason"], "aborted")
        self.assertEqual(message["content"], "1\n2\n3\n")


class NativeProtocolTests(unittest.TestCase):
    def test_agents_on_native_adapters_use_native_tool_calls(self):
        """ThoughtFlow's "auto" protocol would refuse the anthropic / gemini services."""
        from hotfix_harness.llm_factory import ResilientTimeoutLLM
        from hotfix_harness.roles.mmu_agent import MMUAgent

        for adapter in (AnthropicChatLLM, GeminiChatLLM, OpenAIResponsesLLM):
            llm = ResilientTimeoutLLM(adapter("some-model", key="test-key"))
            agent = MMUAgent(
                llm=llm,
                tools=[],
                role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
                config=merge_config(DEFAULT_CONFIG, {"require_green_closure": False}),
                allow=["read_slice"],
                max_iterations=2,
            )
            self.assertEqual(agent.protocol, "native", adapter.__name__)
            self.assertTrue(agent._use_native())


# ---------------------------------------------------------------------------
# Catalog, engine, and onboarding (isolated HOTFIX_HOME)
# ---------------------------------------------------------------------------


class _IsolatedHome(unittest.TestCase):
    """Point ``HOTFIX_HOME`` at a fresh temp dir and clear provider keys from the environment."""

    KEY_NAMES = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "CEREBRAS_API_KEY", "GROQ_API_KEY", "DEEPSEEK_API_KEY")

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._cwd = tempfile.TemporaryDirectory()
        patched = {"HOTFIX_HOME": self._home.name}
        for name in self.KEY_NAMES:
            patched[name] = ""
        self._env = mock.patch.dict(os.environ, patched)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._home.cleanup()
        self._cwd.cleanup()

    def _write_user_models(self, doc):
        with open(os.path.join(self._home.name, "models.json"), "w", encoding="utf-8") as handle:
            json.dump(doc, handle)


class CatalogTests(_IsolatedHome):
    def test_user_file_adds_models_instead_of_hiding_the_packaged_list(self):
        packaged = [m["id"] for m in load_models_catalog(cwd=self._cwd.name)["openrouter"]["models"]]
        self._write_user_models({"providers": {"openrouter": {"models": [{"id": "x-ai/grok-5", "name": "Grok 5"}]}}})
        merged = [m["id"] for m in load_models_catalog(cwd=self._cwd.name)["openrouter"]["models"]]
        self.assertEqual(merged[: len(packaged)], packaged)
        self.assertIn("x-ai/grok-5", merged)

    def test_save_model_connection_is_idempotent_and_policy_checked(self):
        save_model_connection("anthropic", "claude-next-6", name="Claude Next 6")
        save_model_connection("anthropic", "claude-next-6", name="Claude Next 6")
        with open(os.path.join(self._home.name, "models.json"), encoding="utf-8") as handle:
            doc = json.load(handle)
        self.assertEqual([m["id"] for m in doc["providers"]["anthropic"]["models"]], ["claude-next-6"])
        catalog_ids = [m["id"] for m in load_models_catalog(cwd=self._cwd.name)["anthropic"]["models"]]
        self.assertIn("claude-sonnet-5-5", catalog_ids)
        self.assertIn("claude-next-6", catalog_ids)

        strict = merge_config(DEFAULT_CONFIG, STRICT_LOCAL_POLICY)
        with self.assertRaises(ValueError):
            save_model_connection("ollama", "qwen4", base_url="http://localhost:11434/v1", config=strict)

    def test_list_catalog_models_rows_and_policy_filter(self):
        rows = list_catalog_models(config=DEFAULT_CONFIG, cwd=self._cwd.name)
        by_key = {(row["provider"], row["id"]): row for row in rows}
        sonnet = by_key[("anthropic", "claude-sonnet-5-5")]
        self.assertEqual(sonnet["api"], "anthropic-messages")
        self.assertFalse(sonnet["is_local"])
        self.assertEqual(sonnet["contextWindow"], 1000000)
        self.assertIn("input", sonnet["cost"])
        self.assertEqual(by_key[("openai", "gpt-6.2-sol")]["api"], "openai-responses")
        self.assertTrue(any(row["provider"] == "ollama" for row in rows))

        glm = by_key[("openrouter", "z-ai/glm-5.3")]
        self.assertEqual(glm["pinned_providers"], ["z-ai/fp8"])
        self.assertEqual(sonnet["pinned_providers"], [])

        strict = merge_config(DEFAULT_CONFIG, STRICT_LOCAL_POLICY)
        strict_rows = list_catalog_models(config=strict, cwd=self._cwd.name)
        providers = set(row["provider"] for row in strict_rows)
        self.assertNotIn("ollama", providers)
        self.assertIn("anthropic", providers)

    def _home_doc(self):
        with open(os.path.join(self._home.name, "models.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_complete_saved_providers_fills_a_cerebras_entry(self):
        """A home entry that only saved a key and models gets the packaged endpoint."""
        self._write_user_models({
            "providers": {
                "cerebras": {
                    "apiKey": "$CEREBRAS_API_KEY",
                    "models": [{"id": "qwen-3.8-27b"}],
                }
            }
        })
        self.assertTrue(complete_saved_providers(home_dir=self._home.name))
        entry = self._home_doc()["providers"]["cerebras"]
        self.assertEqual(entry["baseUrl"], "https://api.cerebras.ai/v1")
        self.assertEqual(entry["api"], "openai-completions")
        self.assertEqual(entry["apiKey"], "$CEREBRAS_API_KEY")
        self.assertIn("compat", entry)
        for field in ("api", "baseUrl", "compat", "name"):
            self.assertIn(field, entry["catalogFields"])
        self.assertNotIn("apiKey", entry["catalogFields"])

    def test_complete_saved_providers_keeps_a_hand_set_base_url(self):
        self._write_user_models({
            "providers": {
                "cerebras": {
                    "baseUrl": "https://cerebras.example/v1",
                    "models": [{"id": "qwen-3.8-27b"}],
                }
            }
        })
        complete_saved_providers(home_dir=self._home.name)
        entry = self._home_doc()["providers"]["cerebras"]
        self.assertEqual(entry["baseUrl"], "https://cerebras.example/v1")
        self.assertNotIn("baseUrl", entry.get("catalogFields") or [])

    def test_complete_saved_providers_refreshes_a_listed_field(self):
        self._write_user_models({
            "providers": {
                "cerebras": {
                    "baseUrl": "https://old.example/v1",
                    "catalogFields": ["baseUrl"],
                    "models": [{"id": "qwen-3.8-27b"}],
                }
            }
        })
        complete_saved_providers(home_dir=self._home.name)
        entry = self._home_doc()["providers"]["cerebras"]
        self.assertEqual(entry["baseUrl"], "https://api.cerebras.ai/v1")

    def test_complete_saved_providers_leaves_a_custom_provider_alone(self):
        custom = {"baseUrl": "https://api.cerebras.ai/v1", "models": [{"id": "qwen-3.8-27b"}]}
        self._write_user_models({"providers": {"cerebras-ai": custom}})
        self.assertFalse(complete_saved_providers(home_dir=self._home.name))
        self.assertEqual(self._home_doc()["providers"]["cerebras-ai"], custom)

    def test_complete_saved_providers_second_call_writes_nothing(self):
        self._write_user_models({
            "providers": {"cerebras": {"models": [{"id": "qwen-3.8-27b"}]}}
        })
        self.assertTrue(complete_saved_providers(home_dir=self._home.name))
        before = self._home_doc()
        self.assertFalse(complete_saved_providers(home_dir=self._home.name))
        self.assertEqual(self._home_doc(), before)

    def test_complete_saved_providers_fills_a_venice_entry(self):
        """A saved venice row with no endpoint gets the packaged baseUrl."""
        self._write_user_models({
            "providers": {
                "venice": {
                    "apiKey": "$VENICE_API_KEY",
                    "models": [],
                }
            }
        })
        self.assertTrue(complete_saved_providers(home_dir=self._home.name))
        entry = self._home_doc()["providers"]["venice"]
        self.assertEqual(entry["baseUrl"], "https://api.venice.ai/api/v1")

    def test_build_raw_llm_refuses_an_empty_generic_endpoint(self):
        spec = {
            "provider": "cerebras",
            "model": "qwen-3.8-27b",
            "base_url": "",
            "api": "openai-completions",
            "api_key": "fake",
        }
        with self.assertRaisesRegex(ValueError, "no endpoint"):
            build_raw_llm(spec, {}, 5)


class OpenRouterWireDefaultsTests(_IsolatedHome):
    def test_openrouter_client_carries_settings_and_the_catalog_pin(self):
        """Wire defaults must be top-level body fields, never nested under "default_params"."""
        from hotfix_harness.llm_factory import build_llm

        config = merge_config(DEFAULT_CONFIG, {"default_provider": "openrouter", "default_model": "z-ai/glm-5.3"})
        llm, spec = build_llm(config, thinking="high")
        defaults = llm._inner.default_params
        self.assertNotIn("default_params", defaults)
        self.assertEqual(defaults["max_tokens"], spec["max_tokens"])
        self.assertEqual(defaults["provider"], {"only": ["z-ai/fp8"], "allow_fallbacks": False})
        self.assertEqual(defaults["reasoning"], {"effort": "high"})


class EngineModelTests(_IsolatedHome):
    def _engine(self, provider="openrouter", model="deepseek/deepseek-v4.1-flash-1017", extra_config=None):
        from tests.conversation_fixtures import CONVERSATION_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session
        from hotfix_harness.conversation import SessionEngine

        repo = tempfile.mkdtemp(dir=self._cwd.name)
        _make_repo(repo)
        config = {"default_provider": provider, "default_model": model}
        config.update(extra_config or {})
        session = _make_session(repo, ScriptedConversationLLM(CONVERSATION_SCRIPT), extra_config=config)
        return SessionEngine(session)

    def test_current_model_and_parse_precedence(self):
        engine = self._engine()
        current = engine.current_model()
        self.assertEqual(current["provider"], "openrouter")
        self.assertFalse(current["is_local"])
        # An explicit known provider prefix wins.
        self.assertEqual(engine.parse_model_target("anthropic/claude-sonnet-5-5"), ("anthropic", "claude-sonnet-5-5"))
        # A vendor slug on OpenRouter stays on OpenRouter.
        self.assertEqual(engine.parse_model_target("x-ai/grok-5"), ("openrouter", "x-ai/grok-5"))
        # An id exactly one provider owns goes there.
        self.assertEqual(engine.parse_model_target("claude-sonnet-5-5"), ("anthropic", "claude-sonnet-5-5"))

        local = self._engine(provider="mlx", model="default")
        self.assertTrue(local.current_model()["is_local"])
        # A bare id stays on the local server; a vendor slug goes to OpenRouter.
        self.assertEqual(local.parse_model_target("qwen4-35b"), ("mlx", "qwen4-35b"))
        self.assertEqual(local.parse_model_target("x-ai/grok-5"), ("openrouter", "x-ai/grok-5"))

    def test_set_model_checks_the_resolved_port_and_emits_current(self):
        strict = dict(STRICT_LOCAL_POLICY, allowed_local_ports=[8080])
        self._write_user_models({"providers": {"vllm": {"baseUrl": "http://localhost:8000/v1", "models": [{"id": "qwen4"}]}}})
        engine = self._engine(extra_config=strict)
        with self.assertRaises(ValueError):
            engine.set_model("vllm", "qwen4")
        events = []
        engine.add_listener(events.append)
        engine.set_model("anthropic", "claude-sonnet-5-5")
        changed = [event for event in events if event.get("type") == "model_changed"]
        self.assertEqual(changed[-1]["current"]["provider"], "anthropic")
        self.assertEqual(changed[-1]["current"]["name"], "Claude Sonnet 5.5")

    def test_selected_provider_is_what_the_next_call_uses(self):
        """The model chip and the next Strategist call share one config dict.

        Onboarding writes the chosen provider onto ``session.config``. The runtime
        builder used to keep the dict from launch, so the chip could read
        ``anthropic/claude-sonnet-5-5`` while the call went to ``openrouter/z-ai/glm-5.3``.
        """
        from hotfix_harness.config import DEFAULT_OPENROUTER_MODEL
        from hotfix_harness.conversation.engine import SessionEngine
        from hotfix_harness.session_factory import build_session
        from hotfix_harness.team import apply_team_to_runtime_config, build_default_team_config

        previous = os.getcwd()
        os.chdir(self._cwd.name)
        try:
            hidden_keys = {"OPENROUTER_API_KEY": "", "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": ""}
            with mock.patch.dict(os.environ, hidden_keys, clear=False):
                set_secret("ANTHROPIC_API_KEY", "sk-ant-test-selected", home_dir=self._home.name)
                config = merge_config(DEFAULT_CONFIG, {
                    "default_provider": "openrouter",
                    "default_model": "z-ai/glm-5.3",
                    "bare": True,
                })
                session = build_session(self._cwd.name, config, home_dir=self._home.name)
                engine = SessionEngine(session, sessions_dir=None)
                engine.set_model("anthropic", "claude-sonnet-5-5", persist=False)

                _llm, spec = session.llm_builder(role="strategist")
                self.assertEqual(spec["provider"], "anthropic")
                self.assertEqual(spec["model"], "claude-sonnet-5-5")

                _llm, via_gateway = session.gateway.llm_builder(role="builder")
                self.assertEqual(via_gateway["provider"], "anthropic")
                self.assertEqual(via_gateway["model"], "claude-sonnet-5-5")

                # A role pin to a provider with no key cannot pull the turn off
                # the route the person selected.
                session.config["role_models"] = {
                    "strategist": {"provider": "openrouter", "model": "z-ai/glm-5.3"},
                }
                _llm, pinned = session.llm_builder(role="strategist")
                self.assertEqual((pinned["provider"], pinned["model"]), ("anthropic", "claude-sonnet-5-5"))

                providers = set(row["provider"] for row in engine.list_models())
                self.assertIn("anthropic", providers)
                self.assertNotIn("openrouter", providers)
                self.assertNotIn("openai", providers)

                # The builtin team must not put the session back on the shipped default.
                chosen = merge_config(DEFAULT_CONFIG, {
                    "default_provider": "anthropic",
                    "default_model": "claude-sonnet-5-5",
                })
                merged = apply_team_to_runtime_config(chosen, build_default_team_config())
                self.assertEqual(merged["default_provider"], "anthropic")
                self.assertEqual(merged["default_model"], "claude-sonnet-5-5")

                self.assertEqual(DEFAULT_CONFIG["default_model"], DEFAULT_OPENROUTER_MODEL)
                self.assertTrue(DEFAULT_OPENROUTER_MODEL.startswith("deepseek/"))
        finally:
            os.chdir(previous)

    def test_selecting_ollama_is_what_the_next_call_uses(self):
        """A live Ollama model, once selected, is the model the next turn calls.

        Connecting Ollama saves the id the server reported (often one the packaged
        catalog does not list, and often one that contains a slash), then
        ``set_model`` makes it current. The next Strategist call and the next
        specialist call must name that provider and the Ollama base URL. A stale
        OpenRouter role pin, and a later switch onto a custom local server, must
        not put the turn back on OpenRouter.
        """
        from hotfix_harness.conversation.engine import SessionEngine
        from hotfix_harness.session_factory import build_session

        previous = os.getcwd()
        os.chdir(self._cwd.name)
        try:
            hidden_keys = {"OPENROUTER_API_KEY": "", "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": ""}
            with mock.patch.dict(os.environ, hidden_keys, clear=False):
                config = merge_config(DEFAULT_CONFIG, {
                    "default_provider": "openrouter",
                    "default_model": "z-ai/glm-5.3",
                    "bare": True,
                })
                session = build_session(self._cwd.name, config, home_dir=self._home.name)
                engine = SessionEngine(session, sessions_dir=None)
                live_id = "library/llama3.2:latest"
                save_model_connection(
                    "ollama",
                    live_id,
                    base_url="http://127.0.0.1:11434/v1",
                    config=session.config,
                    home_dir=self._home.name,
                )
                engine.set_model("ollama", live_id, persist=False)

                _llm, spec = session.llm_builder(role="strategist")
                self.assertEqual(spec["provider"], "ollama")
                self.assertEqual(spec["model"], live_id)
                self.assertEqual(spec["base_url"], "http://127.0.0.1:11434/v1")
                self.assertNotIn("openrouter.ai", spec["base_url"])

                _llm, via_gateway = session.gateway.llm_builder(role="builder")
                self.assertEqual(via_gateway["provider"], "ollama")
                self.assertEqual(via_gateway["model"], live_id)
                self.assertEqual(via_gateway["base_url"], "http://127.0.0.1:11434/v1")

                session.config["role_models"] = {
                    "strategist": {"provider": "openrouter", "model": "z-ai/glm-5.3"},
                }
                _llm, pinned = session.llm_builder(role="strategist")
                self.assertEqual((pinned["provider"], pinned["model"]), ("ollama", live_id))

                providers = set(row["provider"] for row in engine.list_models())
                self.assertIn("ollama", providers)
                self.assertNotIn("openrouter", providers)

                save_model_connection(
                    "my-box",
                    "served-model",
                    base_url="http://127.0.0.1:8000/v1",
                    config=session.config,
                    home_dir=self._home.name,
                    provider_fields={"name": "My box", "api": "openai-completions"},
                )
                engine.set_model("my-box", "served-model", persist=False)
                _llm, custom = session.llm_builder(role="strategist")
                self.assertEqual(custom["provider"], "my-box")
                self.assertEqual(custom["model"], "served-model")
                self.assertEqual(custom["base_url"], "http://127.0.0.1:8000/v1")
        finally:
            os.chdir(previous)


class OnboardingVerifyTests(_IsolatedHome):
    def test_native_cloud_verify_lists_models_and_explains_a_bad_key(self):
        listing = {"data": [{"id": "claude-sonnet-5-5"}, {"id": "claude-haiku-5-5"}]}
        with mock.patch.object(onboarding, "_http_get_json", return_value=(200, listing, "")) as fake_get:
            check = onboarding.verify_provider_connection("anthropic", api_key="k")
        self.assertTrue(check["ok"])
        self.assertEqual(check["models"], ["claude-sonnet-5-5", "claude-haiku-5-5"])
        self.assertEqual(fake_get.call_args[1]["headers"]["x-api-key"], "k")

        gemini = {"models": [
            {"name": "models/gemini-4-carbon", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/text-embedding-9", "supportedGenerationMethods": ["embedContent"]},
        ]}
        with mock.patch.object(onboarding, "_http_get_json", return_value=(200, gemini, "")):
            check = onboarding.verify_provider_connection("google", api_key="k")
        self.assertEqual(check["models"], ["gemini-4-carbon"])

        with mock.patch.object(onboarding, "_http_get_json", return_value=(401, {"error": {"message": "invalid x-api-key"}}, "")):
            check = onboarding.verify_provider_connection("anthropic", api_key="bad")
        self.assertFalse(check["ok"])
        self.assertTrue(check["auth_required"])
        self.assertIn("Anthropic rejected that key", check["message"])
        self.assertNotIn("{", check["message"])

        empty = onboarding.verify_provider_connection("deepseek", api_key="")
        self.assertIn("Enter your DeepSeek API key", empty["message"])

    def test_openrouter_verify_returns_the_live_model_list(self):
        answers = [(200, {"data": {"label": "k"}}, ""), (200, {"data": [{"id": "x-ai/grok-5"}]}, "")]
        proof = {"ok": True, "warning": False, "message": "OpenRouter key verified. A test call answered."}
        with mock.patch.object(onboarding, "_http_get_json", side_effect=answers):
            with mock.patch.object(onboarding, "prove_openrouter_key", return_value=proof):
                check = onboarding.verify_provider_connection("openrouter", api_key="sk-or-v1-test")
        self.assertTrue(check["ok"])
        self.assertEqual(check["models"], ["x-ai/grok-5"])
        self.assertIn("test call answered", check["message"])

    def test_openrouter_test_call_reports_answer_credit_and_network(self):
        """The three prove_openrouter_key outcomes stay distinct."""
        answered = (200, {"choices": [{"message": {"content": "12"}}]}, "")
        with_answer = onboarding.prove_openrouter_key("sk-or-v1-test", http_post=lambda *a, **k: answered)
        self.assertTrue(with_answer["ok"])
        self.assertEqual(with_answer["message"], "OpenRouter key verified. A test call answered.")

        no_credit = (402, {"error": {"message": "Insufficient credits"}}, "")
        warned = onboarding.prove_openrouter_key("sk-or-v1-test", http_post=lambda *a, **k: no_credit)
        self.assertTrue(warned["warning"])
        self.assertIn("no credit yet", warned["message"])

        failed = (0, None, "timed out")
        missed = onboarding.prove_openrouter_key("sk-or-v1-test", http_post=lambda *a, **k: failed)
        self.assertFalse(missed["ok"])
        self.assertIn("could not finish", missed["message"])
        self.assertIn("timed out", missed["message"])

    def test_featherless_lists_every_model_and_does_not_claim_the_key(self):
        listing = {"data": [{"id": "Qwen/Qwen3.8-27B"}]}
        with mock.patch.object(onboarding, "_http_get_json", return_value=(200, listing, "")) as fake_get:
            check = onboarding.verify_provider_connection("featherless", api_key="fl-test")
        self.assertTrue(check["ok"])
        self.assertEqual(check["message"], "Key saved. Pick a model to test it.")
        self.assertIn("all=true", fake_get.call_args[0][0])

    def test_venice_lists_text_models_and_does_not_claim_the_key(self):
        listing = {"data": [{"id": "zai-org-glm-5"}]}
        with mock.patch.object(onboarding, "_http_get_json", return_value=(200, listing, "")) as fake_get:
            check = onboarding.verify_provider_connection("venice", api_key="vn-test")
        self.assertTrue(check["ok"])
        self.assertEqual(check["message"], "Key saved. Pick a model to test it.")
        self.assertTrue(fake_get.call_args[0][0].endswith("/models"))

    def test_gemini_key_alias_resolves_to_google_api_key(self):
        set_secret("GOOGLE_API_KEY", "g-test-value", home_dir=self._home.name)
        value, source = resolve_secret_with_source("GEMINI_API_KEY", home_dir=self._home.name, check_keychain=False)
        self.assertEqual(value, "g-test-value")
        self.assertIn("GOOGLE_API_KEY", source)

    def test_local_probe_reads_health_after_a_401(self):
        def fake_get(url, headers=None, timeout=1.0):
            if url.endswith("/models"):
                return 401, None, "unauthorized"
            return 200, {"serving": {"display_name": "Qwen 4 35B"}, "inference_ready": False}, ""

        with mock.patch.object(onboarding, "_http_get_json", side_effect=fake_get):
            probe = onboarding.probe_local_endpoint("http://localhost:8080/v1")
        self.assertTrue(probe["auth_required"])
        self.assertEqual(probe["models"], ["Qwen 4 35B"])
        self.assertIn("no model is mounted", probe["detail"])

    def test_custom_endpoint_ids_and_secret_slots(self):
        self.assertEqual(onboarding.custom_provider_id("https://api.z.ai/api/paas/v4"), "z-ai")
        self.assertEqual(onboarding.custom_provider_id("http://localhost:8000/v1", local=True), "local-8000")
        self.assertEqual(onboarding.custom_provider_id("http://gpu-box:30000/v1", local=True), "local-gpu-box-30000")
        self.assertEqual(onboarding.custom_secret_slot("z-ai"), "Z_AI_API_KEY")


if __name__ == "__main__":
    unittest.main()
