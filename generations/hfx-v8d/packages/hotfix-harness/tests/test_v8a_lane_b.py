"""V8A Lane B: advisory Scout lease, path-seeded Scout, and hard person exclusions."""

import os
import tempfile
import unittest

from hotfix_harness.roles.lane_b import apply_advisory_lease, task_named_paths
from hotfix_harness.roles.strategist import _derive_builder_lease_from_scout_map, exclusions_from_text
from hotfix_harness.tools.common import ToolError, check_path_lease, normalize_exclude_paths, resolve_workspace_path


def _touch(root, rel):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("x = 1\n")


class AdvisoryLeaseTests(unittest.TestCase):
    def test_narrowed_lease_becomes_a_hint_and_a_whole_workspace_lease(self):
        derived = {"allowed_paths": ["pkg/a.py", "pkg/__init__.py"], "narrowed": True}
        allowed, objective = apply_advisory_lease(derived, "Fix the bug.")
        self.assertEqual(allowed, ["**"])
        self.assertIn("Likely files (advisory, not a limit)", objective)
        self.assertIn("- pkg/a.py", objective)

    def test_unnarrowed_lease_is_unchanged(self):
        allowed, objective = apply_advisory_lease({"allowed_paths": ["**"]}, "Fix it.")
        self.assertEqual((allowed, objective), (["**"], "Fix it."))

    def test_advisory_non_goal_does_not_say_stay_within(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "pkg/a.py")
            scout_map = {"spans": [{"path": "pkg/a.py", "lines": "1-2", "tag": "target"}], "pointers": ["pkg/a.py:1-2"]}
            derived = _derive_builder_lease_from_scout_map(scout_map, tmp, advisory=True)
            self.assertTrue(derived["narrowed"])
            self.assertNotIn("Stay within", derived["non_goals"][0])
            hard = _derive_builder_lease_from_scout_map(scout_map, tmp, advisory=False)
            self.assertIn("Stay within", hard["non_goals"][0])

    def test_whole_workspace_lease_allows_an_unlisted_caller(self):
        with tempfile.TemporaryDirectory() as tmp:
            check_path_lease("other/caller.py", ["**"], cwd=tmp)

    def test_person_exclusion_stays_hard_under_a_whole_workspace_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "private/secret.py")
            roots = normalize_exclude_paths(tmp, ["private"])
            with self.assertRaises(ToolError):
                resolve_workspace_path(tmp, "private/secret.py", exclude_paths=roots)


class PathSeedTests(unittest.TestCase):
    def test_only_existing_named_files_seed_scout(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "src/client.py")
            _touch(tmp, ".github/workflows/ci.yml")
            text = "Fix the retry bug in src/client.py (see e.g. docs, also src/missing.py and .github/workflows/ci.yml)."
            self.assertEqual(task_named_paths(text, tmp), ["src/client.py", ".github/workflows/ci.yml"])

    def test_absolute_path_inside_workspace_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "a/b.py")
            absolute = os.path.join(os.path.realpath(tmp), "a", "b.py")
            self.assertEqual(task_named_paths("edit %s now" % absolute, tmp), ["a/b.py"])

    def test_excluded_and_internal_paths_never_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "private/secret.py")
            _touch(tmp, ".hotfix/state.json")
            roots = normalize_exclude_paths(tmp, ["private"])
            text = "look at private/secret.py and .hotfix/state.json"
            self.assertEqual(task_named_paths(text, tmp, exclude_roots=roots), [])

    def test_cap_and_empty_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            for index in range(12):
                _touch(tmp, "m%d.py" % index)
            text = " ".join("m%d.py" % i for i in range(12))
            self.assertEqual(len(task_named_paths(text, tmp)), 8)
            self.assertEqual(task_named_paths("", tmp), [])

    def test_exclusions_from_text_normalizes_dot_slash_and_dot_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "private/secret.py")
            _touch(tmp, ".secrets/key.txt")
            found = exclusions_from_text(
                "Stay out of ./private/ and keep out of ./.secrets/.",
                tmp,
            )
            self.assertEqual(found, ["private", ".secrets"])


if __name__ == "__main__":
    unittest.main()
