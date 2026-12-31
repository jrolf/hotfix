"""The kernel boundary: ``neo/`` imports nothing else from ``hotfix_harness`` and stays small."""

import ast
import os
import sys
import unittest

import hotfix_harness.neo as neo_pkg


NEO_DIR = os.path.dirname(os.path.abspath(neo_pkg.__file__))
PACKAGE_DIR = os.path.dirname(NEO_DIR)
# NEO-02 raises the 01C budget of 3100: the base ports 01D land-write and 01F
# graded.py, and those two seams cannot fit in the remaining 67 lines.
# NEO-03 adds about 110 lines for the three surface repairs (3866 lines in all).
# NEO-03A adds clock.py.
# The manifest upgrade of NEO-04A adds the extras seam, suspension, and the
# clone lifecycle to the loop; everything else it added lives outside ``neo/``.
# NEO-04B adds the per-profile frame and four switches; the budget moved with them.
# NEO-06 adds the parameter surface (profile.py and the stamp reader). Plays
# stay outside neo/, but the surface itself is kernel data.
# The async workspace cache lives in neo/ because the kernel session owns it
# and neo/ may not import plays or extras.
KERNEL_LINE_BUDGET = 5600
PROMPT_WORD_BUDGET = 900
FORBIDDEN_IN_PACKAGE = ("roles", "mmu", "graph", "index", "team.py", "rpc")


def _imported_modules(path):
    """Return every module name imported by the Python file at ``path``."""
    with open(path, "r", encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def _kernel_files():
    return sorted(name for name in os.listdir(NEO_DIR) if name.endswith(".py"))


class NeoBoundaryTests(unittest.TestCase):
    def test_kernel_imports_only_stdlib_thoughtflow_and_itself(self):
        stdlib = set(sys.stdlib_module_names)
        for name in _kernel_files():
            for module in _imported_modules(os.path.join(NEO_DIR, name)):
                top = module.split(".")[0]
                if module.startswith("hotfix_harness"):
                    self.assertTrue(module.startswith("hotfix_harness.neo"), "%s imports %s" % (name, module))
                else:
                    self.assertIn(top, stdlib | {"thoughtflow"}, "%s imports %s" % (name, module))

    def test_kernel_stays_inside_its_line_budget(self):
        total = 0
        for name in _kernel_files():
            with open(os.path.join(NEO_DIR, name), "r", encoding="utf-8") as handle:
                total += len(handle.read().splitlines())
        self.assertLess(total, KERNEL_LINE_BUDGET)

    def test_prompt_stays_under_its_word_budget(self):
        budgets = {
            "prompt_classic.md": PROMPT_WORD_BUDGET,
            "prompt_delegate_first.md": PROMPT_WORD_BUDGET,
            "prompt_lean.md": PROMPT_WORD_BUDGET,
            "prompt_conductor.md": 1800,
        }
        for name, budget in budgets.items():
            with open(os.path.join(NEO_DIR, name), "r", encoding="utf-8") as handle:
                words = len(handle.read().split())
            self.assertLess(words, budget, name)
        with open(os.path.join(NEO_DIR, "prompt_lean.md"), "r", encoding="utf-8") as handle:
            self.assertLess(len(handle.read().split()), 450, "prompt_lean.md")

    def test_retired_subsystems_are_absent(self):
        for name in FORBIDDEN_IN_PACKAGE:
            self.assertFalse(os.path.exists(os.path.join(PACKAGE_DIR, name)), name)


if __name__ == "__main__":
    unittest.main()
