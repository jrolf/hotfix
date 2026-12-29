"""MCP stub protocol, loaded from the fixture file by path.

The test does not start the HTTP server, mount the app, or call a model.
"""

import importlib.util
import os
import unittest

from hotfix_coder.playtest.world import playtests_dir


def _load_stub():
    """Load the fixture stub as a module without starting it."""
    path = os.path.join(playtests_dir(), "fixtures", "mcp_stub", "stub.py")
    spec = importlib.util.spec_from_file_location("playtest_mcp_stub", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class McpStubTests(unittest.TestCase):
    def test_handle_rpc_echoes_id_lists_echo_and_returns_errors(self):
        """The stub echoes the request id, names echo, returns call text, and rejects unknown methods."""
        stub = _load_stub()
        listed = stub.handle_rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}})
        self.assertEqual(listed["id"], 7)
        names = [item["name"] for item in listed["result"]["tools"]]
        self.assertIn("echo", names)
        called = stub.handle_rpc({
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"text": "hello"}},
        })
        self.assertEqual(called["id"], 8)
        self.assertEqual(called["result"]["content"][0]["text"], "hello")
        unknown = stub.handle_rpc({"jsonrpc": "2.0", "id": 9, "method": "nope", "params": {}})
        self.assertEqual(unknown["error"]["code"], -32601)
        notice = stub.handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(notice)
        started = stub.handle_rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        })
        self.assertEqual(started["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", started["result"]["capabilities"])
