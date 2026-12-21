"""V8A guard repairs: path normalizer and the removed shell protected-write pre-check."""

import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.relpath import normalize_rel_path
from hotfix_harness.llm_factory import per_call_ceiling
from hotfix_harness.roles.draft_gate import check_executor_draft_gate
from hotfix_harness.roles.strategist import (
    StrategistSession,
    _strip_acceptance_check_prose,
    run_tier1_deterministic_checks,
)
from hotfix_harness.tools.bash_scoped import (
    calibrate_bash_command,
    classify_command_intent,
    make_bash_scoped_tool,
    rewrite_root_scan,
    v8a_timeout,
)
from hotfix_harness.tools.common import check_path_lease


class NormalizeRelPathTests(unittest.TestCase):
    def test_dot_directories_survive(self):
        self.assertEqual(normalize_rel_path(".github/ci.yml"), ".github/ci.yml")
        self.assertEqual(normalize_rel_path("./.env.example"), ".env.example")

    def test_only_literal_dot_slash_prefix_is_stripped(self):
        self.assertEqual(normalize_rel_path("././a/b.py"), "a/b.py")
        self.assertEqual(normalize_rel_path("../a.py"), "../a.py")
        self.assertEqual(normalize_rel_path("."), "")
        self.assertEqual(normalize_rel_path(None), "")

    def test_absolute_inside_root_becomes_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = os.path.realpath(tmp)
            self.assertEqual(normalize_rel_path(os.path.join(real, "solution.py"), cwd=tmp), "solution.py")
            self.assertEqual(normalize_rel_path("/elsewhere/x.py", cwd=tmp), "/elsewhere/x.py")

    def test_absolute_lease_matches_relative_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            lease = [os.path.join(os.path.realpath(tmp), "solution.py")]
            check_path_lease("solution.py", lease, cwd=tmp)
            check_path_lease(os.path.join(tmp, "solution.py"), lease, cwd=tmp)

    def test_dot_directory_lease_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            check_path_lease(".github/workflows/ci.yml", [".github/**"], cwd=tmp)


class ShellPrecheckRemovedTests(unittest.TestCase):
    def test_interactive_shell_test_edit_is_not_reverted(self):
        """With no protected set (interactive), a shell edit to a test file must persist."""
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            os.makedirs(os.path.join(tmp, "tests"))
            path = os.path.join(tmp, "tests", "test_core.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("assert True\n")
            tool = make_bash_scoped_tool({"cwd": tmp, "config": DEFAULT_CONFIG})
            result = tool({"command": "echo 'assert 1' >> tests/test_core.py"})
            self.assertNotIn("PROTECTED_TEST_DENIED", result)
            self.assertNotIn("reverted", result)
            with open(path, encoding="utf-8") as handle:
                self.assertIn("assert 1", handle.read())


class ShellRepairTests(unittest.TestCase):
    def test_intent_timeouts(self):
        self.assertEqual(classify_command_intent("pytest -x"), "check")
        self.assertEqual(classify_command_intent("grep -rn foo src"), "explore")
        self.assertEqual(classify_command_intent("python build.py"), "other")
        self.assertEqual(v8a_timeout("explore", 120, {}), 30)
        self.assertEqual(v8a_timeout("check", 30, {}), 120)
        self.assertEqual(v8a_timeout("check", 300, {}), 300)
        self.assertEqual(v8a_timeout("other", 45, {}), 45)

    def test_root_scan_is_rewritten_not_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            rewritten = rewrite_root_scan("grep -rn TODO ~", tmp)
            self.assertIsNotNone(rewritten)
            self.assertEqual(rewritten[0], "grep -rn TODO .")
            self.assertIsNone(rewrite_root_scan("grep -rn TODO src", tmp))

    def test_site_packages_read_is_allowed_in_eval(self):
        cfg = dict(DEFAULT_CONFIG, eval_enforcement=True, profile="eval")
        with tempfile.TemporaryDirectory() as tmp:
            read = "cat /Users/x/.venv/lib/python3.12/site-packages/foo/bar.py | head -50"
            self.assertEqual(calibrate_bash_command(read, tmp, config=cfg), "")
            write = "cp x.py /Users/x/.venv/lib/python3.12/site-packages/foo/bar.py"
            self.assertIn("site-packages", calibrate_bash_command(write, tmp, config=cfg))


class CeilingAndGateTests(unittest.TestCase):
    def test_adaptive_ceiling_follows_observed_latency(self):
        policy = {"draft_s": 75, "working_s": 150, "floor_s": 15, "fraction": 0.75, "adaptive_factor": 2.0}
        self.assertEqual(per_call_ceiling(2000.0, True, policy, observed_s=0.0), 150.0)
        self.assertEqual(per_call_ceiling(2000.0, True, policy, observed_s=200.0), 400.0)
        self.assertEqual(per_call_ceiling(100.0, True, policy, observed_s=200.0), 75.0)
        off = dict(policy, adaptive_factor=0.0)
        self.assertEqual(per_call_ceiling(2000.0, True, off, observed_s=200.0), 150.0)

    def test_draft_gate_stops_locking_after_two_locks(self):
        cfg = dict(DEFAULT_CONFIG, eval_enforcement=True, profile="eval")
        kwargs = dict(
            config=cfg, role_name="builder", has_draft=False, consecutive_readonly_steps=40,
            own_tokens=500000, stage_token_limit=None, tool_name="read",
        )
        self.assertTrue(check_executor_draft_gate(prior_locks=0, **kwargs))
        self.assertTrue(check_executor_draft_gate(prior_locks=1, **kwargs))
        self.assertEqual(check_executor_draft_gate(prior_locks=2, **kwargs), "")


class AcceptanceCheckProseTests(unittest.TestCase):
    def test_trailing_prose_outcome_is_trimmed_and_unittest_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "tests"))
            with open(os.path.join(tmp, "app.py"), "w", encoding="utf-8") as handle:
                handle.write("def ok():\n    return 1\n")
            with open(os.path.join(tmp, "tests", "test_app.py"), "w", encoding="utf-8") as handle:
                handle.write(
                    "import unittest\nfrom app import ok\n\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_ok(self):\n        self.assertEqual(ok(), 1)\n"
                )
            raw = "python -m unittest discover -s tests -v exits 0 with all 4 tests passing"
            self.assertEqual(_strip_acceptance_check_prose(raw), "python -m unittest discover -s tests -v")
            self.assertEqual(
                _strip_acceptance_check_prose('python3 -c "print(\'passes\')" returns 0'),
                'python3 -c "print(\'passes\')"',
            )
            self.assertEqual(
                _strip_acceptance_check_prose("pytest tests/test_returns.py"),
                "pytest tests/test_returns.py",
            )
            res = run_tier1_deterministic_checks(
                tmp,
                {"allowed_paths": ["**"], "acceptance_checks": [raw]},
                ["app.py"],
            )
            self.assertTrue(res["passed"], res)


class DelegateStringCoercionTests(unittest.TestCase):
    def test_bare_string_assignment_is_coerced_to_objective_dict(self):
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as home:
            session = StrategistSession(
                cwd=ws,
                config={"profile": "interactive"},
                home_dir=home,
                llm_builder=lambda role=None, **kw: (None, {"model": "stub", "cost": {}}),
            )
            seen = []

            def _fake_dispatch(**kwargs):
                seen.extend(kwargs.get("raw_contracts") or [])
                return [{"quarantined_text": "<specialist_data/>"}]

            session.gateway.dispatch_contracts = _fake_dispatch
            tools = {tool.name: tool for tool in session.build_strategist_tools()}
            out = tools["delegate_task"].fn(assignments="Inspect app.py")
            self.assertEqual(out, "<specialist_data/>")
            self.assertEqual(len(seen), 1)
            self.assertIsInstance(seen[0], dict)
            self.assertIn("Inspect app.py", seen[0]["objective"])


if __name__ == "__main__":
    unittest.main()
