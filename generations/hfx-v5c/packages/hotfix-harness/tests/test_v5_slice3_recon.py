"""V5 Slice 3 spot-check suite: calibrated reconnaissance, grep modes, ast_search, JSON schema preview, and 256KB shell cap."""

import json
import os
import tempfile
import time
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.prompt.skills import discover_extra_skills
from hotfix_harness.tools import (
    build_specialist_tools,
    ensure_recon_toolchain,
    format_recon_toolchain_header,
    make_ast_search_tool,
)
from hotfix_harness.tools.bash_scoped import calibrate_bash_command, make_bash_scoped_tool
from hotfix_harness.tools.read_slice import make_read_slice_tool
from hotfix_harness.tools.search import make_grep_tool


class V5Slice3ReconTests(unittest.TestCase):
    """Validate Slice 3 calibrated reconnaissance tools, toolchain linking, and shell guards."""

    def test_toolchain_discovery_and_specialist_discovery_tool_restoration(self):
        """ensure_recon_toolchain populates ~/.hotfix/bin and builder/debugger/architect get discovery tools."""
        with tempfile.TemporaryDirectory() as home_tmp, tempfile.TemporaryDirectory() as cwd_tmp:
            manifest = ensure_recon_toolchain(home_dir=home_tmp, force_refresh=True)
            self.assertTrue(os.path.isdir(manifest["bin_dir"]))
            header = format_recon_toolchain_header(home_dir=home_tmp)
            self.assertIn("Recon CLI Available:", header)

            ctx = {
                "cwd": cwd_tmp,
                "home_dir": home_tmp,
                "config": DEFAULT_CONFIG,
                "artifact_store": ArtifactStore(os.path.join(cwd_tmp, ".hotfix")),
                "calibrator": default_calibrator(),
            }
            for role in ("scout", "architect", "builder", "debugger"):
                names = [t.name for t in build_specialist_tools(role, ctx)]
                for expected in ("find", "ls", "repo_map", "ast_search", "grep", "read_slice"):
                    self.assertIn(expected, names, "Role %s missing %s" % (role, expected))

            skills = [s["name"] for s in discover_extra_skills(cwd=cwd_tmp, home_dir=home_tmp)]
            self.assertIn("filesystem-reconnaissance", skills)

    def test_grep_progressive_modes_minified_line_guard_and_hotfix_exclusion(self):
        """grep supports files_only, count, fixed_strings, 240-col minified line guard, and excludes .hotfix/."""
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".hotfix"), exist_ok=True)
            with open(os.path.join(tmp, ".hotfix", "secret_trace.txt"), "w", encoding="utf-8") as h:
                h.write("NEEDLE_TOKEN = 999\n")
            with open(os.path.join(tmp, "mod_a.py"), "w", encoding="utf-8") as h:
                h.write("def compute():\n    NEEDLE_TOKEN = 1\n    return NEEDLE_TOKEN\n")
            with open(os.path.join(tmp, "bundle.min.js"), "w", encoding="utf-8") as h:
                h.write("var x='" + ("A" * 40000) + "'; NEEDLE_TOKEN(a+b); var y='" + ("B" * 40000) + "';\n")

            ctx = {
                "cwd": tmp,
                "config": DEFAULT_CONFIG,
                "artifact_store": ArtifactStore(os.path.join(tmp, ".hotfix")),
                "calibrator": default_calibrator(),
            }
            grep_tool = make_grep_tool(ctx)

            files_out = grep_tool.fn(pattern="NEEDLE_TOKEN", mode="files_only")
            self.assertIn("mod_a.py", files_out)
            self.assertNotIn(".hotfix", files_out)

            count_out = grep_tool.fn(pattern="NEEDLE_TOKEN", mode="count", file_glob="*.py")
            self.assertIn("mod_a.py:2", count_out)
            self.assertNotIn("bundle.min.js", count_out)

            literal_out = grep_tool.fn(pattern="NEEDLE_TOKEN(a+b)", fixed_strings=True)
            self.assertIn("bundle.min.js", literal_out)
            # 80KB minified line is strictly clamped near 240 cols instead of dumping 80KB!
            self.assertLess(len(literal_out), 1200)

    def test_ast_search_finds_definitions_and_call_sites(self):
        """ast_search locates function/class definitions and call sites with exact line spans."""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "engine.py"), "w", encoding="utf-8") as h:
                h.write(
                    "class CoreRunner:\n"
                    "    def dispatch_wave(self, items):\n"
                    "        return len(items)\n\n"
                    "def run_all():\n"
                    "    r = CoreRunner()\n"
                    "    return r.dispatch_wave([1, 2, 3])\n"
                )
            ctx = {
                "cwd": tmp,
                "config": DEFAULT_CONFIG,
                "artifact_store": ArtifactStore(os.path.join(tmp, ".hotfix")),
                "calibrator": default_calibrator(),
            }
            ast_tool = make_ast_search_tool(ctx)

            cls_out = ast_tool.fn(pattern="CoreRunner", kind="class")
            self.assertIn("engine.py:1-3", cls_out)

            call_out = ast_tool.fn(pattern="dispatch_wave", kind="call")
            self.assertIn("engine.py:7-7", call_out)
            self.assertIn("r.dispatch_wave", call_out)

    def test_read_slice_large_json_and_jsonl_schema_preview(self):
        """read_slice on >50KB .json/.jsonl returns <800-token schema preview unless explicit range is given."""
        with tempfile.TemporaryDirectory() as tmp:
            big_json = os.path.join(tmp, "catalog.json")
            payload = {
                "version": "1.0",
                "models": [{"id": "m_%d" % i, "context": 128000, "desc": "x" * 180} for i in range(400)],
                "metadata": {"owner": "hotfix"},
            }
            with open(big_json, "w", encoding="utf-8") as h:
                json.dump(payload, h, indent=2)
            self.assertGreater(os.path.getsize(big_json), 50 * 1024)

            big_jsonl = os.path.join(tmp, "events.jsonl")
            with open(big_jsonl, "w", encoding="utf-8") as h:
                for i in range(600):
                    h.write(json.dumps({"seq": i, "event": "step", "blob": "z" * 120}) + "\n")
            self.assertGreater(os.path.getsize(big_jsonl), 50 * 1024)

            cal = default_calibrator()
            ctx = {
                "cwd": tmp,
                "config": DEFAULT_CONFIG,
                "artifact_store": ArtifactStore(os.path.join(tmp, ".hotfix")),
                "calibrator": cal,
            }
            rs = make_read_slice_tool(ctx)

            preview_json = rs.fn(path="catalog.json")
            self.assertIn("Top-Level JSON Object", preview_json)
            self.assertIn("models (list, len=400)", preview_json)
            self.assertLessEqual(cal.estimate_text(preview_json), 800)

            preview_jsonl = rs.fn(path="events.jsonl")
            self.assertIn("JSON Lines (600 records)", preview_jsonl)
            self.assertIn("seq (int)", preview_jsonl)
            self.assertLessEqual(cal.estimate_text(preview_jsonl), 800)

            # Explicit end_line still reads exact numbered lines!
            exact = rs.fn(path="catalog.json", start_line=1, end_line=10)
            self.assertIn("[File catalog.json | lines 1-10", exact)

    def test_bash_scoped_calibration_governor_and_live_256kb_stream_cap(self):
        """bash_scoped blocks interactive/catastrophic commands and terminates >256KB streams live."""
        with tempfile.TemporaryDirectory() as tmp:
            huge_file = os.path.join(tmp, "dump.log")
            with open(huge_file, "w", encoding="utf-8") as h:
                h.write("L" * (320 * 1024))

            self.assertIn("Interactive", calibrate_bash_command("vim dump.log", tmp))
            self.assertIn("Interactive", calibrate_bash_command("tail -f dump.log", tmp))
            self.assertIn("Interactive", calibrate_bash_command("python3", tmp))
            self.assertIn("Unpruned", calibrate_bash_command("find / -name '*.py'", tmp))
            self.assertIn("256 KB", calibrate_bash_command("cat dump.log", tmp))
            # Piped cat (`cat dump.log | head -c 100`) is allowed!
            self.assertEqual(calibrate_bash_command("cat dump.log | head -c 100", tmp), "")

            ctx = {
                "cwd": tmp,
                "config": DEFAULT_CONFIG,
                "artifact_store": ArtifactStore(os.path.join(tmp, ".hotfix")),
                "calibrator": default_calibrator(),
            }
            bash_tool = make_bash_scoped_tool(ctx)

            # Live stream cap terminates runaway 5MB generator in <2s!
            t0 = time.monotonic()
            out = bash_tool.fn(command="python3 -c \"print('X' * 5000000)\"")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 3.0)
            self.assertTrue("256 KB" in out or "obs_" in out)


if __name__ == "__main__":
    unittest.main()
