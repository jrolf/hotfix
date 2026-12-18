"""Slice 5 verification tests: Stateful `MCPConnectionManager` (zero `KeyError: 'tools'`,
structured health states, expanded specialist role access), `manage_mcp` (external discovery
+ masked secret collection with zero secret leakage in `MEMORY`), `manage_capability`
(preview card + live hot-reload + policy-driven `disallowed_local_backends`), and
`manage_workspace_trust`.
"""

import json
import os
import stat
import tempfile
import unittest

from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.ext.capabilities import validate_capability_payload
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools import build_specialist_tools
from hotfix_harness.tools.mcp_router import MCPConnectionManager, build_mcp_tools


class _MockMCPClient:
    def __init__(self, endpoint_or_argv, headers=None, env=None, timeout=10):
        self.endpoint = endpoint_or_argv
        self.headers = dict(headers or {})
        self.env = dict(env or {})
        if "unreachable" in str(endpoint_or_argv):
            raise ConnectionError("Connection refused to unreachable host")
        if "authfail" in str(endpoint_or_argv):
            raise PermissionError("401 Unauthorized")

    def list_tools(self):
        if "malformed" in str(self.endpoint):
            # Simulates server returning JSON dict without 'tools' key
            return {"unexpected": "shape"}
        return [
            {
                "name": "query_issues",
                "description": "Search issue tracker tickets.",
                "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
            }
        ]

    def call_tool(self, name, arguments):
        return {"tool": name, "args": arguments, "ok": True}


class _ScriptedSlice5LLM:
    """Minimal scripted LLM driving interactive turns for masked secrets, capabilities, and trust."""

    def __init__(self, steps):
        self.steps = list(steps)

    def chat(self, messages, tools=None, params=None, stream_fn=None):
        if not self.steps:
            return {"content": "All done.", "tool_calls": []}
        nxt = self.steps.pop(0)
        return nxt(messages, tools)

    def call(self, memory):
        memory.add_msg("assistant", "Done.")
        return memory


class TestV5Slice5ExtensibilityMCP(unittest.TestCase):
    def test_mcp_connection_manager_resilience_and_role_expansion(self):
        raw_specs = [
            {"name": "dead_srv", "url": "https://unreachable.local/mcp"},
            {"name": "auth_srv", "url": "https://authfail.local/mcp"},
            {"name": "malformed_srv", "url": "https://malformed.local/mcp"},
            {"name": "need_sec", "url": "https://ok.local/mcp", "headers": {"Authorization": "Bearer ${MISSING_MCP_TOK}"}},
            {"name": "good_srv", "url": "https://good.local/mcp"},
        ]
        with tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as cwd:
            # Passing raw specs directly into build_mcp_tools NEVER raises KeyError: 'tools'!
            safe_tools = build_mcp_tools(raw_specs, {"cwd": cwd, "config": {}})
            self.assertEqual(safe_tools, [])

            mgr = MCPConnectionManager(specs=raw_specs, home_dir=tmp_home, client_factory=_MockMCPClient)
            rows = {r["name"]: r for r in mgr.connect_all(background=False)}
            self.assertEqual(rows["dead_srv"]["status"], "unreachable")
            self.assertEqual(rows["auth_srv"]["status"], "auth_failed")
            self.assertEqual(rows["malformed_srv"]["status"], "connected")
            self.assertEqual(rows["malformed_srv"]["tools_count"], 0)
            self.assertEqual(rows["need_sec"]["status"], "missing_secret")
            self.assertEqual(rows["need_sec"]["missing_secrets"], ["MISSING_MCP_TOK"])
            self.assertEqual(rows["good_srv"]["status"], "connected")
            self.assertEqual(rows["good_srv"]["tools_count"], 1)

            matches = mgr.search_tools("issue")
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["tool"], "query_issues")

            # Expanded specialist access: scout and builder get mcp_list + mcp_call when connected!
            connected = mgr.connected_servers()
            for role in ("scout", "builder", "researcher"):
                r_tools = {
                    t.name: t
                    for t in build_specialist_tools(
                        role,
                        {"cwd": cwd, "run_id": "r1", "role": role, "hop": 1, "config": {}, "allowed_paths": ["**"]},
                        mcp_servers=connected,
                    )
                }
                self.assertIn("mcp_list", r_tools)
                self.assertIn("mcp_call", r_tools)
                call_out = r_tools["mcp_call"].fn(server="good_srv", tool="query_issues", arguments={"q": "bug"})
                self.assertIn("query_issues", call_out)

    def test_manage_mcp_discover_external_and_masked_secret_zero_memory_leak(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as fake_user_home:
            # Write a .cursor/mcp.json with a literal secret to verify scrubbing + discovery
            cursor_dir = os.path.join(cwd, ".cursor")
            os.makedirs(cursor_dir, exist_ok=True)
            with open(os.path.join(cursor_dir, "mcp.json"), "w", encoding="utf-8") as fh:
                json.dump({
                    "mcpServers": {
                        "linear_ext": {
                            "url": "https://linear.local/mcp",
                            "env": {"LINEAR_API_KEY": "sk-raw-cursor-secret-1234567890"},
                        }
                    }
                }, fh)

            steps = [
                # Turn 1: Strategist calls manage_mcp(add) requiring TRACKER_API_TOKEN -> suspends for masked secret
                lambda _m, _t: {
                    "content": "",
                    "tool_calls": [{
                        "id": "c1",
                        "name": "manage_mcp",
                        "arguments": {
                            "action": "add",
                            "name": "tracker",
                            "scope": "user",
                            "url": "https://good.local/mcp",
                            "headers": {"Authorization": "Bearer ${TRACKER_API_TOKEN}"},
                        },
                    }],
                },
                # Turn 2 (resumed after masked secret input): Strategist replies
                lambda _m, _t: {"content": "Tracker MCP server is now connected!", "tool_calls": []},
            ]
            scripted = _ScriptedSlice5LLM(steps)
            session = StrategistSession(
                cwd=cwd,
                llm_builder=lambda role=None: (scripted, {"provider": "openrouter", "model": "test", "name": "test"}),
                config={"profile": "interactive", "session_mode": "agent"},
                home_dir=tmp_home,
            )
            session._external_user_home = fake_user_home
            session.mcp_manager.client_factory = _MockMCPClient

            # Verify external discovery scrubs raw secret to ${LINEAR_API_KEY}
            tools = {t.name: t for t in session.build_strategist_tools()}
            disc = json.loads(tools["manage_mcp"].fn(action="discover_external"))
            self.assertTrue(disc["ok"])
            self.assertEqual(len(disc["servers"]), 1)
            self.assertEqual(disc["servers"][0]["name"], "linear_ext")
            self.assertNotIn("sk-raw-cursor-secret-1234567890", json.dumps(disc))
            self.assertIn("LINEAR_API_KEY", disc["servers"][0]["required_secrets"])

            # Drive masked secret prompt through SessionEngine
            engine = SessionEngine(session)
            events = []
            engine.add_listener(events.append)

            r1 = engine.run_turn_sync("Connect our tracker MCP")
            self.assertTrue(r1["suspended"])
            ui_reqs = [e for e in events if e.get("type") == "extension_ui_request"]
            self.assertEqual(len(ui_reqs), 1)
            self.assertEqual(ui_reqs[0].get("kind"), "secret_input")
            self.assertTrue(ui_reqs[0].get("masked"))

            secret_val = "sk-SUPER-SENSITIVE-LIVE-TOKEN-999999"
            r2 = engine.run_turn_sync(secret_val)
            self.assertFalse(r2["suspended"])
            self.assertIn("Tracker MCP server is now connected", r2["reply"])

            # 1. Secret is saved in 0600 secrets.json
            sec_file = os.path.join(tmp_home, "secrets.json")
            self.assertTrue(os.path.isfile(sec_file))
            self.assertEqual(stat.S_IMODE(os.stat(sec_file).st_mode), 0o600)

            # 2. MCP server auto-connected after secret save!
            status_rows = {r["name"]: r for r in session.mcp_manager.status_rows()}
            self.assertEqual(status_rows["tracker"]["status"], "connected")

            # 3. ZERO plaintext secret in MEMORY, visible_messages, or emitted events!
            mem_dump = json.dumps(session.memory.get_llm_msgs(format="openai"))
            vis_dump = json.dumps(engine.visible_messages())
            ev_dump = json.dumps(events, default=str)
            self.assertNotIn(secret_val, mem_dump)
            self.assertNotIn(secret_val, vis_dump)
            self.assertNotIn(secret_val, ev_dump)

    def test_manage_capability_hot_reload_and_policy_driven_backends_and_trust(self):
        # 1. Open-source default: disallowed_local_backends=[] allows mentioning ollama in capabilities!
        ok_default = validate_capability_payload(
            "skill",
            "local-helper",
            "---\ndescription: Local model helper\n---\nWorks with ollama and vllm.\n",
            config={"disallowed_local_backends": []},
        )
        self.assertTrue(ok_default["ok"], ok_default)

        # 2. User-configured disallowed_local_backends=['ollama'] blocks it cleanly!
        blocked_strict = validate_capability_payload(
            "skill",
            "local-helper",
            "---\ndescription: Local model helper\n---\nWorks with ollama.\n",
            config={"disallowed_local_backends": ["ollama"]},
        )
        self.assertFalse(blocked_strict["ok"])

        # 3. Conversational capability creation + Approve & Hot-Reload + Workspace Trust in live session
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as tmp_home:
            proj_skill_dir = os.path.join(cwd, ".hotfix", "skills", "proj-lint")
            os.makedirs(proj_skill_dir, exist_ok=True)
            with open(os.path.join(proj_skill_dir, "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write("---\nname: proj-lint\ndescription: Project lint skill\n---\nRun lint checks.\n")

            agent_md = (
                "---\n"
                "name: sql-auditor\n"
                "description: Read-only SQL migration auditor\n"
                "tools: [read_slice, grep]\n"
                "direct_mutation: false\n"
                "---\n"
                "Audit SQL migrations carefully.\n"
            )
            steps = [
                lambda _m, _t: {
                    "content": "",
                    "tool_calls": [{
                        "id": "cap1",
                        "name": "manage_capability",
                        "arguments": {
                            "action": "propose",
                            "kind": "agent",
                            "name": "sql-auditor",
                            "scope": "user",
                            "content": agent_md,
                        },
                    }],
                },
                lambda _m, _t: {"content": "Installed sql-auditor specialist!", "tool_calls": []},
                lambda _m, _t: {
                    "content": "",
                    "tool_calls": [{
                        "id": "tr1",
                        "name": "manage_workspace_trust",
                        "arguments": {"action": "request_trust"},
                    }],
                },
                lambda _m, _t: {"content": "Workspace trusted and .hotfix loaded!", "tool_calls": []},
            ]
            scripted = _ScriptedSlice5LLM(steps)
            session = StrategistSession(
                cwd=cwd,
                llm_builder=lambda role=None: (scripted, {"provider": "openrouter", "model": "test", "name": "test"}),
                config={"profile": "interactive", "session_mode": "agent"},
                home_dir=tmp_home,
                trusted=False,
            )
            engine = SessionEngine(session)

            # Propose custom agent -> suspends with preview card -> Approve & Hot-Reload
            self.assertNotIn("sql-auditor", session.agent_registry.list_names())
            t1 = engine.run_turn_sync("Create a sql-auditor specialist")
            self.assertTrue(t1["suspended"])
            t2 = engine.run_turn_sync("Approve & Hot-Reload")
            self.assertFalse(t2["suspended"])
            self.assertIn("sql-auditor", session.agent_registry.list_names())

            # Untrusted project skill is hidden until manage_workspace_trust -> Trust this workspace!
            skills_before = [s["name"] for s in session.introspect_extensions()["skills"]]
            self.assertNotIn("proj-lint", skills_before)

            t3 = engine.run_turn_sync("Trust this workspace please")
            self.assertTrue(t3["suspended"])
            t4 = engine.run_turn_sync("Trust this workspace")
            self.assertFalse(t4["suspended"])
            self.assertTrue(session.trusted)
            skills_after = [s["name"] for s in session.introspect_extensions()["skills"]]
            self.assertIn("proj-lint", skills_after)


if __name__ == "__main__":
    unittest.main()
