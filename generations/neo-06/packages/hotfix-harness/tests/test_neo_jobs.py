"""Shell jobs: foreground results, background continuation, notices, caps, and stops.

Waits are in tenths of seconds so the whole module runs in a few seconds.
"""

import sys
import os
import tempfile
import threading
import time
import unittest

from hotfix_harness.neo.jobs import JobTable
from hotfix_harness.neo.policy import child_env, policy_for
from hotfix_harness.neo.tools import run_tool

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import make_workspace, remove_workspace, tool_ctx


class ShellToolTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({"a.txt": "hello\n"})
        self.ctx = tool_ctx(self.root)

    def tearDown(self):
        self.ctx["jobs"].close()
        remove_workspace(self.root)

    def test_fast_command_returns_output_and_exit_code(self):
        out = run_tool(self.ctx, "shell", {"command": "cat a.txt", "wait_s": 5})
        self.assertFalse(out["is_error"])
        self.assertIn("exit 0", out["text"])
        self.assertIn("hello", out["text"])

    def test_failing_command_is_an_error_with_exit_code(self):
        out = run_tool(self.ctx, "shell", {"command": "echo boom; exit 3", "wait_s": 5})
        self.assertTrue(out["is_error"])

    def test_pipeline_reports_the_failing_command_not_head(self):
        out = run_tool(self.ctx, "shell", {"command": "false | cat", "wait_s": 5})
        self.assertTrue(out["is_error"])
        self.assertNotIn("exit 0", out["text"])
        self.assertEqual(out["error_code"], "nonzero_exit")

    def test_slow_command_becomes_a_job_and_finishes_as_a_notice(self):
        out = run_tool(self.ctx, "shell", {"command": "sleep 0.4; echo finished", "wait_s": 0})
        self.assertFalse(out["is_error"])
        self.assertIn("continues as job", out["text"])
        job_id = out["job_id"]
        self.assertTrue(self.ctx["jobs"].get(job_id)["backgrounded"])
        self.ctx["jobs"].wait(job_id, 5)
        notices = self.ctx["jobs"].take_notices("owner")
        self.assertEqual([job["job_id"] for job in notices], [job_id])
        self.assertIn("finished", self.ctx["jobs"].output_text(job_id))
        self.assertEqual(self.ctx["jobs"].take_notices("owner"), [])

    def test_manifest_A3_job_tool_lists_waits_and_stops(self):
        started = run_tool(self.ctx, "shell", {"command": "sleep 30", "wait_s": 0})
        listing = run_tool(self.ctx, "job", {})
        self.assertIn(started["job_id"], listing["text"])
        stopped = run_tool(self.ctx, "job", {"id": started["job_id"], "stop": True})
        self.assertIn("stopped", stopped["text"])
        self.assertEqual(self.ctx["jobs"].get(started["job_id"])["status"], "stopped")

    def test_job_id_none_lists_jobs(self):
        listing = run_tool(self.ctx, "job", {"id": "None"})
        self.assertFalse(listing["is_error"])
        self.assertIn("no jobs", listing["text"].lower())

    def test_duplicate_running_command_returns_the_same_job(self):
        first = run_tool(self.ctx, "shell", {"command": "sleep 5", "wait_s": 0})
        second = run_tool(self.ctx, "shell", {"command": "sleep 5", "wait_s": 0})
        self.assertEqual(first["job_id"], second["job_id"])


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace()
        self.logs = tempfile.mkdtemp(prefix="neo-test-jobs-")

    def tearDown(self):
        remove_workspace(self.root)

    def test_firehose_output_is_killed_with_a_reason(self):
        policy = dict(policy_for({"profile": "eval"}), shell_firehose_mb=0.05)
        table = JobTable(self.logs, policy)
        job = table.start_shell("owner", "yes neo", self.root, dict(os.environ))
        table.wait(job["job_id"], 10)
        self.assertEqual(job["status"], "killed")
        self.assertIn("output exceeded", job["reason"])

    def test_owner_cancel_kills_its_jobs(self):
        table = JobTable(self.logs, policy_for({"profile": "eval"}))
        cancel = threading.Event()
        table.register_owner("owner", cancel)
        job = table.start_shell("owner", "sleep 30", self.root, dict(os.environ))
        cancel.set()
        table.wait(job["job_id"], 5)
        self.assertEqual(job["status"], "killed")
        self.assertEqual(job["reason"], "owner cancelled")

    def test_large_output_is_trimmed_with_log_path(self):
        table = JobTable(self.logs, policy_for({"profile": "eval"}))
        job = table.start_shell("owner", "seq 1 20000", self.root, dict(os.environ))
        table.wait(job["job_id"], 10)
        text = table.output_text(job["job_id"])
        self.assertIn("bytes elided; full log:", text)
        self.assertTrue(text.rstrip().endswith("20000"))

    def test_close_stops_everything(self):
        table = JobTable(self.logs, policy_for({"profile": "eval"}))
        job = table.start_shell("owner", "sleep 30", self.root, dict(os.environ))
        started = time.time()
        table.close()
        self.assertNotEqual(job["status"], "running")
        self.assertLess(time.time() - started, 4)


class EnvPolicyTests(unittest.TestCase):
    def test_eval_env_drops_secrets_and_hotfix_vars(self):
        base = {"PATH": "/bin", "OPENROUTER_API_KEY": "x", "HOTFIX_HOME": "/h", "MY_TOKEN": "t", "LANG": "C"}
        env = child_env(policy_for({"profile": "eval"}), base, session_token="neo-s")
        self.assertEqual(env["PATH"], "/bin")
        self.assertNotIn("OPENROUTER_API_KEY", env)
        self.assertNotIn("HOTFIX_HOME", env)
        self.assertNotIn("MY_TOKEN", env)
        self.assertEqual(env["HOTFIX_SESSION_TOKEN"], "neo-s")

    def test_eval_env_points_home_at_the_workspace(self):
        env = child_env(policy_for({"profile": "eval"}), {"PATH": "/bin", "HOME": "/Users/someone"}, cwd="/trial")
        self.assertTrue(env.get("TMPDIR"))
        self.assertEqual(env["HOME"], os.path.realpath(env["TMPDIR"]))

    def test_eval_env_points_home_at_a_private_tmpdir(self):
        # HOME=workspace made rustup write ``.rustup`` into the graded tree.
        env = child_env(
            policy_for({"profile": "eval"}),
            {"PATH": "/bin", "HOME": "/Users/someone", "TMPDIR": "/scratch/trial"},
            cwd="/trial",
        )
        self.assertEqual(env["HOME"], os.path.realpath("/scratch/trial"))

    def test_eval_env_keeps_git_config_key(self):
        base = {
            "PATH": "/bin",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "safe.directory",
            "GIT_CONFIG_VALUE_0": "*",
            "OPENROUTER_API_KEY": "x",
        }
        env = child_env(policy_for({"profile": "eval"}), base, session_token="neo-s")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "safe.directory")
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")
        self.assertNotIn("OPENROUTER_API_KEY", env)

    def test_interactive_env_passes_through(self):
        env = child_env(policy_for({"profile": "interactive"}), {"OPENROUTER_API_KEY": "x"})
        self.assertEqual(env["OPENROUTER_API_KEY"], "x")


if __name__ == "__main__":
    unittest.main()
