"""Model detection at key setup: chat filter, short-list register, drop, probe, adoption.

Every test talks to a stub HTTP server on an ephemeral loopback port. No live
provider and no local model server is started.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.llm_factory import (
    adopt_saved_cloud_provider,
    list_catalog_models,
    load_models_catalog,
    resolve_model_spec,
    save_model_connection,
)
from hotfix_harness.certification import connect_provider
from hotfix_harness.onboarding import (
    apply_detected_models,
    filter_chat_models,
    maybe_refresh_detected_models,
    refresh_detected_models,
    register_detected_models,
    verify_provider_connection,
)


class _DetectHandler(BaseHTTPRequestHandler):
    """Loopback OpenAI-compatible stub: lists models and answers a tiny chat call."""

    models = []
    fail_probe_ids = set()

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path.endswith("/models"):
            payload = {
                "object": "list",
                "data": list(self.models),
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = {}
        model_id = str(payload.get("model") or "")
        if model_id in self.fail_probe_ids:
            body = json.dumps({"error": {"message": "model `%s` does not exist" % model_id}}).encode("utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        # Certification passes only when the model text contains the digits 12.
        # ThoughtFlow reads a JSON chat completion, not the old SSE wake body.
        body = json.dumps({"choices": [{"message": {"role": "assistant", "content": "12"}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _start_stub(models, fail_probe_ids=None):
    """Bind a stub server on an ephemeral port and return ``(server, base_url)``."""
    handler = type(
        "BoundDetectHandler",
        (_DetectHandler,),
        {"models": list(models), "fail_probe_ids": set(fail_probe_ids or [])},
    )
    # Certification sends the plain call and the seven level calls together.
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, "http://%s:%s/v1" % (host, port)


def _chat_rows(count, prefix="chat-model"):
    """Return ``count`` chat model dicts, plus a whisper id the filter must drop."""
    rows = []
    for index in range(count):
        rows.append({
            "id": "%s-%d" % (prefix, index + 1),
            "object": "model",
            "context_window": 8192,
            "max_completion_tokens": 1024,
        })
    rows.append({"id": "whisper-large", "object": "model"})
    return rows


class ModelDetectionTests(unittest.TestCase):
    """Detection, registration, refresh, probe, and Cerebras/Groq adoption."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"HOTFIX_HOME": self._home.name, "CEREBRAS_API_KEY": "", "GROQ_API_KEY": ""})
        self._env.start()
        self._servers = []

    def tearDown(self):
        for server in self._servers:
            server.shutdown()
            server.server_close()
        self._env.stop()
        self._home.cleanup()

    def _stub(self, count, fail_probe_ids=None):
        server, base_url = _start_stub(_chat_rows(count), fail_probe_ids=fail_probe_ids)
        self._servers.append(server)
        return base_url

    def _home_models(self, provider_id):
        path = os.path.join(self._home.name, "models.json")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
        entry = (doc.get("providers") or {}).get(provider_id) or {}
        return [m for m in (entry.get("models") or []) if isinstance(m, dict)]

    def test_filter_drops_speech_guard_embedding_and_moderation_ids(self):
        rows = filter_chat_models([
            "gpt-oss-120b",
            "whisper-large",
            "text-embedding-3",
            "llama-guard-3",
            "omni-moderation",
            {"id": "qwen-3.8-27b", "context_window": 65536},
        ])
        self.assertEqual([row["id"] for row in rows], ["gpt-oss-120b", "qwen-3.8-27b"])
        self.assertEqual(rows[1]["context_window"], 65536)

    def test_filter_drops_image_batch_and_non_text_outputs(self):
        rows = filter_chat_models([
            "gpt-oss-120b",
            "black-forest-labs/flux-1",
            "openai/dall-e-3",
            "deepseek/deepseek-v4.1-flash-1017:batch",
            "deepseek/deepseek-v4.1-flash-1017:tee",
            {"id": "google/gemini-image", "architecture": {"output_modalities": ["text", "image"]}},
            {"id": "plain-text", "architecture": {"output_modalities": ["text"]}},
        ])
        self.assertEqual([row["id"] for row in rows], ["gpt-oss-120b", "plain-text"])
        from hotfix_harness.onboarding import model_outputs_images
        self.assertTrue(model_outputs_images("black-forest-labs/flux-1"))
        self.assertTrue(model_outputs_images("google/gemini-image", [{"id": "google/gemini-image", "architecture": {"output_modalities": ["image"]}}]))
        self.assertFalse(model_outputs_images("plain-text", [{"id": "plain-text", "architecture": {"output_modalities": ["text"]}}]))

    def test_stub_with_three_models_registers_all_and_fills_catalog_fields(self):
        base_url = self._stub(3)
        check = verify_provider_connection("cerebras", base_url=base_url, api_key="c-test")
        self.assertTrue(check["ok"])
        self.assertEqual(len(check["models"]), 3)
        self.assertNotIn("whisper-large", check["models"])
        # Loopback URLs take the local probe, which currently returns ids. Register
        # the stub rows themselves so context and output limits are exercised.
        apply_detected_models("cerebras", _chat_rows(3), home_dir=self._home.name, base_url=base_url)
        saved = self._home_models("cerebras")
        self.assertEqual([m["id"] for m in saved], ["chat-model-1", "chat-model-2", "chat-model-3"])
        self.assertEqual(saved[0]["contextWindow"], 8192)
        self.assertEqual(saved[0]["maxTokens"], 1024)
        self.assertFalse(saved[0].get("unavailable"))

    def test_stub_with_seven_models_registers_all(self):
        base_url = self._stub(7)
        check = verify_provider_connection("groq", base_url=base_url, api_key="g-test")
        self.assertEqual(len(check["models"]), 7)
        apply_detected_models("groq", check["model_rows"], home_dir=self._home.name, base_url=base_url)
        self.assertEqual(len(self._home_models("groq")), 7)

    def test_stub_with_eight_models_does_not_register_the_long_list(self):
        base_url = self._stub(8)
        check = verify_provider_connection("custom-box", base_url=base_url, api_key="k")
        self.assertEqual(len(check["models"]), 8)
        apply_detected_models("custom-box", check["model_rows"], home_dir=self._home.name, base_url=base_url)
        self.assertEqual(self._home_models("custom-box"), [])
        path = os.path.join(self._home.name, "models.json")
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
        self.assertTrue(doc["providers"]["custom-box"].get("last_detected"))

    def test_known_cerebras_id_keeps_the_packaged_name_and_does_not_copy_thinking_levels(self):
        register_detected_models(
            "cerebras",
            [{"id": "gpt-oss-120b", "context_window": 131072, "max_completion_tokens": 40960}],
            home_dir=self._home.name,
        )
        saved = self._home_models("cerebras")[0]
        self.assertEqual(saved["name"], "GPT OSS 120B")
        self.assertNotIn("thinkingLevels", saved)
        self.assertNotIn("cost", saved)
        catalog = load_models_catalog(home_dir=self._home.name)
        merged = None
        for row in catalog["cerebras"]["models"]:
            if row.get("id") == "gpt-oss-120b":
                merged = row
                break
        self.assertEqual(merged["cost"]["input"], 0.35)

    def test_dropped_model_is_marked_unavailable_and_not_deleted(self):
        register_detected_models(
            "cerebras",
            [{"id": "gpt-oss-120b"}, {"id": "qwen-3.8-27b"}, {"id": "inkling-2-small"}],
            home_dir=self._home.name,
        )
        apply_detected_models(
            "cerebras",
            [{"id": "gpt-oss-120b"}, {"id": "qwen-3.8-27b"}],
            home_dir=self._home.name,
        )
        saved = {m["id"]: m for m in self._home_models("cerebras")}
        self.assertIn("inkling-2-small", saved)
        self.assertTrue(saved["inkling-2-small"].get("unavailable"))
        listed = [row["id"] for row in list_catalog_models(config=DEFAULT_CONFIG) if row["provider"] == "cerebras"]
        self.assertNotIn("inkling-2-small", listed)
        self.assertIn("gpt-oss-120b", listed)

    def test_failing_probe_saves_nothing_and_returns_the_provider_error(self):
        base_url = self._stub(1, fail_probe_ids=["no-such-model"])
        result = connect_provider(
            "cerebras",
            "no-such-model",
            api_key="c-test",
            base_url=base_url,
            home_dir=self._home.name,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(self._home_models("cerebras"), [])

    def test_successful_probe_registers_the_model(self):
        base_url = self._stub(1)
        result = connect_provider(
            "cerebras",
            "chat-model-1",
            api_key="c-test",
            base_url=base_url,
            home_dir=self._home.name,
        )
        self.assertTrue(result["ok"])
        self.assertEqual([m["id"] for m in self._home_models("cerebras")], ["chat-model-1"])

    def test_custom_cerebras_host_resolves_as_the_first_class_provider(self):
        save_model_connection(
            "cerebras-ai",
            "gpt-oss-120b",
            base_url="https://api.cerebras.ai/v1",
            api_key_slot="CEREBRAS_AI_API_KEY",
            home_dir=self._home.name,
            provider_fields={"name": "My Cerebras", "api": "openai-completions"},
        )
        catalog = load_models_catalog(home_dir=self._home.name)
        adopted, entry = adopt_saved_cloud_provider("cerebras-ai", catalog)
        self.assertEqual(adopted, "cerebras")
        self.assertEqual(entry.get("apiKey"), "$CEREBRAS_AI_API_KEY")
        spec = resolve_model_spec(
            DEFAULT_CONFIG,
            provider="cerebras-ai",
            model="gpt-oss-120b",
            home_dir=self._home.name,
        )
        self.assertEqual(spec["provider"], "cerebras")
        self.assertEqual(spec["compat"].get("thinkingFormat"), "reasoning-effort")

    def test_refresh_respects_the_twenty_four_hour_gate(self):
        base_url = self._stub(3)
        refresh_detected_models("cerebras", api_key="c-test", base_url=base_url, home_dir=self._home.name)
        skipped = maybe_refresh_detected_models(
            "cerebras",
            api_key="c-test",
            base_url=base_url,
            home_dir=self._home.name,
        )
        self.assertTrue(skipped.get("skipped"))
