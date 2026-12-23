"""F1: a pure inspection shell command is translated instead of refused."""

import os
import subprocess
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool, translate_recon_batch


class V8FReconTranslationTests(unittest.TestCase):
    """Batch inspection runs through native tools when the switch is on."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        subprocess.check_call(["git", "init"], cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with open(os.path.join(self.root, "a.py"), "w") as handle:
            handle.write("alpha = 1\nbeta = 2\n")
        with open(os.path.join(self.root, "b.py"), "w") as handle:
            handle.write("one\ntwo\nthree\nfour\n")
        subprocess.check_call(["git", "add", "a.py", "b.py"], cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def tearDown(self):
        self.tmp.cleanup()

    def _ctx(self, translate=True):
        return {
            "cwd": self.root,
            "config": merge_config(DEFAULT_CONFIG, {
                "profile": "eval",
                "eval_enforcement": True,
                "enable_v8f_recon_translation": translate,
                "bash_recon_max_consecutive": 2,
            }),
        }

    def test_compound_inspection_returns_two_sections(self):
        ctx = self._ctx(True)
        result = translate_recon_batch(
            'grep -n "alpha" a.py | head; sed -n \'1,3p\' b.py',
            ctx,
            ctx["config"],
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.count("--- "), 2)
        self.assertIn("alpha", result)
        self.assertIn("one", result)
        self.assertIn("two", result)
        self.assertIn("three", result)

    def test_or_chain_is_not_translated(self):
        ctx = self._ctx(True)
        result = translate_recon_batch("grep -n x a.py || echo no", ctx, ctx["config"])
        self.assertIsNone(result)

    def test_three_inspections_never_redirect_when_on(self):
        tool = make_bash_scoped_tool(self._ctx(True))
        for _ in range(3):
            out = tool.fn(command="cat a.py")
            self.assertNotIn("RECON_REDIRECT", out)

    def test_third_inspection_redirects_when_off(self):
        tool = make_bash_scoped_tool(self._ctx(False))
        tool.fn(command="cat a.py")
        tool.fn(command="cat a.py")
        third = tool.fn(command="cat a.py")
        self.assertIn("RECON_REDIRECT", third)
