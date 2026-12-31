"""Hyperlog parsers, triggers, redaction, packing, and the launch flag.

These tests stay inside a temporary directory. They do not sample live
processes, start a TUI, or call a model. See docs/TESTING.md.
"""

import json
import os
import tempfile
import unittest
import zipfile

from hotfix_coder.hyperlog import bundle, platforms, probe, recorder
from hotfix_coder import cli


PS_TABLE = """\
  10     1    10   2048   1.5 S    /usr/bin/login
  20    10    20   4096  12.0 R    /Users/pat/.local/bin/hotfix
  21    20    21   1024   0.0 S    /usr/bin/python /path/engine_host.py
  22    21    21    512   0.0 S    git status
"""

PROC_STATUS = """\
Name:	python
State:	S (sleeping)
PPid:	20
VmSize:	   10000 kB
VmRSS:	    2048 kB
VmSwap:	     512 kB
Threads:	4
"""

SMAPS = """\
Rss:                2048 kB
Pss:                1800 kB
Swap:                512 kB
"""

VM_STAT = """\
Mach Virtual Memory Statistics: (page size of 4096 bytes)
Pages free:                               1000.
Pages inactive:                           2000.
Pages speculative:                         500.
Pages purgeable:                           100.
"""

MEMINFO = """\
MemTotal:        8000000 kB
MemFree:          100000 kB
MemAvailable:    2000000 kB
SwapTotal:       1000000 kB
SwapFree:         400000 kB
"""


class HyperlogPlatformTests(unittest.TestCase):
    """Process-table and memory parsers used by the recorder."""

    def test_parse_ps_table_reads_pid_rss_and_command(self):
        rows = platforms.parse_ps_table(PS_TABLE)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1]["pid"], 20)
        self.assertEqual(rows[1]["rss_bytes"], 4096 * 1024)
        self.assertIn("hotfix", rows[1]["command"])

    def test_parse_proc_status_and_smaps_rollup(self):
        status = platforms.parse_proc_status(PROC_STATUS)
        self.assertEqual(status["ppid"], 20)
        self.assertEqual(status["rss_bytes"], 2048 * 1024)
        self.assertEqual(status["threads"], 4)
        rollup = platforms.parse_smaps_rollup(SMAPS)
        self.assertEqual(rollup["pss_bytes"], 1800 * 1024)
        self.assertEqual(rollup["swap_bytes"], 512 * 1024)

    def test_linux_memory_prefers_pss_plus_swap(self):
        memory = platforms.memory_for_pid(1, status_text=PROC_STATUS, smaps_text=SMAPS)
        self.assertTrue(memory["ok"])
        self.assertEqual(memory["resident_bytes"], 2048 * 1024)
        self.assertEqual(memory["footprint_bytes"], (1800 + 512) * 1024)

    def test_vm_stat_available_memory_counts_reclaimable_pages(self):
        parsed = platforms.parse_vm_stat(VM_STAT)
        self.assertEqual(parsed["available_bytes"], (1000 + 2000 + 500 + 100) * 4096)

    def test_meminfo_reports_available_and_swap(self):
        parsed = platforms.parse_meminfo(MEMINFO)
        self.assertEqual(parsed["available_bytes"], 2000000 * 1024)
        self.assertEqual(parsed["swap_used_bytes"], 600000 * 1024)

    def test_swapusage_reads_used_megabytes(self):
        text = "total = 2048.00M  used = 816.69M  free = 1231.31M"
        self.assertEqual(platforms.parse_swapusage(text), int(816.69 * 1024 * 1024))


class HyperlogRecorderLogicTests(unittest.TestCase):
    """Role labels, ceiling math, snapshot triggers, and session tailing."""

    def test_classify_role_names_the_engine_host_and_the_interface(self):
        self.assertEqual(recorder.classify_role("python engine_host.py", 21, 20, 99), "engine_host")
        self.assertEqual(recorder.classify_role("/bin/hotfix", 20, 20, 99), "tui")
        self.assertFalse(recorder.is_hotfix_command("python /Users/pat/HOTFIX/scripts/hyperlog_check.py"))
        self.assertTrue(recorder.is_hotfix_command("/Users/pat/.local/bin/hotfix"))
        self.assertEqual(recorder.classify_role("recorder.py", 99, 20, 99), "recorder")

    def test_ceiling_defaults_to_three_gigabytes_on_a_sixteen_gigabyte_machine(self):
        ram = 16 * 1024 ** 3
        self.assertEqual(recorder.ceiling_bytes(ram), 3 * 1024 ** 3)

    def test_ceiling_uses_a_one_gigabyte_floor_and_zero_disarms(self):
        self.assertEqual(recorder.ceiling_bytes(2 * 1024 ** 3), 1 * 1024 ** 3)
        self.assertEqual(recorder.ceiling_bytes(16 * 1024 ** 3, override_gb=0), 0)
        self.assertEqual(recorder.ceiling_bytes(16 * 1024 ** 3, override_gb=2), 2 * 1024 ** 3)

    def test_jump_and_threshold_triggers_use_footprint(self):
        previous = {
            "by_pid": {7: {"footprint_bytes": 100}},
            "children": set(),
        }
        current = {
            "by_pid": {7: {"footprint_bytes": 100 + recorder.JUMP_BYTES}},
            "children": set(),
        }
        reasons = recorder.trigger_reasons(previous, current, set())
        self.assertTrue(any(reason.startswith("jump-7-") for reason in reasons))
        current["by_pid"][7]["footprint_bytes"] = 2 * 1024 ** 3
        reasons = recorder.trigger_reasons(previous, current, set())
        self.assertIn("threshold-7-%s" % (1 * 1024 ** 3), reasons)
        self.assertIn("threshold-7-%s" % (2 * 1024 ** 3), reasons)

    def test_over_ceiling_names_the_largest_python_pid(self):
        samples = [
            {"pid": 1, "role": "tui", "footprint_bytes": 100},
            {"pid": 2, "role": "engine_host", "footprint_bytes": 500},
            {"pid": 3, "role": "terminal", "footprint_bytes": 9000},
        ]
        offender = recorder.over_ceiling(samples, 400)
        self.assertEqual(offender["pid"], 2)
        self.assertIsNone(recorder.over_ceiling(samples, 0))

    def test_session_tail_reads_a_new_file_from_byte_zero(self):
        root = tempfile.mkdtemp(prefix="hyperlog-tail-")
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        sessions = os.path.join(root, "sessions", "work-abc")
        os.makedirs(sessions)
        dest = os.path.join(root, "session-events.jsonl")
        tail = recorder.SessionTail(os.path.join(root, "sessions"), dest, {})
        self.assertEqual(tail.poll(), [])
        path = os.path.join(sessions, "s1.events.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "hotfix_user_message", "text": "hello"}) + "\n")
        kinds = tail.poll()
        self.assertEqual(kinds, ["hotfix_user_message"])
        self.assertTrue(tail.seen_user)
        rows = bundle.read_jsonl(dest)
        self.assertEqual(rows[0]["event"]["text"], "hello")


class HyperlogProbeAndBundleTests(unittest.TestCase):
    """Marks, audit rows, analysis, redaction, and the fail-closed zip scan."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="hyperlog-bundle-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        self.home = os.path.join(self.root, "home")
        self.record = os.path.join(self.home, "hyperlog", "rec1")
        os.makedirs(self.record)

    def test_mark_writes_a_json_line_when_the_record_dir_is_set(self):
        old = os.environ.get("HOTFIX_HYPERLOG_DIR")
        os.environ["HOTFIX_HYPERLOG_DIR"] = self.record
        self.addCleanup(lambda: os.environ.__setitem__("HOTFIX_HYPERLOG_DIR", old) if old is not None else os.environ.pop("HOTFIX_HYPERLOG_DIR", None))
        probe.mark("call_begin", call="submit")
        rows = bundle.read_jsonl(os.path.join(self.record, "marks.jsonl"))
        self.assertEqual(rows[0]["name"], "call_begin")
        self.assertEqual(rows[0]["call"], "submit")

    def test_audit_row_records_an_open_path_and_mode(self):
        probe._STATE["seen_paths"] = set()
        probe._STATE["audit_capped"] = False
        probe._STATE["role"] = "engine_host"
        row = probe._audit_row("open", ("/tmp/Photos/a.journal", "r"))
        self.assertEqual(row["path"], "/tmp/Photos/a.journal")
        self.assertEqual(row["detail"], "r")
        self.assertEqual(row["event"], "open")

    def test_analysis_reports_peak_footprint_and_a_missing_reply(self):
        processes = os.path.join(self.record, "processes.jsonl")
        with open(processes, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "time": "2026-12-31T18:00:00.000Z",
                "processes": [{"pid": 9, "role": "engine_host", "footprint_bytes": 40, "resident_bytes": 40, "command": "engine_host.py"}],
            }) + "\n")
            handle.write(json.dumps({
                "time": "2026-12-31T18:00:02.000Z",
                "processes": [{
                    "pid": 9,
                    "role": "engine_host",
                    "footprint_bytes": 600 * 1024 * 1024,
                    "resident_bytes": 80 * 1024 * 1024,
                    "command": "engine_host.py",
                }],
            }) + "\n")
        with open(os.path.join(self.record, "session-events.jsonl"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "time": "2026-12-31T18:00:01.000Z",
                "event": {"type": "hotfix_user_message", "text": "hello"},
            }) + "\n")
        bundle.write_json(os.path.join(self.record, "stop.json"), {"reason": "watch_pid_exited", "reply": False})
        analysis = bundle.analyze_record(self.record)
        self.assertFalse(analysis["reply_arrived"])
        self.assertTrue(analysis["user_message"])
        self.assertEqual(analysis["peaks"][0]["peak_footprint_bytes"], 600 * 1024 * 1024)
        self.assertTrue(analysis["resident_footprint_divergence"])

    def test_pack_redacts_a_secret_and_writes_the_zip(self):
        secret = "sk-or-test-secret-value"
        bundle.write_json(os.path.join(self.home, "secrets.json"), {"OPENROUTER_API_KEY": secret})
        bundle.write_json(os.path.join(self.record, "manifest.json"), {
            "record_id": "rec1",
            "hotfix_version": "0.18.5",
            "cwd": "/tmp/work",
            "argv": ["hotfix"],
        })
        with open(os.path.join(self.record, "recorder.log"), "w", encoding="utf-8") as handle:
            handle.write("key %s\n" % secret)
        with open(os.path.join(self.record, "doctor.txt"), "w", encoding="utf-8") as handle:
            handle.write("doctor skipped in test\n")
        zip_path = bundle.pack_record(self.record, self.home)
        self.assertTrue(os.path.isfile(zip_path))
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            self.assertIn("README.md", names)
            self.assertIn("analysis.json", names)
            self.assertIn("redaction-report.json", names)
            blob = archive.read("recorder.log").decode("utf-8")
        self.assertNotIn(secret, blob)
        self.assertIn("[redacted]", blob)

    def test_pack_refuses_a_zip_that_still_contains_a_secret(self):
        secret = "super-secret-token-value"
        zip_path = os.path.join(self.root, "leak.zip")
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("note.txt", "token %s" % secret)
        self.assertTrue(bundle.zip_contains_secret(zip_path, [secret]))
        self.assertFalse(bundle.zip_contains_secret(zip_path, ["other-secret-value"]))

    def test_settings_toggle_writes_hyperlog_on_and_off(self):
        bundle.set_settings_enabled(self.home, True)
        self.assertTrue(bundle.settings_enabled(self.home))
        bundle.set_settings_enabled(self.home, False)
        self.assertFalse(bundle.settings_enabled(self.home))

    def test_opt_in_reads_the_flag_the_environment_and_the_setting(self):
        self.assertTrue(bundle.opted_in(["--hyperlog"], self.home, environ={}))
        self.assertTrue(bundle.opted_in([], self.home, environ={"HOTFIX_HYPERLOG": "1"}))
        bundle.set_settings_enabled(self.home, True)
        self.assertTrue(bundle.opted_in([], self.home, environ={}))
        bundle.set_settings_enabled(self.home, False)
        self.assertFalse(bundle.opted_in([], self.home, environ={}))

    def test_hyperlog_flag_is_stripped_before_an_older_generation_sees_argv(self):
        kept = bundle.strip_hyperlog_flag(["--hyperlog", "--cwd", "/tmp", "--hyperlog=1", "neo-v7"])
        self.assertEqual(kept, ["--cwd", "/tmp", "neo-v7"])
        self.assertEqual(cli._strip_hyperlog(["--hyperlog", "--repl"]), ["--repl"])

    def test_cli_hyperlog_on_and_status_use_the_home_directory(self):
        from io import StringIO

        home = os.path.join(self.root, "cli-home")
        os.makedirs(home)
        out = StringIO()
        self.assertEqual(bundle.run_cli(["on"], home_dir=home, out=out), 0)
        self.assertTrue(bundle.settings_enabled(home))
        out = StringIO()
        self.assertEqual(bundle.run_cli(["status"], home_dir=home, out=out), 0)
        self.assertIn("Hyperlog setting: on", out.getvalue())
