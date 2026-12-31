"""Certification of a model and its thinking levels, fully offline.

Every live call goes to a loopback ``ThreadingHTTPServer``. No provider and no
local model server is started. Each case uses a temporary ``HOTFIX_HOME``.
A certification pass sends the plain call and the distinct level calls together,
so a case that talks to the stub takes a few tenths of a second.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from hotfix_harness.certification import (
    WAKE_PROMPT,
    certify_saved_model,
    connect_provider,
    connections_command,
    provider_label_from_url,
    record_certification,
)
from hotfix_harness.config import DEFAULT_CONFIG, load_config, merge_config, save_user_settings
from hotfix_harness.conversation.turns import INTERACTIVE_CONFIG
from hotfix_harness.llm_factory import (
    build_raw_llm,
    default_call_params,
    load_models_catalog,
    resolve_model_spec,
    save_model_connection,
)
from hotfix_harness.sovereignty.credentials import save_credential
from hotfix_harness.sovereignty.secrets import get_secret


# The wake question is a product constant. A change here would silently retune
# every setup path, so the test pins the exact string.
PINNED_WAKE_PROMPT = (
    "This is a simple test to see if you are awake. "
    "Answer this question with only your numeric response: 5 + 7 ="
)


def _interactive(**extra):
    """Return an interactive config with optional overrides."""
    patch = dict(INTERACTIVE_CONFIG)
    patch.update(extra)
    return merge_config(DEFAULT_CONFIG, patch)


class _CertifyHandler(BaseHTTPRequestHandler):
    """Loopback stub that records bodies and answers according to ``mode``."""

    mode = "open"
    dialect = "openai"
    bodies = None
    lock = None

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = {}
        if self.lock is not None:
            with self.lock:
                self.bodies.append(payload)
        else:
            self.bodies.append(payload)

        status, body = self._answer(payload)
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _has_thinking_field(self, payload):
        """True when the request asked the model to think, or not to think."""
        if "reasoning_effort" in payload or "reasoning" in payload:
            return True
        if "chat_template_kwargs" in payload:
            return True
        if "thinking" in payload or "output_config" in payload:
            return True
        generation = payload.get("generationConfig")
        if isinstance(generation, dict) and "thinkingConfig" in generation:
            return True
        return False

    def _accepted_level(self, payload):
        """Return the level name a strict endpoint is willing to serve, or ``""``."""
        effort = str(payload.get("reasoning_effort") or "")
        if effort:
            return effort
        reasoning = payload.get("reasoning")
        if isinstance(reasoning, dict):
            if reasoning.get("enabled") is False:
                return "none"
            return str(reasoning.get("effort") or "")
        kwargs = payload.get("chat_template_kwargs")
        if isinstance(kwargs, dict):
            return "medium" if kwargs.get("enable_thinking") else "none"
        output = payload.get("output_config")
        if isinstance(output, dict) and output.get("effort"):
            return str(output.get("effort"))
        generation = payload.get("generationConfig")
        if isinstance(generation, dict):
            thinking = generation.get("thinkingConfig") or {}
            if thinking.get("thinkingLevel"):
                return str(thinking.get("thinkingLevel"))
        return ""

    def _is_none_request(self, payload):
        """True when this request asked for the ``none`` level."""
        if str(payload.get("reasoning_effort") or "") == "none":
            return True
        reasoning = payload.get("reasoning")
        if isinstance(reasoning, dict) and reasoning.get("enabled") is False:
            return True
        if isinstance(reasoning, dict) and str(reasoning.get("effort") or "") == "none":
            return True
        kwargs = payload.get("chat_template_kwargs")
        if isinstance(kwargs, dict) and kwargs.get("enable_thinking") is False:
            return True
        return False

    def _answer(self, payload):
        """Return ``(status, body)`` for one captured request."""
        if self.mode == "no_twelve":
            return 200, self._ok_body("11")
        if self.mode == "reject_thinking" and self._has_thinking_field(payload):
            return 400, {"error": {"message": "thinking is not supported"}}
        if self.mode == "strict":
            if self._has_thinking_field(payload):
                level = self._accepted_level(payload)
                if level not in ("low", "medium", "high"):
                    return 400, {"error": {"message": "unsupported thinking level"}}
        body = self._ok_body("12")
        if self.mode == "none_thinks" and self._is_none_request(payload):
            body = self._ok_body("12", reasoning="still thinking")
        return 200, body

    def _ok_body(self, text, reasoning=""):
        """Return a dialect-shaped success body whose text is ``text``."""
        if self.dialect == "anthropic":
            content = [{"type": "text", "text": text}]
            if reasoning:
                content.insert(0, {"type": "thinking", "thinking": reasoning, "signature": "sig"})
            return {
                "role": "assistant",
                "content": content,
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 4, "output_tokens": 1},
            }
        if self.dialect == "gemini":
            parts = [{"text": text}]
            if reasoning:
                parts.insert(0, {"text": reasoning, "thought": True})
            return {
                "candidates": [{
                    "content": {"role": "model", "parts": parts},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 1},
            }
        if self.dialect == "openai-responses":
            output = [{
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            }]
            if reasoning:
                output.insert(0, {
                    "type": "reasoning",
                    "summary": [{"type": "summary_text", "text": reasoning}],
                })
            return {"status": "completed", "output": output, "usage": {"input_tokens": 4, "output_tokens": 1}}
        message = {"role": "assistant", "content": text}
        if reasoning:
            message["reasoning"] = reasoning
        return {"choices": [{"message": message}]}


def _start_stub(mode="open", dialect="openai"):
    """Bind a certification stub and return ``(server, base_url, bodies)``."""
    bodies = []
    lock = threading.Lock()
    handler = type(
        "BoundCertifyHandler",
        (_CertifyHandler,),
        {"mode": mode, "dialect": dialect, "bodies": bodies, "lock": lock},
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    # The default 0.5s poll makes every shutdown wait half a second.
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, "http://%s:%s/v1" % (host, port), bodies


class CertificationTests(unittest.TestCase):
    """Wake prompt, level discovery, connect, rerun, remove, and commands."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._cwd = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self._home.name})
        self._env.start()
        self._servers = []

    def tearDown(self):
        for server in self._servers:
            server.shutdown()
            server.server_close()
        self._env.stop()
        self._home.cleanup()
        self._cwd.cleanup()

    def _stub(self, mode="open", dialect="openai"):
        server, base_url, bodies = _start_stub(mode=mode, dialect=dialect)
        self._servers.append(server)
        return base_url, bodies

    def _home_doc(self):
        path = os.path.join(self._home.name, "models.json")
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def _connect_custom(self, base_url, model_id="stub-model", name="", api_key="k-test", local=False):
        return connect_provider(
            "custom-box",
            model_id,
            api_key=api_key,
            base_url=base_url,
            name=name,
            api_key_slot="CUSTOM_BOX_API_KEY",
            local=local,
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )

    def test_wake_prompt_is_the_pinned_string(self):
        self.assertEqual(WAKE_PROMPT, PINNED_WAKE_PROMPT)

    def test_provider_label_from_url_reduces_the_address(self):
        self.assertEqual(provider_label_from_url("https://openrouter.ai/api/v1"), "openrouter.ai")
        self.assertEqual(provider_label_from_url("https://api.z.ai/api/paas/v4"), "z.ai")
        self.assertEqual(provider_label_from_url("http://localhost:8000/v1"), "localhost:8000")

    def test_strict_endpoint_certifies_low_medium_high_with_four_notes(self):
        base_url, _bodies = self._stub(mode="strict")
        result = self._connect_custom(base_url)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertEqual(result["levels"], ["low", "medium", "high"])
        self.assertEqual(sorted(result["notes"]), ["max", "minimal", "none", "xhigh"])

    def test_endpoint_that_rejects_thinking_is_functional_with_na(self):
        base_url, _bodies = self._stub(mode="reject_thinking")
        result = self._connect_custom(base_url)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertEqual(result["levels"], [])
        self.assertTrue(result["plain"])
        config = _interactive(default_provider="custom-box", default_model="stub-model")
        spec = resolve_model_spec(config, home_dir=self._home.name, cwd=self._cwd.name)
        self.assertEqual(spec["thinking_effective"], "NA")
        params = default_call_params(spec)
        self.assertNotIn("reasoning_effort", params)
        self.assertNotIn("reasoning", params)
        self.assertNotIn("chat_template_kwargs", params)

    def test_model_that_never_says_twelve_writes_nothing(self):
        base_url, _bodies = self._stub(mode="no_twelve")
        result = self._connect_custom(base_url, api_key="secret-should-not-save")
        self.assertFalse(result["ok"])
        self.assertEqual(self._home_doc(), {})
        self.assertEqual(
            get_secret("CUSTOM_BOX_API_KEY", home_dir=self._home.name, check_keychain=False),
            "",
        )

    def test_none_that_comes_back_with_thinking_is_not_certified(self):
        base_url, _bodies = self._stub(mode="none_thinks")
        result = self._connect_custom(base_url)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertNotIn("none", result["levels"])
        self.assertIn("none", result["notes"])

    def test_on_off_server_sends_three_requests_and_lists_none_and_medium(self):
        base_url, bodies = self._stub(mode="open")
        result = self._connect_custom(base_url, local=True)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertEqual(result["levels"], ["none", "medium"])
        self.assertEqual(len(bodies), 3)

    def test_unlisted_id_that_answers_is_saved_with_its_record(self):
        """A typed id that is not in the listed rows still saves after the wake check."""
        base_url, _bodies = self._stub()
        result = connect_provider(
            "custom-box",
            "typed-unlisted",
            api_key="k-test",
            base_url=base_url,
            listed_models=[{"id": "other-listed"}],
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertTrue(result["ok"], result.get("message"))
        models = {row["id"]: row for row in self._home_doc()["providers"]["custom-box"]["models"]}
        self.assertIn("typed-unlisted", models)
        self.assertTrue(models["typed-unlisted"].get("certification"))

    def test_failed_typed_id_saves_nothing(self):
        """A typed id that never answers writes neither the provider nor the key."""
        base_url, _bodies = self._stub(mode="no_twelve")
        result = connect_provider(
            "custom-box",
            "typed-fail",
            api_key="secret-should-not-save",
            base_url=base_url,
            api_key_slot="CUSTOM_BOX_API_KEY",
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(self._home_doc(), {})

    def test_connect_provider_saves_key_provider_name_model_and_record(self):
        base_url, _bodies = self._stub()
        result = self._connect_custom(base_url, name="")
        self.assertTrue(result["ok"], result.get("message"))
        doc = self._home_doc()
        entry = doc["providers"]["custom-box"]
        self.assertEqual(entry["name"], provider_label_from_url(base_url))
        self.assertEqual(entry["baseUrl"], base_url.rstrip("/"))
        models = {row["id"]: row for row in entry["models"]}
        self.assertIn("stub-model", models)
        record = models["stub-model"]["certification"]
        self.assertEqual(record["levels"], result["levels"])
        self.assertTrue(record["plain"])
        self.assertEqual(
            get_secret("CUSTOM_BOX_API_KEY", home_dir=self._home.name, check_keychain=False),
            "k-test",
        )

        named = self._connect_custom(base_url, model_id="named-model", name="Lab Box")
        self.assertTrue(named["ok"], named.get("message"))
        self.assertEqual(self._home_doc()["providers"]["custom-box"]["name"], "Lab Box")

    def _real_turn_body(self, provider, model, level, bodies):
        """Send one real-turn wake through the saved route and return that body.

        Certification must have posted the same thinking fields. The helper
        builds params with ``default_call_params``, which is the regression
        check for setup inventing its own request body.
        """
        config = _interactive(default_provider=provider, default_model=model)
        spec = resolve_model_spec(config, home_dir=self._home.name, cwd=self._cwd.name)
        spec["interactive_thinking"] = True
        spec["max_tokens"] = 4096
        spec["thinking"] = level
        spec["thinking_effective"] = level
        params = default_call_params(spec)
        before = len(bodies)
        llm = build_raw_llm(spec, params, 10.0)
        llm.chat([{"role": "user", "content": WAKE_PROMPT}])
        self.assertEqual(len(bodies), before + 1)
        return bodies[-1], params

    def _thinking_view(self, body):
        """Return the thinking fields a stub actually received."""
        view = {}
        for key in (
            "reasoning_effort",
            "reasoning",
            "chat_template_kwargs",
            "thinking",
            "output_config",
        ):
            if key in body:
                view[key] = body[key]
        generation = body.get("generationConfig")
        if isinstance(generation, dict) and "thinkingConfig" in generation:
            view["thinkingConfig"] = generation["thinkingConfig"]
        return view

    def test_custom_cloud_body_matches_default_call_params(self):
        base_url, bodies = self._stub()
        result = self._connect_custom(base_url)
        self.assertTrue(result["ok"], result.get("message"))
        certified_bodies = list(bodies)
        for level in result["levels"]:
            turn_body, params = self._real_turn_body("custom-box", "stub-model", level, bodies)
            self.assertEqual(params.get("reasoning_effort"), level)
            matched = [
                body for body in certified_bodies
                if self._thinking_view(body) == self._thinking_view(turn_body)
            ]
            self.assertTrue(matched, level)

    def test_qwen_local_body_matches_default_call_params(self):
        base_url, bodies = self._stub()
        result = self._connect_custom(base_url, local=True)
        self.assertTrue(result["ok"], result.get("message"))
        certified_bodies = list(bodies)
        for level in ("none", "medium"):
            turn_body, params = self._real_turn_body("custom-box", "stub-model", level, bodies)
            self.assertIn("chat_template_kwargs", params)
            matched = [
                body for body in certified_bodies
                if self._thinking_view(body) == self._thinking_view(turn_body)
            ]
            self.assertTrue(matched, level)

    def test_openrouter_dialect_body_matches_default_call_params(self):
        # A custom host whose URL contains openrouter.ai takes the OpenRouter
        # thinking dialect while still posting to the loopback stub.
        server, _base, bodies = _start_stub()
        self._servers.append(server)
        port = server.server_address[1]
        base_url = "http://127.0.0.1:%s/openrouter.ai/v1" % port
        result = connect_provider(
            "or-proxy",
            "stub-model",
            api_key="k-test",
            base_url=base_url,
            api_key_slot="OR_PROXY_API_KEY",
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertTrue(result["ok"], result.get("message"))
        certified_bodies = list(bodies)
        for level in ("none", "medium"):
            turn_body, params = self._real_turn_body("or-proxy", "stub-model", level, bodies)
            self.assertIn("reasoning", params)
            matched = [
                body for body in certified_bodies
                if self._thinking_view(body) == self._thinking_view(turn_body)
            ]
            self.assertTrue(matched, level)

    def test_native_dialects_send_the_same_thinking_fields_as_a_real_turn(self):
        cases = (
            ("anthropic-box", "anthropic-messages", "anthropic", "claude-sonnet-5-5"),
            ("gemini-box", "google-generative-ai", "gemini", "gemini-4-carbon"),
            ("openai-box", "openai-responses", "openai-responses", "gpt-6.3-astra"),
        )
        for provider_id, api, dialect, model_id in cases:
            base_url, bodies = self._stub(dialect=dialect)
            save_model_connection(
                provider_id,
                model_id,
                base_url=base_url,
                api_key_slot="NATIVE_TEST_API_KEY",
                home_dir=self._home.name,
                provider_fields={"name": provider_id, "api": api, "baseUrl": base_url, "apiKey": "$NATIVE_TEST_API_KEY"},
            )
            save_credential("NATIVE_TEST_API_KEY", "native-test", home_dir=self._home.name)
            result = certify_saved_model(
                provider_id,
                model_id,
                home_dir=self._home.name,
                cwd=self._cwd.name,
            )
            self.assertTrue(result["ok"], (provider_id, result.get("message")))
            certified_bodies = list(bodies)
            turn_body, params = self._real_turn_body(provider_id, model_id, "xhigh", bodies)
            self.assertEqual(params.get("reasoning"), {"effort": "xhigh"})
            matched = [
                body for body in certified_bodies
                if self._thinking_view(body) == self._thinking_view(turn_body)
            ]
            self.assertTrue(matched, provider_id)

    def test_failed_rerun_keeps_the_previous_record(self):
        base_url, _bodies = self._stub()
        first = self._connect_custom(base_url)
        self.assertTrue(first["ok"], first.get("message"))
        before = self._home_doc()["providers"]["custom-box"]["models"][0]["certification"]
        self._servers[-1].shutdown()
        self._servers[-1].server_close()
        self._servers.pop()
        bad_url, _bodies = self._stub(mode="no_twelve")
        # Point the saved route at a stub that never says 12.
        doc = self._home_doc()
        doc["providers"]["custom-box"]["baseUrl"] = bad_url
        with open(os.path.join(self._home.name, "models.json"), "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
        rerun = certify_saved_model(
            "custom-box",
            "stub-model",
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertFalse(rerun["ok"])
        after = self._home_doc()["providers"]["custom-box"]["models"][0]["certification"]
        self.assertEqual(after["levels"], before["levels"])
        self.assertEqual(after["at"], before["at"])

    def test_remove_model_and_provider_clear_entry_key_and_thinking(self):
        base_url, _bodies = self._stub()
        result = self._connect_custom(base_url)
        self.assertTrue(result["ok"], result.get("message"))
        save_user_settings(
            {"model_thinking": {"custom-box/stub-model": "medium", "other/model": "low"}},
            home_dir=self._home.name,
        )
        removed = connections_command(
            ["remove", "custom-box/stub-model"],
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertIn("Removed custom-box/stub-model", removed)
        models = self._home_doc()["providers"]["custom-box"].get("models") or []
        self.assertEqual(models, [])
        settings = load_config(cwd=self._cwd.name)
        self.assertNotIn("custom-box/stub-model", settings.get("model_thinking") or {})
        self.assertEqual((settings.get("model_thinking") or {}).get("other/model"), "low")

        again = self._connect_custom(base_url)
        self.assertTrue(again["ok"], again.get("message"))
        save_user_settings(
            {"model_thinking": {"custom-box/stub-model": "low"}},
            home_dir=self._home.name,
        )
        gone = connections_command(
            ["remove", "custom-box"],
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertIn("Removed custom-box", gone)
        self.assertNotIn("custom-box", (self._home_doc().get("providers") or {}))
        self.assertEqual(
            get_secret("CUSTOM_BOX_API_KEY", home_dir=self._home.name, check_keychain=False),
            "",
        )
        settings = load_config(cwd=self._cwd.name)
        self.assertNotIn("custom-box/stub-model", settings.get("model_thinking") or {})

    def test_home_certification_keeps_shipped_compat_after_merge(self):
        record_certification(
            "openrouter",
            "qwen/qwen4-35b-a3b",
            {"levels": ["medium"], "plain": True, "notes": {}},
            home_dir=self._home.name,
        )
        catalog = load_models_catalog(home_dir=self._home.name, cwd=self._cwd.name)
        found = None
        for row in catalog["openrouter"]["models"]:
            if row.get("id") == "qwen/qwen4-35b-a3b":
                found = row
                break
        self.assertIsNotNone(found)
        routing = (found.get("compat") or {}).get("openRouterRouting") or {}
        self.assertEqual(routing.get("only"), ["primeintellect/fp8"])
        self.assertEqual(found["certification"]["levels"], ["medium"])

    def test_off_in_saved_settings_and_thinking_flag_is_read_as_none(self):
        save_user_settings({"default_thinking_level": "off"}, home_dir=self._home.name)
        config = load_config(cwd=self._cwd.name)
        self.assertEqual(config["default_thinking_level"], "none")
        base_url, _bodies = self._stub()
        connected = self._connect_custom(base_url)
        self.assertTrue(connected["ok"], connected.get("message"))
        interactive = _interactive(
            default_provider="custom-box",
            default_model="stub-model",
            default_thinking_level="off",
        )
        spec = resolve_model_spec(
            interactive,
            thinking="off",
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertEqual(spec["thinking_effective"], "none")

    def test_connections_command_list_show_certify_and_remove(self):
        base_url, _bodies = self._stub()
        result = self._connect_custom(base_url)
        self.assertTrue(result["ok"], result.get("message"))
        listed = connections_command(["list"], home_dir=self._home.name, cwd=self._cwd.name)
        self.assertIn("custom-box", listed)
        self.assertIn("stub-model", listed)
        shown = connections_command(
            ["show", "custom-box/stub-model"],
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertIn("custom-box/stub-model", shown)
        certified = connections_command(
            ["certify", "custom-box/stub-model"],
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertIn("certified", certified)
        removed = connections_command(
            ["remove", "custom-box/stub-model"],
            home_dir=self._home.name,
            cwd=self._cwd.name,
        )
        self.assertIn("Removed", removed)


if __name__ == "__main__":
    unittest.main()
