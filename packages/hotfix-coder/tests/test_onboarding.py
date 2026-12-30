"""Tests for Step-0 onboarding, local model discovery, and API failure recovery in ``hotfix_coder``.

Covers:
  1. Pre-flight readiness detection for OpenRouter and local OpenAI-compatible servers.
  2. Policy-respecting passive local server discovery (``STRICT_LOCAL_POLICY`` vs open-source defaults)
     against a real ephemeral loopback HTTP server.
  3. Live handshake verification and custom local endpoint persistence in ``models.json``.
  4. Raw error translation (``classify_turn_failure``) across HTTP 401 (missing vs invalid key),
     HTTP 402 (credits), HTTP 429, HTTP 404, unreachable local servers, and missing tool secrets.
  5. Interactive CLI setup wizard (``hotfix setup``) for both OpenRouter and Local Server paths.
  6. Full-screen Textual ``InterfaceApp`` onboarding banner, ``SetupModal`` zero-lost-prompt auto-send,
     cancel prompt restoration, ``RecoveryCard`` rendering, and ``Hotfix 0.6.0`` top-bar branding.
  7. REPL / Rich REPL onboarding and ``hotfix -p`` headless readiness diagnostics.
"""

import asyncio
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from hotfix_coder import __version__, cli, onboarding
from hotfix_coder.repl import make_renderer, run_repl
from hotfix_harness.config import STRICT_LOCAL_POLICY, load_config
from hotfix_harness.sovereignty.secrets import get_secret, set_secret


def _wake_ok(provider_id, model_id, api_key="", base_url="", timeout=20.0, home_dir=None, config=None, provider_entry=None, cwd=None, name="", api_key_slot="", local=False, listed_models=None):
    """Stand in for certification so setup tests never call a live cloud model."""
    return {"ok": True, "message": "%s answered." % model_id, "levels": ["medium"], "provider": provider_id, "model": model_id}


def _connect_ok(provider_id="", model_id="", api_key="", base_url="", name="", api_key_slot="", local=False, listed_models=None, home_dir=None, cwd=None, config=None):
    """Stand in for ``connect_provider``: save the key and model the wizard expects."""
    from hotfix_harness.llm_factory import save_model_connection
    from hotfix_harness.sovereignty.credentials import save_credential

    if api_key and api_key_slot:
        save_credential(api_key_slot, api_key, home_dir=home_dir)
    save_model_connection(
        provider_id,
        model_id,
        base_url=base_url,
        name=name or model_id,
        api_key_slot=api_key_slot,
        config=config,
        home_dir=home_dir,
    )
    return {
        "ok": True,
        "message": "%s answered." % model_id,
        "levels": ["medium"],
        "provider": provider_id,
        "model": model_id,
    }


class _FakeLocalModelHandler(BaseHTTPRequestHandler):
    """Minimal loopback OpenAI-compatible server for discovery, verification, and the wake check."""

    require_bearer = ""
    served_models = ["qwen/qwen4-35b-a3b-mlx"]
    inference_ready = True

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        auth = self.headers.get("Authorization") or ""
        if self.require_bearer and auth != ("Bearer %s" % self.require_bearer):
            body = json.dumps({"error": {"message": "Unauthorized local server", "code": 401}}).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/health":
            payload = {
                "inference_ready": self.inference_ready,
                "serving": {
                    "backend": "mlx",
                    "display_name": self.served_models[0] if self.served_models else "",
                },
            }
        elif self.path.endswith("/models"):
            payload = {
                "object": "list",
                "data": [{"id": mid, "object": "model"} for mid in self.served_models],
            }
        elif self.path.endswith("/key"):
            payload = {"data": {"label": "test-openrouter-key"}}
        else:
            self.send_response(404)
            self.end_headers()
            return

        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        """Answer the wake check with 12 so a local setup can finish without a real model."""
        auth = self.headers.get("Authorization") or ""
        if self.require_bearer and auth != ("Bearer %s" % self.require_bearer):
            body = json.dumps({"error": {"message": "Unauthorized local server", "code": 401}}).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        # The wake check passes only when the model text contains the digits 12.
        body = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": "12"}}],
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _start_ephemeral_server(require_bearer="", models=None, inference_ready=True):
    """Start an ephemeral 127.0.0.1 HTTP server on an OS-assigned port and return ``(server, base_url)``."""

    class BoundHandler(_FakeLocalModelHandler):
        pass

    BoundHandler.require_bearer = require_bearer
    BoundHandler.served_models = list(models if models is not None else ["qwen/qwen4-35b-a3b-mlx"])
    BoundHandler.inference_ready = inference_ready

    server = ThreadingHTTPServer(("127.0.0.1", 0), BoundHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, "http://127.0.0.1:%d/v1" % port, port


class _DummySession:
    """Lightweight session double for pure ``onboarding.py`` readiness checks."""

    def __init__(self, config, cwd):
        self.config = config
        self.cwd = cwd
        self.llm_builder = None


class _DummyEngine:
    """Lightweight engine double wrapping ``_DummySession`` for pure readiness tests."""

    def __init__(self, config, cwd):
        self.session = _DummySession(config, cwd)
        self.saved_models = []

    def set_model(self, provider, model, persist=True):
        self.session.config["default_provider"] = provider
        self.session.config["default_model"] = model
        self.saved_models.append((provider, model))
        return {"provider": provider, "model": model}


class OnboardingCoreTests(unittest.TestCase):
    """Unit tests for readiness checks, local discovery, verification, and error translation."""

    def test_shared_handshake_is_the_harness_module(self):
        import hotfix_coder.onboarding as coder_onboarding
        import hotfix_harness.onboarding as harness_onboarding

        self.assertIs(coder_onboarding.verify_provider_connection, harness_onboarding.verify_provider_connection)
        self.assertIs(coder_onboarding.classify_turn_failure, harness_onboarding.classify_turn_failure)
        self.assertIs(coder_onboarding.probe_local_endpoint, harness_onboarding.probe_local_endpoint)

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._cwd = tempfile.TemporaryDirectory()
        self._saved_home = os.environ.get("HOTFIX_HOME")
        self._saved_tfc = os.environ.get("TFC_HOME")
        self._saved_or = os.environ.pop("OPENROUTER_API_KEY", None)
        os.environ["HOTFIX_HOME"] = self._home.name
        os.environ.pop("TFC_HOME", None)
        with open(os.path.join(self._home.name, "settings.json"), "w", encoding="utf-8") as handle:
            json.dump({"disallowed_local_backends": ["ollama", "llama.cpp", "llamacpp", "llama-server"]}, handle)

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_home
        if self._saved_tfc is not None:
            os.environ["TFC_HOME"] = self._saved_tfc
        if self._saved_or is not None:
            os.environ["OPENROUTER_API_KEY"] = self._saved_or
        self._home.cleanup()
        self._cwd.cleanup()

    def test_openrouter_readiness_detects_missing_and_configured_key(self):
        cfg = load_config(cwd=self._cwd.name)
        engine = _DummyEngine(cfg, self._cwd.name)

        with mock.patch.object(onboarding, "_keychain_lookup_disabled", True, create=True):
            with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                unready = onboarding.check_model_readiness(engine, home_dir=self._home.name, env={})
        self.assertFalse(unready["ready"])
        self.assertEqual(unready["reason"], "missing_api_key")
        self.assertEqual(unready["secret_slot"], "OPENROUTER_API_KEY")
        self.assertIn("OPENROUTER_API_KEY", unready["headline"])

        set_secret("OPENROUTER_API_KEY", "sk-or-v1-test-key-123456", home_dir=self._home.name)
        ready = onboarding.check_model_readiness(engine, home_dir=self._home.name, env={})
        self.assertTrue(ready["ready"])
        self.assertEqual(ready["secret_source"], "secrets.json")

    def test_local_endpoint_probe_verification_and_policy_filtering(self):
        server, base_url, port = _start_ephemeral_server(models=["qwen4-local-mlx"])
        try:
            probe = onboarding.probe_local_endpoint(base_url, timeout=1.5)
            self.assertTrue(probe["reachable"])
            self.assertTrue(probe["ready"])
            self.assertIn("qwen4-local-mlx", probe["models"])

            # Save custom local provider and confirm readiness is green without any API key.
            saved = onboarding.save_custom_local_provider(
                "mlx-ephemeral",
                base_url=base_url,
                model_id="qwen4-local-mlx",
                home_dir=self._home.name,
            )
            self.assertEqual(saved["provider"], "mlx-ephemeral")

            cfg = load_config(
                cwd=self._cwd.name,
                overrides={"default_provider": "mlx-ephemeral", "default_model": "qwen4-local-mlx"},
            )
            engine = _DummyEngine(cfg, self._cwd.name)
            readiness = onboarding.check_model_readiness(engine, home_dir=self._home.name, env={})
            self.assertTrue(readiness["ready"])
            self.assertTrue(readiness["is_local"])

            # Under STRICT_LOCAL_POLICY, disallowed backends (ollama/llamacpp) and non-8080 ports are filtered out.
            strict_opts = onboarding.list_local_provider_options(
                config=dict(STRICT_LOCAL_POLICY, allowed_local_ports=[8080]),
                probe=False,
                home_dir=self._home.name,
                cwd=self._cwd.name,
            )
            strict_ids = [row["provider"] for row in strict_opts]
            self.assertIn("mlx", strict_ids)
            self.assertNotIn("ollama", strict_ids)
            self.assertNotIn("llamacpp", strict_ids)
            self.assertNotIn("mlx-ephemeral", strict_ids)

            # When allowed_local_ports permits our ephemeral port, live custom server sorts first
            # (and we never probe host Ollama/8080 ports during unit tests).
            open_opts = onboarding.list_local_provider_options(
                config={"allowed_local_ports": [port, 8080]},
                probe=True,
                home_dir=self._home.name,
                cwd=self._cwd.name,
            )
            self.assertEqual(open_opts[0]["provider"], "mlx-ephemeral")
            self.assertTrue(open_opts[0]["ready"])
        finally:
            server.shutdown()
            server.server_close()

    def test_auth_gated_local_server_requests_key_and_verifies(self):
        server, base_url, _ = _start_ephemeral_server(require_bearer="local-secret-xyz")
        try:
            rejected = onboarding.verify_provider_connection("mlx", base_url=base_url, api_key="")
            self.assertFalse(rejected["ok"])
            self.assertTrue(rejected["auth_required"])

            accepted = onboarding.verify_provider_connection(
                "mlx",
                base_url=base_url,
                api_key="local-secret-xyz",
            )
            self.assertTrue(accepted["ok"])
            self.assertFalse(accepted["auth_required"])
        finally:
            server.shutdown()
            server.server_close()

    def test_classify_turn_failure_translates_raw_errors_into_guidance(self):
        raw_401 = (
            '(No reply: the model call to openrouter/deepseek/deepseek-v4.1-flash-1017 failed: '
            'HTTP 401: {"error":{"message":"No API key in the Authorization header: expected '
            '\\"Bearer sk-or-...\\". Check that your OpenRouter API key environment variable is set","code":401}})'
        )
        with mock.patch("hotfix_harness.onboarding._resolve_slot", return_value=("", "")):
            missing = onboarding.classify_turn_failure(
                reply=raw_401,
                config={"default_provider": "openrouter"},
                home_dir=self._home.name,
                env={},
            )
        self.assertEqual(missing["kind"], "missing_api_key")
        self.assertEqual(missing["secret_slot"], "OPENROUTER_API_KEY")
        self.assertNotIn("{", missing["summary"])
        self.assertNotIn("{", missing["technical"])
        self.assertTrue(any("local model" in step.lower() for step in missing["steps"]))

        # When a key IS set and OpenRouter still returns 401, classify as invalid_api_key.
        set_secret("OPENROUTER_API_KEY", "sk-or-bad-token", home_dir=self._home.name)
        invalid = onboarding.classify_turn_failure(
            reply=raw_401,
            config={"default_provider": "openrouter"},
            home_dir=self._home.name,
            env={},
        )
        self.assertEqual(invalid["kind"], "invalid_api_key")
        self.assertIn("rejected", invalid["summary"])

        # HTTP 402 credits exhausted.
        raw_402 = (
            '(No reply: the model call to openrouter/z-ai/glm-5.3 failed: '
            'HTTP 402: {"error":{"message":"Insufficient credits","code":402}})'
        )
        credits = onboarding.classify_turn_failure(reply=raw_402, home_dir=self._home.name, env={})
        self.assertEqual(credits["kind"], "insufficient_credits")

        # Unreachable local server.
        raw_local = (
            "(No reply: the model call to mlx/default failed: "
            "<urlopen error [Errno 61] Connection refused>)"
        )
        local_err = onboarding.classify_turn_failure(reply=raw_local, home_dir=self._home.name, env={})
        self.assertEqual(local_err["kind"], "local_unreachable")
        self.assertIn("localhost:8080", local_err["summary"])

        # Normal assistant replies and aborted turns return None.
        self.assertIsNone(onboarding.classify_turn_failure(reply="Here is how calc.py works."))
        self.assertIsNone(onboarding.classify_turn_failure(reply="(Turn aborted.)"))

    def test_cli_setup_wizard_supports_openrouter_and_local_paths(self):
        server, base_url, _ = _start_ephemeral_server(models=["qwen4-coder"])
        try:
            # Path 1: OpenRouter setup
            cfg = load_config(cwd=self._cwd.name)
            engine = _DummyEngine(cfg, self._cwd.name)
            out = io.StringIO()
            with mock.patch(
                "hotfix_coder.onboarding.verify_provider_connection",
                return_value={"ok": True, "message": "OpenRouter key verified.", "models": [], "network_error": False, "auth_required": False},
            ), mock.patch("hotfix_coder.onboarding.connect_provider", side_effect=_connect_ok):
                res_or = onboarding.run_cli_setup_wizard(
                    engine=engine,
                    home_dir=self._home.name,
                    input_fn=lambda prompt="": "2",
                    getpass_fn=lambda prompt="": "sk-or-wizard-secret-9999",
                    out=out,
                )
            self.assertTrue(res_or["configured"])
            self.assertEqual(res_or["provider"], "openrouter")
            self.assertEqual(get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False), "sk-or-wizard-secret-9999")
            self.assertNotIn("sk-or-wizard-secret-9999", out.getvalue())

            # Path 2: Custom local server setup
            answers = iter(["3", "999"])
            bad_out = io.StringIO()
            res_bad = onboarding.run_cli_setup_wizard(
                engine=engine,
                home_dir=self._home.name,
                input_fn=lambda prompt="": next(answers),
                out=bad_out,
            )
            self.assertFalse(res_bad["configured"])

            local_opts = onboarding.list_local_provider_options(config=cfg, probe=False, home_dir=self._home.name)
            custom_idx = str(len(local_opts) + 1)
            local_inputs = iter(["3", custom_idx, base_url, "qwen4-coder", ""])
            local_out = io.StringIO()
            res_local = onboarding.run_cli_setup_wizard(
                engine=engine,
                home_dir=self._home.name,
                input_fn=lambda prompt="": next(local_inputs),
                out=local_out,
            )
            self.assertTrue(res_local["configured"])
            self.assertEqual(res_local["provider"], "local-custom")
            self.assertEqual(res_local["model"], "qwen4-coder")
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_setup_wizard_cloud_branch_checks_then_saves(self):
        """[4] Anthropic: key, live check with models, pick one, then save; a rejected key saves nothing."""
        cfg = load_config(cwd=self._cwd.name)
        engine = _DummyEngine(cfg, self._cwd.name)
        verified = {
            "ok": True,
            "message": "Anthropic key verified. 2 models available.",
            "models": ["claude-next-6", "claude-sonnet-5-5"],
            "network_error": False,
            "auth_required": False,
        }
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            with mock.patch("hotfix_coder.onboarding.verify_provider_connection", return_value=verified) as verify, mock.patch(
                "hotfix_coder.onboarding.connect_provider",
                side_effect=_connect_ok,
            ):
                answers = iter(["4", "1", "2"])
                out = io.StringIO()
                res = onboarding.run_cli_setup_wizard(
                    engine=engine,
                    home_dir=self._home.name,
                    input_fn=lambda prompt="": next(answers),
                    getpass_fn=lambda prompt="": "sk-ant-wizard-secret-4242",
                    out=out,
                )
            self.assertEqual(verify.call_args[0][0], "anthropic")
            # Catalog models the key can use come first, so [1] is Sonnet and [2] the new id.
            self.assertTrue(res["configured"])
            self.assertEqual((res["provider"], res["model"]), ("anthropic", "claude-next-6"))
            self.assertEqual(get_secret("ANTHROPIC_API_KEY", home_dir=self._home.name, check_keychain=False), "sk-ant-wizard-secret-4242")
            self.assertNotIn("sk-ant-wizard-secret-4242", out.getvalue())
            with open(os.path.join(self._home.name, "models.json"), encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual([m["id"] for m in saved["providers"]["anthropic"]["models"]], ["claude-next-6"])

            rejected = dict(verified, ok=False, message="OpenAI rejected that key (HTTP 401).", models=[], auth_required=True)
            with mock.patch("hotfix_coder.onboarding.verify_provider_connection", return_value=rejected):
                answers = iter(["4", "3"])
                res_bad = onboarding.run_cli_setup_wizard(
                    engine=engine,
                    home_dir=self._home.name,
                    input_fn=lambda prompt="": next(answers),
                    getpass_fn=lambda prompt="": "sk-proj-bad",
                    out=io.StringIO(),
                )
            self.assertFalse(res_bad["configured"])
            self.assertEqual(get_secret("OPENAI_API_KEY", home_dir=self._home.name, check_keychain=False), "")

    def _found_anthropic_row(self):
        """A hand-written discovery row. Tests patch discovery so no host port is probed."""
        return {
            "kind": "cloud",
            "provider": "anthropic",
            "provider_name": "Anthropic",
            "model": "claude-sonnet-5-5",
            "base_url": "https://api.anthropic.com",
            "secret_slot": "ANTHROPIC_API_KEY",
            "source": "environment",
            "detail": "ANTHROPIC_API_KEY found in environment",
        }

    def test_cli_setup_wizard_offers_a_found_route_first_and_copies_no_key(self):
        """Enter accepts the lettered found route, certifies it, and copies no key into secrets.json."""
        cfg = load_config(cwd=self._cwd.name)
        engine = _DummyEngine(cfg, self._cwd.name)
        row = self._found_anthropic_row()
        recorded = mock.Mock(return_value={
            "ok": True,
            "levels": ["medium"],
            "provider": row["provider"],
            "model": row["model"],
        })
        out = io.StringIO()
        with mock.patch("hotfix_coder.onboarding.list_local_provider_options", return_value=[]), mock.patch(
            "hotfix_coder.onboarding.discover_ready_routes",
            return_value=[row],
        ), mock.patch("hotfix_coder.onboarding.connect_provider", recorded):
            result = onboarding.run_cli_setup_wizard(
                engine=engine,
                home_dir=self._home.name,
                input_fn=lambda prompt="": "",
                out=out,
            )
        self.assertTrue(result["configured"])
        self.assertEqual(result["provider"], row["provider"])
        self.assertEqual(result["model"], row["model"])
        text = out.getvalue()
        self.assertIn("Already set up on this machine", text)
        self.assertIn("[a]", text)
        self.assertEqual(recorded.call_args.kwargs.get("api_key", ""), "")
        self.assertEqual(engine.saved_models[-1], (row["provider"], row["model"]))
        self.assertEqual(
            get_secret("ANTHROPIC_API_KEY", home_dir=self._home.name, check_keychain=False, env={}),
            "",
        )

    def test_cli_setup_numbers_stay_stable_when_routes_are_found(self):
        """Choosing 5 still cancels, even when a found route is offered as [a]."""
        cfg = load_config(cwd=self._cwd.name)
        engine = _DummyEngine(cfg, self._cwd.name)
        row = self._found_anthropic_row()
        recorded = mock.Mock()
        with mock.patch("hotfix_coder.onboarding.list_local_provider_options", return_value=[]), mock.patch(
            "hotfix_coder.onboarding.discover_ready_routes",
            return_value=[row],
        ), mock.patch("hotfix_coder.onboarding.connect_provider", recorded):
            result = onboarding.run_cli_setup_wizard(
                engine=engine,
                home_dir=self._home.name,
                input_fn=lambda prompt="": "5",
                out=io.StringIO(),
            )
        self.assertFalse(result["configured"])
        recorded.assert_not_called()

    def test_headless_hint_and_doctor_name_a_found_route(self):
        """The headless hint and doctor name a found route before asking for a new key."""
        row = self._found_anthropic_row()
        found_help = onboarding.format_cli_readiness_help(
            {"headline": "x", "secret_slot": "OPENROUTER_API_KEY"},
            found_routes=[row],
        )
        self.assertIn("hotfix --provider anthropic --model", found_help)
        self.assertLess(found_help.index("hotfix --provider anthropic --model"), found_help.index("hotfix setup"))
        plain_help = onboarding.format_cli_readiness_help(
            {"headline": "x", "secret_slot": "OPENROUTER_API_KEY"},
        )
        self.assertIn("hotfix setup", plain_help)
        self.assertIn("hotfix secrets set OPENROUTER_API_KEY", plain_help)

        doc_out = io.StringIO()
        with mock.patch("hotfix_coder.onboarding.list_local_provider_options", return_value=[]), mock.patch(
            "hotfix_coder.onboarding.discover_ready_routes",
            return_value=[row],
        ):
            rc = onboarding.run_cli_doctor(
                config={"default_provider": "openrouter", "default_model": "deepseek/deepseek-v4.1-flash-1017"},
                home_dir=self._home.name,
                out=doc_out,
                current_version="0.13.0",
                library_drift_fn=lambda: [],
            )
        self.assertEqual(rc, 1)
        self.assertIn("[INFO] Ready to connect: anthropic/", doc_out.getvalue())

    def test_clipboard_detection_smart_default_and_update_doctor(self):
        self.assertEqual(
            onboarding.detect_clipboard_openrouter_key(read_fn=lambda: "sk-or-v1-abc123456789"),
            "sk-or-v1-abc123456789",
        )
        self.assertEqual(
            onboarding.detect_clipboard_openrouter_key(read_fn=lambda: "sk-or-v1-bad\nsecond-line"),
            "",
        )
        self.assertEqual(
            onboarding.detect_clipboard_openrouter_key(read_fn=lambda: "not-a-key"),
            "",
        )
        models = [{"id": "openai/gpt-5"}, {"id": "deepseek/deepseek-v4.1-flash-1017"}]
        self.assertEqual(
            onboarding.recommended_openrouter_model(models),
            "deepseek/deepseek-v4.1-flash-1017",
        )
        self.assertEqual(
            onboarding.detect_install_method(executable_path="/Users/demo/.local/share/uv/tools/hotfix-coder/bin/python"),
            "uv",
        )

        called = {}

        def fake_run(cmd, **kwargs):
            called["cmd"] = cmd
            return mock.Mock(returncode=0, stdout="Upgraded hotfix-coder", stderr="")

        out_buf = io.StringIO()
        with mock.patch("hotfix_coder.onboarding.detect_install_method", return_value="uv"):
            with mock.patch("hotfix_coder.onboarding.shutil.which", return_value="/usr/local/bin/uv"):
                rc = onboarding.run_cli_update(out=out_buf, run_cmd=fake_run, current_version="0.13.0")
        self.assertEqual(rc, 0)
        self.assertEqual(called["cmd"], ["/usr/local/bin/uv", "tool", "upgrade", "hotfix-coder"])

        doc_out = io.StringIO()
        rc_fail = onboarding.run_cli_doctor(
            config={"default_provider": "openrouter", "default_model": "deepseek/deepseek-v4.1-flash-1017"},
            home_dir=self._home.name,
            out=doc_out,
            current_version="0.13.0",
            library_drift_fn=lambda: [],
        )
        self.assertEqual(rc_fail, 1)
        self.assertIn("[FAIL] Active model", doc_out.getvalue())

        set_secret("OPENROUTER_API_KEY", "sk-or-doctor-valid-123", home_dir=self._home.name)
        doc_ok_out = io.StringIO()
        rc_ok = onboarding.run_cli_doctor(
            config={"default_provider": "openrouter", "default_model": "deepseek/deepseek-v4.1-flash-1017"},
            home_dir=self._home.name,
            out=doc_ok_out,
            current_version="0.13.0",
            library_drift_fn=lambda: [],
        )
        self.assertEqual(rc_ok, 0)
        self.assertIn("[OK] Active model", doc_ok_out.getvalue())

    def test_openrouter_oauth_pkce_loopback_saves_key_without_echoing_it(self):
        import base64
        import hashlib
        import urllib.parse
        import urllib.request

        pair = onboarding.generate_pkce_pair()
        digest = hashlib.sha256(pair["code_verifier"].encode("utf-8")).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        self.assertEqual(pair["code_challenge"], expected)

        cfg = load_config(cwd=self._cwd.name)
        engine = _DummyEngine(cfg, self._cwd.name)
        seen = {}

        class _FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return b'{"key":"sk-or-oauth-loopback-123456"}'

        def fake_open(request, timeout=20):
            body = request.data.decode("utf-8")
            self.assertIn("code_verifier", body)
            self.assertNotIn("sk-or-", body)
            return _FakeResponse()

        def on_status(message):
            if str(message).startswith("https://openrouter.ai/auth"):
                seen["url"] = str(message)

        holder = {}

        def _run():
            holder["result"] = onboarding.run_openrouter_oauth_flow(
                on_status=on_status,
                timeout=8.0,
                open_browser=False,
                opener=fake_open,
                engine=engine,
                home_dir=self._home.name,
            )

        worker = threading.Thread(target=_run)
        worker.start()
        deadline = time.time() + 5
        while "url" not in seen and time.time() < deadline:
            time.sleep(0.05)
        self.assertIn("url", seen)
        parsed = urllib.parse.urlparse(seen["url"])
        query = urllib.parse.parse_qs(parsed.query)
        callback = query["callback_url"][0]
        state = query["state"][0]
        with urllib.request.urlopen(callback + "?code=auth-code-1&state=" + urllib.parse.quote(state)) as response:
            page = response.read().decode("utf-8")
        self.assertIn("close this tab", page)
        self.assertNotIn("sk-or-", page)
        worker.join(8)
        result = holder["result"]
        self.assertTrue(result["configured"])
        self.assertNotIn("sk-or-", json.dumps(result))
        self.assertEqual(
            get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False),
            "sk-or-oauth-loopback-123456",
        )

    def test_browser_sign_in_key_request_writes_nothing_when_cancelled(self):
        """A cancelled browser sign-in returns no key and writes no secrets.json."""
        event = threading.Event()
        event.set()
        result = onboarding.request_openrouter_oauth_key(
            open_browser=False,
            timeout=2.0,
            cancel_event=event,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["message"], "Sign-in cancelled.")
        self.assertFalse(os.path.exists(os.path.join(self._home.name, "secrets.json")))

    def test_browser_sign_in_flow_saves_only_after_a_key_is_returned(self):
        """The saving flow writes nothing on failure, and saves the key only after one is returned."""
        cfg = load_config(cwd=self._cwd.name)
        engine = _DummyEngine(cfg, self._cwd.name)
        with mock.patch(
            "hotfix_harness.onboarding.request_openrouter_oauth_key",
            return_value={"ok": False, "key": "", "message": "Sign-in cancelled."},
        ):
            failed = onboarding.run_openrouter_oauth_flow(engine=engine, home_dir=self._home.name)
        self.assertFalse(failed["configured"])
        self.assertEqual(get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False, env={}), "")

        fake_key = "sk-or-v1-test-not-a-real-key"
        with mock.patch(
            "hotfix_harness.onboarding.request_openrouter_oauth_key",
            return_value={"ok": True, "key": fake_key, "message": "OpenRouter connected."},
        ):
            result = onboarding.run_openrouter_oauth_flow(engine=engine, home_dir=self._home.name)
        self.assertTrue(result["configured"])
        self.assertEqual(
            get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False, env={}),
            fake_key,
        )
        self.assertNotIn("sk-or-", json.dumps(result))


class FullStackOnboardingTests(unittest.TestCase):
    """End-to-end Textual TUI, REPL, and CLI tests once ``hotfix_harness`` imports cleanly."""

    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self._repo = tempfile.TemporaryDirectory()
        self._saved_home = os.environ.get("HOTFIX_HOME")
        self._saved_tfc = os.environ.get("TFC_HOME")
        self._saved_or = os.environ.pop("OPENROUTER_API_KEY", None)
        os.environ["HOTFIX_HOME"] = self._home.name
        os.environ.pop("TFC_HOME", None)
        with open(os.path.join(self._home.name, "settings.json"), "w", encoding="utf-8") as handle:
            json.dump({"disallowed_local_backends": ["ollama", "llama.cpp", "llamacpp", "llama-server"]}, handle)

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = self._saved_home
        if self._saved_tfc is not None:
            os.environ["TFC_HOME"] = self._saved_tfc
        if self._saved_or is not None:
            os.environ["OPENROUTER_API_KEY"] = self._saved_or
        self._home.cleanup()
        self._repo.cleanup()

    def _build_scripted_engine(self):
        harness_tests = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "hotfix-harness", "tests"))
        if harness_tests not in sys.path:
            sys.path.insert(0, harness_tests)
        from conversation_fixtures import CONVERSATION_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session
        from hotfix_harness.conversation import SessionEngine

        _make_repo(self._repo.name)
        llm = ScriptedConversationLLM(
            CONVERSATION_SCRIPT
            + [
                ("hi there", [{"role": "assistant", "content": "Hello! Ready to help.", "tool_calls": [], "finish_reason": "stop", "usage": {"prompt_tokens": 50, "completion_tokens": 10}}]),
                ("hello local", [{"role": "assistant", "content": "Connected to local model!", "tool_calls": [], "finish_reason": "stop", "usage": {"prompt_tokens": 40, "completion_tokens": 8}}]),
            ]
        )
        sessions_dir = os.path.join(self._home.name, "sessions")
        return SessionEngine(_make_session(self._repo.name, llm), sessions_dir=sessions_dir)

    def test_cli_headless_print_fails_cleanly_with_onboarding_guidance(self):
        stderr_buf = io.StringIO()
        stdout_buf = io.StringIO()
        with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
            with mock.patch.object(sys, "stderr", stderr_buf), mock.patch.object(sys, "stdout", stdout_buf):
                # A real launch execs the default generation folder. This check
                # stays on the installed host so the test process is not replaced.
                with mock.patch.object(cli, "exec_launch_build", return_value=None):
                    rc = cli.main(["--cwd", self._repo.name, "-p", "hi there"])
        self.assertEqual(rc, 1)
        self.assertEqual(stdout_buf.getvalue(), "")
        err_text = stderr_buf.getvalue()
        self.assertIn("hotfix setup", err_text)
        self.assertIn("hotfix secrets set OPENROUTER_API_KEY", err_text)
        self.assertNotIn('{"error"', err_text)

    def test_tui_step_zero_intercepts_prompt_saves_key_and_sends_held_message(self):
        from hotfix_coder.interface import Composer, InterfaceApp, RecoveryCard, SetupModal
        from textual.widgets import Input

        engine = self._build_scripted_engine()

        async def scenario():
            with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                app = InterfaceApp(engine, enforce_readiness=True)
            async with app.run_test(size=(130, 46)) as pilot:
                await pilot.pause()
                brand_text = str(app.query_one("#brand").content)
                self.assertIn("HotfixCoder.com", brand_text)
                self.assertIn("setup needed", str(app.query_one("#meta").content))

                # 2. Sending "hi there" while unconfigured opens SetupModal and holds "hi there".
                with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                    await pilot.press(*"hi there")
                    await pilot.press("enter")
                    await pilot.pause(0.2)
                self.assertIsInstance(app.screen, SetupModal)

                # 3. Esc defers setup and restores "hi there" back into the composer!
                await pilot.press("escape")
                await pilot.pause(0.2)
                self.assertNotIsInstance(app.screen, SetupModal)
                self.assertEqual(app.query_one("#composer", Composer).text, "hi there")

                # 4. Press Enter again -> paste masked OpenRouter key -> Enter verifies, saves, and runs "hi there"!
                with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                    await pilot.press("enter")
                    await pilot.pause(0.2)
                self.assertIsInstance(app.screen, SetupModal)
                key_input = app.screen.query_one("#setup-or-key", Input)
                self.assertTrue(key_input.password)
                with mock.patch(
                    "hotfix_coder.interface.verify_provider_connection",
                    return_value={"ok": True, "message": "Verified", "models": [], "network_error": False, "auth_required": False},
                ), mock.patch("hotfix_harness.certification.connect_provider", side_effect=_connect_ok):
                    await pilot.press(*"sk-or-tui-test-123456")
                    await pilot.press("enter")
                    deadline = time.monotonic() + 10.0
                    while engine.is_running() and time.monotonic() < deadline:
                        await pilot.pause(0.05)
                    await pilot.pause(0.3)

                self.assertEqual(get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False), "sk-or-tui-test-123456")
                replies = [str(m.source) if hasattr(m, "source") else "" for m in app.query("Markdown.reply")]
                visible = engine.visible_messages()
                self.assertTrue(any("Hello! Ready to help." in msg["content"] for msg in visible))

                # 5. Simulate a runtime 401 failure event -> renders RecoveryCard + fail mark, never raw JSON.
                raw_401 = (
                    '(No reply: the model call to openrouter/deepseek/deepseek-v4.1-flash-1017 failed: '
                    'HTTP 401: {"error":{"message":"Invalid key","code":401}})'
                )
                app._handle_event({"type": "hotfix_user_message", "text": "test fail"})
                app._handle_event({"type": "hotfix_turn_result", "reply": raw_401, "error": "", "turn_cost_usd": 0.0})
                await pilot.pause(0.2)
                cards = list(app.query(RecoveryCard))
                self.assertEqual(len(cards), 1)
                footers = [str(f.content) for f in app.query(".turnfooter")]
                self.assertIn("connection needed", footers[-1])

        asyncio.run(scenario())

    def test_tui_setup_modal_local_server_tab_connects_and_sends_prompt(self):
        from hotfix_coder.interface import InterfaceApp, SetupModal
        from textual.widgets import Button, Input

        server, base_url, port = _start_ephemeral_server(models=["qwen4-35b-a3b-mlx"])
        try:
            # Restrict allowed_local_ports in test settings so only our ephemeral local server is probed.
            with open(os.path.join(self._home.name, "settings.json"), "w", encoding="utf-8") as handle:
                json.dump({"allowed_local_ports": [port]}, handle)
            onboarding.save_custom_local_provider(
                "mlx-local",
                base_url=base_url,
                model_id="qwen4-35b-a3b-mlx",
                home_dir=self._home.name,
            )
            engine = self._build_scripted_engine()

            async def scenario():
                with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                    app = InterfaceApp(engine, enforce_readiness=True)
                async with app.run_test(size=(130, 46)) as pilot:
                    await pilot.pause()
                    with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                        await pilot.press(*"hello local")
                        await pilot.press("enter")
                        await pilot.pause(0.2)
                    self.assertIsInstance(app.screen, SetupModal)
                    # Live local server banner is rendered at the top of SetupModal.
                    live_banner = str(app.screen.query_one("#setup-live-banner").content)
                    self.assertIn("127.0.0.1:%d" % port, live_banner)

                    # Switch to Path 2 (Local Model Server) and connect.
                    app.screen.query_one("#setup-tab-local", Button).press()
                    await pilot.pause(0.15)
                    self.assertIn(str(port), app.screen.query_one("#setup-local-url", Input).value)
                    app.screen.query_one("#setup-local-save", Button).press()
                    await pilot.pause(0.15)

                    deadline = time.monotonic() + 10.0
                    while engine.is_running() and time.monotonic() < deadline:
                        await pilot.pause(0.05)
                    await pilot.pause(0.3)

                    self.assertEqual(engine.session.config.get("default_provider"), "mlx-local")
                    visible = engine.visible_messages()
                    self.assertTrue(any("Connected to local model!" in msg["content"] for msg in visible))

            asyncio.run(scenario())
        finally:
            server.shutdown()
            server.server_close()

    def test_repl_renders_clean_recovery_on_401_and_supports_setup_wizard(self):
        engine = self._build_scripted_engine()
        buf = io.StringIO()
        listener, _ = make_renderer(buf, color=False, engine=engine)
        raw_401 = (
            '(No reply: the model call to openrouter/deepseek/deepseek-v4.1-flash-1017 failed: '
            'HTTP 401: {"error":{"message":"No API key","code":401}})'
        )
        listener({"type": "tfc_turn_result", "reply": raw_401, "error": ""})
        rendered = buf.getvalue()
        self.assertIn("Model Connection Needed", rendered)
        self.assertNotIn('{"error"', rendered)

        # Unconfigured REPL intercepts first message, runs setup wizard, then executes the turn.
        wizard_steps = iter(["hi there", "2", "/quit"])
        repl_out = io.StringIO()
        calls = {"checked": 0}

        def fake_readiness(eng, probe_local=True):
            calls["checked"] += 1
            if get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False):
                return {"ready": True}
            return {"ready": False, "headline": "OPENROUTER_API_KEY is not set."}

        with mock.patch("hotfix_coder.repl.check_model_readiness", side_effect=fake_readiness):
            with mock.patch(
                "hotfix_coder.onboarding.verify_provider_connection",
                return_value={"ok": True, "message": "Verified", "models": [], "network_error": False, "auth_required": False},
            ), mock.patch("hotfix_coder.onboarding.connect_provider", side_effect=_connect_ok):
                run_repl(
                    engine,
                    input_fn=lambda prompt="": next(wizard_steps),
                    getpass_fn=lambda prompt="": "sk-or-repl-key-7777",
                    out=repl_out,
                    rich_ui=False,
                    enforce_readiness=True,
                )
        self.assertIn("Hello! Ready to help.", repl_out.getvalue())
        self.assertNotIn("sk-or-repl-key-7777", repl_out.getvalue())

    def test_tui_setup_modal_clipboard_and_browser_quick_wins(self):
        from hotfix_coder.interface import InterfaceApp, SetupModal
        from textual.widgets import Button, Input

        engine = self._build_scripted_engine()
        clip_key = "sk-or-v1-clipboard-fast-999"

        async def scenario():
            with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                app = InterfaceApp(engine, enforce_readiness=True)
            async with app.run_test(size=(130, 46)) as pilot:
                await pilot.pause()
                with mock.patch("hotfix_coder.interface.detect_clipboard_openrouter_key", return_value=clip_key):
                    with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                        await pilot.press(*"hi there")
                        await pilot.press("enter")
                        await pilot.pause(0.2)
                self.assertIsInstance(app.screen, SetupModal)

                # 1. Open openrouter.ai/keys button invokes webbrowser.open cleanly.
                with mock.patch("hotfix_coder.interface.webbrowser.open", return_value=True) as open_mock:
                    app.screen.query_one("#setup-or-open-url", Button).press()
                    await pilot.pause(0.1)
                open_mock.assert_called_once_with("https://openrouter.ai/keys")

                # 2. Paste from Clipboard fills the masked input without echoing plaintext in status.
                with mock.patch("hotfix_coder.interface.read_clipboard_text", return_value=clip_key):
                    app.screen.query_one("#setup-or-paste", Button).press()
                    await pilot.pause(0.1)
                self.assertEqual(app.screen.query_one("#setup-or-key", Input).value, clip_key)

                # 3. One-click Use sk-or-... from Clipboard verifies, saves, and sends the held prompt.
                with mock.patch(
                    "hotfix_coder.interface.verify_provider_connection",
                    return_value={"ok": True, "message": "Verified", "models": [], "network_error": False, "auth_required": False},
                ), mock.patch("hotfix_harness.certification.connect_provider", side_effect=_connect_ok):
                    app.screen.query_one("#setup-or-use-clipboard", Button).press()
                    await pilot.pause(0.15)
                    deadline = time.monotonic() + 10.0
                    while engine.is_running() and time.monotonic() < deadline:
                        await pilot.pause(0.05)
                    await pilot.pause(0.3)

                self.assertEqual(get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False), clip_key)
                visible = engine.visible_messages()
                self.assertTrue(any("Hello! Ready to help." in msg["content"] for msg in visible))

        asyncio.run(scenario())

    def test_tui_setup_modal_oauth_button_connects_and_sends_prompt(self):
        from hotfix_coder.interface import InterfaceApp, SetupModal
        from textual.widgets import Button

        engine = self._build_scripted_engine()

        def fake_flow(**kwargs):
            set_secret("OPENROUTER_API_KEY", "sk-or-oauth-tui-123456", home_dir=self._home.name)
            return {"configured": True, "provider": "openrouter", "model": "z-ai/glm-5.3"}

        async def scenario():
            with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                app = InterfaceApp(engine, enforce_readiness=True)
            async with app.run_test(size=(130, 46)) as pilot:
                await pilot.pause()
                with mock.patch("hotfix_harness.onboarding.resolve_secret_with_source", return_value=("", "")):
                    await pilot.press(*"hi there")
                    await pilot.press("enter")
                    await pilot.pause(0.2)
                self.assertIsInstance(app.screen, SetupModal)
                with mock.patch("hotfix_coder.interface.run_openrouter_oauth_flow", side_effect=fake_flow), mock.patch(
                    "hotfix_coder.interface.certify_saved_model",
                    side_effect=_wake_ok,
                ):
                    app.screen.query_one("#setup-or-oauth", Button).press()
                    await pilot.pause(0.3)
                    deadline = time.monotonic() + 10.0
                    while (engine.is_running() or isinstance(app.screen, SetupModal)) and time.monotonic() < deadline:
                        await pilot.pause(0.05)
                    await pilot.pause(0.3)
                visible = engine.visible_messages()
                self.assertTrue(any("Hello! Ready to help." in msg["content"] for msg in visible))
                self.assertEqual(
                    get_secret("OPENROUTER_API_KEY", home_dir=self._home.name, check_keychain=False),
                    "sk-or-oauth-tui-123456",
                )

        asyncio.run(scenario())


class RemovalTests(unittest.TestCase):
    """``hotfix uninstall`` keeps ``~/.hotfix``. ``hotfix nuke`` deletes a stand-in home.

    Every case uses a temporary user home and a fake command runner. Nothing here
    calls ``uv``, ``brew``, or ``pip`` on the developer machine, and ``brew_cellars=[]``
    hides a real Homebrew keg from the planner.
    """

    def setUp(self):
        self._root = tempfile.TemporaryDirectory()
        self.user_home = os.path.join(self._root.name, "user")
        self.home_dir = os.path.join(self.user_home, ".hotfix")
        self.sibling = os.path.join(self._root.name, "sibling")
        os.makedirs(os.path.join(self.home_dir, "sessions"))
        os.makedirs(self.sibling)
        self.secret_text = "sk-or-sentinel-do-not-print-9f3a"
        self.session_text = '{"role":"user","content":"remember this chat"}\n'
        self.secret_path = os.path.join(self.home_dir, "secrets.json")
        self.session_path = os.path.join(self.home_dir, "sessions", "chat.json")
        with open(self.secret_path, "w", encoding="utf-8") as handle:
            handle.write(self.secret_text)
        with open(self.session_path, "w", encoding="utf-8") as handle:
            handle.write(self.session_text)
        self.local_bin = os.path.join(self.user_home, ".local", "bin")
        os.makedirs(self.local_bin)
        for name in ("hotfix", "hfx"):
            with open(os.path.join(self.local_bin, name), "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n")
        self._real_home = os.path.expanduser("~/.hotfix")
        if os.path.isdir(self._real_home):
            self._real_listing = sorted(os.listdir(self._real_home))
        else:
            self._real_listing = None

    def tearDown(self):
        if self._real_listing is None:
            self.assertFalse(os.path.isdir(self._real_home))
        else:
            self.assertEqual(sorted(os.listdir(self._real_home)), self._real_listing)
        self._root.cleanup()

    def _which(self, known):
        def finder(name):
            return known.get(name) or None
        return finder

    def _run(self, mode, yes=False, dry_run=False, method="uv", which=None, isatty_fn=None, input_fn=None, editable_checkout=None):
        called = []

        def fake_run(cmd, **kwargs):
            called.append(list(cmd))
            return mock.Mock(returncode=0, stdout="", stderr="")

        out = io.StringIO()
        rc = onboarding.run_cli_removal(
            mode=mode,
            yes=yes,
            dry_run=dry_run,
            out=out,
            run_cmd=fake_run,
            input_fn=input_fn,
            isatty_fn=isatty_fn or (lambda: False),
            user_home=self.user_home,
            home_dir=self.home_dir,
            method=method,
            brew_cellars=[],
            which_fn=which if which is not None else self._which({"uv": "/usr/local/bin/uv"}),
            editable_checkout=editable_checkout,
        )
        return rc, out.getvalue(), called

    def _assert_secrets_unprinted(self, text):
        self.assertNotIn(self.secret_text, text)

    def _assert_data_kept(self):
        with open(self.secret_path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), self.secret_text)
        with open(self.session_path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), self.session_text)
        self.assertTrue(os.path.isdir(self.sibling))

    def test_dry_run_and_missing_yes_leave_the_temp_home_untouched(self):
        dry_rc, dry_out, dry_called = self._run("nuke", dry_run=True)
        self.assertEqual(dry_rc, 0)
        self.assertEqual(dry_called, [])
        self.assertIn("Dry run. Nothing was removed.", dry_out)
        self._assert_secrets_unprinted(dry_out)
        self._assert_data_kept()
        self.assertTrue(os.path.isfile(os.path.join(self.local_bin, "hotfix")))

        held_rc, held_out, held_called = self._run("uninstall", yes=False, dry_run=False)
        self.assertEqual(held_rc, 2)
        self.assertEqual(held_called, [])
        self.assertIn("Nothing was removed.", held_out)
        self._assert_data_kept()

    def test_uninstall_yes_removes_the_uv_tool_and_keeps_chats(self):
        rc, out, called = self._run("uninstall", yes=True, method="uv")
        self.assertEqual(rc, 0)
        self.assertEqual(called, [["/usr/local/bin/uv", "tool", "uninstall", "hotfix-coder"]])
        self.assertFalse(os.path.exists(os.path.join(self.local_bin, "hotfix")))
        self.assertFalse(os.path.exists(os.path.join(self.local_bin, "hfx")))
        self.assertIn("User data kept:", out)
        self._assert_secrets_unprinted(out)
        self._assert_data_kept()

    def test_nuke_yes_deletes_only_the_temp_home(self):
        rc, out, called = self._run("nuke", yes=True, method="uv")
        self.assertEqual(rc, 0)
        self.assertEqual(called, [["/usr/local/bin/uv", "tool", "uninstall", "hotfix-coder"]])
        joined = " ".join(" ".join(cmd) for cmd in called)
        self.assertNotIn("uninstall uv", joined)
        self.assertNotIn("python@3.12", joined)
        self.assertNotIn("uninstall python", joined)
        self.assertFalse(os.path.isdir(self.home_dir))
        self.assertTrue(os.path.isdir(self.sibling))
        self.assertIn("Deleted user data:", out)
        self._assert_secrets_unprinted(out)

    def test_homebrew_and_pipx_record_only_their_own_uninstall(self):
        brew_rc, brew_out, brew_called = self._run(
            "uninstall",
            yes=True,
            method="homebrew",
            which=self._which({"brew": "/opt/homebrew/bin/brew"}),
        )
        self.assertEqual(brew_rc, 0)
        self.assertEqual(brew_called, [["/opt/homebrew/bin/brew", "uninstall", "hotfix"]])
        self.assertNotIn("python", " ".join(brew_called[0]))
        self._assert_secrets_unprinted(brew_out)
        self._assert_data_kept()

        pipx_rc, pipx_out, pipx_called = self._run(
            "nuke",
            yes=True,
            method="pipx",
            which=self._which({"pipx": "/usr/local/bin/pipx"}),
        )
        self.assertEqual(pipx_rc, 0)
        self.assertEqual(pipx_called, [["/usr/local/bin/pipx", "uninstall", "hotfix-coder"]])
        self._assert_secrets_unprinted(pipx_out)
        self.assertFalse(os.path.isdir(self.home_dir))
        self.assertTrue(os.path.isdir(self.sibling))

    def test_pip_uninstall_removes_lite_with_the_other_packages(self):
        """A pip install removes hotfix-lite together with coder, harness, and studio."""
        rc, out, called = self._run("uninstall", yes=True, method="pip", which=self._which({}))
        self.assertEqual(rc, 0)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][-4:], ["hotfix-coder", "hotfix-harness", "hotfix-studio", "hotfix-lite"])
        self._assert_secrets_unprinted(out)
        self._assert_data_kept()

    def test_editable_checkout_is_not_pip_uninstalled(self):
        checkout = os.path.join(self._root.name, "checkout")
        os.makedirs(checkout)
        marker = os.path.join(checkout, "pyproject.toml")
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("[project]\nname='demo'\n")

        rc, out, called = self._run(
            "uninstall",
            yes=True,
            method="editable",
            which=self._which({}),
            editable_checkout=checkout,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(called, [])
        self.assertTrue(os.path.isfile(marker))
        self.assertIn("Source checkout left in place:", out)
        self._assert_data_kept()
        self._assert_secrets_unprinted(out)

        nuke_rc, nuke_out, nuke_called = self._run(
            "nuke",
            yes=True,
            method="editable",
            which=self._which({}),
            editable_checkout=checkout,
        )
        self.assertEqual(nuke_rc, 0)
        self.assertEqual(nuke_called, [])
        self.assertTrue(os.path.isfile(marker))
        self.assertFalse(os.path.isdir(self.home_dir))
        self.assertNotIn("pip", nuke_out)
        self._assert_secrets_unprinted(nuke_out)

    def test_tty_confirm_accepts_only_the_mode_word(self):
        answers = iter(["nope", "uninstall"])

        def read_answer(prompt):
            return next(answers)

        refused, refused_out, refused_called = self._run(
            "uninstall",
            yes=False,
            isatty_fn=lambda: True,
            input_fn=read_answer,
        )
        self.assertEqual(refused, 2)
        self.assertEqual(refused_called, [])
        self._assert_data_kept()
        self._assert_secrets_unprinted(refused_out)

        accepted, accepted_out, accepted_called = self._run(
            "uninstall",
            yes=False,
            isatty_fn=lambda: True,
            input_fn=read_answer,
        )
        self.assertEqual(accepted, 0)
        self.assertEqual(accepted_called, [["/usr/local/bin/uv", "tool", "uninstall", "hotfix-coder"]])
        self._assert_data_kept()
        self._assert_secrets_unprinted(accepted_out)

    def test_cli_flags_dispatch_without_running_a_real_uninstall(self):
        with mock.patch("hotfix_coder.cli.run_cli_removal", return_value=2) as removal:
            self.assertEqual(cli.main(["nuke", "--help"]), 0)
            removal.assert_not_called()
            self.assertEqual(cli.main(["uninstall"]), 2)
            removal.assert_called_with(mode="uninstall", yes=False, dry_run=False)
            self.assertEqual(cli.main(["nuke", "--yes", "--dry-run"]), 2)
            removal.assert_called_with(mode="nuke", yes=True, dry_run=True)
        self.assertEqual(cli.main(["uninstall", "--please"]), 2)

    def test_uninstall_sh_keeps_or_purges_a_temporary_home(self):
        script = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "installers", "uninstall.sh"
        ))
        self.assertTrue(os.path.isfile(script))
        syntax = subprocess_run(["sh", "-n", script])
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        log_path = os.path.join(self._root.name, "commands.log")
        fake_bin = os.path.join(self._root.name, "fake-bin")
        os.makedirs(fake_bin)
        uv_path = os.path.join(fake_bin, "uv")
        brew_path = os.path.join(fake_bin, "brew")
        with open(uv_path, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$LOG\"\nexit 0\n")
        with open(brew_path, "w", encoding="utf-8") as handle:
            handle.write(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$LOG\"\n"
                "if [ \"$1\" = \"list\" ]; then exit 1; fi\n"
                "exit 0\n"
            )
        os.chmod(uv_path, 0o755)
        os.chmod(brew_path, 0o755)
        os.makedirs(os.path.join(self.user_home, ".local", "share", "uv", "tools", "hotfix-coder"))

        env = os.environ.copy()
        env["HOME"] = self.user_home
        env["LOG"] = log_path
        env["PATH"] = fake_bin + os.pathsep + env.get("PATH", "")
        env.pop("HOTFIX_HOME", None)
        env.pop("TFC_HOME", None)

        def invoke(*args):
            if os.path.exists(log_path):
                os.remove(log_path)
            return subprocess_run(["sh", script, *args], env=env)

        dry = invoke("--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertFalse(os.path.exists(log_path))
        self.assertIn("User data kept:", dry.stdout)
        self._assert_data_kept()
        self._assert_secrets_unprinted(dry.stdout)

        held = invoke()
        self.assertEqual(held.returncode, 2, held.stderr)
        self.assertFalse(os.path.exists(log_path))
        self._assert_data_kept()

        kept = invoke("--yes")
        self.assertEqual(kept.returncode, 0, kept.stderr + kept.stdout)
        with open(log_path, "r", encoding="utf-8") as handle:
            log = handle.read()
        self.assertIn("tool uninstall hotfix-coder", log)
        self.assertNotIn("uninstall hotfix\n", log)
        self.assertNotIn("python", log)
        self.assertFalse(os.path.exists(os.path.join(self.local_bin, "hotfix")))
        self._assert_data_kept()
        self._assert_secrets_unprinted(kept.stdout)

        # Recreate the shim and the tool dir so the purge run has the same footprints.
        os.makedirs(self.local_bin, exist_ok=True)
        with open(os.path.join(self.local_bin, "hotfix"), "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\n")
        os.makedirs(os.path.join(self.user_home, ".local", "share", "uv", "tools", "hotfix-coder"), exist_ok=True)
        purged = invoke("--yes", "--purge")
        self.assertEqual(purged.returncode, 0, purged.stderr + purged.stdout)
        self.assertFalse(os.path.isdir(self.home_dir))
        self.assertTrue(os.path.isdir(self.sibling))
        self._assert_secrets_unprinted(purged.stdout)
        with open(log_path, "r", encoding="utf-8") as handle:
            purge_log = handle.read()
        self.assertIn("tool uninstall hotfix-coder", purge_log)
        self.assertNotIn("python", purge_log)


class StudioDefaultTests(unittest.TestCase):
    """Studio ships with hotfix-coder. The headless flag is the exception.

    Install-script cases use a temporary HOME and a fake ``uv`` that only appends
    its arguments to a log. Nothing here installs into the developer tool environment.
    """

    def setUp(self):
        self._root = tempfile.TemporaryDirectory()
        self.user_home = os.path.join(self._root.name, "user")
        self.home_dir = os.path.join(self.user_home, ".hotfix")
        self.sibling = os.path.join(self._root.name, "sibling")
        os.makedirs(self.home_dir)
        os.makedirs(self.sibling)
        with open(os.path.join(self.sibling, "keep.txt"), "w", encoding="utf-8") as handle:
            handle.write("leave me")
        self._real_home = os.path.expanduser("~/.hotfix")
        if os.path.isdir(self._real_home):
            self._real_listing = sorted(os.listdir(self._real_home))
        else:
            self._real_listing = None

    def tearDown(self):
        if self._real_listing is None:
            self.assertFalse(os.path.isdir(self._real_home))
        else:
            self.assertEqual(sorted(os.listdir(self._real_home)), self._real_listing)
        self._root.cleanup()

    def _install_env(self):
        log_path = os.path.join(self._root.name, "commands.log")
        fake_bin = os.path.join(self._root.name, "fake-bin")
        os.makedirs(fake_bin, exist_ok=True)
        uv_path = os.path.join(fake_bin, "uv")
        with open(uv_path, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$LOG\"\nexit 0\n")
        os.chmod(uv_path, 0o755)
        env = os.environ.copy()
        env["HOME"] = self.user_home
        env["LOG"] = log_path
        env["PATH"] = fake_bin + os.pathsep + env.get("PATH", "")
        env.pop("HOTFIX_HOME", None)
        env.pop("TFC_HOME", None)
        return log_path, env

    def _run_install(self, *args, create_tool_python=False, local_bin_on_path=False):
        """Run installers/install.sh against the temporary HOME and return (proc, uv log).

        ``local_bin_on_path`` controls whether the launching terminal's PATH
        already searches ``$HOME/.local/bin``, the way a configured machine does.
        """
        script = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "installers", "install.sh"
        ))
        log_path, env = self._install_env()
        if local_bin_on_path:
            local_bin = os.path.join(self.user_home, ".local", "bin")
            env["PATH"] = local_bin + os.pathsep + env["PATH"]
        if create_tool_python:
            tool_python = os.path.join(
                self.user_home, ".local", "share", "uv", "tools", "hotfix-coder", "bin", "python"
            )
            os.makedirs(os.path.dirname(tool_python))
            with open(tool_python, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\n")
            os.chmod(tool_python, 0o755)
        if os.path.exists(log_path):
            os.remove(log_path)
        proc = subprocess_run(["sh", script, *args], env=env)
        log = ""
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8") as handle:
                log = handle.read()
        return proc, log

    def test_install_sh_syntax_and_default_includes_studio(self):
        script = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "installers", "install.sh"
        ))
        syntax = subprocess_run(["sh", "-n", script])
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        proc, log = self._run_install()
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("tool install --python 3.12 --upgrade hotfix-coder", log)
        self.assertNotIn("uninstall hotfix-studio", log)
        self.assertNotIn("[studio]", log)
        self.assertFalse(os.path.isfile(os.path.join(self.home_dir, "no-studio")))
        self.assertTrue(os.path.isfile(os.path.join(self.sibling, "keep.txt")))
        self.assertIn("hotfix studio", proc.stdout)

    def test_install_sh_tells_a_fresh_terminal_the_truth_about_path(self):
        # A fresh Mac: uv just created ~/.local/bin, but the terminal that ran
        # the installer never searched it. The script must not promise that
        # 'hotfix' runs on the next line; it must hand over the export line.
        local_bin = os.path.join(self.user_home, ".local", "bin")
        os.makedirs(local_bin)

        fresh, _ = self._run_install()
        self.assertEqual(fresh.returncode, 0, fresh.stderr + fresh.stdout)
        self.assertNotIn("Next step: run 'hotfix'", fresh.stdout)
        self.assertIn("this terminal window cannot see 'hotfix' yet", fresh.stdout)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', fresh.stdout)
        self.assertIn("hotfix studio", fresh.stdout)

        configured, _ = self._run_install(local_bin_on_path=True)
        self.assertEqual(configured.returncode, 0, configured.stderr + configured.stdout)
        self.assertIn("Next step: run 'hotfix'", configured.stdout)
        self.assertNotIn("export PATH", configured.stdout)

    def test_install_sh_hands_a_real_terminal_a_fresh_shell_that_finds_hotfix(self):
        # Same fresh-Mac setup, but run inside a pseudo-terminal the way a person
        # runs curl | sh. The installer must end by exec'ing $SHELL as a login
        # shell whose PATH starts with ~/.local/bin. The fake shell only prints.
        import pty
        import select
        import time

        local_bin = os.path.join(self.user_home, ".local", "bin")
        os.makedirs(local_bin)
        fake_shell = os.path.join(self._root.name, "fake-shell")
        with open(fake_shell, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nprintf 'FAKE_SHELL args=%s path=%s\\n' \"$*\" \"$PATH\"\n")
        os.chmod(fake_shell, 0o755)
        script = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "installers", "install.sh"
        ))
        _, env = self._install_env()
        env["SHELL"] = fake_shell

        pid, fd = pty.fork()
        if pid == 0:
            os.execve("/bin/sh", ["sh", script], env)
        chunks = []
        deadline = time.time() + 30
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 1.0)
            if not ready:
                continue
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            chunks.append(data.decode("utf-8", "replace"))
        os.close(fd)
        _, status = os.waitpid(pid, 0)
        output = "".join(chunks)

        self.assertEqual(os.waitstatus_to_exitcode(status), 0, output)
        self.assertIn("Opening a fresh shell in this window", output)
        self.assertIn("FAKE_SHELL args=-l path=%s:" % local_bin, output)
        self.assertNotIn("export PATH", output)

    @unittest.skipUnless(sys.platform == "darwin", "the developer-tools stub only exists on macOS")
    def test_install_sh_keeps_the_developer_tools_dialog_away_on_a_bare_mac(self):
        # On a Mac without Command Line Tools, uv's call to install_name_tool hits
        # Apple's stub and pops an "install developer tools" dialog. The installer
        # must hand uv a quiet stand-in there, remove it afterwards, and leave a
        # Mac that has the tools alone.
        def run_with_xcode_select(exit_code):
            log_path, env = self._install_env()
            fake_bin = env["PATH"].split(os.pathsep)[0]
            with open(os.path.join(fake_bin, "uv"), "w", encoding="utf-8") as handle:
                handle.write(
                    "#!/bin/sh\n"
                    "printf 'install_name_tool=%s\\n' \"$(command -v install_name_tool)\" >> \"$LOG\"\n"
                    "exit 0\n"
                )
            with open(os.path.join(fake_bin, "xcode-select"), "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\nexit %d\n" % exit_code)
            os.chmod(os.path.join(fake_bin, "xcode-select"), 0o755)
            scratch = os.path.join(self._root.name, "tmp-%d" % exit_code)
            os.makedirs(scratch)
            env["TMPDIR"] = scratch
            if os.path.exists(log_path):
                os.remove(log_path)
            script = os.path.abspath(os.path.join(
                os.path.dirname(__file__), "..", "..", "..", "installers", "install.sh"
            ))
            proc = subprocess_run(["sh", script], env=env)
            with open(log_path, "r", encoding="utf-8") as handle:
                lines = [line.strip() for line in handle if line.startswith("install_name_tool=")]
            return proc, lines, scratch

        bare, bare_lines, bare_scratch = run_with_xcode_select(1)
        self.assertEqual(bare.returncode, 0, bare.stderr + bare.stdout)
        self.assertTrue(bare_lines)
        for line in bare_lines:
            self.assertTrue(line.startswith("install_name_tool=" + bare_scratch), line)
        self.assertEqual(os.listdir(bare_scratch), [])

        tooled, tooled_lines, tooled_scratch = run_with_xcode_select(0)
        self.assertEqual(tooled.returncode, 0, tooled.stderr + tooled.stdout)
        for line in tooled_lines:
            self.assertNotIn(tooled_scratch, line)
        self.assertEqual(os.listdir(tooled_scratch), [])

    def test_install_sh_without_studio_writes_the_marker(self):
        proc, log = self._run_install("--without-studio", create_tool_python=True)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("tool install --python 3.12 --upgrade hotfix-coder", log)
        self.assertIn("pip uninstall --python", log)
        self.assertIn("hotfix-studio", log)
        marker = os.path.join(self.home_dir, "no-studio")
        self.assertTrue(os.path.isfile(marker))
        self.assertEqual(os.path.getsize(marker), 0)
        self.assertTrue(os.path.isfile(os.path.join(self.sibling, "keep.txt")))

    def test_update_reinstalls_then_drops_studio_only_when_marked(self):
        called = []

        def fake_run(cmd, **kwargs):
            called.append(list(cmd))
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch("hotfix_coder.onboarding.detect_install_method", return_value="uv"):
            with mock.patch("hotfix_coder.onboarding.shutil.which", return_value="/usr/local/bin/uv"):
                plain = onboarding.run_cli_update(
                    out=io.StringIO(),
                    run_cmd=fake_run,
                    current_version="0.14.2",
                    home_dir=self.home_dir,
                    user_home=self.user_home,
                )
        self.assertEqual(plain, 0)
        self.assertEqual(called, [["/usr/local/bin/uv", "tool", "upgrade", "hotfix-coder"]])

        marker = os.path.join(self.home_dir, "no-studio")
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("")
        called.clear()
        with mock.patch("hotfix_coder.onboarding.detect_install_method", return_value="uv"):
            with mock.patch("hotfix_coder.onboarding.shutil.which", return_value="/usr/local/bin/uv"):
                opted = onboarding.run_cli_update(
                    out=io.StringIO(),
                    run_cmd=fake_run,
                    current_version="0.14.2",
                    home_dir=self.home_dir,
                    user_home=self.user_home,
                )
        self.assertEqual(opted, 0)
        tool_python = onboarding.uv_tool_python(self.user_home)
        self.assertEqual(
            called,
            [
                ["/usr/local/bin/uv", "tool", "upgrade", "hotfix-coder"],
                ["/usr/local/bin/uv", "pip", "uninstall", "--python", tool_python, "hotfix-studio"],
            ],
        )
        self.assertTrue(os.path.isfile(marker))
        self.assertNotIn(os.path.expanduser("~"), tool_python)

    def test_importing_cli_does_not_import_studio(self):
        code = (
            "import sys\n"
            "for name in list(sys.modules):\n"
            "    if name == 'hotfix_studio' or name.startswith('hotfix_studio.'):\n"
            "        del sys.modules[name]\n"
            "import hotfix_coder.cli\n"
            "assert 'hotfix_studio' not in sys.modules\n"
            "print('lazy-ok')\n"
        )
        proc = subprocess_run([sys.executable, "-c", code])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("lazy-ok", proc.stdout)


def subprocess_run(cmd, env=None):
    """Run a short process and return the completed result. Used by the uninstall script tests."""
    import subprocess
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


if __name__ == "__main__":
    unittest.main()
