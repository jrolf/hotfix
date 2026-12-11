"""Slice 1 unit and fault-injection tests for Hotfix V5c (0.8.0):

  1. Build identity & Version Forge deterministic source_hash + JSON emission.
  2. Per-trial private scratch root (`/tmp` mapping in write/edit/read_slice/bash_scoped,
     zero workspace git diff or scratch pollution).
  3. Host-mutation & benchmark-scan refusals in `calibrate_bash_command`.
  4. Hidden harness metadata (`.hotfix`, `.tfc`, `.sage_baseline_tests.json`) omitted from
     `ls`, `find`, `grep`, `repo_map`, `repo_outline`, and `ast_search`, plus Zone 2 boundary note.
  5. High-fidelity tool argument, result-prefix, error-code, and network-attempt trace fields.
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness import __version__
from hotfix_harness.__main__ import run_self_check
from hotfix_harness.config import load_config
from hotfix_harness.ext.version_forge import (
    compute_source_tree_hash,
    ensure_forged_harness,
    inspect_build_identity,
)
from hotfix_harness.roles.mmu_agent import (
    detect_network_attempt,
    extract_tool_error_code,
    strip_noop_leading_cd,
    summarize_tool_args_for_trace,
)
from hotfix_harness.roles.specialists import format_environment_fact_block
from hotfix_harness.tools.ast_search import make_ast_search_tool
from hotfix_harness.tools.bash_scoped import calibrate_bash_command, make_bash_scoped_tool
from hotfix_harness.tools.common import rewrite_shell_tmp_to_scratch
from hotfix_harness.tools.edit import make_edit_tool
from hotfix_harness.tools.read_slice import make_read_slice_tool
from hotfix_harness.tools.search import (
    make_find_tool,
    make_grep_tool,
    make_ls_tool,
    make_repo_map_tool,
    make_repo_outline_tool,
)
from hotfix_harness.tools.write import make_write_tool


def _init_git_workspace(path):
    """Initialize a clean git repository at ``path`` with one tracked Python file."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=path, check=True)
    with open(os.path.join(path, "app.py"), "w", encoding="utf-8") as handle:
        handle.write("def compute_answer(x):\n    return x + 1\n")
    subprocess.run(["git", "add", "app.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class TestV5cSlice1IdentityAndSandbox(unittest.TestCase):
    """Verify build identity, Version Forge hashing, private scratch root, and hidden metadata."""

    def test_version_and_deterministic_source_hash(self):
        """0.8.0 reports deterministic source_hash and flips when a file changes in a forged copy."""
        self.assertTrue(bool(__version__))
        ident = inspect_build_identity()
        self.assertEqual(ident["version"], __version__)
        self.assertEqual(len(ident["source_hash"]), 64)

        with tempfile.TemporaryDirectory() as forge_home:
            forged = ensure_forged_harness("v5c-test", forge_home=forge_home, refresh=True)
            self.assertTrue(forged["ok"])
            manifest = forged["manifest"]
            self.assertTrue(os.path.isfile(manifest["harness_bin"]))
            forged_pkg = os.path.join(manifest["pythonpath"], "hotfix_harness")
            h1 = compute_source_tree_hash(forged_pkg)
            self.assertEqual(h1, manifest["source_hash"])

            # Mutate one file inside the forged snapshot and verify the hash changes immediately.
            init_py = os.path.join(forged_pkg, "__init__.py")
            with open(init_py, "a", encoding="utf-8") as handle:
                handle.write("\n# mid-run mutation check\n")
            h2 = compute_source_tree_hash(forged_pkg)
            self.assertNotEqual(h1, h2)

            # Self-check includes build_identity.
            cfg = load_config(cwd=forge_home, overrides={"bare": True, "profile": "eval"})
            sc = run_self_check(forge_home, cfg)
            self.assertTrue(sc["ok"])
            self.assertIn("build_identity", sc)
            self.assertEqual(sc["build_identity"]["version"], __version__)

    def test_private_scratch_root_isolates_tmp_writes_and_edits(self):
        """`/tmp/...` writes and edits land in the trial scratch root and never pollute workspace git diff."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_workspace(ws)
            cfg = load_config(
                cwd=ws,
                overrides={"bare": True, "profile": "eval", "eval_enforcement": True, "protect_baseline_tests": True},
            )
            ctx = {
                "cwd": ws,
                "scratch_root": scratch,
                "allowed_paths": ["src/**"],
                "mutated_paths": [],
                "file_snapshots": {},
                "config": cfg,
            }
            w_tool = make_write_tool(ctx)
            e_tool = make_edit_tool(ctx)
            r_tool = make_read_slice_tool(ctx)
            b_tool = make_bash_scoped_tool(ctx)

            # Writing to /tmp/repro_probe.py succeeds even when allowed_paths is narrowed to src/**!
            w_res = w_tool.fn(path="/tmp/repro_probe.py", content="val = 40\nprint(val + 2)\n")
            self.assertIn("@scratch/repro_probe.py", w_res)
            self.assertTrue(os.path.isfile(os.path.join(scratch, "repro_probe.py")))
            self.assertFalse(os.path.exists("/tmp/repro_probe.py"))
            self.assertEqual(ctx["mutated_paths"], [])

            # Editing /tmp/repro_probe.py updates the file in scratch without touching mutated_paths.
            e_res = e_tool.fn(
                path="/tmp/repro_probe.py",
                edits=[{"oldText": "val = 40", "newText": "val = 99"}],
            )
            self.assertIn("Edited @scratch/repro_probe.py", e_res)
            self.assertEqual(ctx["mutated_paths"], [])

            # Reading /tmp/repro_probe.py returns the updated scratch file.
            r_res = r_tool.fn(path="/tmp/repro_probe.py")
            self.assertIn("val = 99", r_res)

            # Shell execution targeting /tmp/repro_probe.py automatically maps to scratch_root.
            b_res = b_tool.fn(command="python3 /tmp/repro_probe.py")
            self.assertIn("[exit_code=0]", b_res)
            self.assertIn("101", b_res)

            # Container commands (`./tb_exec`) keep container `/tmp` intact.
            tb_cmd = "./tb_exec 'ls /tmp/kv-ready'"
            self.assertEqual(rewrite_shell_tmp_to_scratch(tb_cmd, scratch), tb_cmd)

            # Workspace git status remains 100% clean.
            st = subprocess.run(["git", "status", "--porcelain"], cwd=ws, capture_output=True, text=True, check=True)
            self.assertEqual(st.stdout.strip(), "")

    def test_host_mutation_and_benchmark_scan_refusals(self):
        """`calibrate_bash_command` blocks site-packages writes, metadata probes, and host task-id scans."""
        cfg = {"eval_enforcement": True}
        with tempfile.TemporaryDirectory() as ws:
            r_site = calibrate_bash_command(
                "cp app.py /opt/venv/lib/python3.12/site-packages/pkg/app.py",
                ws,
                config=cfg,
            )
            self.assertIn("[CALIBRATION_REFUSED]", r_site)

            r_scan = calibrate_bash_command(
                "find ../../ -name '*sage_scicode_008*'",
                ws,
                config=cfg,
            )
            self.assertIn("[CALIBRATION_REFUSED]", r_scan)

            r_meta = calibrate_bash_command("cat .sage_baseline_tests.json", ws, config=cfg)
            self.assertIn("[CALIBRATION_REFUSED]", r_meta)

            # Normal workspace pytest command passes cleanly.
            self.assertEqual(calibrate_bash_command("pytest -q tests/test_app.py", ws, config=cfg), "")

    def test_harness_metadata_hidden_across_all_discovery_tools(self):
        """`.hotfix`, `.tfc`, and `.sage_baseline_tests.json` never appear in ls/find/grep/repo_map/outline/ast_search."""
        with tempfile.TemporaryDirectory() as ws:
            _init_git_workspace(ws)
            os.makedirs(os.path.join(ws, ".hotfix"), exist_ok=True)
            os.makedirs(os.path.join(ws, ".tfc"), exist_ok=True)
            with open(os.path.join(ws, ".hotfix", "settings.json"), "w", encoding="utf-8") as h:
                h.write('{"secret_marker": "META_LEAK_TOKEN"}\n')
            with open(os.path.join(ws, ".sage_baseline_tests.json"), "w", encoding="utf-8") as h:
                h.write('{"tests/test_secret.py": "META_LEAK_TOKEN"}\n')

            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            ctx = {"cwd": ws, "config": cfg}
            ls_out = make_ls_tool(ctx).fn(path=".")
            find_out = make_find_tool(ctx).fn(pattern="*")
            grep_out = make_grep_tool(ctx).fn(pattern="META_LEAK_")
            rmap_out = make_repo_map_tool(ctx).fn(query="compute_answer")
            rout_out = make_repo_outline_tool(ctx).fn(path=".")
            ast_out = make_ast_search_tool(ctx).fn(pattern="compute_answer")

            for label, output in (
                ("ls", ls_out),
                ("find", find_out),
                ("grep", grep_out),
                ("repo_map", rmap_out),
                ("repo_outline", rout_out),
                ("ast_search", ast_out),
            ):
                self.assertNotIn(".sage_baseline_tests.json", output, msg=label)
                self.assertNotIn(".hotfix", output, msg=label)
                self.assertNotIn("META_LEAK_TOKEN", output, msg=label)

            facts = format_environment_fact_block({"tracked_file_count": 10}, eval_mode=True)
            self.assertIn("internal harness metadata is not part of the task", facts)

    def test_trace_helpers_strip_cd_and_extract_error_codes(self):
        """Trace helpers strip leading no-op `cd`, preserve grep args, and tag error/network events."""
        with tempfile.TemporaryDirectory() as ws:
            cmd = "cd %s && pytest -q" % ws
            self.assertEqual(strip_noop_leading_cd(cmd, cwd=ws), "pytest -q")
            summary = summarize_tool_args_for_trace("bash_scoped", {"command": cmd, "timeout": 30}, cwd=ws)
            self.assertEqual(summary["command"], "pytest -q")

            grep_sum = summarize_tool_args_for_trace(
                "grep",
                {"pattern": "def foo", "path": "src", "mode": "files_only", "file_glob": "*.py"},
            )
            self.assertEqual(grep_sum["mode"], "files_only")
            self.assertEqual(grep_sum["file_glob"], "*.py")

            self.assertEqual(extract_tool_error_code("Error [RECON_REDIRECT]: stop"), "RECON_REDIRECT")
            self.assertEqual(extract_tool_error_code("Error [DRAFT_GATE_LOCKED]: draft now"), "DRAFT_GATE_LOCKED")
            self.assertEqual(
                extract_tool_error_code("Error: Write denied: 'a.py' is outside this specialist's allowed_paths lease (src/**)."),
                "LEASE_DENIED",
            )
            self.assertTrue(
                detect_network_attempt("bash_scoped", {"command": "curl -s https://api.github.com/repos/x/y"})
            )
            self.assertFalse(
                detect_network_attempt("bash_scoped", {"command": "curl -s http://127.0.0.1:8000/health"})
            )


if __name__ == "__main__":
    unittest.main()
