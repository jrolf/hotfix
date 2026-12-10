"""Slice 4 verification tests: Self-awareness (`<harness_identity>`, `introspect_self`),
`@self/` dual-root read-only access from external `/tmp`, secret store refusal, and
Version Forge (`fork_harness_version` -> `test_harness_version` -> `activate_harness_version`).
"""

import json
import os
import tempfile
import unittest

from hotfix_harness.config import list_tfc_harnesses
from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.ext.version_forge import (
    activate_harness_version,
    fork_harness_version,
    list_forged_versions,
    revert_to_previous,
    test_harness_version,
)
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools import build_specialist_tools
from hotfix_harness.tools.common import ToolError, coder_package_root, resolve_workspace_path
from hotfix_harness.tools.introspect import format_harness_identity_block


class _NoopLLM:
    def call(self, memory):
        memory.add_msg("assistant", "ok")
        return memory


class TestV5Slice4SelfAwareness(unittest.TestCase):
    def test_harness_identity_and_introspect_self_from_external_tmp(self):
        with tempfile.TemporaryDirectory() as ext_cwd, tempfile.TemporaryDirectory() as tmp_home:
            session = StrategistSession(
                cwd=ext_cwd,
                config={"profile": "interactive"},
                home_dir=tmp_home,
                llm_builder=lambda role, **kw: _NoopLLM(),
            )
            block = format_harness_identity_block(session)
            self.assertIn("<harness_identity>", block)
            self.assertIn("hfx-v5a", block)
            self.assertIn("@self/", block)
            self.assertIn("coder_source_root (@coder/)", block)
            self.assertIn(ext_cwd, block)

            z2 = session._build_zone2_strategist_context("quick")
            self.assertIn("<harness_identity>", z2)

            tools = {t.name: t for t in session.build_strategist_tools()}
            self.assertIn("introspect_self", tools)
            self.assertIn("manage_harness_version", tools)

            for sec in ("summary", "architecture", "roles", "tools", "config", "versions", "extensions"):
                raw = tools["introspect_self"].fn(section=sec)
                parsed = json.loads(raw)
                self.assertEqual(parsed["identity"]["harness_id"], "hfx-v5a")
                self.assertEqual(os.path.realpath(parsed["identity"]["workspace_cwd"]), os.path.realpath(ext_cwd))

    def test_self_dual_root_read_and_secret_and_write_refusal_from_tmp(self):
        with tempfile.TemporaryDirectory() as ext_cwd, tempfile.TemporaryDirectory() as tmp_home:
            with open(os.path.join(tmp_home, "settings.json"), "w", encoding="utf-8") as fh:
                json.dump({"default_provider": "openrouter"}, fh)
            with open(os.path.join(tmp_home, "secrets.json"), "w", encoding="utf-8") as fh:
                json.dump({"OPENROUTER_API_KEY": "sk-super-secret-value"}, fh)

            old_env = os.environ.get("HOTFIX_HOME")
            os.environ["HOTFIX_HOME"] = tmp_home
            try:
                scout_ctx = {
                    "cwd": ext_cwd,
                    "run_id": "s1",
                    "role": "scout",
                    "hop": 1,
                    "config": {},
                    "allowed_paths": ["**"],
                    "home_dir": tmp_home,
                }
                scout_tools = {t.name: t for t in build_specialist_tools("scout", scout_ctx)}

                # Both @self/roles/gateway.py and @self/hotfix_harness/roles/gateway.py resolve cleanly!
                s1 = scout_tools["read_slice"].fn(path="@self/roles/gateway.py", start_line=1, end_line=25)
                s2 = scout_tools["read_slice"].fn(path="@self/hotfix_harness/roles/gateway.py", start_line=1, end_line=25)
                self.assertIn("AdmissionGateway", s1 + scout_tools["grep"].fn(pattern="class AdmissionGateway", path="@self/roles/gateway.py"))
                self.assertEqual(s1, s2)

                # Non-secret ~/.hotfix/settings.json is readable, secrets.json is unconditionally blocked!
                cfg_out = scout_tools["read_slice"].fn(path=os.path.join(tmp_home, "settings.json"), start_line=1, end_line=10)
                self.assertIn("openrouter", cfg_out)
                sec_out = scout_tools["read_slice"].fn(path=os.path.join(tmp_home, "secrets.json"), start_line=1, end_line=10)
                self.assertIn("Access denied", sec_out)
                self.assertNotIn("sk-super-secret-value", sec_out)

                # Builder cannot write to @self/ or .hotfix/!
                b_ctx = {
                    "cwd": ext_cwd,
                    "run_id": "b1",
                    "role": "builder",
                    "hop": 1,
                    "config": {},
                    "allowed_paths": ["**"],
                    "home_dir": tmp_home,
                }
                b_tools = {t.name: t for t in build_specialist_tools("builder", b_ctx)}
                w1 = b_tools["write"].fn(path="@self/roles/gateway.py", content="hacked\n")
                self.assertIn("Write denied", w1)
                w2 = b_tools["write"].fn(path=".hotfix/policy.json", content="{}\n")
                self.assertIn("not permitted", w2.lower())
            finally:
                if old_env is None:
                    os.environ.pop("HOTFIX_HOME", None)
                else:
                    os.environ["HOTFIX_HOME"] = old_env

    def test_version_forge_fork_test_constitutional_guard_and_activate(self):
        with tempfile.TemporaryDirectory() as ext_cwd, tempfile.TemporaryDirectory() as tmp_home, tempfile.TemporaryDirectory() as sess_dir:
            old_env = os.environ.get("HOTFIX_HOME")
            os.environ["HOTFIX_HOME"] = tmp_home
            try:
                fork_res = fork_harness_version("0.6.1-test1", summary="Test forged build", home_dir=tmp_home)
                self.assertTrue(fork_res["ok"], fork_res)
                manifest = fork_res["manifest"]
                self.assertEqual(manifest["id"], "hotfix-0.6.1-test1")
                self.assertTrue(os.path.isdir(os.path.join(manifest["pythonpath"], "hotfix_harness")))
                self.assertTrue(os.path.isdir(os.path.join(manifest["pythonpath"], "hotfix_coder")))
                self.assertTrue(os.access(manifest["bin"], os.X_OK))

                # Unverified activation is refused by default!
                unverified = activate_harness_version("0.6.1-test1", home_dir=tmp_home, require_verified=True)
                self.assertFalse(unverified["ok"])

                # Safe non-constitutional edit inside forged package passes --self-check!
                banner_file = os.path.join(manifest["pythonpath"], "hotfix_harness", "forged_note.py")
                with open(banner_file, "w", encoding="utf-8") as fh:
                    fh.write('FORGED_MARKER = "0.6.1-test1"\n')

                test_res = test_harness_version("0.6.1-test1", home_dir=tmp_home, run_unit_tests=False)
                self.assertTrue(test_res["ok"], test_res)
                self.assertTrue(test_res["self_check_ok"])

                # Forged build appears in list_tfc_harnesses and switches cleanly via SessionEngine!
                all_harnesses = list_tfc_harnesses(home_dir=tmp_home)
                ids = [h["id"] for h in all_harnesses]
                self.assertIn("hotfix-0.6.1-test1", ids)

                session = StrategistSession(
                    cwd=ext_cwd,
                    config={"profile": "interactive"},
                    home_dir=tmp_home,
                    llm_builder=lambda role, **kw: _NoopLLM(),
                )
                engine = SessionEngine(session, sessions_dir=sess_dir)
                events = []
                engine.add_listener(events.append)

                act_res = activate_harness_version("0.6.1-test1", engine=engine, home_dir=tmp_home)
                self.assertTrue(act_res["ok"], act_res)
                self.assertIsNotNone(engine.pending_switch)
                self.assertEqual(engine.pending_switch["id"], "hotfix-0.6.1-test1")
                self.assertEqual(engine.pending_switch["pythonpath"], manifest["pythonpath"])
                self.assertTrue(any(e.get("type") == "harness_switch" for e in events))

                # Constitutional guard blocks modifying version_forge.py inside a forged build!
                frozen_target = os.path.join(manifest["pythonpath"], "hotfix_harness", "ext", "version_forge.py")
                with open(frozen_target, "a", encoding="utf-8") as fh:
                    fh.write("\n# unauthorized edit\n")
                blocked_res = test_harness_version("0.6.1-test1", home_dir=tmp_home, run_unit_tests=False)
                self.assertFalse(blocked_res["ok"])
                self.assertTrue(blocked_res["constitutional_violations"])
            finally:
                if old_env is None:
                    os.environ.pop("HOTFIX_HOME", None)
                else:
                    os.environ["HOTFIX_HOME"] = old_env


    def test_coder_alias_is_readable_and_not_writable(self):
        root = coder_package_root()
        self.assertTrue(root and os.path.isfile(os.path.join(root, "interface.py")))
        abs_path, label = resolve_workspace_path("/tmp", "@coder/interface.py", allow_self_read=True)
        self.assertTrue(abs_path.endswith(os.path.join("hotfix_coder", "interface.py")))
        self.assertEqual(label, "@coder/interface.py")
        with self.assertRaises(ToolError) as caught:
            resolve_workspace_path("/tmp", "@coder/interface.py", allow_self_read=False)
        self.assertIn("Fork a version", str(caught.exception))

    def test_decline_leaves_the_current_version_and_revert_restores_latest(self):
        with tempfile.TemporaryDirectory() as ext_cwd, tempfile.TemporaryDirectory() as tmp_home:
            session = StrategistSession(
                cwd=ext_cwd,
                config={"profile": "interactive"},
                home_dir=tmp_home,
                llm_builder=lambda role, **kw: _NoopLLM(),
            )
            session.memory.suspend(
                reason="switch",
                pending={"kind": "version_activate_approval", "version": "try"},
            )
            reply = session.intercept_pending_answer("Keep current version")
            self.assertIn("Keep current version", reply)
            self.assertFalse(session.memory.is_suspended())

            versions = os.path.join(tmp_home, "versions")
            os.makedirs(versions)
            ledger = os.path.join(versions, "forge_ledger.jsonl")
            with open(ledger, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({
                    "action": "activate",
                    "id": "hotfix-try",
                    "previous_id": "latest",
                }) + "\n")
            with open(os.path.join(tmp_home, "settings.json"), "w", encoding="utf-8") as handle:
                json.dump({"default_harness": "hotfix-try"}, handle)
            restored = revert_to_previous(home_dir=tmp_home, engine=None)
            self.assertTrue(restored.get("ok"), restored)
            self.assertEqual(restored.get("id"), "latest")
            with open(os.path.join(tmp_home, "settings.json"), encoding="utf-8") as handle:
                self.assertEqual(json.load(handle).get("default_harness"), "latest")


if __name__ == "__main__":
    unittest.main()
