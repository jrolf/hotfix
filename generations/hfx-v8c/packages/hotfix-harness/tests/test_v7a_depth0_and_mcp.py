"""V7a S1 guards: Depth-0 lookups, the Streamable HTTP MCP client, verified adds, and Cursor import fidelity.

Every case here corresponds to something a person hit in the two V7a sessions:

- A question about an already-connected documentation server could not be answered in
  one turn, because Depth 0 held orchestration tools only and every lookup needed a
  specialist. The Depth-0 toolset is asserted directly, and the eval profile's tool list
  is asserted to be untouched so benchmark physics do not move.
- Adding a server by URL failed twice: first with ``HTTP 406`` because the client never
  offered ``text/event-stream``, then with ``Expecting value: line 1 column 1`` because
  an event-stream reply was parsed as one JSON document. The client below is exercised
  against an injectable transport, so both reply shapes are covered without a network.
- The failed add left a dead duplicate entry in ``mcp.json``. Adding is now
  verify-before-persist, and a duplicate URL is refused with the existing server named.
- Importing a Cursor config reported false missing secrets (``${env:VAR}``,
  ``${userHome}``), treated a ``$HOME`` inside ``sh -c`` as a secret, and registered the
  home path itself for redaction. Each is pinned here.
"""

import json
import os
import tempfile
import unittest

from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.ext.importer import _sanitize_mcp_config, discover_external_mcp_servers
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.sovereignty.secrets import get_secret
from hotfix_harness.tools.mcp_router import (
    StreamableHTTPMCPClient,
    extract_secret_placeholders,
    normalize_mcp_spec_entry,
)


class _FakeResponse:
    """Minimal stand-in for one ``urllib`` response object."""

    def __init__(self, status=200, headers=None, body=""):
        self.status = status
        self.code = status
        self.headers = dict(headers or {})
        self._body = body.encode("utf-8") if isinstance(body, str) else bytes(body or b"")

    def read(self):
        """Return the raw response body."""
        return self._body

    def close(self):
        """Match the urllib response interface; closing a fake is a no-op."""
        return None


class _ScriptedOpener:
    """Capture every request and answer it from a queue of prepared responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout):
        """Record ``request`` and return the next prepared response."""
        self.requests.append(request)
        if not self.responses:
            return _FakeResponse(status=202, body="")
        return self.responses.pop(0)


def _sse_event(payload, event_id=None):
    """Render one ``text/event-stream`` event block carrying ``payload`` as JSON."""
    lines = []
    if event_id is not None:
        lines.append("id: %s" % event_id)
    lines.append("event: message")
    lines.append("data: %s" % payload)
    lines.append("")
    return "\n".join(lines)


def _tools_list_body(request_id=2):
    """Return a ``tools/list`` result answering request id ``request_id``.

    The client numbers requests only: ``initialize`` takes id 1 and the initialized
    notification takes none, so ``tools/list`` is id 2. The default matches that, and the
    id is explicit here because matching the wrong id is exactly the parsing bug this
    client fixes.
    """
    return json.dumps({
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "tools": [{
                "name": "lookup_docs",
                "description": "Look up a documentation page.",
                "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
            }],
        },
    })


class _BodyReader:
    """File-like reader for an ``HTTPError`` body."""

    def __init__(self, payload):
        self._payload = payload

    def read(self):
        """Return the prepared body bytes."""
        return self._payload

    def close(self):
        """Match the file interface."""
        return None


class _FakeMCPClient:
    """Deterministic MCP client double for ``manage_mcp`` handshake tests.

    ``fail_prefix`` makes any endpoint containing it raise, which is how the failing
    handshake case is driven without opening a socket.
    """

    def __init__(self, endpoint_or_argv, headers=None, env=None, timeout=10, fail_prefix=None):
        self.endpoint = endpoint_or_argv
        self.tools = []
        if fail_prefix and fail_prefix in str(endpoint_or_argv):
            raise ConnectionError("Connection refused (fake)")

    def list_tools(self):
        """Return one tool so a successful handshake has something to report."""
        return [{
            "name": "lookup_docs",
            "description": "Look up a documentation page.",
            "inputSchema": {"type": "object", "properties": {}},
        }]

    def call_tool(self, name, arguments):
        """Return a fixed tool result."""
        return {"tool": name, "args": arguments}

    def close(self):
        """Match the client interface."""
        return None


def _fake_factory(fail_prefix=None):
    """Return a factory closure shaped like ``client_factory``."""

    def _factory(endpoint_or_argv, headers=None, env=None, timeout=10):
        return _FakeMCPClient(
            endpoint_or_argv,
            headers=headers,
            env=env,
            timeout=timeout,
            fail_prefix=fail_prefix,
        )

    return _factory


class DepthZeroLookupTests(unittest.TestCase):
    """The interactive Strategist answers single lookups itself; the eval profile does not move."""

    def _interactive_tools(self, cwd, home):
        """Build one interactive session and return it with its tools keyed by name."""
        session = StrategistSession(
            cwd=cwd,
            config=dict(INTERACTIVE_CONFIG),
            home_dir=home,
            llm_builder=lambda role=None, **kw: (None, {"model": "stub", "cost": {}}),
        )
        return session, {tool.name: tool for tool in session.build_strategist_tools()}

    def test_interactive_depth_zero_exposes_lookups_and_nothing_mutating(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            _session, tools = self._interactive_tools(cwd, home)

            for expected in ("repo_outline", "read_slice", "web_search", "web_fetch", "mcp_call"):
                self.assertIn(expected, tools)
            for forbidden in ("edit", "write", "bash_scoped", "grep", "find", "ls", "repo_map"):
                self.assertNotIn(forbidden, tools)

    def test_eval_profile_tool_list_is_unchanged(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = StrategistSession(
                cwd=cwd,
                config={"enable_fast_path": False},
                home_dir=home,
                llm_builder=lambda role=None, **kw: (None, {"model": "stub", "cost": {}}),
            )
            self.assertEqual(session.profile, "eval")
            names = [tool.name for tool in session.build_strategist_tools()]
            self.assertEqual(
                names,
                ["delegate_task", "update_work_graph", "inspect_artifact_meta", "ask_user", "propose_capability"],
            )

    def test_mcp_call_with_no_connected_server_explains_instead_of_raising(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            _session, tools = self._interactive_tools(cwd, home)
            output = tools["mcp_call"].fn(server="docs", tool="lookup_docs", arguments={})
            self.assertIn("no MCP servers are configured", output)
            self.assertNotIn("Traceback", output)

    def test_mcp_call_reaches_a_server_connected_after_tool_construction(self):
        """The lookup is resolved per call, so a server added later is visible immediately."""
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session, tools = self._interactive_tools(cwd, home)
            session.mcp_manager.client_factory = _fake_factory()
            session.mcp_manager.register_entry({"name": "docs", "url": "https://docs.example/mcp"})
            session.mcp_manager.connect_one("docs")

            output = tools["mcp_call"].fn(server="docs", tool="lookup_docs", arguments={"q": "install"})
            self.assertIn("<untrusted_mcp_data", output)
            self.assertIn("lookup_docs", output)


class StreamableClientTests(unittest.TestCase):
    """The stdlib client parses both reply shapes and speaks the session-id protocol."""

    def _handshake_responses(self, session_id=None, tools_body=None):
        """Return the two handshake responses plus the prepared ``tools/list`` reply."""
        headers = {"Content-Type": "application/json"}
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        initialize_body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})
        return [
            _FakeResponse(status=200, headers=headers, body=initialize_body),
            _FakeResponse(status=202, body=""),
            tools_body if tools_body is not None else _FakeResponse(
                status=200,
                headers={"Content-Type": "application/json"},
                body=_tools_list_body(),
            ),
        ]

    def test_parses_a_single_event_sse_tools_reply(self):
        sse_body = _sse_event(_tools_list_body())
        opener = _ScriptedOpener(self._handshake_responses(
            tools_body=_FakeResponse(
                status=200,
                headers={"Content-Type": "text/event-stream"},
                body=sse_body,
            ),
        ))
        client = StreamableHTTPMCPClient("https://docs.example/mcp", opener=opener)
        tools = client.list_tools()
        self.assertEqual([tool.name for tool in tools], ["lookup_docs"])

    def test_parses_the_matching_event_when_it_is_second(self):
        notification = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
        sse_body = "\n".join([
            ": keepalive",
            _sse_event(notification),
            _sse_event(_tools_list_body()),
        ])
        opener = _ScriptedOpener(self._handshake_responses(
            tools_body=_FakeResponse(
                status=200,
                headers={"Content-Type": "text/event-stream"},
                body=sse_body,
            ),
        ))
        client = StreamableHTTPMCPClient("https://docs.example/mcp", opener=opener)
        tools = client.list_tools()
        self.assertEqual([tool.name for tool in tools], ["lookup_docs"])

    def test_parses_a_plain_json_body(self):
        opener = _ScriptedOpener(self._handshake_responses())
        client = StreamableHTTPMCPClient("https://docs.example/mcp", opener=opener)
        tools = client.list_tools()
        self.assertEqual([tool.name for tool in tools], ["lookup_docs"])

    def test_treats_202_with_empty_body_as_an_acknowledged_notification(self):
        """The initialized notification answers 202 with no body and must not raise."""
        opener = _ScriptedOpener(self._handshake_responses())
        StreamableHTTPMCPClient("https://docs.example/mcp", opener=opener)
        # The constructor already sent initialize (200 JSON) and the notification (202).
        self.assertEqual(len(opener.requests), 2)
        notified = json.loads(opener.requests[1].data.decode("utf-8"))
        self.assertEqual(notified["method"], "notifications/initialized")
        self.assertNotIn("id", notified)

    def test_sends_the_dual_accept_header_and_preserves_user_headers(self):
        opener = _ScriptedOpener(self._handshake_responses())
        client = StreamableHTTPMCPClient(
            "https://docs.example/mcp",
            headers={"X-Tenant": "docs", "Accept": "application/json"},
            opener=opener,
        )
        client.list_tools()
        first = opener.requests[0]
        accept = first.get_header("Accept") or ""
        tokens = [token.strip() for token in accept.split(",")]
        self.assertIn("application/json", tokens)
        self.assertIn("text/event-stream", tokens)
        self.assertEqual(first.get_header("Content-type"), "application/json")
        self.assertEqual(first.get_header("X-tenant"), "docs")

    def test_echoes_the_session_id_on_every_later_request(self):
        opener = _ScriptedOpener(self._handshake_responses(session_id="sess-42"))
        client = StreamableHTTPMCPClient("https://docs.example/mcp", opener=opener)
        client.list_tools()
        # The first request establishes the session and cannot echo it; every later
        # request must, including the initialized notification and tools/list.
        self.assertIsNone(opener.requests[0].get_header("Mcp-session-id"))
        for request in opener.requests[1:]:
            self.assertEqual(request.get_header("Mcp-session-id"), "sess-42")

    def test_a_401_names_browser_sign_in_and_the_bridge(self):
        import urllib.error

        def _opener(request, timeout):
            raise urllib.error.HTTPError(
                request.full_url,
                401,
                "Unauthorized",
                {},
                _BodyReader(b'{"error": "login required"}'),
            )

        with self.assertRaises(Exception) as raised:
            StreamableHTTPMCPClient("https://docs.example/mcp", opener=_opener)
        message = str(raised.exception)
        self.assertIn("browser sign-in", message)
        self.assertIn("mcp-remote", message)
        self.assertIn("401", message)


class DelegationRefusalReasonCodeTests(unittest.TestCase):
    """A read-only-mode refusal says why and names the one action that clears it."""

    def test_read_only_mode_refusal_carries_a_machine_readable_reason_code(self):
        from hotfix_harness.roles.mmu_agent import extract_tool_error_code

        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = StrategistSession(
                cwd=cwd,
                config=dict(INTERACTIVE_CONFIG),
                home_dir=home,
                llm_builder=lambda role=None, **kw: (None, {"model": "stub", "cost": {}}),
            )
            session.set_mode("ask")
            tools = {tool.name: tool for tool in session.build_strategist_tools()}
            output = tools["delegate_task"].fn(assignments=[{
                "task_id": "T1",
                "role": "builder",
                "objective": "Change one constant.",
                "allowed_paths": ["app.py"],
            }])

            self.assertTrue(output.startswith("Error [MODE_READ_ONLY]:"), output)
            self.assertEqual(extract_tool_error_code(output), "MODE_READ_ONLY")
            # The sentence after the tag still tells the person what clears it.
            self.assertIn("Coder or Executor mode", output)
            self.assertIn("ask_user does not", output)


class ManageMcpVerifyBeforePersistTests(unittest.TestCase):
    """Adding a server verifies first, refuses duplicates, and never leaves a dead entry."""

    def _session(self, home, cwd, fail_prefix=None):
        """Build a minimal interactive session whose MCP factory is deterministic."""
        session = StrategistSession(
            cwd=cwd,
            config=dict(INTERACTIVE_CONFIG),
            home_dir=home,
            llm_builder=lambda role=None, **kw: (None, {"model": "stub", "cost": {}}),
        )
        session.mcp_manager.client_factory = _fake_factory(fail_prefix=fail_prefix)
        return session

    def _manage_tool(self, session):
        """Return the ``manage_mcp`` tool for ``session``."""
        return {tool.name: tool for tool in session.build_strategist_tools()}["manage_mcp"]

    def test_duplicate_url_is_refused_with_the_existing_server_named(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            session = self._session(home, cwd)
            manage = self._manage_tool(session)

            first = json.loads(manage.fn(action="add", name="docs", url="https://docs.example/mcp", scope="user"))
            self.assertTrue(first["ok"], first)
            self.assertTrue(first["written"], first)

            path = os.path.join(home, "mcp.json")
            with open(path, "rb") as handle:
                before = handle.read()
            second = json.loads(manage.fn(action="add", name="docs_again", url="https://docs.example/mcp/", scope="user"))
            with open(path, "rb") as handle:
                after = handle.read()

            self.assertTrue(second["duplicate"], second)
            self.assertEqual(second["server"], "docs")
            self.assertFalse(second["written"])
            self.assertEqual(before, after)

    def test_a_failing_handshake_leaves_mcp_json_byte_identical(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            session = self._session(home, cwd, fail_prefix="dead")
            manage = self._manage_tool(session)
            path = os.path.join(home, "mcp.json")

            # Case 1: the file does not exist yet and must not be created.
            result = json.loads(manage.fn(action="add", name="dead", url="https://dead.example/mcp", scope="user"))
            self.assertFalse(result["ok"], result)
            self.assertFalse(result["written"])
            self.assertFalse(os.path.exists(path))
            self.assertIn("nothing was written", result["message"])

            # Case 2: an existing file must come back byte for byte.
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"mcpServers": {"keep": {"url": "https://keep.example/mcp"}}}, handle, indent=2, sort_keys=True)
                handle.write("\n")
            with open(path, "rb") as handle:
                before = handle.read()
            again = json.loads(manage.fn(action="add", name="dead2", url="https://dead.example/mcp", scope="user"))
            self.assertFalse(again["ok"], again)
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), before)

    def test_save_disconnected_is_the_explicit_escape_hatch(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            session = self._session(home, cwd, fail_prefix="dead")
            manage = self._manage_tool(session)
            result = json.loads(manage.fn(
                action="add",
                name="offline",
                url="https://dead.example/mcp",
                scope="user",
                save_disconnected=True,
            ))
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["written"])
            with open(os.path.join(home, "mcp.json"), encoding="utf-8") as handle:
                doc = json.load(handle)
            self.assertIn("offline", doc["mcpServers"])

    def test_status_rows_show_transport_and_a_secret_redacted_target(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            session = self._session(home, cwd)
            manage = self._manage_tool(session)
            session.mcp_manager.register_entry({
                "name": "docs",
                "url": "https://docs.example/mcp?api_key=leaked-value-123",
            })
            session.mcp_manager.register_entry({
                "name": "local_tool",
                "command": "npx",
                "args": ["-y", "srv", "--api-key", "sk-live-abcdef123456"],
            })

            rows = json.loads(manage.fn(action="list"))["servers"]
            row = [item for item in rows if item["name"] == "docs"][0]
            self.assertEqual(row["transport"], "http")
            self.assertIn("docs.example", row["target"])
            self.assertNotIn("leaked-value-123", row["target"])

            local = [item for item in rows if item["name"] == "local_tool"][0]
            self.assertEqual(local["transport"], "stdio")
            self.assertIn("npx", local["target"])
            self.assertNotIn("sk-live-abcdef123456", local["target"])

    def test_status_target_never_prints_basic_auth_credentials(self):
        """A token in the URL userinfo is a secret even when it was never registered."""
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd:
            session = self._session(home, cwd)
            manage = self._manage_tool(session)
            session.mcp_manager.register_entry({
                "name": "private",
                "url": "https://user:sup3rs3cret@private.example/mcp",
            })
            rows = json.loads(manage.fn(action="list"))["servers"]
            row = [item for item in rows if item["name"] == "private"][0]
            self.assertIn("private.example", row["target"])
            self.assertNotIn("sup3rs3cret", row["target"])


class CursorImportFidelityTests(unittest.TestCase):
    """Imported Cursor configs keep their macros, lose their literals, and report no false gaps."""

    def test_env_macro_and_path_macros_are_expanded_before_secret_scanning(self):
        raw = json.dumps({
            "mcpServers": {
                "docs": {
                    "command": "${userHome}/.local/bin/docs-mcp",
                    "args": ["--root", "${workspaceFolder}"],
                    "env": {"DOCS_TOKEN": "${env:DOCS_TOKEN}"},
                    "url": "https://docs.example/mcp",
                    "headers": {"Authorization": "Bearer ${env:DOCS_TOKEN}"},
                },
            },
        })
        sanitized, warnings = _sanitize_mcp_config(raw, user_home="/fake/home", workspace_dir="/fake/ws")
        entry = sanitized["mcpServers"]["docs"]

        self.assertEqual(entry["command"], "/fake/home/.local/bin/docs-mcp")
        self.assertEqual(entry["args"], ["--root", "/fake/ws"])
        # The Cursor reference survives verbatim: it is a reference, not a literal.
        self.assertEqual(entry["env"]["DOCS_TOKEN"], "${env:DOCS_TOKEN}")
        self.assertEqual(entry["headers"]["Authorization"], "Bearer ${env:DOCS_TOKEN}")
        self.assertEqual(warnings, [])
        self.assertEqual(extract_secret_placeholders(entry), ["DOCS_TOKEN"])

    def test_user_home_and_workspace_folder_are_not_reported_missing(self):
        entry = {
            "command": "${userHome}/bin/srv",
            "args": ["${workspaceFolder}/data"],
            "env": {"HOME_DIR": "${userHome}"},
        }
        self.assertEqual(extract_secret_placeholders(entry), [])
        spec = normalize_mcp_spec_entry("srv", entry, user_home="/fake/home", workspace_dir="/fake/ws")
        self.assertEqual(spec["missing_secrets"], [])
        self.assertEqual(spec["command"], "/fake/home/bin/srv")

    def test_bare_home_inside_an_inline_shell_script_is_not_a_missing_secret(self):
        entry = {"command": "sh", "args": ["-c", "exec ${userHome}/bin/srv --port $PORT"]}
        found = extract_secret_placeholders(entry)
        self.assertNotIn("HOME", found)
        self.assertNotIn("PORT", found)

    def test_cursor_import_is_deduplicated_by_real_path(self):
        with tempfile.TemporaryDirectory() as home:
            cursor_dir = os.path.join(home, ".cursor")
            os.makedirs(cursor_dir, exist_ok=True)
            with open(os.path.join(cursor_dir, "mcp.json"), "w", encoding="utf-8") as handle:
                json.dump({"mcpServers": {"docs": {"url": "https://docs.example/mcp"}}}, handle)

            # cwd == home makes the same file a user candidate and a project candidate.
            found = discover_external_mcp_servers(
                cwd=home,
                user_home=home,
                hotfix_home_dir=os.path.join(home, ".hotfix"),
            )
            self.assertEqual([server["name"] for server in found["servers"]], ["docs"])

    def test_literal_header_tokens_are_scrubbed_and_placeholders_survive(self):
        raw = json.dumps({
            "mcpServers": {
                "docs": {
                    "url": "https://docs.example/mcp",
                    "headers": {
                        "Authorization": "Bearer sk-live-abcdef1234567890",
                        "X-Reference": "${env:DOCS_TOKEN}",
                        "X-Static": "public",
                    },
                },
            },
        })
        sanitized, warnings = _sanitize_mcp_config(raw, user_home="/fake/home", workspace_dir="/fake/ws")
        headers = sanitized["mcpServers"]["docs"]["headers"]
        self.assertEqual(headers["Authorization"], "${Authorization}")
        self.assertEqual(headers["X-Reference"], "${env:DOCS_TOKEN}")
        self.assertEqual(headers["X-Static"], "public")
        self.assertTrue(any("Authorization" in warning for warning in warnings))

    def test_get_secret_refuses_ordinary_os_variables(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": "/Users/somebody", "PATH": "/usr/bin:/bin", "SHELL": "/bin/zsh"}
            for name in ("HOME", "PATH", "SHELL", "USER", "TMPDIR"):
                self.assertEqual(get_secret(name, env=env, home_dir=home, check_keychain=False), "", name)

    def test_a_real_secret_reference_still_resolves(self):
        with tempfile.TemporaryDirectory() as home:
            from hotfix_harness.sovereignty.secrets import set_secret

            set_secret("DOCS_TOKEN", "tok-abcdef123456", home_dir=home)
            entry = {"url": "https://docs.example/mcp", "headers": {"Authorization": "Bearer ${env:DOCS_TOKEN}"}}
            spec = normalize_mcp_spec_entry("docs", entry, home_dir=home)
            self.assertEqual(spec["missing_secrets"], [])
            self.assertEqual(spec["headers"]["Authorization"], "Bearer tok-abcdef123456")


if __name__ == "__main__":
    unittest.main()
