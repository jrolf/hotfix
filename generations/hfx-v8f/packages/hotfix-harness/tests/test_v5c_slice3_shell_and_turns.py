"""Slice 3 unit and V5a corpus replay tests for Hotfix V5c shell & turn economy:

  1. Governor normalization (`2>/dev/null`, `2>&1`, `>/dev/null`, trailing `head`/`tail`/`wc`/`sort`,
     quote-aware pipe splitting) + full V5a command corpus replay verifying search/read commands
     with stderr/null redirects are classified while zero executable commands are misclassified.
  2. Leading no-op `cd` stripping before execution and trace recording.
  3. Zero-turn rewrite of simple unscoped recursive shell `grep` to native `grep` with 1-line notice.
  4. Sharpened `RECON_REDIRECT` naming exact native tool calls for requested files/patterns.
  5. `sed -i` / `perl -i` on workspace files rewritten (plain literal) or redirected to `edit`,
     while `/tmp` scratch edits remain allowed.
  6. `read_slice` deduplication on unchanged windows, one-time Zone 4 `BATCHING_REMINDER_NOTICE`,
     and tighter Lane B `DRAFT_GATE_LOCKED` thresholds when evidence pointers are present.
"""

import json
import os
import re
import subprocess
import tempfile
import unittest

from thoughtflow import MEMORY

from hotfix_harness.config import load_config
from hotfix_harness.roles.draft_gate import BATCHING_REMINDER_NOTICE, check_executor_draft_gate
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.tools.bash_scoped import (
    format_recon_redirect_suggestions,
    handle_inplace_shell_edit,
    is_pure_recon_shell_command,
    make_bash_scoped_tool,
    parse_simple_unscoped_shell_grep,
    strip_noop_leading_cd,
)
from hotfix_harness.tools.read_slice import make_read_slice_tool
from hotfix_harness.tools.search import make_grep_tool, make_ls_tool


def _init_git_repo(path):
    """Create a small git workspace with two source files for search/edit/read tests."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@hotfix.local"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Hotfix Test"], cwd=path, check=True)
    os.makedirs(os.path.join(path, "pkg"), exist_ok=True)
    with open(os.path.join(path, "pkg", "calc.py"), "w", encoding="utf-8") as handle:
        handle.write("RATE = 10\n\ndef compute_total(val):\n    return val * RATE\n")
    with open(os.path.join(path, "pkg", "helper.py"), "w", encoding="utf-8") as handle:
        handle.write("from pkg.calc import compute_total\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


# Representative corpus covering the V5a search/read commands that previously bypassed the
# governor via `2>/dev/null`, `2>&1`, `| head`, quoted `|` regex alternation, and `git -C . log`,
# paired with real executable commands (heredocs, file redirects, pytest, python3, go test, ./tb_exec).
REPRESENTATIVE_SEARCH_CORPUS = [
    "cat TASK.md 2>/dev/null; ls -la; cat solution.py 2>/dev/null",
    'ls; cat TASK.md 2>/dev/null | head -50; ls tests 2>/dev/null; find . -name "*test*" -not -path "./.git/*" | head',
    'grep -rn "default_empty_label\\|radio_fields" django/contrib/admin/utils.py 2>/dev/null | head',
    'grep -rn "ITRS" astropy/coordinates/builtin_frames/*.py | grep -i "transform|register" | head -40',
    'cd "$(pwd)" && sed -n "2010,2045p" xarray/core/common.py 2>&1 | head -n 40',
    "ls src; ls src/matplotlib 2>/dev/null | head; find src -maxdepth 2 2>/dev/null | head -20",
    "find . -maxdepth 3 -type f 2>/dev/null | sort | wc -l",
]

REPRESENTATIVE_EXECUTABLE_CORPUS = [
    "pytest -q tests/test_calc.py 2>&1 | tail -n 30",
    "python3 -c \"import pkg.calc as c; assert c.compute_total(3) == 30\"",
    "cat > /tmp/check_probe.py <<'EOF'\nimport sys\nprint('ok')\nEOF",
    "echo 'marker' > output.txt && cat output.txt",
    "go test -count=1 ./config/... 2>&1 | head -n 40",
    "cargo test --lib 2>&1",
    "npm test 2>/dev/null",
    "./tb_exec 'ls -la /app 2>/dev/null | head'",
    "sed -i '' 's/RATE = 10/RATE = 20/' pkg/calc.py",
]


class TestV5cSlice3ShellAndTurnEconomy(unittest.TestCase):
    """Verify shell recon normalization, grep/sed rewrites, read dedup, and batching reminders."""

    def test_recon_governor_normalizes_null_redirects_and_replays_v5a_corpus(self):
        """Normalized governor catches `2>/dev/null | head` searches and misclassifies 0 executables."""
        for cmd in REPRESENTATIVE_SEARCH_CORPUS:
            self.assertTrue(is_pure_recon_shell_command(cmd), msg=f"Should classify as recon: {cmd!r}")
        for cmd in REPRESENTATIVE_EXECUTABLE_CORPUS:
            self.assertFalse(is_pure_recon_shell_command(cmd), msg=f"Must NOT classify executable as recon: {cmd!r}")

        # Also replay full 928-command V5a historical trajectory file when present locally
        # (kept relative to workspace parent so no personal path is hardcoded).
        repo_top = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".."))
        v5a_diag = os.path.join(
            repo_top,
            "eval-vault",
            "historical-runs",
            "sage50_v2_hfx-v5a_qwen4_35b_a3b",
            "trial_diagnostics.jsonl",
        )
        if os.path.isfile(v5a_diag):
            exec_re = re.compile(
                r"(?:<<|(?:^|[;&|]\s*)(?:env\s+|PYTHONPATH=\S+\s+)*(?:python3?|pytest|go\s+(?:test|build|vet|run)|cargo|npm|pnpm|yarn|"
                r"javac|scala|sbt|mvn|gradle|make|gcc|g\+\+|curl|wget|pip3?|unzip|tar|\./tb_exec|docker)\b)"
            )
            classified_total = 0
            exec_checked = 0
            with open(v5a_diag, "r", encoding="utf-8") as handle:
                for line in handle:
                    rec = json.loads(line)
                    for ev in rec.get("trajectory_events") or []:
                        if ev.get("tool") != "bash_scoped":
                            continue
                        act = str(ev.get("action") or "")
                        if act.startswith("[") and "] " in act:
                            act = act.split("] ", 1)[1]
                        if len(act) >= 175:
                            # Skip V5a entries truncated mid-quote by the legacy 180-char clip.
                            continue
                        if exec_re.search(act):
                            exec_checked += 1
                            self.assertFalse(
                                is_pure_recon_shell_command(act),
                                msg=f"V5a executable misclassified: {act!r}",
                            )
                        elif is_pure_recon_shell_command(act):
                            classified_total += 1
            self.assertGreaterEqual(exec_checked, 90)
            self.assertGreaterEqual(classified_total, 120)

    def test_noop_cd_strip_and_simple_unscoped_grep_rewrite(self):
        """Simple unscoped `grep -rn` runs through native `grep` with 1-line notice and 0 turn penalty."""
        with tempfile.TemporaryDirectory() as ws:
            _init_git_repo(ws)
            cfg = load_config(cwd=ws, overrides={
                "bare": True,
                "profile": "eval",
                "eval_enforcement": True,
                "enable_v8f_recon_translation": False,
            })
            ctx = {"cwd": ws, "config": cfg}
            bash_tool = make_bash_scoped_tool(ctx)

            cmd = "cd %s && grep -rn 'compute_total' . 2>/dev/null | head -20" % ws
            self.assertEqual(strip_noop_leading_cd(cmd, cwd=ws), "grep -rn 'compute_total' . 2>/dev/null | head -20")
            parsed = parse_simple_unscoped_shell_grep(cmd, cwd=ws)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["pattern"], "compute_total")
            self.assertEqual(parsed["limit"], 20)

            out = bash_tool.fn(command=cmd)
            self.assertIn("[exit_code=0]", out)
            self.assertIn("[Rewritten to native grep(", out)
            self.assertIn("pkg/calc.py", out)

            # Scoped `--include` grep is NOT rewritten (returns None from parser).
            self.assertIsNone(parse_simple_unscoped_shell_grep("grep -rn --include='*.py' RATE .", cwd=ws))

    def test_sharpened_recon_redirect_names_exact_native_tool_calls(self):
        """Streak redirect names exact `grep(...)` and `read_slice(...)` calls for the attempted command."""
        with tempfile.TemporaryDirectory() as ws:
            _init_git_repo(ws)
            cfg = load_config(
                cwd=ws,
                overrides={
                    "bare": True,
                    "profile": "eval",
                    "eval_enforcement": True,
                    "bash_recon_max_consecutive": 2,
                    "enable_v8f_recon_translation": False,
                },
            )
            ctx = {"cwd": ws, "config": cfg}
            bash_tool = make_bash_scoped_tool(ctx)

            bash_tool.fn(command="ls -la 2>/dev/null")
            bash_tool.fn(command="cat pkg/calc.py 2>/dev/null | head -20")
            redir = bash_tool.fn(command="sed -n '1,4p' pkg/calc.py && grep -rn 'compute_total' pkg")
            self.assertIn("Error [RECON_REDIRECT]", redir)
            self.assertIn("read_slice(path='pkg/calc.py', start_line=1, end_line=4)", redir)
            self.assertIn("grep(pattern='compute_total', path='pkg', mode='files_only')", redir)

    def test_inplace_sed_rewrites_literal_via_edit_and_redirects_regex(self):
        """Plain literal `sed -i` on workspace file rewrites via `edit` (recording mutated_paths); regex redirects."""
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as scratch:
            _init_git_repo(ws)
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            ctx = {
                "cwd": ws,
                "scratch_root": scratch,
                "mutated_paths": [],
                "file_originals": {},
                "config": cfg,
            }
            bash_tool = make_bash_scoped_tool(ctx)

            # 1. Plain literal `sed -i` rewrites cleanly through `edit`!
            res = bash_tool.fn(command="sed -i '' 's/RATE = 10/RATE = 25/' pkg/calc.py")
            self.assertIn("[Rewritten in-place sed to edit(", res)
            self.assertIn("pkg/calc.py", ctx["mutated_paths"])
            with open(os.path.join(ws, "pkg", "calc.py"), "r", encoding="utf-8") as handle:
                self.assertIn("RATE = 25", handle.read())

            # 2. Complex regex `sed -i` redirects to `edit(...)` without bypassing undo/lease.
            res_re = bash_tool.fn(command="sed -i '' 's/RATE = [0-9]+/RATE = 99/' pkg/calc.py")
            self.assertIn("Error [INPLACE_EDIT_REDIRECT]", res_re)

            # 3. Scratch `/tmp/...` `sed -i` passes through untouched (`handle_inplace_shell_edit` -> None).
            self.assertIsNone(handle_inplace_shell_edit("sed -i '' 's/a/b/' /tmp/probe.py", ctx))

    def test_read_slice_dedup_and_zone4_batching_reminder_and_lane_b_draft_gate(self):
        """Repeat `read_slice` returns compact pointer; 2 single-read turns trigger 1-shot batching tip; Lane B gate is tighter."""
        with tempfile.TemporaryDirectory() as ws:
            _init_git_repo(ws)
            cfg = load_config(cwd=ws, overrides={"bare": True, "profile": "eval", "eval_enforcement": True})
            ctx = {"cwd": ws, "config": cfg}
            r_tool = make_read_slice_tool(ctx)

            first = r_tool.fn(path="pkg/calc.py", start_line=1, end_line=10)
            self.assertIn("RATE = 10", first)
            second = r_tool.fn(path="pkg/calc.py", start_line=1, end_line=4)
            self.assertIn("[Duplicate read_slice skipped:", second)

            # Modify file on disk -> dedup invalidates automatically and returns fresh lines!
            with open(os.path.join(ws, "pkg", "calc.py"), "w", encoding="utf-8") as handle:
                handle.write("RATE = 42\n")
            third = r_tool.fn(path="pkg/calc.py", start_line=1, end_line=5)
            self.assertIn("RATE = 42", third)

            # Verify one-time Zone 4 batching reminder fires after 2 single-call read turns and never repeats.
            seen_prompts = []
            step = {"n": 0}

            class _BatchCheckLLM:
                service = "openai"

                def chat(self, messages, tools=None, params=None, stream_fn=None):
                    step["n"] += 1
                    seen_prompts.append(json.dumps(messages))
                    if step["n"] == 1:
                        return {"content": "", "tool_calls": [{"id": "c1", "name": "ls", "arguments": {"path": "."}}]}
                    if step["n"] == 2:
                        return {"content": "", "tool_calls": [{"id": "c2", "name": "grep", "arguments": {"pattern": "RATE"}}]}
                    if step["n"] == 3:
                        return {"content": "", "tool_calls": [{"id": "c3", "name": "ls", "arguments": {"path": "pkg"}}]}
                    return {"content": '{"status":"completed","summary":"ok","artifacts_written":[],"uncertainties":[]}', "tool_calls": []}

            events = []
            agent = MMUAgent(
                llm=_BatchCheckLLM(),
                tools=[make_ls_tool(ctx), make_grep_tool(ctx)],
                role_spec={"role": "builder", "hop": 1, "disposition": "Test builder."},
                config=cfg,
                max_iterations=5,
                emit_event=events.append,
            )
            mem = MEMORY()
            mem.add_msg("user", "Inspect workspace.")
            agent(mem)

            # Turn 3 prompt carries BATCHING_REMINDER_NOTICE; Turn 4 prompt does NOT repeat it!
            self.assertNotIn(BATCHING_REMINDER_NOTICE, seen_prompts[0])
            self.assertNotIn(BATCHING_REMINDER_NOTICE, seen_prompts[1])
            self.assertIn(BATCHING_REMINDER_NOTICE, seen_prompts[2])
            self.assertNotIn(BATCHING_REMINDER_NOTICE, seen_prompts[3])
            self.assertEqual(sum(1 for e in events if e.get("type") == "hotfix_batching_reminder"), 1)

            # Verify Lane B draft gate triggers at 8 steps when evidence_pointers exist (vs 14 on Lane A).
            gated_cfg = dict(cfg, enable_executor_draft_gate=True)
            self.assertEqual(
                check_executor_draft_gate(gated_cfg, "builder", False, 8, 50000, 800000, "grep", has_evidence_pointers=False),
                "",
            )
            self.assertIn(
                "DRAFT_GATE_LOCKED",
                check_executor_draft_gate(gated_cfg, "builder", False, 8, 50000, 800000, "grep", has_evidence_pointers=True),
            )


if __name__ == "__main__":
    unittest.main()
