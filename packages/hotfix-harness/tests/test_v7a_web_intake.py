"""V7a web intake guards: Brave search, Jina fetch, and the masked-key path.

The failed sessions showed two distinct defects here: search fell through to an
endpoint that returns no organic results, so a real query came back empty with
no explanation, and fetch stringified a response envelope, so a page arrived as
a dictionary dump. These tests pin the behaviour that replaces both, plus the
parts that make a missing key recoverable instead of silent.
"""

import json
import os
import tempfile
import unittest
import urllib.request
from unittest import mock

from hotfix_harness.sovereignty.credentials import web_stack_readiness
from hotfix_harness.sovereignty.secrets import set_secret
from hotfix_harness.tools.web import (
    _body_from_fetch_result,
    _is_private_host,
    _search_results_from,
    _status_from_fetch_result,
    make_web_fetch_tool,
    make_web_search_tool,
    pick_search_provider,
    render_search_results,
)


def _runtime_ctx(home_dir, **extra):
    """Build the minimal runtime context the web tools read."""
    ctx = {
        "cwd": "/tmp",
        "config": {},
        "artifact_store": None,
        "calibrator": None,
        "cancel": None,
        "home_dir": home_dir,
        "env": {},
    }
    ctx.update(extra)
    return ctx


class SearchProviderTests(unittest.TestCase):
    def test_no_key_reports_none_instead_of_a_dead_engine(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(pick_search_provider(home_dir=home, env={})["provider"], "none")

    def test_brave_wins_then_exa_then_google(self):
        with tempfile.TemporaryDirectory() as home:
            set_secret("EXA_API_KEY", "exa-value", home_dir=home)
            self.assertEqual(pick_search_provider(home_dir=home, env={})["provider"], "exa")
            set_secret("GOOGLE_SEARCH_API_KEY", "g-value", home_dir=home)
            set_secret("GOOGLE_SEARCH_CX", "g-cx", home_dir=home)
            self.assertEqual(pick_search_provider(home_dir=home, env={})["provider"], "exa")
            set_secret("BRAVE_API_KEY", "brave-value", home_dir=home)
            self.assertEqual(pick_search_provider(home_dir=home, env={})["provider"], "brave")


class SearchRenderTests(unittest.TestCase):
    def test_rows_normalize_and_inline_markup_is_removed(self):
        payload = {
            "provider": "brave",
            "results": [
                {"title": "Memory <strong>Is Not</strong> Storage", "url": "https://x.test/a", "description": "memory <strong>is</strong> not storage"},
                {"title": "No url row", "url": "", "description": ""},
                "not a dict",
            ],
        }
        rows = _search_results_from(payload)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Memory Is Not Storage")
        self.assertEqual(rows[0]["snippet"], "memory is not storage")

    def test_render_is_a_numbered_list_with_urls(self):
        rows = [
            {"title": "First", "url": "https://a.test", "snippet": "alpha"},
            {"title": "Second", "url": "https://b.test", "snippet": ""},
        ]
        rendered = render_search_results("alpha", "brave", rows)
        self.assertIn("1. First", rendered)
        self.assertIn("https://a.test", rendered)
        self.assertIn("2. Second", rendered)
        self.assertNotIn("{", rendered)

    def test_search_without_a_key_offers_a_masked_prompt(self):
        """With a suspension function the turn asks for the key instead of failing."""
        with tempfile.TemporaryDirectory() as home:
            calls = []

            def suspend(question, choices=None, extra=None):
                calls.append({"question": question, "extra": extra})

            tool = make_web_search_tool(_runtime_ctx(home, suspend_fn=suspend))
            output = tool.fn(query="rolfsen.ai")

        self.assertIn("suspended", output.lower())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["extra"]["kind"], "secret_input")
        self.assertEqual(calls[0]["extra"]["secret_name"], "BRAVE_API_KEY")

    def test_search_without_a_key_or_suspension_names_the_key(self):
        with tempfile.TemporaryDirectory() as home:
            tool = make_web_search_tool(_runtime_ctx(home))
            output = tool.fn(query="rolfsen.ai")

        self.assertIn("MISSING_KEY: BRAVE_API_KEY", output)
        self.assertIn("did not run", output)


class FetchTests(unittest.TestCase):
    def test_envelope_body_is_extracted_not_stringified(self):
        envelope = {"status_code": 200, "data": "<html><body><p>Hello</p></body></html>", "headers": {"a": "b"}}
        self.assertEqual(_body_from_fetch_result(envelope), "<html><body><p>Hello</p></body></html>")
        self.assertEqual(_status_from_fetch_result(envelope), 200)

    def test_private_hosts_skip_the_public_reader(self):
        for host in ("localhost", "127.0.0.1", "10.0.0.5", "192.168.1.4", "172.20.3.1", "printer.local", "wiki.internal"):
            self.assertTrue(_is_private_host(host), host)
        for host in ("www.rolfsen.ai", "github.com", "172.32.0.1"):
            self.assertFalse(_is_private_host(host), host)

    def test_fetch_uses_the_reader_and_labels_the_source(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            body = "# Title\n\nMarkdown Content:\nHello."

            class _Response:
                status = 200

                def read(self, _limit=None):
                    return body.encode("utf-8")

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            return _Response()

        with tempfile.TemporaryDirectory() as home:
            tool = make_web_fetch_tool(_runtime_ctx(home))
            with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
                output = tool.fn(url="https://www.rolfsen.ai/")

        self.assertTrue(captured["url"].startswith("https://r.jina.ai/https://www.rolfsen.ai/"))
        self.assertIn("untrusted_external_content source=\"jina:", output)
        self.assertIn("Markdown Content", output)

    def test_fetch_sends_the_jina_key_when_registered(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}

            class _Response:
                status = 200

                def read(self, _limit=None):
                    return b"body"

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            return _Response()

        with tempfile.TemporaryDirectory() as home:
            set_secret("JINA_API_KEY", "jina-value", home_dir=home)
            tool = make_web_fetch_tool(_runtime_ctx(home))
            with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
                tool.fn(url="https://example.test/page")

        self.assertEqual(captured["headers"].get("authorization"), "Bearer jina-value")

    def test_fetch_falls_back_to_a_direct_read_of_the_envelope_body(self):
        """When the reader is unreachable, the direct fetch supplies the body, cleaned of markup."""
        with tempfile.TemporaryDirectory() as home:
            tool = make_web_fetch_tool(_runtime_ctx(home))
            direct_body = "<html><body><p>Direct body</p></body></html>"
            with mock.patch("hotfix_harness.tools.web._fetch_direct", return_value=(direct_body, "")):
                with mock.patch("hotfix_harness.tools.web._fetch_via_jina", return_value=("", "reader down")):
                    output = tool.fn(url="https://example.test/page")

        self.assertIn("Direct body", output)
        self.assertNotIn("<p>", output)
        self.assertNotIn("{'status_code'", output)


class ReadinessTests(unittest.TestCase):
    def test_readiness_sentence_names_the_pair(self):
        with tempfile.TemporaryDirectory() as home:
            set_secret("BRAVE_API_KEY", "brave-value", home_dir=home)
            ready = web_stack_readiness(home_dir=home, env={})
        self.assertEqual(ready["search"], "brave")
        self.assertEqual(ready["fetch"], "jina-keyless")
        self.assertIn("search via brave", ready["line"])

    def test_readiness_says_what_to_add_when_search_is_missing(self):
        with tempfile.TemporaryDirectory() as home:
            ready = web_stack_readiness(home_dir=home, env={})
        self.assertEqual(ready["search"], "none")
        self.assertIn("BRAVE_API_KEY", ready["line"])


if __name__ == "__main__":
    unittest.main()
