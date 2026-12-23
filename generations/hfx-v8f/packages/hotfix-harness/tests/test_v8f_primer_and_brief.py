"""F3 workspace primer and F4 verification brief."""

import os
import tempfile
import unittest

from hotfix_harness.roles.specialists import (
    _ENV_PROBE_CACHE,
    format_environment_fact_block,
    probe_workspace_environment,
)
from hotfix_harness.roles.strategist import build_workspace_primer


class V8FPrimerAndBriefTests(unittest.TestCase):
    """The primer pastes small files and the brief names tests or their absence."""

    def setUp(self):
        _ENV_PROBE_CACHE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()
        _ENV_PROBE_CACHE.clear()

    def test_lane_a_primer_includes_file_text_and_task_sentence(self):
        with open(os.path.join(self.root, "solution.py"), "w") as handle:
            handle.write("def solve():\n    return 7\n")
        primer = build_workspace_primer(self.root, "fix solution.py", "A", {})
        self.assertIn("`TASK.md` repeats the task statement above. Do not read it.", primer)
        self.assertIn("return 7", primer)
        self.assertIn("## Workspace (already read for you)", primer)

    def test_large_file_yields_outline_not_text(self):
        body = "UNIQUE_BODY_TOKEN_V8F = 1\n" + ("x = 1\n" * 2000)
        self.assertGreater(len(body), 9000)
        with open(os.path.join(self.root, "big.py"), "w") as handle:
            handle.write("def big():\n    " + body.replace("\n", "\n    "))
        primer = build_workspace_primer(
            self.root,
            "look at big.py",
            "A",
            {"v8f_primer_file_max_chars": 4000, "v8f_primer_max_chars": 6000},
        )
        self.assertIn("### big.py", primer)
        self.assertNotIn("UNIQUE_BODY_TOKEN_V8F", primer)

    def test_lane_b_primer_is_listing_only(self):
        with open(os.path.join(self.root, "solution.py"), "w") as handle:
            handle.write("SECRET_LANE_B_BODY = 1\n")
        primer = build_workspace_primer(self.root, "fix solution.py", "B", {})
        self.assertIn("solution.py", primer)
        self.assertNotIn("SECRET_LANE_B_BODY", primer)
        self.assertIn("`TASK.md` repeats the task statement above. Do not read it.", primer)

    def test_brief_says_none_when_no_tests(self):
        with open(os.path.join(self.root, "mod.py"), "w") as handle:
            handle.write("X = 1\n")
        info = probe_workspace_environment(self.root)
        block = format_environment_fact_block(info, brief=True)
        self.assertIn("none", block)

    def test_brief_names_tests_folder(self):
        os.makedirs(os.path.join(self.root, "tests"))
        with open(os.path.join(self.root, "tests", "test_mod.py"), "w") as handle:
            handle.write("def test_ok():\n    assert True\n")
        info = probe_workspace_environment(self.root)
        block = format_environment_fact_block(info, brief=True)
        self.assertIn("tests", block)
        self.assertIn("Tests live in:", block)

    def test_brief_false_matches_v8e_output(self):
        with open(os.path.join(self.root, "mod.py"), "w") as handle:
            handle.write("X = 1\n")
        info = probe_workspace_environment(self.root)
        v8e = format_environment_fact_block(info)
        off = format_environment_fact_block(info, brief=False)
        self.assertEqual(off, v8e)
        self.assertNotIn("Tests in this workspace:", off)
