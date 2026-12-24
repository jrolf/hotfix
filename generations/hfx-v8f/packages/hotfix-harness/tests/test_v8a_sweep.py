"""V8A call-site sweep: symbol filtering, bounded site search, and critic input."""

import os
import shutil
import subprocess
import tempfile
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.undo import capture_tree
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.callsite_sweep import (
    changed_line_ranges,
    changed_symbols_from_diff,
    find_reference_sites,
    format_breakage_candidates,
    run_callsite_sweep,
)
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.stage_clock import plan_stages
from hotfix_harness.roles.strategist import run_verify_repair_rounds
from tests.test_v7b_critic import _ScriptedCriticLLM

DIFF = """--- a/a.py
+++ b/a.py
@@ -1,3 +1,3 @@ class Parser
-def parse_row(line):
+def parse_row(line, sep=","):
     return line.split(sep)
+def get(x):
+    return x
+def __repr__(self):
+    return "p"
"""


def _git(path, *args):
    subprocess.run(["git"] + list(args), cwd=path, check=True, capture_output=True)


def _make_repo():
    path = tempfile.mkdtemp()
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "t@hotfix.local")
    _git(path, "config", "user.name", "T")
    files = {
        "a.py": "def parse_row(line):\n    return line.split(',')\n",
        "far/away/b.py": "from a import parse_row\n\nrows = [parse_row(l) for l in open('x')]\n",
        "tests/test_a.py": (
            "import unittest\nfrom a import parse_row\n\n"
            "class T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(parse_row('a,b')[0], 'a')\n"
        ),
        "vendor/c.py": "parse_row('vendored')\n",
    }
    for rel, text in files.items():
        full = os.path.join(path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text)
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "init")
    return path


class SymbolTests(unittest.TestCase):
    def test_generic_and_dunder_names_are_filtered(self):
        names = changed_symbols_from_diff(DIFF, 8)
        self.assertIn("parse_row", names)
        self.assertIn("Parser", names)
        self.assertNotIn("get", names)
        self.assertNotIn("__repr__", names)

    def test_symbol_cap(self):
        self.assertEqual(len(changed_symbols_from_diff(DIFF, 1)), 1)

    def test_changed_ranges(self):
        self.assertEqual(changed_line_ranges(DIFF)["a.py"][0][0], 1)


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.repo = _make_repo()
        self.addCleanup(shutil.rmtree, self.repo, True)

    def test_sites_exclude_tests_vendor_and_changed_lines(self):
        sites = find_reference_sites(self.repo, ["parse_row"], {"a.py": [(1, 2)]}, 40, 5)
        paths = sorted(site["path"] for site in sites)
        self.assertEqual(paths, ["far/away/b.py", "far/away/b.py"])

    def test_site_cap_and_wall(self):
        sites = find_reference_sites(self.repo, ["parse_row"], {}, 1, 5)
        self.assertEqual(len(sites), 1)
        self.assertEqual(find_reference_sites(self.repo, ["parse_row"], {}, 40, 0.0), [])

    def test_run_callsite_sweep_end_to_end(self):
        base = capture_tree(self.repo)
        with open(os.path.join(self.repo, "a.py"), "w", encoding="utf-8") as handle:
            handle.write("def parse_row(line, sep=','):\n    return line.split(sep)\n")
        sweep = run_callsite_sweep(self.repo, base, {})
        self.assertEqual(sweep["symbols"], ["parse_row"])
        self.assertTrue(any(site["path"] == "far/away/b.py" for site in sweep["sites"]))
        section = format_breakage_candidates(sweep)
        self.assertIn("candidates", section)
        self.assertIn("far/away/b.py", section)
        self.assertEqual(format_breakage_candidates({"sites": []}), "")

    def test_nothing_to_sweep_is_empty(self):
        base = capture_tree(self.repo)
        sweep = run_callsite_sweep(self.repo, base, {})
        self.assertEqual((sweep["symbols"], sweep["sites"]), ([], []))


class CriticInputTests(unittest.TestCase):
    def _close(self, lane, overrides=None):
        repo = _make_repo()
        scratch = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, True)
        self.addCleanup(shutil.rmtree, scratch, True)
        base = capture_tree(repo)
        with open(os.path.join(repo, "a.py"), "w", encoding="utf-8") as handle:
            handle.write("def parse_row(line, sep=','):\n    return line.split(sep)\n")
        passed = {
            "content": '{"passed": true, "status": "passed", "missing_callers": [], "spec_deviations": [], "scratch_files": [], "reason": "ok", "next_action": ""}',
            "tool_calls": [],
            "finish_reason": "stop",
        }
        llm = _ScriptedCriticLLM([passed])
        cfg = load_config(
            cwd=repo,
            overrides=dict({"bare": True, "profile": "eval", "eval_enforcement": True,
                            "enable_executable_critic": False, "max_verify_rounds": 1,
                            "enable_v8d_adaptive_spine": False}, **(overrides or {})),
        )
        cfg["scratch_root"] = scratch
        events = []
        gateway = AdmissionGateway(
            cwd=repo,
            config=cfg,
            work_graph=WorkGraph(os.path.join(scratch, "wg.json")),
            artifact_store=ArtifactStore(os.path.join(scratch, "art")),
            llm_builder=lambda role="verifier", **_kw: (llm, {"reasoning": False}),
            emit_event=events.append,
        )
        run_verify_repair_rounds(
            gateway=gateway,
            build_contract={"task_id": "T1", "objective": "Add sep to parse_row.", "role": "builder"},
            mutated_paths=["a.py"],
            plan=plan_stages(120.0, [{"name": "verify", "share": 0.5}]),
            user_task="Add sep to parse_row.",
            base_tree=base,
            lane=lane,
        )
        return llm, events

    def test_lane_b_critic_sees_candidates_and_event_is_emitted(self):
        llm, events = self._close("B")
        prompt = llm.calls[0]["messages"][1]["content"]
        self.assertIn("Possible Breakage Candidates", prompt)
        self.assertIn("far/away/b.py", prompt)
        self.assertLess(prompt.index("Possible Breakage Candidates"), prompt.index("Candidate Git Diff"))
        sweep_events = [e for e in events if e.get("type") == "hotfix_v8a_sweep"]
        self.assertEqual(len(sweep_events), 1)
        self.assertGreaterEqual(sweep_events[0]["site_count"], 1)

    def test_kill_switch_and_other_lanes_get_no_sweep(self):
        llm, events = self._close("B", {"enable_v8a_callsite_sweep": False})
        self.assertNotIn("Possible Breakage Candidates", llm.calls[0]["messages"][1]["content"])
        self.assertEqual([e for e in events if e.get("type") == "hotfix_v8a_sweep"], [])
        llm, events = self._close("T")
        self.assertNotIn("Possible Breakage Candidates", llm.calls[0]["messages"][1]["content"])

    def test_run_callsite_sweep_honors_kill_switch_directly(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = run_callsite_sweep(tmp, None, config={"enable_v8a_callsite_sweep": False})
            self.assertEqual(
                res,
                {"symbols": [], "sites": [], "elapsed_s": 0.0, "mode": "signature"},
            )


if __name__ == "__main__":
    unittest.main()
