"""Unit tests for V3 Portable Team Constitution (``team.json``): extends, hermetic isolation, round-trip, CLI, and RPC."""

import io
import json
import os
import tempfile
import unittest

from hotfix_harness.__main__ import main as tfc_main
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.rpc.rpc_server import StudioRPCServer
from hotfix_harness.team import (
    TEAM_SCHEMA_VERSION,
    build_default_team_config,
    diff_team_configs,
    export_team_config,
    resolve_team_config,
    validate_team_config,
)


class _StubTeamLLM:
    """Deterministic LLM stub capturing Zone 1 system prompts per specialist call."""

    service = "openai"
    model = "z-ai/glm-5.3"

    def __init__(self):
        self.seen_system_prompts = []

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None):
        sys_txt = ""
        for m in messages or []:
            if m.get("role") == "system":
                sys_txt = str(m.get("content") or "")
                break
        self.seen_system_prompts.append(sys_txt)
        return {
            "role": "assistant",
            "content": (
                "Custom analyst report complete.\n\n"
                "{\"status\": \"completed\", \"summary\": \"Custom analyst report complete.\", "
                "\"artifacts_written\": [], \"evidence\": [], \"locked_micro_decisions\": [], "
                "\"uncertainties\": [], \"recommended_next\": \"\"}"
            ),
            "tool_calls": [],
            "usage": {"prompt_tokens": 100, "completion_tokens": 40},
        }


class V3PortableTeamConfigTests(unittest.TestCase):
    """Verify portable team.json compilation, extends, hermetic isolation, custom teams, CLI, and RPC."""

    def _write(self, root, rel, text):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_default_team_validation_and_policy_rejection(self):
        default_team = build_default_team_config()
        self.assertEqual(default_team["schema_version"], TEAM_SCHEMA_VERSION)
        self.assertIn("strategist", default_team["orchestrator"]["name"])
        self.assertTrue(default_team["orchestrator"]["system_prompt"])
        for role in ("scout", "researcher", "architect", "builder", "debugger", "verifier", "evolver"):
            self.assertIn(role, default_team["agents"])
        self.assertTrue(validate_team_config(default_team)["ok"])

        # Open-source default allows local Ollama; strict policy rejects it.
        local_team = build_default_team_config()
        local_team["runtime"]["default_provider"] = "ollama"
        self.assertTrue(validate_team_config(local_team)["ok"])

        from hotfix_harness.config import STRICT_AI_SERVER_POLICY

        res_bad = validate_team_config(local_team, policy_config=STRICT_AI_SERVER_POLICY)
        self.assertFalse(res_bad["ok"])
        self.assertTrue(any("banned" in e.lower() for e in res_bad["errors"]))

    def test_extends_fallback_null_deletion_and_cycle_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_path = self._write(
                tmp,
                "base.json",
                json.dumps({
                    "schema_version": 1,
                    "id": "research-base",
                    "version": "1.0.0",
                    "extends": "builtin:default",
                    "agents": {
                        "builder": None,
                        "debugger": None,
                        "verifier": None,
                        "analyst": {
                            "description": "Deep research analyst",
                            "system_prompt": "You are the Research Analyst.",
                            "tools": ["read", "grep", "find"],
                            "mutating": False,
                        },
                    },
                    "orchestrator": {
                        "routing": {
                            "readonly_role": "analyst",
                            "mutating_role": None,
                            "verifier_role": None,
                            "repair_role": None,
                        }
                    },
                }),
            )
            child_path = self._write(
                tmp,
                "child.json",
                json.dumps({
                    "schema_version": 1,
                    "id": "research-v2",
                    "version": "2.0.0",
                    "extends": "./base.json",
                    "runtime": {"per_agent_context_cap_tokens": 32000},
                }),
            )

            resolved = resolve_team_config(team_path=child_path)
            self.assertEqual(resolved["id"], "research-v2")
            self.assertEqual(resolved["runtime"]["per_agent_context_cap_tokens"], 32000)
            self.assertIn("analyst", resolved["agents"])
            self.assertNotIn("builder", resolved["agents"])
            self.assertEqual(resolved["orchestrator"]["routing"]["readonly_role"], "analyst")

            # Cycle detection
            cyc_a = os.path.join(tmp, "cyc_a.json")
            cyc_b = os.path.join(tmp, "cyc_b.json")
            self._write(tmp, "cyc_a.json", json.dumps({"schema_version": 1, "extends": "./cyc_b.json"}))
            self._write(tmp, "cyc_b.json", json.dumps({"schema_version": 1, "extends": "./cyc_a.json"}))
            with self.assertRaises(ValueError):
                resolve_team_config(team_path=cyc_a)

    def test_hermetic_isolation_vs_overlay_and_non_coding_team_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = os.path.join(tmp, "tfc_home")
            proj = os.path.join(tmp, "proj")
            os.makedirs(fake_home)
            os.makedirs(proj)

            # Ambient project .tfc/ extensions that MUST be ignored in hermetic mode.
            self._write(
                proj,
                ".tfc/agents/ambient-agent.md",
                "---\nname: ambient-agent\ndescription: Ambient\ntools: [read]\nmutating: false\n---\n\nAmbient.\n",
            )
            self._write(proj, ".tfc/rules/ambient.md", "---\nalways: true\n---\n\nAMBIENT_RULE_MARKER\n")
            self._write(proj, ".tfc/policy.json", json.dumps({"deny": [{"tool": "read_slice", "reason": "Ambient deny"}]}))

            custom_team = resolve_team_config(
                team_dict={
                    "schema_version": 1,
                    "id": "research-hermetic",
                    "version": "1.2.0",
                    "extends": "builtin:default",
                    "orchestrator": {
                        "system_prompt": "CUSTOM_RESEARCH_ORCHESTRATOR_PROMPT",
                        "routing": {
                            "enable_fast_path": True,
                            "readonly_role": "analyst",
                            "mutating_role": None,
                            "verifier_role": None,
                            "repair_role": None,
                        },
                    },
                    "agents": {
                        "builder": None,
                        "debugger": None,
                        "verifier": None,
                        "analyst": {
                            "description": "Read-only research analyst",
                            "system_prompt": "CUSTOM_ANALYST_SYSTEM_PROMPT_TOKEN",
                            "seed_skill": "CUSTOM_ANALYST_SEED_SKILL",
                            "tools": ["read_slice", "grep", "find"],
                            "mutating": False,
                        },
                    },
                    "rules": [{"name": "team-rule", "always": True, "body": "INLINE_TEAM_RULE_TOKEN"}],
                }
            )

            stub_llm = _StubTeamLLM()
            sess_hermetic = StrategistSession(
                cwd=proj,
                llm_builder=lambda role=None: (stub_llm, {"provider": "openrouter", "model": "z-ai/glm-5.3"}),
                home_dir=fake_home,
                trusted=True,
                team_config=custom_team,
                hermetic_team=True,
            )

            # Hermetic mode: ambient agent/rule/policy are completely ignored; inline team items are active.
            intro = sess_hermetic.introspect_extensions()
            self.assertEqual(intro["team_id"], "research-hermetic")
            self.assertTrue(intro["hermetic_team"])
            self.assertIn("analyst", intro["agents_active"])
            self.assertNotIn("ambient-agent", intro["agents_active"])
            self.assertEqual([r["name"] for r in intro["rules"]], ["team-rule"])
            self.assertEqual(sess_hermetic.policy_engine.evaluate("read_slice", {})["decision"], "allow")

            # Run a turn on the non-coding research team: fast-path dispatches to 'analyst' with custom prompt!
            out = sess_hermetic.run_turn("Where is the version string defined in this repo?")
            self.assertEqual(out["execution_route"], "fast_path")
            self.assertEqual(out["metrics"]["roles_invoked"], ["analyst"])
            self.assertTrue(any("CUSTOM_ANALYST_SYSTEM_PROMPT_TOKEN" in s for s in stub_llm.seen_system_prompts))

            # Overlay mode (--overlay-project): ambient .tfc/ agent & policy DO layer on top.
            sess_overlay = StrategistSession(
                cwd=proj,
                llm_builder=lambda role=None: (stub_llm, {"provider": "openrouter", "model": "z-ai/glm-5.3"}),
                home_dir=fake_home,
                trusted=True,
                team_config=custom_team,
                hermetic_team=False,
            )
            self.assertIn("ambient-agent", sess_overlay.agent_registry.list_names(include_dormant=False))
            self.assertEqual(sess_overlay.policy_engine.evaluate("read_slice", {})["decision"], "deny")

    def test_export_delta_diff_cli_and_studio_rpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            default_t = build_default_team_config()
            custom_t = resolve_team_config(
                team_dict={
                    "schema_version": 1,
                    "id": "lean-32k",
                    "version": "1.1.0",
                    "extends": "builtin:default",
                    "runtime": {"per_agent_context_cap_tokens": 32000},
                    "mcp_servers": {"docs": {"command": "npx", "env": {"API_KEY": "sk-secret1234567890"}}},
                }
            )
            delta = export_team_config(team_config=custom_t, delta=True)
            self.assertEqual(delta["extends"], "builtin:default")
            self.assertEqual(delta["runtime"], {"per_agent_context_cap_tokens": 32000})
            self.assertEqual(delta["mcp_servers"]["docs"]["env"]["API_KEY"], "${API_KEY}")
            self.assertNotIn("agents", delta)

            diff = diff_team_configs(default_t, custom_t)
            self.assertFalse(diff["identical"])
            self.assertIn("per_agent_context_cap_tokens", diff["runtime_changes"])
            self.assertIn("mcp_servers", diff["sections_changed"])

            # CLI: export -> validate -> diff
            p_a = os.path.join(tmp, "a.json")
            p_b = os.path.join(tmp, "b.json")
            self.assertEqual(tfc_main(["team", "export", "--output", p_a]), 0)
            self.assertEqual(tfc_main(["team", "validate", p_a]), 0)
            with open(p_b, "w", encoding="utf-8") as handle:
                json.dump(delta, handle)
            self.assertEqual(tfc_main(["team", "validate", p_b]), 0)
            self.assertEqual(tfc_main(["team", "diff", p_a, p_b]), 0)

            # Studio RPC: get_team_config and export_team_config
            stub_llm = _StubTeamLLM()
            sess = StrategistSession(
                cwd=tmp,
                llm_builder=lambda role=None: (stub_llm, {"provider": "openrouter", "model": "z-ai/glm-5.3"}),
                team_config=custom_t,
                hermetic_team=True,
            )
            buf = io.StringIO()
            rpc = StudioRPCServer(session=sess, out_stream=buf)
            rpc.handle_command({"id": "r1", "type": "get_team_config"})
            rpc.handle_command({"id": "r2", "type": "export_team_config", "delta": True})
            lines = [json.loads(ln) for ln in buf.getvalue().splitlines() if ln.strip()]
            resps = {r["id"]: r for r in lines if r.get("type") == "response"}
            self.assertTrue(resps["r1"]["success"])
            self.assertEqual(resps["r1"]["data"]["team"]["id"], "lean-32k")
            self.assertTrue(resps["r1"]["data"]["hermetic"])
            self.assertEqual(resps["r2"]["data"]["team"]["extends"], "builtin:default")


if __name__ == "__main__":
    unittest.main()
