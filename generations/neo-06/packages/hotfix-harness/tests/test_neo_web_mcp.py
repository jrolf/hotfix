"""Web search, web fetch, and MCP servers, with every outside service faked."""

import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from unittest import mock

from hotfix_harness.session_factory import build_session
from hotfix_harness.sovereignty.redact import clear_redactions
from hotfix_harness.sovereignty.vault import clear_vault

from tests.neo_fixtures import make_workspace, remove_workspace


class _Response:
    """A minimal ``urlopen`` response."""

    status = 200

    def __init__(self, body):
        self.body = body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=None):
        return self.body


class _FakeMCP:
    """An MCP client double; an endpoint containing ``dead`` refuses the connection."""

    def __init__(self, endpoint, headers=None, env=None, timeout=10):
        if "dead" in str(endpoint):
            raise ConnectionError("Connection refused (fake)")

    def list_tools(self):
        return [{"name": "lookup_docs", "description": "Look up a page.", "inputSchema": {"type": "object", "properties": {}}}]

    def call_tool(self, name, arguments):
        return {"tool": name, "args": arguments}

    def close(self):
        pass


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({})
        self.home = tempfile.mkdtemp(prefix="neo-test-home-")
        clear_vault()
        clear_redactions()
        # Keys on the developer's machine must not leak into these tests.
        self.no_env = mock.patch.dict(os.environ, {"BRAVE_API_KEY": "", "JINA_API_KEY": "", "EXA_API_KEY": ""})
        self.no_env.start()
        self.session = build_session(self.root, {"profile": "interactive", "neo_profile": "neo-06"}, home_dir=self.home)
        self.addCleanup(self.session.close)

    def tearDown(self):
        self.no_env.stop()
        clear_redactions()
        remove_workspace(self.root)
        shutil.rmtree(self.home, ignore_errors=True)

    def _call(self, tool_name, **args):
        """Run one extra tool as the owner and return its outcome dict."""
        entries = self.session.extras["tools"]({"depth": 0, "capability": "write"}, "coder")
        entry = [item for item in entries if item["schema"]["function"]["name"] == tool_name][0]
        ctx = {"agent": {"depth": 0}, "cancel": None, "redact": self.session.extras["redact"]}
        return entry["run"](ctx, args)


class WebTests(_Base):
    def test_manifest_B4_missing_search_key_asks_in_the_masked_prompt(self):
        """Interactive chat with no key gets fetch guidance and does not suspend."""
        outcome = self._call("web_search", query="latest release")
        self.assertFalse(outcome.get("suspend"))
        self.assertFalse(self.session.memory.is_suspended())
        self.assertIn("web_fetch", outcome["text"])
        self.assertIn("Brave Search key", outcome["text"])
        self.assertIn("Settings, Keys", outcome["text"])

    def test_eval_missing_search_key_keeps_the_old_text(self):
        """Eval and headless sessions still get the missing-key text, not fetch guidance."""
        from hotfix_harness.tools.web import make_web_search_tool

        tool = make_web_search_tool({
            "config": {"profile": "eval"},
            "home_dir": self.home,
            "env": {},
            "cancel": None,
        })
        text = tool.fn(query="latest release")
        self.assertIn("MISSING_KEY", text)
        self.assertNotIn("web_fetch", text)

    def test_manifest_B5_fetch_reads_pages_in_parts_and_can_ask_for_a_fresh_copy(self):
        seen = []

        def _urlopen(request, timeout=None):
            seen.append(request)
            return _Response("Warning: This is a cached snapshot of the original page.\n" + "a" * 30000)

        with mock.patch.object(urllib.request, "urlopen", _urlopen):
            first = self._call("web_fetch", url="https://docs.example/page")["text"]
            self._call("web_fetch", url="https://docs.example/page", fresh=True, start=18000)

        self.assertIn("cached copy", first)
        self.assertIn("start=18000", first)
        self.assertIn("untrusted_external_content", first)
        self.assertTrue(seen[0].full_url.startswith("https://r.jina.ai/"))
        self.assertIsNone(seen[0].get_header("X-no-cache"))
        self.assertEqual(seen[1].get_header("X-no-cache"), "true")

    def test_manifest_B5_local_addresses_never_reach_an_outside_service(self):
        seen = []

        def _urlopen(request, timeout=None):
            seen.append(request.full_url)
            return _Response("local page")

        with mock.patch.object(urllib.request, "urlopen", _urlopen):
            self._call("web_fetch", url="http://127.0.0.1:9/status")

        self.assertEqual(seen, ["http://127.0.0.1:9/status"])


class McpTests(_Base):
    def setUp(self):
        super().setUp()
        self.session.mcp_manager.client_factory = _FakeMCP

    def test_manifest_B3_one_working_and_one_broken_server(self):
        added = json.loads(self._call("manage_mcp", action="add", name="docs", url="https://docs.example/mcp")["text"])
        self.assertTrue(added["written"])
        path = os.path.join(self.home, "mcp.json")
        with open(path, "rb") as handle:
            before = handle.read()

        broken = json.loads(self._call("manage_mcp", action="add", name="dead", url="https://dead.example/mcp")["text"])
        self.assertFalse(broken["written"])
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before)

        called = self._call("mcp_call", server="docs", tool="lookup_docs", arguments={"q": "install"})["text"]
        self.assertIn("untrusted_mcp_data", called)
        rows = json.loads(self._call("mcp_status")["text"])["servers"]
        self.assertEqual([row["name"] for row in rows], ["docs"])

    def test_manifest_B3_search_finds_a_connected_tool(self):
        """Searching a connected server returns the tool and its qualified name."""
        self._call("manage_mcp", action="add", name="docs", url="https://docs.example/mcp")
        found = json.loads(self._call("mcp_search_tools", query="lookup")["text"])
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["matches"][0]["tool"], "lookup_docs")
        self.assertEqual(found["matches"][0]["qualified_name"], "docs__lookup_docs")

    def test_a_missing_server_key_is_asked_for_and_the_add_then_finishes(self):
        asked = self._call(
            "manage_mcp",
            action="add",
            name="private",
            url="https://private.example/mcp",
            headers={"Authorization": "Bearer ${NEO_TEST_MCP_TOKEN}"},
        )
        self.assertTrue(asked["suspend"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "mcp.json")))
        note = self.session.extras["resume"]("tok-" + "a1" * 12)
        self.assertIn("verified and saved", note)
        with open(os.path.join(self.home, "mcp.json"), encoding="utf-8") as handle:
            self.assertIn("${NEO_TEST_MCP_TOKEN}", handle.read())

    def test_placeholders_in_stdio_arguments_are_expanded_but_shell_scripts_are_not(self):
        self.session.mcp_manager.register_entry({"name": "a", "command": "sh", "args": ["-c", "echo $HOME"]})
        with mock.patch.dict(os.environ, {"NEO_TEST_MCP_TOKEN": "value-123456789"}):
            self.session.mcp_manager.register_entry({"name": "b", "command": "srv", "args": ["--token=${NEO_TEST_MCP_TOKEN}"]})
        specs = self.session.mcp_manager._specs
        self.assertEqual(specs["a"]["args"][1], "echo $HOME")
        self.assertEqual(specs["b"]["args"], ["--token=value-123456789"])


if __name__ == "__main__":
    unittest.main()
