"""Interactive thinking is resolved per model. Eval request bodies stay unchanged.

Every test is offline. Native adapters are asked to build a request; no provider
is called except the loopback stub used by thinking-level detection.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.conversation.turns import INTERACTIVE_CONFIG
from hotfix_harness.llm_factory import (
    default_call_params,
    reduced_thinking_params,
    resolve_model_spec,
    resolve_thinking,
)
from hotfix_harness.native_chat import AnthropicChatLLM, GeminiChatLLM, OpenAIResponsesLLM
from hotfix_harness.onboarding import detect_thinking_levels, register_detected_models


def _interactive(**extra):
    """Return an interactive config with optional overrides."""
    patch = dict(INTERACTIVE_CONFIG)
    patch.update(extra)
    return merge_config(DEFAULT_CONFIG, patch)


def _certify(home, provider, model, levels):
    """Write a certification record so interactive resolution can see ``levels``."""
    path = os.path.join(home, "models.json")
    doc = {"providers": {}}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    entry = doc.setdefault("providers", {}).setdefault(provider, {})
    models = [row for row in (entry.get("models") or []) if isinstance(row, dict)]
    found = False
    for row in models:
        if row.get("id") == model:
            row["certification"] = {"at": 1, "levels": list(levels), "plain": True, "notes": {}}
            found = True
            break
    if not found:
        models.append({
            "id": model,
            "certification": {"at": 1, "levels": list(levels), "plain": True, "notes": {}},
        })
    entry["models"] = models
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle)


class ResolveThinkingTests(unittest.TestCase):
    """The Pseudo ladder, remembered choice, and the none case."""

    def test_ladder_prefers_medium_then_high_then_low_then_none(self):
        self.assertEqual(
            resolve_thinking({"thinking_levels": ["low", "medium", "high"]}, None)["level"],
            "medium",
        )
        self.assertEqual(
            resolve_thinking({"thinking_levels": ["low", "high"]}, None)["level"],
            "high",
        )
        self.assertEqual(
            resolve_thinking({"thinking_levels": ["low"]}, None)["level"],
            "low",
        )
        self.assertEqual(
            resolve_thinking({"thinking_levels": ["none"]}, None)["level"],
            "none",
        )

    def test_remembered_xhigh_wins_and_ladder_never_picks_it(self):
        levels = ["none", "low", "medium", "high", "xhigh"]
        self.assertEqual(resolve_thinking({"thinking_levels": levels}, None)["level"], "medium")
        remembered = resolve_thinking({"thinking_levels": levels}, "xhigh")
        self.assertEqual(remembered["level"], "xhigh")
        self.assertEqual(remembered["reason"], "remembered")

    def test_empty_levels_return_na(self):
        resolved = resolve_thinking({"thinking_levels": []}, "high")
        self.assertEqual(resolved["level"], "NA")
        self.assertEqual(resolved["reason"], "no thinking level is certified for this model")

    def test_cannot_be_off_returns_the_lowest_supported_level(self):
        resolved = resolve_thinking({"thinking_levels": ["xhigh", "max"]}, None)
        self.assertEqual(resolved["level"], "xhigh")
        self.assertEqual(resolved["reason"], "cannot be turned off")


class InteractiveCallParamTests(unittest.TestCase):
    """Exact request bodies per dialect, including Off. Eval stays unchanged."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self._home.name})
        self._env.start()
        _certify(self._home.name, "openrouter", "deepseek/deepseek-v4.1-flash-1017", ["low", "medium", "high"])
        _certify(self._home.name, "cerebras", "qwen-3.8-27b", ["none", "low", "medium", "high"])
        _certify(self._home.name, "cerebras", "gpt-oss-120b", ["low", "medium", "high"])

    def tearDown(self):
        self._env.stop()
        self._home.cleanup()

    def test_eval_openrouter_params_are_unchanged(self):
        spec = resolve_model_spec(DEFAULT_CONFIG, role="scout", provider="openrouter", model="z-ai/glm-5.3")
        params = default_call_params(spec)
        self.assertEqual(params.get("reasoning"), {"effort": "low"})
        self.assertNotIn("interactive_thinking", spec)
        off_spec = resolve_model_spec(
            DEFAULT_CONFIG,
            provider="openrouter",
            model="z-ai/glm-5.3",
            thinking="none",
        )
        off_params = default_call_params(off_spec)
        self.assertNotIn("reasoning", off_params)

    def test_fresh_interactive_install_sends_medium_on_a_model_that_has_it(self):
        config = _interactive(default_provider="openrouter", default_model="deepseek/deepseek-v4.1-flash-1017")
        spec = resolve_model_spec(config)
        self.assertEqual(spec["thinking_effective"], "medium")
        params = default_call_params(spec)
        self.assertEqual(params.get("reasoning"), {"effort": "medium"})

    def test_cerebras_off_sends_reasoning_effort_none(self):
        config = _interactive(
            default_provider="cerebras",
            default_model="qwen-3.8-27b",
            model_thinking={"cerebras/qwen-3.8-27b": "none"},
        )
        spec = resolve_model_spec(config)
        params = default_call_params(spec)
        self.assertEqual(params["reasoning_effort"], "none")
        self.assertEqual(params["reasoning_format"], "parsed")

    def test_cerebras_levels_send_flat_reasoning_effort(self):
        for level in ("low", "medium", "high"):
            config = _interactive(
                default_provider="cerebras",
                default_model="gpt-oss-120b",
                model_thinking={"cerebras/gpt-oss-120b": level},
            )
            spec = resolve_model_spec(config)
            params = default_call_params(spec)
            self.assertEqual(spec["thinking_effective"], level)
            self.assertEqual(params["reasoning_effort"], level)

    def test_gpt_oss_cannot_resolve_to_off(self):
        config = _interactive(
            default_provider="cerebras",
            default_model="gpt-oss-120b",
            model_thinking={"cerebras/gpt-oss-120b": "none"},
        )
        spec = resolve_model_spec(config)
        self.assertEqual(spec["thinking_effective"], "medium")
        self.assertNotIn("none", spec["thinking_levels"])

    def test_openrouter_off_sends_reasoning_enabled_false(self):
        config = _interactive(
            default_provider="openrouter",
            default_model="deepseek/deepseek-v4.1-flash-1017",
            model_thinking={"openrouter/deepseek/deepseek-v4.1-flash-1017": "none"},
        )
        spec = resolve_model_spec(config)
        # DeepSeek catalog levels are low/medium/high, so Off is not supported
        # and the ladder stays on medium. Use a synthetic spec for the Off body.
        self.assertEqual(spec["thinking_effective"], "medium")
        off_spec = {
            "provider": "openrouter",
            "base_url": "https://openrouter.ai/api/v1",
            "reasoning": True,
            "thinking": "none",
            "thinking_effective": "none",
            "interactive_thinking": True,
            "max_tokens": 128,
            "compat": {},
        }
        params = default_call_params(off_spec)
        self.assertEqual(params["reasoning"], {"enabled": False})

    def test_qwen_template_off_and_on(self):
        off_spec = {
            "reasoning": True,
            "thinking": "none",
            "thinking_effective": "none",
            "interactive_thinking": True,
            "max_tokens": 64,
            "compat": {"thinkingFormat": "qwen-chat-template"},
        }
        self.assertEqual(
            default_call_params(off_spec)["chat_template_kwargs"],
            {"enable_thinking": False},
        )
        on_spec = dict(off_spec)
        on_spec["thinking"] = "medium"
        on_spec["thinking_effective"] = "medium"
        on_spec["explicit_thinking"] = "medium"
        self.assertEqual(
            default_call_params(on_spec)["chat_template_kwargs"],
            {"enable_thinking": True},
        )

    def test_anthropic_off_request_has_no_thinking_block(self):
        llm = AnthropicChatLLM("claude-sonnet-5-5", key="sk-test")
        _url, _headers, payload = llm._build_request(
            [{"role": "user", "content": "hi"}],
            [],
            {"max_tokens": 32, "reasoning": {"enabled": False}},
            False,
        )
        self.assertNotIn("thinking", payload)
        self.assertNotIn("output_config", payload)

    def test_gemini_2_off_sends_a_zero_budget(self):
        llm = GeminiChatLLM("gemini-2.5-flash", key="g-test")
        _url, _headers, payload = llm._build_request(
            [{"role": "user", "content": "hi"}],
            [],
            {"max_tokens": 32, "reasoning": {"enabled": False}},
            False,
        )
        thinking = payload["generationConfig"]["thinkingConfig"]
        self.assertEqual(thinking["thinkingBudget"], 0)

    def test_openai_responses_off_sends_effort_none(self):
        llm = OpenAIResponsesLLM("gpt-6.3-astra", key="sk-test")
        _url, _headers, payload = llm._build_request(
            [{"role": "user", "content": "hi"}],
            [],
            {"max_tokens": 32, "reasoning": {"enabled": False}},
            False,
        )
        self.assertEqual(payload["reasoning"], {"effort": "none"})

    def test_eval_anthropic_omitted_thinking_still_has_no_thinking_block(self):
        llm = AnthropicChatLLM("claude-sonnet-5-5", key="sk-test")
        _url, _headers, payload = llm._build_request(
            [{"role": "user", "content": "hi"}],
            [],
            {"max_tokens": 32},
            False,
        )
        self.assertNotIn("thinking", payload)

    def test_interactive_retry_never_raises_off_to_low(self):
        spec = {
            "provider": "openrouter",
            "base_url": "https://openrouter.ai/api/v1",
            "reasoning": True,
            "thinking": "none",
            "thinking_effective": "none",
            "interactive_thinking": True,
            "max_tokens": 32000,
            "compat": {},
        }
        overrides = reduced_thinking_params(spec, {"ceiling_retry_max_tokens": 8000})
        self.assertEqual(overrides["reasoning"], {"enabled": False})
        self.assertNotEqual(overrides.get("reasoning"), {"effort": "low"})

    def test_eval_retry_still_sets_low_effort(self):
        spec = {
            "model": "stub/reasoner",
            "max_tokens": 32000,
            "reasoning": True,
            "base_url": "https://openrouter.ai/api/v1",
        }
        overrides = reduced_thinking_params(spec, {"ceiling_retry_max_tokens": 8000})
        self.assertEqual(overrides, {"max_tokens": 8000, "reasoning": {"effort": "low"}})


class PerModelMemoryTests(unittest.TestCase):
    """A level chosen on one model comes back when that model is selected again."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._cwd = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self._home.name})
        self._env.start()
        _certify(self._home.name, "anthropic", "claude-sonnet-5-5", ["none", "low", "medium", "high"])
        _certify(self._home.name, "cerebras", "gpt-oss-120b", ["low", "medium", "high"])
        _certify(self._home.name, "openrouter", "deepseek/deepseek-v4.1-flash-1017", ["low", "medium", "high"])

    def tearDown(self):
        self._env.stop()
        self._home.cleanup()
        self._cwd.cleanup()

    def _engine(self, provider, model):
        from tests.conversation_fixtures import CONVERSATION_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session
        from hotfix_harness.conversation import SessionEngine

        repo = tempfile.mkdtemp(dir=self._cwd.name)
        _make_repo(repo)
        session = _make_session(
            repo,
            ScriptedConversationLLM(CONVERSATION_SCRIPT),
            extra_config={"default_provider": provider, "default_model": model},
        )
        return SessionEngine(session)

    def test_switch_away_and_back_restores_the_remembered_level(self):
        engine = self._engine("anthropic", "claude-sonnet-5-5")
        engine.set_thinking_level("high", persist=False)
        self.assertEqual(engine.thinking_view()["thinking_effective"], "high")
        engine.set_model("cerebras", "gpt-oss-120b", persist=False)
        self.assertEqual(engine.thinking_view()["thinking_effective"], "medium")
        engine.set_model("anthropic", "claude-sonnet-5-5", persist=False)
        self.assertEqual(engine.thinking_view()["thinking_effective"], "high")

    def test_fresh_chip_matches_the_first_request(self):
        engine = self._engine("openrouter", "deepseek/deepseek-v4.1-flash-1017")
        view = engine.thinking_view()
        spec = resolve_model_spec(engine.session.config)
        params = default_call_params(spec)
        self.assertEqual(view["thinking_effective"], spec["thinking_effective"])
        self.assertEqual(params.get("reasoning"), {"effort": view["thinking_effective"]})
        self.assertEqual(engine.state()["thinking_effective"], view["thinking_effective"])


class _ThinkHandler(BaseHTTPRequestHandler):
    """Loopback stub: Off returns plain text; other levels include a thought."""

    reject_levels = set()

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = {}
        effort = str(payload.get("reasoning_effort") or "")
        reasoning = payload.get("reasoning") if isinstance(payload.get("reasoning"), dict) else {}
        level = effort or str(reasoning.get("effort") or "")
        if reasoning.get("enabled") is False or effort in ("none", "off"):
            level = "none"
        if level in self.reject_levels:
            body = json.dumps({"error": {"message": "level not supported"}}).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if level == "none":
            body = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'
        else:
            body = b'data: {"choices":[{"delta":{"reasoning":"hmm","content":"ok"}}]}\n\ndata: [DONE]\n\n'
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class DetectThinkingLevelsTests(unittest.TestCase):
    """Unknown ids record the levels the stub accepts. Off needs a thought-free body."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self._home.name})
        self._env.start()
        handler = type("BoundThinkHandler", (_ThinkHandler,), {"reject_levels": {"xhigh"}})
        self._server = HTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        host, port = self._server.server_address
        self._base_url = "http://%s:%s/v1" % (host, port)

    def tearDown(self):
        self._server.shutdown()
        self._server.server_close()
        self._env.stop()
        self._home.cleanup()

    def test_detect_records_accepted_levels_and_off_when_no_thoughts(self):
        levels = detect_thinking_levels(
            "cerebras",
            "unknown-thinker",
            api_key="c-test",
            base_url=self._base_url,
            home_dir=self._home.name,
        )
        self.assertEqual(levels, ["none", "low", "medium", "high"])

    def test_register_unknown_id_writes_detected_levels(self):
        register_detected_models(
            "cerebras",
            [{"id": "unknown-thinker"}],
            home_dir=self._home.name,
            base_url=self._base_url,
        )
        path = os.path.join(self._home.name, "models.json")
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
        saved = doc["providers"]["cerebras"]["models"][0]
        self.assertEqual(saved["id"], "unknown-thinker")
        self.assertEqual(saved.get("thinkingLevels"), ["none", "low", "medium", "high"])


if __name__ == "__main__":
    unittest.main()
