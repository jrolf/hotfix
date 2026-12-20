"""Profile envelope tests separating hermetic ``eval`` from ``interactive`` YOLO mode."""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.onboarding import acknowledge_yolo_disclosure, needs_yolo_disclosure
from hotfix_harness.prompt.assemble import load_role_disposition
from hotfix_harness.sovereignty.redact import clear_redactions
from hotfix_harness.sovereignty.trust import is_repo_trusted, revoke_repo_trust, trust_repo
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool
from hotfix_harness.tools.common import ToolError, check_path_lease, resolve_workspace_path
from hotfix_harness.tools.edit import make_edit_tool
from hotfix_harness.tools.write import make_write_tool


class ProfileEnvelopeTests(unittest.TestCase):
    """Verify ``eval`` hermeticity alongside ``interactive`` YOLO reach and protections."""

    def setUp(self):
        clear_redactions()
        self._tmp = tempfile.TemporaryDirectory()
        self.cwd = os.path.join(self._tmp.name, "repo")
        self.sibling = os.path.join(self._tmp.name, "sibling")
        self.home = os.path.join(self._tmp.name, "home")
        os.makedirs(self.cwd)
        os.makedirs(self.sibling)
        os.makedirs(self.home)
        with open(os.path.join(self.cwd, "a.py"), "w", encoding="utf-8") as fh:
            fh.write("VAL = 1\n")
        with open(os.path.join(self.cwd, "b.py"), "w", encoding="utf-8") as fh:
            fh.write("VAL = 2\n")
        with open(os.path.join(self.sibling, "ext.py"), "w", encoding="utf-8") as fh:
            fh.write("EXT = 1\n")
        with open(os.path.join(self.home, "secrets.json"), "w", encoding="utf-8") as fh:
            fh.write('{"OPENROUTER_API_KEY": "sk-or-secret-test-value"}\n')

    def tearDown(self):
        clear_redactions()
        self._tmp.cleanup()

    def test_eval_strips_credentials_jails_paths_and_completes_large_output(self):
        """Eval strips ambient tokens, blocks ``../``, untrusts repos, and finishes >256 KB commands."""
        old_gh = os.environ.get("GH_TOKEN")
        os.environ["GH_TOKEN"] = "ghp_eval_secret_value_12345"
        try:
            cfg = dict(DEFAULT_CONFIG)
            cfg.update({"profile": "eval", "eval_enforcement": True})
            ctx = {
                "cwd": self.cwd,
                "home_dir": self.home,
                "config": cfg,
            }
            tool = make_bash_scoped_tool(ctx)
            env_out = tool.fn(command="python3 -c \"import os; print('HAS_GH=' + str(bool(os.environ.get('GH_TOKEN'))))\"")
            self.assertIn("HAS_GH=False", env_out)

            big_out = tool.fn(command="python3 -c \"print('x' * 300000)\"")
            self.assertIn("[exit_code=0]", big_out)
        finally:
            if old_gh is None:
                os.environ.pop("GH_TOKEN", None)
            else:
                os.environ["GH_TOKEN"] = old_gh

        with self.assertRaises(ToolError) as err:
            resolve_workspace_path(self.cwd, "../sibling/ext.py", config={"profile": "eval"}, home_dir=self.home)
        self.assertIn("escapes workspace root", str(err.exception))
        self.assertFalse(is_repo_trusted(self.cwd, home_dir=self.home, profile="eval"))

    def test_advisory_vs_hard_path_leases(self):
        """Single-agent out-of-lease edits return an advisory note; worktree_parallel raises LEASE_DENIED."""
        ctx = {"cwd": self.cwd, "allowed_paths": ["a.py"], "config": {"profile": "eval"}}
        note = check_path_lease("b.py", ["a.py"], cwd=self.cwd, config=ctx["config"], runtime_ctx=ctx)
        self.assertIn("Advisory note", note)
        self.assertEqual(ctx["_lease_exceeded_count"], 1)

        wt_ctx = {"cwd": self.cwd, "allowed_paths": ["a.py"], "hard_lease_required": True, "config": {"profile": "eval"}}
        with self.assertRaises(ToolError) as err:
            check_path_lease("b.py", ["a.py"], cwd=self.cwd, config=wt_ctx["config"], runtime_ctx=wt_ctx)
        self.assertIn("LEASE_DENIED", str(err.exception))

    def test_interactive_env_passthrough_redaction_and_writeback_guard(self):
        """Interactive passes GH_TOKEN to child, masks stdout, and rejects writing ``[redacted: ...]``."""
        old_gh = os.environ.get("GH_TOKEN")
        os.environ["GH_TOKEN"] = "ghp_interactive_secret_98765"
        try:
            cfg = dict(DEFAULT_CONFIG)
            cfg.update({"profile": "interactive", "eval_enforcement": False})
            ctx = {
                "cwd": self.cwd,
                "home_dir": self.home,
                "config": cfg,
            }
            bash = make_bash_scoped_tool(ctx)
            out = bash.fn(command="python3 -c \"import os; print('LEN=' + str(len(os.environ.get('GH_TOKEN', '')))); print(os.environ.get('GH_TOKEN'))\"")
            self.assertIn("LEN=28", out)
            self.assertIn("[redacted: GH_TOKEN]", out)
            self.assertNotIn("ghp_interactive_secret_98765", out)

            edit_tool = make_edit_tool(ctx)
            edit_res = edit_tool.fn(path="a.py", oldText="VAL = 1", newText="VAL = '[redacted: GH_TOKEN]'")
            self.assertIn("Write rejected", edit_res)

            write_tool = make_write_tool(ctx)
            write_res = write_tool.fn(path="c.py", content="TOK = '[redacted: GH_TOKEN]'\n")
            self.assertIn("Write rejected", write_res)
        finally:
            if old_gh is None:
                os.environ.pop("GH_TOKEN", None)
            else:
                os.environ["GH_TOKEN"] = old_gh

    def test_interactive_external_reach_keeps_self_and_secrets_protected(self):
        """Interactive can resolve sibling paths outside cwd, while @self write and secrets.json stay blocked."""
        cfg = {"profile": "interactive"}
        abs_ext, rel_ext = resolve_workspace_path(
            self.cwd,
            os.path.join(self.sibling, "ext.py"),
            config=cfg,
            home_dir=self.home,
        )
        self.assertEqual(abs_ext, os.path.realpath(os.path.join(self.sibling, "ext.py")))
        self.assertEqual(rel_ext, abs_ext)

        with self.assertRaises(ToolError):
            resolve_workspace_path(self.cwd, "@self/__init__.py", allow_self_read=False, config=cfg, home_dir=self.home)
        with self.assertRaises(ToolError):
            resolve_workspace_path(
                self.cwd,
                os.path.join(self.home, "secrets.json"),
                allow_self_read=True,
                config=cfg,
                home_dir=self.home,
            )

    def test_interactive_builder_prompt_trust_and_yolo_disclosure(self):
        """Interactive builder omits baseline-test freeze; trust defaults True; YOLO modal tracks version."""
        eval_disp = load_role_disposition("builder", home_dir=self.home, profile="eval")
        inter_disp = load_role_disposition("builder", home_dir=self.home, profile="interactive")
        self.assertIn("Never modify existing baseline tests", eval_disp)
        self.assertNotIn("Never modify existing baseline tests", inter_disp)

        self.assertTrue(is_repo_trusted(self.cwd, home_dir=self.home, profile="interactive"))
        revoke_repo_trust(self.cwd, home_dir=self.home)
        self.assertFalse(is_repo_trusted(self.cwd, home_dir=self.home, profile="interactive"))
        trust_repo(self.cwd, home_dir=self.home)
        self.assertTrue(is_repo_trusted(self.cwd, home_dir=self.home, profile="interactive"))

        self.assertTrue(needs_yolo_disclosure("0.15.0", home_dir=self.home, env={}))
        acknowledge_yolo_disclosure("0.15.0", home_dir=self.home)
        self.assertFalse(needs_yolo_disclosure("0.15.0", home_dir=self.home, env={}))
        self.assertTrue(needs_yolo_disclosure("0.16.0", home_dir=self.home, env={}))
        self.assertFalse(needs_yolo_disclosure("0.16.0", home_dir=self.home, env={"HOTFIX_ACCEPT_YOLO": "1"}))


if __name__ == "__main__":
    unittest.main()
