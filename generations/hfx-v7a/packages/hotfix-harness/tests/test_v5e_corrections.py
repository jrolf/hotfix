"""V5e corrections for scout-command trust, env-blocked repair, and critic gaps.

These tests lock the couplings that made hfx-v5d lose to hfx-v5c on SAGE-50-V1:
a hallucinated pytest command on a JavaScript repo, debugger dispatch on host
toolchain failures, cosmetic spec nits treated as behavioral gaps, and a
deterministic-only critic pass used as a hard exit on Lane A.
"""

import os
import tempfile
import unittest

from hotfix_harness.roles.handoffs import verify_recipe_from_test_command
from hotfix_harness.roles.specialists import probe_workspace_environment
from hotfix_harness.roles.strategist import (
    _acceptance_checks_for_scout_command,
    _derive_builder_lease_from_scout_map,
    classify_tier1_env_blocked,
    host_can_execute_command,
    scout_map_grounded,
    split_spec_deviations,
)


class TestV5eScoutTrust(unittest.TestCase):
    """Scout maps must not become host-executed commands when they are ungrounded."""

    def test_javascript_repo_rejects_pytest_command(self):
        """A Node package.json workspace must not host-run pytest."""
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "package.json"), "w", encoding="utf-8") as handle:
                handle.write('{"name":"demo"}\n')
            user_js = os.path.join(root, "src", "middleware")
            os.makedirs(user_js)
            target = os.path.join(user_js, "user.js")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("module.exports = {};\n")
            env = probe_workspace_environment(root)
            self.assertEqual(env.get("primary_ecosystem"), "node")
            scout_map = {
                "spans": [{"path": "src/middleware/user.js", "tag": "target", "lines": "1-4"}],
                "pointers": ["src/middleware/user.js:1-4"],
                "test_command": "pytest -q",
            }
            self.assertTrue(scout_map_grounded(scout_map, root))
            self.assertFalse(host_can_execute_command("pytest -q", env, cwd=root))
            derived = _derive_builder_lease_from_scout_map(scout_map, root, env_info=env)
            joined = " ".join(derived["acceptance_checks"])
            self.assertNotIn("pytest -q", [c for c in derived["acceptance_checks"] if not c.startswith("Review")])
            self.assertIn("do not treat it as a host command", joined)
            self.assertEqual(derived.get("verify_recipe"), "")

    def test_ungrounded_map_is_full_lease_without_executable_command(self):
        """Invented paths drop the lease narrowing and the executable check."""
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "package.json"), "w", encoding="utf-8") as handle:
                handle.write("{}\n")
            scout_map = {
                "spans": [{"path": "app/middleware/enforcement.py", "tag": "target", "lines": "1-20"}],
                "pointers": ["app/middleware/enforcement.py:1-20"],
                "test_command": "pytest -q",
            }
            self.assertFalse(scout_map_grounded(scout_map, root))
            derived = _derive_builder_lease_from_scout_map(scout_map, root, env_info={"has_package_json": True})
            self.assertFalse(derived["narrowed"])
            self.assertEqual(derived["allowed_paths"], ["**"])
            self.assertFalse(derived["grounded"])
            for check in derived["acceptance_checks"]:
                self.assertFalse(check.startswith("pytest"))

    def test_grounded_python_pytest_still_promotes(self):
        """A real Python file plus pytest remains an executable check."""
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "pyproject.toml"), "w", encoding="utf-8") as handle:
                handle.write("[project]\nname='demo'\n")
            with open(os.path.join(root, "solution.py"), "w", encoding="utf-8") as handle:
                handle.write("def task_func():\n    return 1\n")
            env = {"has_pyproject": True, "primary_ecosystem": "python"}
            scout_map = {
                "spans": [{"path": "solution.py", "tag": "target", "lines": "1-2"}],
                "pointers": ["solution.py:1-2"],
                "test_command": "pytest -q solution.py",
            }
            checks, recipe, executable = _acceptance_checks_for_scout_command(
                "pytest -q solution.py",
                env,
                root,
                True,
            )
            self.assertTrue(executable)
            self.assertEqual(checks[0], "pytest -q solution.py")
            self.assertNotIn("verifier_blocked", recipe)
            derived = _derive_builder_lease_from_scout_map(scout_map, root, env_info=env)
            self.assertTrue(derived["narrowed"])
            self.assertIn("pytest -q solution.py", derived["acceptance_checks"])


class TestV5eVerificationPolicy(unittest.TestCase):
    """Env failures and cosmetic critic notes follow the V5e repair policy."""

    def test_pluggy_defect_is_environment_blocked(self):
        """A host pluggy ImportError is not a patch failure."""
        defects = ["Acceptance check 'pytest -q' failed (exit 1): ImportError: cannot import name HookimplOpts from pluggy"]
        self.assertTrue(classify_tier1_env_blocked(defects))
        self.assertFalse(classify_tier1_env_blocked(["AssertionError: expected 4"]))

    def test_cosmetic_notes_do_not_count_as_behavioral(self):
        """Whitespace and docstring nits stay out of the behavioral bucket."""
        behavioral, cosmetic = split_spec_deviations([
            "trailing newline at solution.py:40",
            "network error string does not match the required message",
        ])
        self.assertEqual(cosmetic, ["trailing newline at solution.py:40"])
        self.assertEqual(behavioral, ["network error string does not match the required message"])

    def test_recipe_prose_does_not_embed_the_ladder_token(self):
        """Recipe text must not collide with the verifier_blocked metric name."""
        recipe = verify_recipe_from_test_command("pytest -q")
        self.assertNotIn("verifier_blocked", recipe)
        self.assertIn("blocked by the environment", recipe)


if __name__ == "__main__":
    unittest.main()
