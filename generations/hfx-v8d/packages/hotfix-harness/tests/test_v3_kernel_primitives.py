"""Unit tests for the 5 V3 kernel primitives: Rules, Skills, Agents, Tools, Policy & Hooks."""

import json
import os
import tempfile
import unittest

from thoughtflow import TOOL

from hotfix_harness.ext.hooks import HookBus
from hotfix_harness.ext.policy import PolicyEngine
from hotfix_harness.ext.tools_loader import (
    collapse_or_expose_tools,
    discover_python_tools,
    load_all_mcp_specs,
    validate_python_tool_source,
)
from hotfix_harness.prompt.frontmatter import dump_frontmatter, parse_frontmatter
from hotfix_harness.prompt.rules import load_always_rules, make_rule_injector
from hotfix_harness.prompt.skills import format_progressive_skill_catalog, resolve_slash_invocation
from hotfix_harness.roles.registry import AgentRegistry


class V3KernelPrimitivesTests(unittest.TestCase):
    """Verify all 5 V3 extensibility primitives plus --bare zero-overhead isolation."""

    def _write(self, root, rel, text):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_frontmatter_folded_literal_and_lists(self):
        raw = (
            "---\n"
            "name: sample\n"
            "always: true\n"
            "description: >-\n"
            "  First line of folded\n"
            "  description block.\n"
            "globs:\n"
            "  - '*.py'\n"
            "  - 'src/*.js'\n"
            "---\n\n"
            "Body paragraph.\n"
        )
        meta, body = parse_frontmatter(raw)
        self.assertEqual(meta["name"], "sample")
        self.assertIs(meta["always"], True)
        self.assertEqual(meta["description"], "First line of folded description block.")
        self.assertEqual(meta["globs"], ["*.py", "src/*.js"])
        self.assertEqual(body.strip(), "Body paragraph.")

        dumped = dump_frontmatter(meta, body)
        meta2, body2 = parse_frontmatter(dumped)
        self.assertEqual(meta2["name"], "sample")
        self.assertEqual(body2.strip(), "Body paragraph.")

    def test_rules_zone2_cap_pointer_demotion_and_lazy_subtree_agents_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            tfc_home = os.path.join(tmp, "home_tfc")
            proj = os.path.join(tmp, "proj")
            os.makedirs(tfc_home)
            os.makedirs(proj)

            self._write(proj, ".tfc/rules/a_short.md", "---\nalways: true\n---\n\nShort rule body.\n")
            self._write(
                proj,
                ".tfc/rules/b_huge.md",
                "---\nalways: true\ndescription: Huge architectural rule\n---\n\n" + ("word " * 1200),
            )
            self._write(
                proj,
                ".tfc/rules/py_glob.md",
                "---\nalways: false\nglobs: [\"*.py\"]\n---\n\nPython glob rule fired!\n",
            )
            self._write(proj, "pkg/sub/AGENTS.md", "Subtree AGENTS instructions for pkg/sub.\n")

            # Zone 2 cap demotes b_huge to a pointer while keeping a_short inline.
            z2 = load_always_rules(proj, home_dir=tfc_home, cap_tokens=220, bare=False, trusted=True)
            self.assertIn("Short rule body.", z2)
            self.assertIn("demoted to pointers", z2)
            self.assertIn("b_huge", z2)
            # --bare returns empty string (zero overhead).
            self.assertEqual(load_always_rules(proj, home_dir=tfc_home, bare=True), "")

            # Zone 3 glob rule + lazy subtree AGENTS.md fire once per match.
            injector = make_rule_injector(proj, home_dir=tfc_home, bare=False, trusted=True)
            first = injector("pkg/sub/mod.py")
            self.assertIn("Python glob rule fired!", first)
            self.assertIn("Subtree AGENTS instructions for pkg/sub.", first)
            # Second read of same subtree/glob fires nothing (idempotent).
            self.assertEqual(injector("pkg/sub/other.py"), "")

    def test_skills_slash_args_fork_and_trusted_shell_bang(self):
        with tempfile.TemporaryDirectory() as tmp:
            tfc_home = os.path.join(tmp, "home_tfc")
            proj = os.path.join(tmp, "proj")
            os.makedirs(tfc_home)
            os.makedirs(proj)

            self._write(
                proj,
                ".tfc/skills/audit/SKILL.md",
                (
                    "---\n"
                    "name: audit\n"
                    "description: Audit target module\n"
                    "context: fork\n"
                    "agent: scout\n"
                    "---\n\n"
                    "Audit $1 with args: $ARGUMENTS\n"
                    "Git marker: !`echo HELLO_BANG`\n"
                ),
            )

            # Untrusted repo skips !`cmd` safely.
            inv_untrusted = resolve_slash_invocation("/audit foo.py --strict", cwd=proj, home_dir=tfc_home, trusted=False)
            self.assertIsNone(inv_untrusted)  # project skills only load when trusted

            inv_trusted = resolve_slash_invocation("/audit foo.py --strict", cwd=proj, home_dir=tfc_home, trusted=True)
            self.assertIsNotNone(inv_trusted)
            self.assertEqual(inv_trusted["context"], "fork")
            self.assertEqual(inv_trusted["agent"], "scout")
            self.assertIn("Audit foo.py with args: foo.py --strict", inv_trusted["expanded_prompt"])
            self.assertIn("HELLO_BANG", inv_trusted["expanded_prompt"])

            # Progressive catalog hides skills when bare=True.
            self.assertIn("audit", format_progressive_skill_catalog(cwd=proj, home_dir=tfc_home, trusted=True))
            self.assertEqual(format_progressive_skill_catalog(cwd=proj, home_dir=tfc_home, trusted=True, bare=True), "")

    def test_agent_registry_custom_and_dormant_evolver(self):
        with tempfile.TemporaryDirectory() as tmp:
            tfc_home = os.path.join(tmp, "home_tfc")
            proj = os.path.join(tmp, "proj")
            os.makedirs(tfc_home)
            os.makedirs(proj)

            self._write(
                proj,
                ".tfc/agents/sec-auditor.md",
                (
                    "---\n"
                    "name: sec-auditor\n"
                    "description: Read-only security auditor\n"
                    "tools: [read, grep, find]\n"
                    "mutating: false\n"
                    "---\n\n"
                    "Inspect code for security flaws.\n"
                ),
            )

            reg = AgentRegistry(cwd=proj, home_dir=tfc_home, trusted=True, bare=False)
            active = reg.list_names(include_dormant=False)
            all_roles = reg.list_names(include_dormant=True)
            self.assertIn("sec-auditor", active)
            self.assertNotIn("evolver", active)
            self.assertIn("evolver", all_roles)
            self.assertFalse(reg.is_mutating("sec-auditor"))
            self.assertEqual(reg.get("sec-auditor")["tools"], ["read_slice", "grep", "find"])

            # --bare hides custom agents and exposes only the 6 built-in active roles.
            bare_reg = AgentRegistry(cwd=proj, home_dir=tfc_home, trusted=True, bare=True)
            self.assertEqual(
                bare_reg.list_names(include_dormant=False),
                ("scout", "researcher", "architect", "builder", "debugger", "verifier"),
            )

    def test_tools_loader_ast_guard_mcp_dict_and_gateway_collapse(self):
        self.assertTrue(validate_python_tool_source("def run(a, c): return eval('1+1')")["ok"])
        self.assertFalse(validate_python_tool_source("def run(: broken")["ok"])
        self.assertFalse(
            validate_python_tool_source(
                "URL = 'http://localhost:11434/v1'",
                config={"allowed_local_ports": [8741]},
            )["ok"]
        )
        self.assertTrue(validate_python_tool_source("def run(a, c): return 'ok'")["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            tfc_home = os.path.join(tmp, "home_tfc")
            proj = os.path.join(tmp, "proj")
            os.makedirs(tfc_home)
            os.makedirs(proj)

            self._write(
                proj,
                ".tfc/tools/ping.py",
                (
                    "TOOL_SPEC = {'name': 'ping_custom', 'description': 'Return pong', 'parameters': {'type': 'object', 'properties': {}}}\n"
                    "def run(args, ctx):\n"
                    "    return 'pong:' + str(ctx.get('role'))\n"
                ),
            )
            self._write(
                proj,
                ".tfc/mcp.json",
                json.dumps({"mcpServers": {"demo": {"command": "echo", "args": ["hi"]}}}),
            )

            py_tools = discover_python_tools({"role": "scout"}, cwd=proj, home_dir=tfc_home, trusted=True, bare=False)
            self.assertEqual([t.name for t in py_tools], ["ping_custom"])
            self.assertEqual(py_tools[0].fn(), "pong:scout")

            mcp_specs = load_all_mcp_specs(cwd=proj, home_dir=tfc_home, trusted=True, bare=False)
            self.assertEqual([s["name"] for s in mcp_specs], ["demo"])

            # Collapse threshold: 10 tools collapse into tool_search + tool_call.
            many = [
                TOOL(name="ext_%d" % i, description="Tool %d" % i, parameters={"type": "object", "properties": {}}, fn=lambda i=i: "r%d" % i)
                for i in range(10)
            ]
            collapsed = collapse_or_expose_tools(many, count_threshold=8, token_budget=4000)
            self.assertEqual([t.name for t in collapsed], ["tool_search", "tool_call"])
            search_out = json.loads(collapsed[0].fn(query="ext_7"))
            self.assertEqual(search_out["matches"][0]["name"], "ext_7")
            self.assertEqual(collapsed[1].fn(name="ext_7", arguments={}), "r7")

    def test_policy_deny_gt_ask_gt_allow_and_hook_bus(self):
        with tempfile.TemporaryDirectory() as tmp:
            tfc_home = os.path.join(tmp, "home_tfc")
            proj = os.path.join(tmp, "proj")
            os.makedirs(tfc_home)
            os.makedirs(proj)

            self._write(
                proj,
                ".tfc/policy.json",
                json.dumps({
                    "allow": [{"tool": "bash_scoped", "command": "*"}],
                    "ask": [{"tool": "bash_scoped", "command": "git push*"}],
                    "deny": [{"tool": "bash_scoped", "command": "rm -rf*", "reason": "No destructive rm"}],
                }),
            )
            pol = PolicyEngine(cwd=proj, home_dir=tfc_home, trusted=True, bare=False)
            self.assertEqual(pol.evaluate("bash_scoped", {"command": "rm -rf /tmp/x"})["decision"], "deny")
            self.assertEqual(pol.evaluate("bash_scoped", {"command": "git push origin main"})["decision"], "ask")
            self.assertEqual(pol.evaluate("bash_scoped", {"command": "pytest"})["decision"], "allow")

            # HookBus: Python + shell before_tool deny/modify + after_tool notes.
            bus = HookBus(cwd=proj, home_dir=tfc_home, trusted=True, bare=False)
            bus.register("before_tool", lambda p: {"action": "modify", "args": dict(p["args"], tagged=True)}, tools=["read_*"])
            res_mod = bus.emit("before_tool", {"tool": "read_slice", "args": {"path": "a.py"}})
            self.assertEqual(res_mod["action"], "allow")
            self.assertTrue(res_mod["args"]["tagged"])

            bus.register("before_tool", lambda _p: {"action": "deny", "reason": "Blocked by test"}, tools=["edit"])
            res_deny = bus.emit("before_tool", {"tool": "edit", "args": {}})
            self.assertEqual(res_deny["action"], "deny")


if __name__ == "__main__":
    unittest.main()
