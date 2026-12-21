"""Native Anthropic Messages, Gemini ``generateContent``, and OpenAI Responses adapters behind ThoughtFlow's ``chat()`` contract.

WHY THIS MODULE EXISTS
----------------------
ThoughtFlow 0.3.1's ``LLM.chat`` speaks only the OpenAI chat-completions dialect
(``openai``, ``openrouter``, ``groq``). Claude and Gemini are reachable through OpenRouter,
but a person holding an Anthropic or Google key should be able to use it directly. OpenAI's
own GPT-6 models refuse function tools on chat completions (they require the Responses
API), so a person holding an OpenAI key needs a native route too. These classes make the
native APIs look exactly like ``LLM.chat`` to the rest of the harness:
``MMUAgent``, ``ResilientTimeoutLLM``, the stream renderer, and usage pricing never learn
which wire protocol answered.

THE CONTRACT (same as ``thoughtflow.llm_chat``)
-----------------------------------------------
Input: OpenAI-format messages (``system`` / ``user`` / ``assistant`` with ``tool_calls`` /
``tool`` results) and OpenAI-format ``tools`` (``TOOL.to_schema()`` entries).

Output: one plain message dict::

    {"role": "assistant", "content": "...", "reasoning": "...",
     "tool_calls": [{"id", "name", "arguments", "raw_arguments", "arguments_error"}],
     "finish_reason": "stop" | "tool_calls" | "length" | "aborted" | ...,
     "usage": {...normalized...}, "model": "..."}

``stream=True`` yields ``text_delta``, ``reasoning_delta``, ``tool_call_delta`` events and
ends with ``done``. ``cancel`` (a ``threading.Event``) shuts the socket down at once and the
stream ends with ``finish_reason == "aborted"``. Failures raise ThoughtFlow's ``ChatError``
(with ``status``, ``body``, ``retryable``), so ``ResilientTimeoutLLM`` retries them the same way.

HOW THE TRANSLATION WORKS
-------------------------
```text
OpenAI shape              Anthropic Messages              Gemini generateContent
leading system msgs   ->  top-level "system" blocks   ->  "systemInstruction"
later system msgs     ->  user text "[System note]"   ->  user text "[System note]"
assistant tool_calls  ->  "tool_use" blocks           ->  "functionCall" parts
tool results          ->  user "tool_result" blocks   ->  user "functionResponse" parts
tools[].function      ->  {name, input_schema}        ->  functionDeclarations (JSON Schema)
reasoning effort      ->  thinking adaptive + effort  ->  thinkingConfig level / budget
```

OpenAI Responses: leading system messages become ``instructions``, later ones ``developer``
messages, assistant tool calls ``function_call`` items, tool results ``function_call_output``
items, tools flat ``{"type": "function", "name", "parameters"}`` entries, and effort
``reasoning.effort`` with a reasoning summary on the thinking channel.

THINKING SIGNATURES
-------------------
All three providers sign their reasoning and want it back when the conversation
continues a tool loop: Anthropic needs the original ``thinking`` blocks in front of the
``tool_use`` blocks, Gemini needs the ``thoughtSignature`` on the ``functionCall`` part, and
OpenAI (with ``store: false``) needs the encrypted ``reasoning`` items in front of the
``function_call`` items.
ThoughtFlow's ``MEMORY`` stores tool calls in its own wire shape and drops unknown keys,
so each adapter keeps a small bounded map from tool-call id to the signed material and
re-attaches it when the same assistant turn is sent back. Only the current tool loop
needs it, and one adapter instance serves one agent's whole loop. On a miss the adapter
degrades safely: Anthropic in budget mode drops thinking for that request, Gemini uses
Google's documented validator-skip signature, and OpenAI simply reasons afresh.

Nothing here prints; failures are exceptions (stdout is a protocol channel in RPC mode).
"""

import base64
import collections
import http.client
import json
import uuid

from thoughtflow import LLM
from thoughtflow.llm_chat import (
    ChatError,
    build_message,
    iter_stream_chunks,
    open_chat_request,
    parse_tool_calls,
    shutdown_connection,
)
from thoughtflow.llm_params import merge_call_params, split_call_params


ANTHROPIC_BASE_URL = "https://api.anthropic.com"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_VERSION = "2023-06-01"

# Google's documented placeholder for a functionCall whose real signature is unknown
# (for example a turn produced by another model). It tells Gemini 3+ to skip validation.
GEMINI_SKIP_SIGNATURE = "skip_thought_signature_validator"

# How many tool-call ids each adapter remembers signed reasoning for.
SIGNATURE_MEMORY = 512

# Thinking-token budgets for models that take a numeric budget (Claude 4.5 and older,
# Gemini 2.x). Newer models take an effort level instead (see ``_effort_level``).
THINKING_BUDGETS = {
    "minimal": 1024,
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "xhigh": 24576,
    "max": 32000,
}

ANTHROPIC_FINISH = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "pause_turn": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "refusal": "content_filter",
}

GEMINI_FINISH = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "SPII": "content_filter",
}


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def requested_effort(wire_params):
    """Pop and return the reasoning effort level from wire params, or ``""`` for none.

    Accepts the same spellings ThoughtFlow does: ``reasoning={"effort": "low"}``,
    ``reasoning="low"``, or ``reasoning_effort="low"``. ``"off"`` and ``"none"`` mean no
    thinking. Both keys are removed so they never reach a native request body.

    Example::

        >>> requested_effort({"reasoning": {"effort": "high"}, "max_tokens": 10})
        'high'
    """
    raw_reasoning = wire_params.pop("reasoning", None)
    raw_effort = wire_params.pop("reasoning_effort", None)
    effort = raw_effort
    if effort is None and isinstance(raw_reasoning, dict):
        effort = raw_reasoning.get("effort")
    elif effort is None and isinstance(raw_reasoning, str):
        effort = raw_reasoning
    effort = str(effort or "").strip().lower()
    if effort in ("", "off", "none"):
        return ""
    return effort


def thinking_explicitly_off(wire_params):
    """True when the caller sent an explicit Off, not merely omitted thinking.

    Interactive Off uses ``reasoning: {"enabled": false}`` or
    ``reasoning_effort`` of ``off`` / ``none``. Eval calls omit the field, so
    this stays false and the adapters keep their current Off behavior.

    Example::

        >>> thinking_explicitly_off({"reasoning": {"enabled": False}})
        True
        >>> thinking_explicitly_off({"max_tokens": 10})
        False
    """
    raw_reasoning = wire_params.get("reasoning")
    if isinstance(raw_reasoning, dict) and raw_reasoning.get("enabled") is False:
        return True
    raw_effort = str(wire_params.get("reasoning_effort") or "").strip().lower()
    if raw_effort in ("off", "none"):
        return True
    if isinstance(raw_reasoning, dict):
        effort = str(raw_reasoning.get("effort") or "").strip().lower()
        if effort in ("off", "none"):
            return True
    return False


def _effort_level(effort):
    """Map Hotfix's seven thinking levels onto the providers' low / medium / high (/ max) scale."""
    if effort in ("minimal", "low"):
        return "low"
    if effort == "medium":
        return "medium"
    if effort == "max":
        return "max"
    return "high"


def _content_parts(content):
    """Split OpenAI message content into ``[("text", str) | ("image", url)]`` pairs.

    Content is either a plain string or a list of OpenAI parts (``{"type": "text"}`` and
    ``{"type": "image_url"}``). Anything else is stringified so nothing is silently lost.
    """
    if content is None:
        return []
    if isinstance(content, str):
        return [("text", content)]
    parts = []
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                parts.append(("text", str(part)))
                continue
            kind = part.get("type")
            if kind == "text":
                parts.append(("text", str(part.get("text") or "")))
            elif kind == "image_url":
                image = part.get("image_url") or {}
                url = image.get("url") if isinstance(image, dict) else str(image)
                if url:
                    parts.append(("image", str(url)))
            else:
                parts.append(("text", json.dumps(part)))
        return parts
    return [("text", str(content))]


def _content_text(content):
    """Return only the text of OpenAI message content, joined with blank lines."""
    texts = []
    for kind, value in _content_parts(content):
        if kind == "text" and value.strip():
            texts.append(value)
    return "\n\n".join(texts)


def _split_data_url(url):
    """Return ``(mime_type, base64_data)`` for a ``data:`` URL, else ``("", "")``."""
    if not str(url).startswith("data:") or "," not in url:
        return "", ""
    header, data = url[5:].split(",", 1)
    mime = header.split(";", 1)[0] or "image/png"
    if ";base64" not in header:
        data = base64.b64encode(data.encode("utf-8")).decode("ascii")
    return mime, data


def _tool_arguments(call):
    """Return a tool call's arguments as a dict, from either the stored or the wire shape."""
    function = call.get("function") if isinstance(call.get("function"), dict) else {}
    raw = function.get("arguments", call.get("arguments", {}))
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw) if str(raw).strip() else {}
    except ValueError:
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def _tool_name(call):
    """Return a tool call's function name from either the stored or the wire shape."""
    function = call.get("function") if isinstance(call.get("function"), dict) else {}
    return str(function.get("name") or call.get("name") or "")


def _openai_tool_parts(tool):
    """Return ``(name, description, json_schema)`` for one OpenAI-format tool entry."""
    function = tool.get("function") if isinstance(tool.get("function"), dict) else tool
    schema = function.get("parameters") or {"type": "object", "properties": {}}
    return str(function.get("name") or ""), str(function.get("description") or ""), schema


def _merge_same_role(turns, content_key):
    """Merge consecutive turns that share a role (both native APIs want strict alternation)."""
    merged = []
    for turn in turns:
        if merged and merged[-1]["role"] == turn["role"]:
            merged[-1][content_key].extend(turn[content_key])
        else:
            merged.append(turn)
    return merged


class _NativeChatBase(LLM):
    """Shared plumbing for the native adapters: params, HTTP, cancel, signatures, ``call()``.

    Subclasses provide ``_build_request(messages, tools, wire, stream)`` returning
    ``(url, headers, payload)``, ``_parse_once(parsed)`` returning ``(message_parts, signed)``,
    and a streaming accumulator (``_new_state``, ``_feed``, ``_finish``). A subclass may
    override ``_retry_payload(payload, error)`` to repair a rejected request once.
    """

    service_name = ""
    default_base_url = ""
    # ThoughtFlow's AGENT trusts ``chat()`` only for the openai / openrouter / groq services
    # under ``protocol="auto"``; this flag tells ``MMUAgent`` to request the native tool-call
    # protocol explicitly, since these adapters implement the full contract.
    speaks_native_chat = True

    def __init__(self, model, key, base_url="", default_params=None, request_timeout=120):
        """Create an adapter for ``model`` authenticated with ``key``.

        ``default_params`` are wire defaults merged under every call's ``params`` exactly like
        ``LLM`` (``max_tokens``, ``temperature``, ``reasoning``...). ``base_url`` overrides
        the provider endpoint (useful for proxies and tests).
        """
        super().__init__(
            model_id="%s:%s" % (self.service_name, model),
            key=key,
            request_timeout=request_timeout,
        )
        self.default_params = dict(default_params or {})
        self.base_url = str(base_url or self.default_base_url).rstrip("/")
        self._signed = collections.OrderedDict()

    # Signature memory
    def _remember(self, call_ids, material):
        """Remember signed reasoning ``material`` for every id in ``call_ids`` (bounded LRU)."""
        for call_id in call_ids:
            if not call_id:
                continue
            self._signed[call_id] = material
            self._signed.move_to_end(call_id)
        while len(self._signed) > SIGNATURE_MEMORY:
            self._signed.popitem(last=False)

    def _recall(self, call_id):
        """Return the signed reasoning remembered for ``call_id``, or ``None``."""
        return self._signed.get(call_id) if call_id else None

    # Public contract
    def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
        """Run one structured chat turn; see the module docstring for the full contract."""
        merged = merge_call_params(self.default_params, params or {})
        self.last_params = dict(merged)
        wire, _transport = split_call_params(merged)
        url, headers, payload = self._build_request(list(messages or []), tools or [], wire, stream)
        if stream:
            return self._chat_stream_native(url, headers, payload, cancel)
        return self._chat_once_native(url, headers, payload, cancel)

    def call(self, msg_list, params=None, output_schema=None, stream=False):
        """Plain-text twin of ``chat`` for ``THOUGHT`` / ``DECIDE`` (returns ``[text]``).

        ``output_schema`` is honored the way ThoughtFlow does for servers without native
        structured output: a system instruction asks for JSON matching the schema.
        """
        messages = list(msg_list or [])
        if output_schema:
            instruction = (
                "You must respond with ONLY valid JSON (no markdown, no explanation) "
                "conforming to this JSON Schema:\n" + json.dumps(output_schema, separators=(",", ":"))
            )
            messages = [{"role": "system", "content": instruction}] + messages
        message = self.chat(messages, params=params or {})
        return [message.get("content") or ""]

    # HTTP
    def _open(self, url, headers, payload, cancel):
        """Open the request, letting the subclass repair one rejected payload and retry."""
        body = json.dumps(payload).encode("utf-8")
        try:
            return open_chat_request(url, headers, body, self.request_timeout, cancel)
        except ChatError as exc:
            repaired = self._retry_payload(payload, exc)
            if repaired is None:
                raise
            body = json.dumps(repaired).encode("utf-8")
            return open_chat_request(url, headers, body, self.request_timeout, cancel)

    def _retry_payload(self, payload, error):
        """Return a repaired payload for one retry after ``error``, or ``None`` to give up."""
        return None

    def _aborted_message(self):
        """Return the empty message a cancelled call resolves to."""
        return build_message(self.service, self.model, "", "", [], "aborted", None)

    def _chat_once_native(self, url, headers, payload, cancel):
        """One non-streaming request; returns the message dict."""
        try:
            connection, response, finished = self._open(url, headers, payload, cancel)
        except ChatError as exc:
            self.last_error = str(exc)[:500]
            self.last_usage = None
            if exc.status == "aborted":
                return self._aborted_message()
            raise
        try:
            text = response.read().decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException) as exc:
            if cancel is not None and cancel.is_set():
                return self._aborted_message()
            self.last_error = str(exc)[:500]
            raise ChatError("Network error: %s" % exc, retryable=True)
        finally:
            finished.set()
            shutdown_connection(connection)
        try:
            parsed = json.loads(text)
        except ValueError:
            raise ChatError("Non-JSON response: %s" % text[:200], body=text[:2000])
        if isinstance(parsed, dict) and parsed.get("error"):
            raise ChatError("Provider error: %s" % str(parsed["error"])[:300], body=text[:2000], retryable=True)
        state = self._new_state()
        self._feed(state, parsed, whole=True)
        message = self._finish(state, aborted=False)
        self._note_chat_message(message)
        return message

    def _chat_stream_native(self, url, headers, payload, cancel):
        """Generator behind ``chat(stream=True)``; yields events and ends with ``done``."""
        state = self._new_state()
        try:
            connection, response, finished = self._open(url, headers, payload, cancel)
        except ChatError as exc:
            self.last_error = str(exc)[:500]
            if exc.status == "aborted":
                yield {"type": "done", "message": self._finish(state, aborted=True)}
                return
            raise
        aborted = False
        try:
            for chunk in iter_stream_chunks(response):
                for event in self._feed(state, chunk, whole=False):
                    yield event
                if cancel is not None and cancel.is_set():
                    aborted = True
                    break
        except (OSError, http.client.HTTPException) as exc:
            if cancel is not None and cancel.is_set():
                aborted = True
            else:
                self.last_error = str(exc)[:500]
                raise ChatError("Network error: %s" % exc, retryable=True)
        except ChatError as exc:
            self.last_error = str(exc)[:500]
            raise
        finally:
            finished.set()
            shutdown_connection(connection)
        if cancel is not None and cancel.is_set():
            aborted = True
        message = self._finish(state, aborted=aborted)
        empty = not message["content"] and not message["reasoning"] and not message["tool_calls"]
        if empty and not aborted and not state.get("finish"):
            self.last_error = "Stream ended with no content"
            raise ChatError("Stream ended with no content", retryable=True)
        self._note_chat_message(message)
        yield {"type": "done", "message": message}


# ---------------------------------------------------------------------------
# Anthropic Messages API
# ---------------------------------------------------------------------------


class AnthropicChatLLM(_NativeChatBase):
    """``chat()`` over the native Anthropic Messages API (``POST /v1/messages``).

    Thinking: Claude 5.x models accept only ``thinking: {"type": "adaptive"}`` with
    ``output_config.effort``; Claude 4.5 and older accept only ``{"type": "enabled",
    "budget_tokens": N}``. The adapter starts in adaptive mode and, if a model rejects it,
    switches to budget mode for the rest of its life (and the reverse). Prompt caching marks
    the system prompt, the tool list, and the newest message with ``cache_control`` so the
    4-Zone MMU's stable prefix is billed at the cache-read rate on every later call.

    Example::

        >>> llm = AnthropicChatLLM("claude-sonnet-5-5", key="sk-ant-...")   # doctest: +SKIP
        >>> llm.chat([{"role": "user", "content": "hi"}])["content"]         # doctest: +SKIP
        'Hi! How can I help?'
    """

    service_name = "anthropic"
    default_base_url = ANTHROPIC_BASE_URL

    def __init__(self, model, key, base_url="", default_params=None, request_timeout=120):
        super().__init__(model, key, base_url=base_url, default_params=default_params, request_timeout=request_timeout)
        self.thinking_mode = "adaptive"

    # Request
    def _user_blocks(self, content):
        """Translate OpenAI user content into Anthropic content blocks (text and images)."""
        blocks = []
        for kind, value in _content_parts(content):
            if kind == "text":
                if value.strip():
                    blocks.append({"type": "text", "text": value})
                continue
            mime, data = _split_data_url(value)
            if data:
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            else:
                blocks.append({"type": "image", "source": {"type": "url", "url": value}})
        return blocks

    def _assistant_blocks(self, message):
        """Translate an OpenAI assistant message, re-attaching remembered thinking blocks."""
        blocks = []
        calls = list(message.get("tool_calls") or [])
        if calls:
            remembered = self._recall(calls[0].get("id"))
            if remembered:
                blocks.extend(remembered)
        text = _content_text(message.get("content"))
        if text.strip():
            blocks.append({"type": "text", "text": text})
        for index, call in enumerate(calls):
            blocks.append({
                "type": "tool_use",
                "id": str(call.get("id") or "toolu_%d" % index),
                "name": _tool_name(call),
                "input": _tool_arguments(call),
            })
        return blocks

    def _translate_messages(self, messages):
        """Return ``(system_blocks, turns)`` for the Anthropic request body."""
        system_blocks = []
        turns = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                text = _content_text(message.get("content"))
                if not text.strip():
                    continue
                if not turns:
                    system_blocks.append({"type": "text", "text": text})
                else:
                    turns.append({"role": "user", "content": [{"type": "text", "text": "[System note]\n" + text}]})
            elif role == "assistant":
                blocks = self._assistant_blocks(message)
                if blocks:
                    turns.append({"role": "assistant", "content": blocks})
            elif role == "tool":
                result_text = _content_text(message.get("content")) or "(no output)"
                turns.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": str(message.get("tool_call_id") or ""),
                        "content": result_text,
                    }],
                })
            else:
                blocks = self._user_blocks(message.get("content"))
                turns.append({"role": "user", "content": blocks or [{"type": "text", "text": "(empty)"}]})

        turns = _merge_same_role(turns, "content")
        if not turns or turns[0]["role"] != "user":
            turns.insert(0, {"role": "user", "content": [{"type": "text", "text": "(continue)"}]})
        return system_blocks, turns

    def _thinking_fields(self, effort, max_tokens):
        """Return the thinking-related payload fields for the current ``thinking_mode``."""
        if not effort:
            return {}
        if self.thinking_mode == "adaptive":
            # Adaptive thinking omits the thinking text by default (the block carries only a
            # signature); "summarized" streams a readable summary onto the thinking channel.
            return {
                "thinking": {"type": "adaptive", "display": "summarized"},
                "output_config": {"effort": _effort_level(effort)},
            }
        budget = THINKING_BUDGETS.get(effort, THINKING_BUDGETS["high"])
        budget = max(1024, min(budget, max(1024, max_tokens - 1024)))
        return {"thinking": {"type": "enabled", "budget_tokens": budget}}

    def _build_request(self, messages, tools, wire, stream):
        """Build ``(url, headers, payload)`` for one Messages API call."""
        # Read the Off flag before requested_effort pops the reasoning keys.
        explicit_off = thinking_explicitly_off(wire)
        effort = requested_effort(wire)
        system_blocks, turns = self._translate_messages(messages)
        max_tokens = int(wire.get("max_tokens") or wire.get("max_completion_tokens") or 8192)

        payload = {"model": self.model, "max_tokens": max_tokens, "messages": turns}
        thinking = {} if explicit_off else self._thinking_fields(effort, max_tokens)
        if thinking.get("thinking", {}).get("type") == "enabled" and self._loop_lacks_thinking(turns):
            # Budget-mode Claude rejects a tool-loop continuation whose assistant turn has
            # no signed thinking block; that happens after a cache miss, so think-free it is.
            thinking = {}
        payload.update(thinking)
        if not thinking:
            # Sampling knobs are incompatible with extended thinking, so only send them without it.
            for key in ("temperature", "top_p", "top_k"):
                if key in wire:
                    payload[key] = wire[key]
        stops = wire.get("stop_sequences") or wire.get("stop")
        if stops:
            payload["stop_sequences"] = [stops] if isinstance(stops, str) else list(stops)

        if system_blocks:
            system_blocks[-1]["cache_control"] = {"type": "ephemeral"}
            payload["system"] = system_blocks
        if tools:
            native_tools = []
            for tool in tools:
                name, description, schema = _openai_tool_parts(tool)
                native_tools.append({"name": name, "description": description, "input_schema": schema})
            native_tools[-1]["cache_control"] = {"type": "ephemeral"}
            payload["tools"] = native_tools
        last_blocks = turns[-1]["content"]
        if last_blocks and last_blocks[-1].get("type") in ("text", "tool_result", "image", "tool_use"):
            last_blocks[-1]["cache_control"] = {"type": "ephemeral"}
        if stream:
            payload["stream"] = True

        headers = {
            "x-api-key": str(self.api_key),
            "anthropic-version": ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        }
        return self.base_url + "/v1/messages", headers, payload

    @staticmethod
    def _loop_lacks_thinking(turns):
        """True when the newest assistant turn has ``tool_use`` but no thinking block."""
        for turn in reversed(turns):
            if turn["role"] != "assistant":
                continue
            kinds = [block.get("type") for block in turn["content"]]
            has_tool = "tool_use" in kinds
            has_thinking = "thinking" in kinds or "redacted_thinking" in kinds
            return has_tool and not has_thinking
        return False

    def _retry_payload(self, payload, error):
        """Flip between adaptive and budget thinking once when a model rejects the current form."""
        body = str(getattr(error, "body", "") or "")
        if getattr(error, "status", None) != 400 or "thinking" not in body or "thinking" not in payload:
            return None
        effort = ""
        if isinstance(payload.get("output_config"), dict):
            effort = payload["output_config"].get("effort") or ""
        repaired = dict(payload)
        repaired.pop("thinking", None)
        repaired.pop("output_config", None)
        if self.thinking_mode == "adaptive" and "adaptive" in body:
            self.thinking_mode = "enabled"
            repaired.update(self._thinking_fields(effort or "high", int(payload["max_tokens"])))
        elif self.thinking_mode == "enabled" and "enabled" in body:
            self.thinking_mode = "adaptive"
            repaired.update(self._thinking_fields("high", int(payload["max_tokens"])))
        return repaired

    # Response
    def _new_state(self):
        """Fresh accumulator: content blocks by index plus finish, usage, and model."""
        return {"blocks": {}, "finish": None, "usage": {}, "model": None}

    def _feed(self, state, chunk, whole):
        """Fold one SSE event (or a whole non-streaming response) into ``state``; return events."""
        events = []
        if whole:
            for index, block in enumerate(chunk.get("content") or []):
                slot = dict(block)
                if block.get("type") == "tool_use":
                    slot["json"] = json.dumps(block.get("input") or {})
                state["blocks"][index] = slot
            state["finish"] = chunk.get("stop_reason")
            state["usage"] = dict(chunk.get("usage") or {})
            state["model"] = chunk.get("model")
            return events

        kind = chunk.get("type")
        if kind == "error":
            error = chunk.get("error") or {}
            retryable = error.get("type") in ("overloaded_error", "api_error", "rate_limit_error")
            raise ChatError("Provider error: %s" % str(error.get("message") or error)[:300], retryable=retryable)
        if kind == "message_start":
            message = chunk.get("message") or {}
            state["model"] = message.get("model")
            state["usage"].update(message.get("usage") or {})
        elif kind == "content_block_start":
            block = dict(chunk.get("content_block") or {})
            if block.get("type") == "tool_use":
                block["json"] = ""
                block.pop("input", None)
                tool_index = self._tool_index(state, chunk.get("index"))
                events.append({
                    "type": "tool_call_delta",
                    "index": tool_index,
                    "id": block.get("id"),
                    "name": block.get("name", ""),
                    "arguments_delta": "",
                })
            state["blocks"][chunk.get("index")] = block
        elif kind == "content_block_delta":
            block = state["blocks"].setdefault(chunk.get("index"), {"type": "text", "text": ""})
            delta = chunk.get("delta") or {}
            delta_kind = delta.get("type")
            if delta_kind == "text_delta":
                block["text"] = block.get("text", "") + delta.get("text", "")
                events.append({"type": "text_delta", "delta": delta.get("text", "")})
            elif delta_kind == "thinking_delta":
                block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
                events.append({"type": "reasoning_delta", "delta": delta.get("thinking", "")})
            elif delta_kind == "signature_delta":
                block["signature"] = block.get("signature", "") + delta.get("signature", "")
            elif delta_kind == "input_json_delta":
                piece = delta.get("partial_json", "")
                block["json"] = block.get("json", "") + piece
                events.append({
                    "type": "tool_call_delta",
                    "index": self._tool_index(state, chunk.get("index")),
                    "id": block.get("id"),
                    "name": block.get("name", ""),
                    "arguments_delta": piece,
                })
        elif kind == "message_delta":
            delta = chunk.get("delta") or {}
            if delta.get("stop_reason"):
                state["finish"] = delta["stop_reason"]
            state["usage"].update(chunk.get("usage") or {})
        return events

    @staticmethod
    def _tool_index(state, block_index):
        """Return the 0-based position of a tool_use block among the tool_use blocks so far."""
        position = 0
        for index in sorted(state["blocks"]):
            if index == block_index:
                return position
            if state["blocks"][index].get("type") == "tool_use":
                position += 1
        return position

    def _finish(self, state, aborted):
        """Turn the accumulator into the result-shape message and remember signed thinking."""
        texts = []
        thoughts = []
        signed = []
        raw_calls = []
        for index in sorted(state["blocks"]):
            block = state["blocks"][index]
            kind = block.get("type")
            if kind == "text":
                texts.append(block.get("text", ""))
            elif kind == "thinking":
                thoughts.append(block.get("thinking", ""))
                signed.append({"type": "thinking", "thinking": block.get("thinking", ""), "signature": block.get("signature", "")})
            elif kind == "redacted_thinking":
                signed.append({"type": "redacted_thinking", "data": block.get("data", "")})
            elif kind == "tool_use":
                raw_calls.append({
                    "id": block.get("id"),
                    "function": {"name": block.get("name", ""), "arguments": block.get("json") or "{}"},
                })
        tool_calls = parse_tool_calls(raw_calls)
        if signed and tool_calls and not aborted:
            self._remember([call["id"] for call in tool_calls], signed)

        usage = state["usage"]
        raw_usage = None
        if usage:
            cache_read = int(usage.get("cache_read_input_tokens") or 0)
            cache_write = int(usage.get("cache_creation_input_tokens") or 0)
            raw_usage = {
                "prompt_tokens": int(usage.get("input_tokens") or 0) + cache_read + cache_write,
                "completion_tokens": int(usage.get("output_tokens") or 0),
                "prompt_tokens_details": {"cached_tokens": cache_read, "cache_write_tokens": cache_write},
            }
        if aborted:
            finish = "aborted"
        else:
            finish = ANTHROPIC_FINISH.get(state["finish"], state["finish"])
            if finish is None:
                finish = "tool_calls" if tool_calls else "stop"
        return build_message(
            self.service, self.model, "".join(texts), "".join(thoughts),
            tool_calls, finish, raw_usage, state["model"],
        )


# ---------------------------------------------------------------------------
# Gemini generateContent API
# ---------------------------------------------------------------------------


class GeminiChatLLM(_NativeChatBase):
    """``chat()`` over the native Gemini API (``models/<id>:generateContent`` / ``:streamGenerateContent``).

    Tools are declared with ``parametersJsonSchema``, which takes the harness's JSON Schema
    unchanged (no lossy OpenAPI-subset rewrite). Thinking uses ``thinkingLevel`` on Gemini 3
    and newer and ``thinkingBudget`` on Gemini 2.x, with ``includeThoughts`` so thought
    summaries stream on the thinking channel. If a model rejects the thinking config, the
    request is retried once without it.

    Example::

        >>> llm = GeminiChatLLM("gemini-3.5-flash", key="AIza...")      # doctest: +SKIP
        >>> llm.chat([{"role": "user", "content": "hi"}])["content"]     # doctest: +SKIP
        'Hello!'
    """

    service_name = "gemini"
    default_base_url = GEMINI_BASE_URL

    # Request
    def _user_parts(self, content):
        """Translate OpenAI user content into Gemini parts (text and inline images)."""
        parts = []
        for kind, value in _content_parts(content):
            if kind == "text":
                if value.strip():
                    parts.append({"text": value})
                continue
            mime, data = _split_data_url(value)
            if data:
                parts.append({"inlineData": {"mimeType": mime, "data": data}})
            else:
                parts.append({"text": "[image: %s]" % value})
        return parts

    def _model_parts(self, message):
        """Translate an OpenAI assistant message, re-attaching remembered thought signatures."""
        parts = []
        text = _content_text(message.get("content"))
        if text.strip():
            parts.append({"text": text})
        calls = list(message.get("tool_calls") or [])
        call_parts = []
        any_signature = False
        for call in calls:
            part = {"functionCall": {"name": _tool_name(call), "args": _tool_arguments(call)}}
            signature = self._recall(call.get("id"))
            if signature:
                part["thoughtSignature"] = signature
                any_signature = True
            call_parts.append(part)
        if call_parts and not any_signature:
            call_parts[0]["thoughtSignature"] = GEMINI_SKIP_SIGNATURE
        parts.extend(call_parts)
        return parts

    def _translate_messages(self, messages):
        """Return ``(system_text, contents)`` for the Gemini request body."""
        system_texts = []
        contents = []
        call_names = {}
        for message in messages:
            role = message.get("role")
            if role == "system":
                text = _content_text(message.get("content"))
                if not text.strip():
                    continue
                if not contents:
                    system_texts.append(text)
                else:
                    contents.append({"role": "user", "parts": [{"text": "[System note]\n" + text}]})
            elif role == "assistant":
                for call in message.get("tool_calls") or []:
                    call_names[str(call.get("id") or "")] = _tool_name(call)
                parts = self._model_parts(message)
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                call_id = str(message.get("tool_call_id") or "")
                name = str(message.get("name") or call_names.get(call_id) or "tool")
                result_text = _content_text(message.get("content")) or "(no output)"
                contents.append({
                    "role": "user",
                    "parts": [{"functionResponse": {"name": name, "response": {"result": result_text}}}],
                })
            else:
                parts = self._user_parts(message.get("content"))
                contents.append({"role": "user", "parts": parts or [{"text": "(empty)"}]})

        contents = _merge_same_role(contents, "parts")
        if not contents or contents[0]["role"] != "user":
            contents.insert(0, {"role": "user", "parts": [{"text": "(continue)"}]})
        return "\n\n".join(system_texts), contents

    def _thinking_config(self, effort, explicit_off=False):
        """Return the ``thinkingConfig`` for ``effort`` on this model family, or ``None``.

        ``explicit_off`` is the interactive Off instruction. Gemini 2.x then
        gets a zero budget. Later Gemini models omit thinkingConfig, which is
        the same Off form Anthropic uses (no thinking block).
        """
        if explicit_off:
            if self.model.startswith("gemini-2"):
                return {"thinkingBudget": 0, "includeThoughts": False}
            return None
        if not effort:
            return None
        if self.model.startswith("gemini-2"):
            return {"thinkingBudget": THINKING_BUDGETS.get(effort, THINKING_BUDGETS["high"]), "includeThoughts": True}
        level = _effort_level(effort)
        if level == "max":
            level = "high"
        return {"thinkingLevel": level, "includeThoughts": True}

    def _build_request(self, messages, tools, wire, stream):
        """Build ``(url, headers, payload)`` for one Gemini call."""
        explicit_off = thinking_explicitly_off(wire)
        effort = requested_effort(wire)
        system_text, contents = self._translate_messages(messages)
        payload = {"contents": contents}
        if system_text:
            payload["systemInstruction"] = {"parts": [{"text": system_text}]}
        if tools:
            declarations = []
            for tool in tools:
                name, description, schema = _openai_tool_parts(tool)
                declarations.append({"name": name, "description": description, "parametersJsonSchema": schema})
            payload["tools"] = [{"functionDeclarations": declarations}]

        generation = {}
        max_tokens = wire.get("max_tokens") or wire.get("max_completion_tokens")
        if max_tokens:
            generation["maxOutputTokens"] = int(max_tokens)
        for source_key, target_key in (("temperature", "temperature"), ("top_p", "topP"), ("top_k", "topK")):
            if source_key in wire:
                generation[target_key] = wire[source_key]
        stops = wire.get("stop_sequences") or wire.get("stop")
        if stops:
            generation["stopSequences"] = [stops] if isinstance(stops, str) else list(stops)
        thinking = self._thinking_config(effort, explicit_off=explicit_off)
        if thinking:
            generation["thinkingConfig"] = thinking
        if generation:
            payload["generationConfig"] = generation

        if stream:
            url = "%s/models/%s:streamGenerateContent?alt=sse" % (self.base_url, self.model)
        else:
            url = "%s/models/%s:generateContent" % (self.base_url, self.model)
        headers = {"x-goog-api-key": str(self.api_key), "Content-Type": "application/json"}
        return url, headers, payload

    def _retry_payload(self, payload, error):
        """Retry once without ``thinkingConfig`` when a model rejects it with HTTP 400."""
        body = str(getattr(error, "body", "") or "").lower()
        generation = payload.get("generationConfig") or {}
        if getattr(error, "status", None) != 400 or "thinking" not in body or "thinkingConfig" not in generation:
            return None
        repaired = dict(payload)
        repaired["generationConfig"] = {k: v for k, v in generation.items() if k != "thinkingConfig"}
        return repaired

    # Response
    def _new_state(self):
        """Fresh accumulator: text, thoughts, calls with signatures, finish, usage, model."""
        return {"text": [], "thoughts": [], "calls": [], "finish": None, "usage": {}, "model": None}

    def _feed(self, state, chunk, whole):
        """Fold one streamed chunk (or a whole response) into ``state``; return the events."""
        events = []
        if chunk.get("error"):
            error = chunk["error"]
            raise ChatError("Provider error: %s" % str(error.get("message") or error)[:300], retryable=True)
        if chunk.get("modelVersion"):
            state["model"] = chunk["modelVersion"]
        if chunk.get("usageMetadata"):
            state["usage"] = dict(chunk["usageMetadata"])
        candidates = chunk.get("candidates") or []
        if not candidates:
            return events
        candidate = candidates[0]
        for part in (candidate.get("content") or {}).get("parts") or []:
            # A signature on a plain text part only matters for multi-turn reasoning quality,
            # never for validity, so only function-call signatures are kept.
            if "functionCall" in part:
                function_call = part["functionCall"] or {}
                call_id = str(function_call.get("id") or "call_%s_%d" % (uuid.uuid4().hex[:8], len(state["calls"])))
                arguments = json.dumps(function_call.get("args") or {})
                state["calls"].append({
                    "id": call_id,
                    "name": str(function_call.get("name") or ""),
                    "arguments": arguments,
                    "signature": part.get("thoughtSignature") or "",
                })
                events.append({
                    "type": "tool_call_delta",
                    "index": len(state["calls"]) - 1,
                    "id": call_id,
                    "name": str(function_call.get("name") or ""),
                    "arguments_delta": arguments,
                })
            elif part.get("text"):
                if part.get("thought"):
                    state["thoughts"].append(part["text"])
                    events.append({"type": "reasoning_delta", "delta": part["text"]})
                else:
                    state["text"].append(part["text"])
                    events.append({"type": "text_delta", "delta": part["text"]})
        if candidate.get("finishReason"):
            state["finish"] = candidate["finishReason"]
        return events

    def _finish(self, state, aborted):
        """Turn the accumulator into the result-shape message and remember call signatures."""
        raw_calls = []
        for call in state["calls"]:
            raw_calls.append({"id": call["id"], "function": {"name": call["name"], "arguments": call["arguments"]}})
            if call["signature"] and not aborted:
                self._remember([call["id"]], call["signature"])
        tool_calls = parse_tool_calls(raw_calls)

        usage = state["usage"]
        raw_usage = None
        if usage:
            thoughts = int(usage.get("thoughtsTokenCount") or 0)
            raw_usage = {
                "prompt_tokens": int(usage.get("promptTokenCount") or 0),
                "completion_tokens": int(usage.get("candidatesTokenCount") or 0) + thoughts,
                "prompt_tokens_details": {"cached_tokens": int(usage.get("cachedContentTokenCount") or 0)},
                "completion_tokens_details": {"reasoning_tokens": thoughts},
            }
        if aborted:
            finish = "aborted"
        elif tool_calls:
            finish = "tool_calls"
        else:
            finish = GEMINI_FINISH.get(state["finish"], str(state["finish"] or "stop").lower())
        return build_message(
            self.service, self.model, "".join(state["text"]), "".join(state["thoughts"]),
            tool_calls, finish, raw_usage, state["model"],
        )


# ---------------------------------------------------------------------------
# OpenAI Responses API
# ---------------------------------------------------------------------------


class OpenAIResponsesLLM(_NativeChatBase):
    """``chat()`` over OpenAI's Responses API (``POST /v1/responses``).

    GPT-6 models reject function tools on ``/v1/chat/completions`` whenever reasoning is
    in play (some at every effort level), so an agent loop on a direct OpenAI key needs this
    route. Requests are stateless (``store: false``): the whole conversation is sent each
    time, and the encrypted reasoning items (``include: ["reasoning.encrypted_content"]``)
    are remembered per tool-call id and replayed in front of the matching ``function_call``
    items, which keeps the model's reasoning continuous across a tool loop. If a model
    rejects the reasoning fields, the request is retried once without them.

    Example::

        >>> llm = OpenAIResponsesLLM("gpt-6.2-sol", key="sk-...")         # doctest: +SKIP
        >>> llm.chat([{"role": "user", "content": "hi"}])["content"]      # doctest: +SKIP
        'Hello!'
    """

    service_name = "openai"
    default_base_url = OPENAI_BASE_URL

    # Request
    def _user_content(self, content):
        """Translate OpenAI chat user content into Responses ``input_text`` / ``input_image`` parts."""
        parts = []
        for kind, value in _content_parts(content):
            if kind == "text":
                if value.strip():
                    parts.append({"type": "input_text", "text": value})
            else:
                parts.append({"type": "input_image", "image_url": value})
        return parts

    def _translate_messages(self, messages):
        """Return ``(instructions, input_items)`` for the Responses request body."""
        instructions = []
        items = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                text = _content_text(message.get("content"))
                if not text.strip():
                    continue
                if not items:
                    instructions.append(text)
                else:
                    items.append({"role": "developer", "content": text})
            elif role == "assistant":
                calls = list(message.get("tool_calls") or [])
                if calls:
                    # Replayed reasoning must sit directly before the calls it produced.
                    items.extend(self._recall(calls[0].get("id")) or [])
                text = _content_text(message.get("content"))
                if text.strip():
                    items.append({"role": "assistant", "content": text})
                for index, call in enumerate(calls):
                    items.append({
                        "type": "function_call",
                        "call_id": str(call.get("id") or "call_%d" % index),
                        "name": _tool_name(call),
                        "arguments": json.dumps(_tool_arguments(call)),
                    })
            elif role == "tool":
                items.append({
                    "type": "function_call_output",
                    "call_id": str(message.get("tool_call_id") or ""),
                    "output": _content_text(message.get("content")) or "(no output)",
                })
            else:
                parts = self._user_content(message.get("content"))
                items.append({"role": "user", "content": parts or [{"type": "input_text", "text": "(empty)"}]})
        return "\n\n".join(instructions), items

    def _build_request(self, messages, tools, wire, stream):
        """Build ``(url, headers, payload)`` for one Responses call."""
        explicit_off = thinking_explicitly_off(wire)
        effort = requested_effort(wire)
        instructions, items = self._translate_messages(messages)
        payload = {"model": self.model, "input": items, "store": False}
        if instructions:
            payload["instructions"] = instructions
        max_tokens = wire.get("max_completion_tokens") or wire.get("max_tokens")
        if max_tokens:
            payload["max_output_tokens"] = int(max_tokens)
        if explicit_off:
            payload["reasoning"] = {"effort": "none"}
        elif effort:
            level = _effort_level(effort)
            if level == "max":
                level = "high"
            payload["reasoning"] = {"effort": level, "summary": "auto"}
            payload["include"] = ["reasoning.encrypted_content"]
        else:
            # Reasoning models reject sampling knobs, so only send them without reasoning.
            for key in ("temperature", "top_p"):
                if key in wire:
                    payload[key] = wire[key]
        if tools:
            native_tools = []
            for tool in tools:
                name, description, schema = _openai_tool_parts(tool)
                native_tools.append({"type": "function", "name": name, "description": description, "parameters": schema})
            payload["tools"] = native_tools
        if stream:
            payload["stream"] = True
        headers = {"Authorization": "Bearer %s" % self.api_key, "Content-Type": "application/json"}
        return self.base_url + "/responses", headers, payload

    def _retry_payload(self, payload, error):
        """Retry once without the reasoning fields when a model rejects them with HTTP 400."""
        body = str(getattr(error, "body", "") or "").lower()
        if getattr(error, "status", None) != 400 or "reasoning" not in body or "reasoning" not in payload:
            return None
        repaired = dict(payload)
        repaired.pop("reasoning", None)
        repaired.pop("include", None)
        return repaired

    # Response
    def _new_state(self):
        """Fresh accumulator: finished output items by index, streamed text, finish, usage, model."""
        return {"items": {}, "text": [], "thoughts": [], "finish": None, "usage": {}, "model": None}

    def _absorb_response(self, state, response):
        """Copy model, usage, status, and (if no items streamed) the output list from a response object."""
        state["model"] = response.get("model") or state["model"]
        if response.get("usage"):
            state["usage"] = dict(response["usage"])
        incomplete = response.get("incomplete_details") or {}
        if response.get("status") == "incomplete":
            state["finish"] = "length" if incomplete.get("reason") == "max_output_tokens" else "content_filter"
        if not state["items"]:
            for index, item in enumerate(response.get("output") or []):
                state["items"][index] = item

    def _feed(self, state, chunk, whole):
        """Fold one SSE event (or a whole non-streaming response) into ``state``; return events."""
        events = []
        if whole:
            if chunk.get("error"):
                raise ChatError("Provider error: %s" % str(chunk["error"])[:300], retryable=True)
            self._absorb_response(state, chunk)
            return events

        kind = chunk.get("type") or ""
        if kind in ("error", "response.failed"):
            error = chunk.get("error") or (chunk.get("response") or {}).get("error") or chunk
            code = str(error.get("code") or "")
            retryable = code in ("server_error", "rate_limit_exceeded", "") or "overloaded" in code
            raise ChatError("Provider error: %s" % str(error.get("message") or error)[:300], retryable=retryable)
        if kind == "response.created":
            state["model"] = (chunk.get("response") or {}).get("model")
        elif kind == "response.output_item.added":
            item = chunk.get("item") or {}
            if item.get("type") == "function_call":
                events.append({
                    "type": "tool_call_delta",
                    "index": self._call_position(state, chunk.get("output_index")),
                    "id": item.get("call_id"),
                    "name": item.get("name", ""),
                    "arguments_delta": "",
                })
            state["items"].setdefault(chunk.get("output_index"), dict(item))
        elif kind == "response.output_text.delta":
            state["text"].append(chunk.get("delta", ""))
            events.append({"type": "text_delta", "delta": chunk.get("delta", "")})
        elif kind == "response.reasoning_summary_text.delta":
            state["thoughts"].append(chunk.get("delta", ""))
            events.append({"type": "reasoning_delta", "delta": chunk.get("delta", "")})
        elif kind == "response.reasoning_summary_part.done" and state["thoughts"]:
            state["thoughts"].append("\n\n")
        elif kind == "response.function_call_arguments.delta":
            item = state["items"].get(chunk.get("output_index")) or {}
            events.append({
                "type": "tool_call_delta",
                "index": self._call_position(state, chunk.get("output_index")),
                "id": item.get("call_id"),
                "name": item.get("name", ""),
                "arguments_delta": chunk.get("delta", ""),
            })
        elif kind == "response.output_item.done":
            state["items"][chunk.get("output_index")] = chunk.get("item") or {}
        elif kind in ("response.completed", "response.incomplete"):
            self._absorb_response(state, chunk.get("response") or {})
            state["finish"] = state["finish"] or "done"
        return events

    @staticmethod
    def _call_position(state, output_index):
        """Return the 0-based position of a function_call item among the calls so far."""
        position = 0
        for index in sorted(key for key in state["items"] if key is not None):
            if index == output_index:
                return position
            if state["items"][index].get("type") == "function_call":
                position += 1
        return position

    def _finish(self, state, aborted):
        """Turn the accumulator into the result-shape message and remember reasoning items."""
        texts = []
        thoughts = []
        reasoning_items = []
        raw_calls = []
        for index in sorted(key for key in state["items"] if key is not None):
            item = state["items"][index]
            kind = item.get("type")
            if kind == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "output_text":
                        texts.append(part.get("text", ""))
            elif kind == "reasoning":
                summary = [part.get("text", "") for part in item.get("summary") or []]
                thoughts.append("\n\n".join(summary))
                if item.get("encrypted_content"):
                    reasoning_items.append({
                        "type": "reasoning",
                        "id": item.get("id"),
                        "summary": item.get("summary") or [],
                        "encrypted_content": item["encrypted_content"],
                    })
            elif kind == "function_call":
                raw_calls.append({
                    "id": item.get("call_id"),
                    "function": {"name": item.get("name", ""), "arguments": item.get("arguments") or "{}"},
                })
        # Finished items are authoritative; streamed deltas cover a Stop before items close.
        content = "".join(texts) or "".join(state["text"])
        reasoning = "".join(thoughts).strip() or "".join(state["thoughts"]).strip()
        tool_calls = parse_tool_calls(raw_calls)
        if reasoning_items and tool_calls and not aborted:
            self._remember([call["id"] for call in tool_calls], reasoning_items)

        usage = state["usage"]
        raw_usage = None
        if usage:
            raw_usage = {
                "prompt_tokens": int(usage.get("input_tokens") or 0),
                "completion_tokens": int(usage.get("output_tokens") or 0),
                "prompt_tokens_details": {"cached_tokens": int((usage.get("input_tokens_details") or {}).get("cached_tokens") or 0)},
                "completion_tokens_details": {"reasoning_tokens": int((usage.get("output_tokens_details") or {}).get("reasoning_tokens") or 0)},
            }
        if aborted:
            finish = "aborted"
        elif tool_calls:
            finish = "tool_calls"
        elif state["finish"] in ("length", "content_filter"):
            finish = state["finish"]
        else:
            finish = "stop"
        return build_message(self.service, self.model, content, reasoning, tool_calls, finish, raw_usage, state["model"])
