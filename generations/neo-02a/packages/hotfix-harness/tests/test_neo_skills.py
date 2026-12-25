"""NEO-02A workspace skills: triggers, catalog, bare eval, and prefix switch."""

import os
import shutil
import tempfile
import unittest

from hotfix_harness.neo.context import build_system_prefix
from hotfix_harness.neo.skills import (
    CATALOG_READ_PREFIX,
    discover_skills,
    prepare_prefix,
    skills_enabled,
    validate_skill_body,
    workspace_shapes,
)
from hotfix_harness.neo.tools import run_tool

from neo_fixtures import tool_ctx


class NeoSkillsTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="neo-skills-test-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_workspace_shapes_on_fake_trees(self):
        repo = os.path.join(self.root, "repo-tests")
        os.makedirs(os.path.join(repo, "tests"))
        shapes = workspace_shapes(repo)
        self.assertTrue(shapes["repo-with-tests"])
        self.assertFalse(shapes["contained-workspace"])

        local = os.path.join(self.root, "local-contract")
        os.makedirs(local)
        with open(os.path.join(local, "TASK.md"), "w", encoding="utf-8") as handle:
            handle.write("Implement foo.\n")
        with open(os.path.join(local, "solution.py"), "w", encoding="utf-8") as handle:
            handle.write("def foo():\n    return 1\n")
        shapes = workspace_shapes(local)
        self.assertTrue(shapes["single-file-contract"])

        contained = os.path.join(self.root, "contained")
        os.makedirs(contained)
        with open(os.path.join(contained, "tb_exec"), "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nexit 0\n")
        shapes = workspace_shapes(contained)
        self.assertTrue(shapes["contained-workspace"])

        chain = os.path.join(self.root, "chain")
        os.makedirs(chain)
        with open(os.path.join(chain, "solution.py"), "w", encoding="utf-8") as handle:
            handle.write(
                "def step_one():\n    pass\n\n"
                "def step_two():\n    raise NotImplementedError\n"
            )
        shapes = workspace_shapes(chain)
        self.assertTrue(shapes["chained-substeps"])

    def test_catalog_lists_all_builtin_names(self):
        plain = os.path.join(self.root, "plain")
        os.makedirs(plain)
        text, events = prepare_prefix(plain, config={"profile": "eval", "bare": True})
        self.assertIn("## NEO skills catalog", text)
        for name in ("repo-with-tests", "single-file-contract", "contained-workspace", "chained-substeps"):
            self.assertIn(name, text)
        self.assertEqual(events, [])

    def test_full_bodies_only_for_matching_shapes(self):
        repo = os.path.join(self.root, "repo-only")
        os.makedirs(os.path.join(repo, "tests"))
        text, events = prepare_prefix(repo, config={"profile": "eval", "bare": True})
        self.assertIn("### repo-with-tests", text)
        self.assertIn("Do not edit, delete, or skip tests", text)
        self.assertNotIn("### contained-workspace", text)
        names = {event["name"] for event in events}
        self.assertEqual(names, {"repo-with-tests"})

    def test_bare_eval_still_loads_builtins(self):
        os.makedirs(os.path.join(self.root, "bare-eval"))
        rows = discover_skills(self.root, config={"profile": "eval", "bare": True})
        names = {row["name"] for row in rows}
        self.assertEqual(
            names,
            {"repo-with-tests", "single-file-contract", "contained-workspace", "chained-substeps"},
        )

    def test_forbidden_skill_body_fails_validation(self):
        reason = validate_skill_body("When stuck, search for sage_swev_009 answers.")
        self.assertIsNotNone(reason)
        self.assertIn("sage_", reason.lower())

    def test_switch_off_restores_neo02_prefix(self):
        repo = os.path.join(self.root, "switch-off")
        os.makedirs(os.path.join(repo, "tests"))
        with_skills = build_system_prefix(
            repo,
            config={"profile": "eval", "neo_skills": True, "bare": True},
        )
        without_skills = build_system_prefix(
            repo,
            config={"profile": "eval", "neo_skills": False, "bare": True},
        )
        self.assertIn("## NEO skills catalog", with_skills)
        self.assertNotIn("## NEO skills catalog", without_skills)
        self.assertNotIn("## Loaded skill bodies", without_skills)
        self.assertFalse(skills_enabled({"neo_skills": False}))

    def test_virtual_read_loads_catalog_skill_by_name(self):
        plain = os.path.join(self.root, "read-skill")
        os.makedirs(plain)
        seen = []
        ctx = tool_ctx(plain, profile="eval")
        ctx["config"] = {"profile": "eval", "bare": True}
        ctx["emit"] = seen.append
        path = "%srepo-with-tests/SKILL.md" % CATALOG_READ_PREFIX
        outcome = run_tool(ctx, "read", {"path": path})
        self.assertFalse(outcome.get("is_error"))
        self.assertIn("Do not edit, delete, or skip tests", outcome.get("text") or "")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["type"], "hotfix_neo_skill")
        self.assertEqual(seen[0]["reason"], "catalog_read")


if __name__ == "__main__":
    unittest.main()