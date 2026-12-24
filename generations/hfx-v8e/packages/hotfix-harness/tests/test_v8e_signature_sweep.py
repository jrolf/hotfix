"""V8E Latch B: the critic runs only for a rewritten definition or a wide code diff."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.callsite_sweep import rewritten_definitions_from_diff
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.strategist import _v8d_latch_b_critic_needed
from tests.test_v7b_critic import _init_git_repo


BODY_ONLY = """--- a/a.py
+++ b/a.py
@@ -1,3 +1,3 @@ def formfield_for_foreignkey(self, db_field):
     def formfield_for_foreignkey(self, db_field):
-        return db_field
+        return db_field.formfield()
"""

SIGNATURE = """--- a/a.py
+++ b/a.py
@@ -1,2 +1,2 @@
-def parse_row(line):
+def parse_row(line, sep=","):
     return line
"""

NEW_ONLY = """--- a/a.py
+++ b/a.py
@@ -1,1 +1,3 @@
 def keep():
+def added_helper():
+    return 1
"""


class SignatureSymbolTests(unittest.TestCase):
    """Only a removed or rewritten declaration line is a sweep symbol."""

    def test_body_only_change_names_no_symbol(self):
        self.assertEqual(rewritten_definitions_from_diff(BODY_ONLY, 8), [])

    def test_rewritten_def_line_is_a_symbol(self):
        self.assertEqual(rewritten_definitions_from_diff(SIGNATURE, 8), ["parse_row"])

    def test_new_definition_is_not_a_symbol(self):
        self.assertEqual(rewritten_definitions_from_diff(NEW_ONLY, 8), [])


class SignatureLatchTests(unittest.TestCase):
    """The critic decision under signature mode."""

    def _gateway(self, ws, scratch, overrides=None):
        cfg = load_config(cwd=ws, overrides=dict({
            "bare": True,
            "profile": "eval",
            "enable_v8d_adaptive_spine": True,
            "escalation_posture": "auto",
        }, **(overrides or {})))
        cfg["scratch_root"] = scratch
        return AdmissionGateway(
            cwd=ws,
            config=cfg,
            work_graph=WorkGraph(os.path.join(scratch, "wg.json")),
            artifact_store=ArtifactStore(os.path.join(scratch, "art")),
            llm_builder=lambda role="verifier", **_kw: (self.fail("no model"), {}),
            emit_event=lambda _e: None,
        )

    def _decide(self, mutated, sweep, overrides=None):
        ws = tempfile.mkdtemp()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, ws, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        _init_git_repo(ws)
        gateway = self._gateway(ws, scratch, overrides)
        with mock.patch("hotfix_harness.roles.strategist.run_callsite_sweep", return_value=sweep):
            needed, _section = _v8d_latch_b_critic_needed(
                gateway, gateway.config, mutated, "tree", "auto", "T1", 1
            )
        return needed

    def test_outside_reference_to_a_rewritten_def_needs_the_critic(self):
        sweep = {
            "symbols": ["parse_row"],
            "sites": [{"path": "caller.py", "line": 3, "text": "parse_row(x)", "symbol": "parse_row"}],
            "elapsed_s": 0.01,
            "mode": "signature",
        }
        self.assertTrue(self._decide(["a.py"], sweep))

    def test_three_code_files_need_the_critic_even_with_no_sites(self):
        sweep = {"symbols": [], "sites": [], "elapsed_s": 0.01, "mode": "signature"}
        self.assertTrue(self._decide(["a.py", "b.py", "c.py"], sweep))

    def test_three_docs_do_not_need_the_critic(self):
        sweep = {"symbols": [], "sites": [], "elapsed_s": 0.01, "mode": "signature"}
        self.assertFalse(self._decide(["a.md", "b.md", "c.txt"], sweep))

    def test_switch_off_keeps_the_hits_only_rule(self):
        sweep = {"symbols": [], "sites": [], "elapsed_s": 0.01, "mode": "mention"}
        needed = self._decide(
            ["a.py", "b.py", "c.py"],
            sweep,
            overrides={"enable_v8e_signature_sweep": False},
        )
        self.assertFalse(needed)


if __name__ == "__main__":
    unittest.main()
