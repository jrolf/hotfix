"""WP-17 key masking: detection, vault, outgoing redaction, and the key tools (fake keys only)."""

import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.redact import redact_text
from hotfix_harness.sovereignty.secrets import get_secret
from hotfix_harness.tools.secret_tools import (
    make_store_secret_tool,
    make_verify_integration_tool,
    verify_call,
)

A = "Fake0Key" * 4  # 32 obviously fake letters and digits
HEX40 = "ab12" * 10
HEX32 = "cd34" * 8

# service id -> (key_pattern copied from the coder registry, obviously fake value)
SHAPES = {
    "github": (r"\b(ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}|gho_[A-Za-z0-9]{36}|ghu_[A-Za-z0-9]{36}|ghs_[A-Za-z0-9]{36})\b", "ghp_" + A + "0000"),
    "brave": (r"\bBSA[A-Za-z0-9_-]{20,}\b", "BSA" + A),
    "jina": (r"\bjina_[A-Za-z0-9]{20,}\b", "jina_" + A),
    "hindsight": (r"\bhsk_[A-Za-z0-9_-]{16,}\b", "hsk_" + A),
    "elevenlabs": (r"\bsk_[A-Za-z0-9]{20,}\b", "sk_" + A),
    "telegram": (r"\b\d{8,}:[A-Za-z0-9_-]{30,}\b", "12345678:" + A),
    "todoist": (r"\b[a-f0-9]{40}\b", HEX40),
    "trello": (r"\b[a-f0-9]{32}\b", HEX32),
    "linear": (r"\blin_api_[A-Za-z0-9]{20,}\b", "lin_api_" + A),
    "agentmail": (r"\bam_[A-Za-z0-9_-]{16,}\b", "am_" + A),
    "context7": (r"\bctx7sk[-A-Za-z0-9]{16,}\b", "ctx7sk-" + A),
    "apify": (r"\bapify_api_[A-Za-z0-9]{30,}\b", "apify_api_" + A),
    "openalex": (r"\b[A-Za-z0-9_-]{16,}\b", A),
    "browserbase": (r"\bbb_[A-Za-z0-9_-]{16,}\b", "bb_" + A),
    "composio": (r"\b(ak|oak|uak)_[A-Za-z0-9_-]{16,}\b", "ak_" + A),
    "supadata": (r"\b[A-Za-z0-9_-]{16,}\b", A),
    "e2b": (r"\be2b_[a-f0-9]{40}\b", "e2b_" + HEX40),
    "n8n": (r"\b[A-Za-z0-9_-]{16,}\b", A),
    "huggingface": (r"\bhf_[A-Za-z0-9]{20,}\b", "hf_" + A),
    "firecrawl": (r"\bfc-[a-f0-9]{32}\b", "fc-" + HEX32),
    "diffbot": (r"\b[A-Za-z0-9]{20,}\b", A),
}
PATTERNS = [{"service": k, "name": k.title(), "pattern": v[0]} for k, v in SHAPES.items()]
SERVICES = [{
    "id": "github", "name": "GitHub", "secrets": ["GITHUB_TOKEN"],
    "verify": {"method": "GET", "url": "https://api.example.invalid/user", "status": 200, "header": "Authorization", "scheme": "Bearer"},
}]
UUID = "123e4567-e89b-12d3-a456-426614174000"
SHA1 = "0123456789abcdef0123456789abcdef01234567"
SHA256 = "0123456789abcdef" * 4


def _session(tmp, profile_config=None):
    cfg = dict(INTERACTIVE_CONFIG)
    cfg["secret_patterns"] = PATTERNS
    cfg["services"] = SERVICES
    cfg.update(profile_config or {})
    return StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (None, {"provider": "openrouter", "model": "scripted", "name": "S", "cost": {}}),
        config=cfg,
        cancel_event=threading.Event(),
        stream_events=False,
        home_dir=tmp,
    )


class DetectionTests(unittest.TestCase):
    def setUp(self):
        vault.clear_vault()

    def tearDown(self):
        vault.clear_vault()

    def test_all_21_shapes_detected_and_masked(self):
        self.assertEqual(len(SHAPES), 21)
        for service, (_pattern, value) in SHAPES.items():
            vault.clear_vault()
            text = "my %s key: %s ok" % (service, value)
            hits = vault.detect_secrets(text, PATTERNS)
            self.assertIn(value, [h["value"] for h in hits], service)
            masked, items = vault.mask_text(text, PATTERNS)
            self.assertNotIn(value, masked, service)
            self.assertEqual(len(items), 1, service)
            self.assertRegex(masked, r"hfx-secret-[0-9A-F]{4}")

    def test_hashes_and_uuids_pass_through(self):
        for value in (UUID, SHA1, SHA256):
            text = "commit %s done" % value
            self.assertEqual(vault.detect_secrets(text, PATTERNS), [], value)
            masked, items = vault.mask_text(text, PATTERNS)
            self.assertEqual((masked, items), (text, []))

    def test_hotfix_server_key_is_masked(self):
        key = "hfx_key_" + ("A" * 33)
        masked, items = vault.mask_text("ingress key " + key, PATTERNS)
        self.assertNotIn(key, masked)
        self.assertTrue(items)

    def test_mask_text_same_value_same_reference(self):
        masked, items = vault.mask_text("token: %s and again %s" % (A, A), PATTERNS)
        self.assertEqual(len(items), 1)
        self.assertEqual(masked.count(items[0]["ref"]), 2)
        self.assertEqual(vault.vault_get(items[0]["ref"]), A)

    def test_control_line_names_reference_not_value(self):
        _masked, items = vault.mask_text("github token: " + SHAPES["github"][1], PATTERNS)
        line = vault.control_line(items)
        self.assertIn(items[0]["ref"], line)
        self.assertNotIn(SHAPES["github"][1], line)


class RedactionTests(unittest.TestCase):
    def setUp(self):
        vault.clear_vault()

    def tearDown(self):
        vault.clear_vault()

    def test_empty_vault_leaves_text_unchanged(self):
        self.assertEqual(redact_text("plain " + A), "plain " + A)

    def test_vault_value_becomes_reference(self):
        ref = vault.vault_put(A, "x")
        self.assertEqual(redact_text("see " + A), "see " + ref)
        self.assertEqual(vault.mask_object({"a": [A]}), {"a": [ref]})


class EngineTests(unittest.TestCase):
    def setUp(self):
        vault.clear_vault()

    def tearDown(self):
        vault.clear_vault()

    def test_mask_secrets_adds_control_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = SessionEngine(_session(tmp), sessions_dir=tmp)
            out = engine.mask_secrets("my github token: " + SHAPES["github"][1])
            self.assertNotIn(SHAPES["github"][1], out)
            self.assertIn("[Secret masked:", out)

    def test_eval_profile_unaffected(self):
        # Eval profile: no secret_patterns in config and no vault; text passes through.
        self.assertFalse(vault.has_items())
        text = "token: " + SHAPES["github"][1]
        self.assertEqual(redact_text(text), text)


class ToolTests(unittest.TestCase):
    def setUp(self):
        vault.clear_vault()
        self._home = tempfile.TemporaryDirectory()
        self.tmp = self._home.name

    def tearDown(self):
        vault.clear_vault()
        self._home.cleanup()

    def test_store_then_verify_and_reference_use(self):
        sess = _session(self.tmp)
        _masked, items = vault.mask_text("github token: " + SHAPES["github"][1], PATTERNS)
        ref = items[0]["ref"]
        store = make_store_secret_tool(sess)
        result = json.loads(store.fn(ref, "GITHUB_TOKEN"))
        self.assertTrue(result["ok"])
        self.assertNotIn(SHAPES["github"][1], json.dumps(result))
        self.assertEqual(get_secret("GITHUB_TOKEN", home_dir=self.tmp), SHAPES["github"][1])

        seen = {}

        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(request, timeout=0):
            seen["auth"] = request.get_header("Authorization")
            return _Resp()

        verify = make_verify_integration_tool(sess, opener=opener)
        out = json.loads(verify.fn("github"))
        self.assertTrue(out["ok"])
        self.assertEqual(seen["auth"], "Bearer " + SHAPES["github"][1])
        self.assertNotIn(SHAPES["github"][1], json.dumps(out))

    def test_store_unknown_reference_and_bad_name(self):
        sess = _session(self.tmp)
        store = make_store_secret_tool(sess)
        self.assertFalse(json.loads(store.fn("hfx-secret-0000", "GITHUB_TOKEN"))["ok"])
        ref = vault.vault_put(A, "x")
        self.assertFalse(json.loads(store.fn(ref, "bad name"))["ok"])

    def test_verify_without_saved_key_and_unknown_service(self):
        sess = _session(self.tmp)
        verify = make_verify_integration_tool(sess)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GITHUB_TOKEN", None)
            self.assertFalse(json.loads(verify.fn("github"))["ok"])
        self.assertFalse(json.loads(verify.fn("nope"))["ok"])

    def test_manage_mcp_style_reference_resolves(self):
        ref = vault.vault_put(A, "x")
        self.assertEqual(vault.resolve_refs("Bearer " + ref), "Bearer " + A)

    def test_request_secret_suspends_without_value(self):
        from hotfix_harness.tools.secret_tools import make_request_secret_tool

        calls = []
        tool = make_request_secret_tool(_session(self.tmp), lambda *a: calls.append(a))
        out = tool.fn("GITHUB_TOKEN", "to read repos")
        self.assertIn("suspended", out)
        self.assertEqual(calls[0][2]["kind"], "secret_input")

    def test_no_secret_value_in_logs(self):
        sess = _session(self.tmp)
        engine = SessionEngine(sess, sessions_dir=self.tmp)
        value = SHAPES["github"][1]
        with self.assertLogs(level="DEBUG") as logs:
            import logging

            logging.getLogger("t").debug("start")
            _masked, items = vault.mask_text("github token: " + value, PATTERNS)
            make_store_secret_tool(sess).fn(items[0]["ref"], "GITHUB_TOKEN")
            engine.mask_secrets("github token: " + value)
        self.assertNotIn(value, "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
