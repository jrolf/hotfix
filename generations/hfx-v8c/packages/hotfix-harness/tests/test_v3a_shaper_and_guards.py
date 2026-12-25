"""Unit tests for V3a W4 (Traceback-Centered Shaper) and W5 (Protected-Test & Git Guardrails)."""

import json
import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.mmu.shaper import shape_and_ingest_observation
from hotfix_harness.tools.bash_scoped import make_bash_scoped_tool
from hotfix_harness.tools.common import ToolError, check_path_lease


class V3aShaperAndGuardsTests(unittest.TestCase):
    """Verify per-tool traceback-centered shaping, .sage_baseline_tests.json guard, and git guard."""

    def test_shell_shaper_preserves_error_anchor_window(self):
        """Oversized bash_scoped output preserves head, first FAILED/AssertionError window, and tail."""
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(tmp)
            lines = ["[info] running setup step %03d" % i for i in range(120)]
            lines.append("FAILED tests/test_core.py::test_edge_case - AssertionError: expected 42 got 0")
            lines.append("E       assert compute_answer() == 42")
            lines.extend(["[info] teardown log line %03d" % i for i in range(140)])
            raw = "\n".join(lines)

            inline, rec = shape_and_ingest_observation(
                "bash_scoped",
                raw,
                is_error=True,
                artifact_store=store,
                config=DEFAULT_CONFIG,
            )
            self.assertIsNotNone(rec)
            self.assertIn("First Error/Failure Window", inline)
            self.assertIn("AssertionError: expected 42 got 0", inline)
            self.assertIn("snipped -> artifact_id=", inline)

    def test_protected_baseline_test_guard_blocks_edits(self):
        """check_path_lease refuses edits to paths listed in .sage_baseline_tests.json."""
        with tempfile.TemporaryDirectory() as tmp:
            manifest = os.path.join(tmp, ".sage_baseline_tests.json")
            with open(manifest, "w", encoding="utf-8") as handle:
                json.dump({"tests/test_app.py": {"exists": True, "sha256": "abc123"}}, handle)

            # Production file is allowed.
            check_path_lease("app/core.py", ["**"], cwd=tmp, config=DEFAULT_CONFIG)

            # Protected baseline test file is refused with clear guidance.
            with self.assertRaises(ToolError) as ctx:
                check_path_lease("tests/test_app.py", ["**"], cwd=tmp, config=DEFAULT_CONFIG)
            self.assertIn("protected baseline test file", str(ctx.exception))

    def test_eval_git_history_guard_blocks_commit_and_reset(self):
        """bash_scoped blocks git commit / git reset --hard when eval_preserve_git_diff=True."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = merge_config(DEFAULT_CONFIG, {"eval_preserve_git_diff": True})
            tool = make_bash_scoped_tool({"cwd": tmp, "config": cfg})

            res_commit = tool({"command": "git commit -m 'wip'"})
            self.assertIn("Error: git history/diff-erasing commands", res_commit)

            res_reset = tool({"command": "git reset --hard HEAD"})
            self.assertIn("Error: git history/diff-erasing commands", res_reset)

            # Normal read-only git diff is still allowed.
            res_echo = tool({"command": "echo ok"})
            self.assertIn("[exit_code=0]", res_echo)


if __name__ == "__main__":
    unittest.main()
