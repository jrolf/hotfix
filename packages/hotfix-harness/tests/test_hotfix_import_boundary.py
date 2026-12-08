"""AST guard: harness must not import UI or studio client packages."""

import ast
import os
import unittest

FORBIDDEN_ROOTS = ("textual", "rich", "hotfix_coder", "hotfix_studio")


class ImportBoundaryTests(unittest.TestCase):
    def test_harness_tree_has_no_forbidden_imports(self):
        """Every module under hotfix_harness stays headless."""
        pkg = os.path.join(
            os.path.dirname(__file__),
            "..",
            "src",
            "hotfix_harness",
        )
        pkg = os.path.abspath(pkg)
        tests_dir = os.path.abspath(os.path.dirname(__file__))
        violations = []
        for root_dir in (pkg, tests_dir):
            for dirpath, _, files in os.walk(root_dir):
                for name in files:
                    if not name.endswith(".py"):
                        continue
                    path = os.path.join(dirpath, name)
                    with open(path, "r", encoding="utf-8") as handle:
                        tree = ast.parse(handle.read(), filename=path)
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            for alias in node.names:
                                root = (alias.name or "").split(".")[0]
                                if root in FORBIDDEN_ROOTS:
                                    violations.append("%s:%d imports %s" % (path, node.lineno, alias.name))
                        elif isinstance(node, ast.ImportFrom):
                            if node.module:
                                root = node.module.split(".")[0]
                                if root in FORBIDDEN_ROOTS:
                                    violations.append("%s:%d imports from %s" % (path, node.lineno, node.module))
        self.assertEqual(violations, [])