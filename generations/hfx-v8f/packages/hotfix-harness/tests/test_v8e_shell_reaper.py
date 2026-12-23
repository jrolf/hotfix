"""V8E shell reaper: a timed-out command returns even when a child left the process group."""

import os
import tempfile
import time
import unittest

from hotfix_harness.tools.bash_scoped import _execute_scrubbed_shell
from hotfix_harness.tools.common import ToolError


_ESCAPED_CHILD = (
    "python3 -c \"import subprocess,sys; "
    "subprocess.Popen([sys.executable,'-c','import time; time.sleep(45)'], start_new_session=True)\"; "
    "sleep 60"
)


class ShellReaperTests(unittest.TestCase):
    """The reaper returns inside the timeout plus the teardown bound."""

    def tearDown(self):
        # The escaped child sleeps 45 s. Kill any leftover so a failed assertion does not
        # leave a process behind. The match is the child's own sleep, not the parent.
        os.system("pkill -f 'time.sleep(45)' >/dev/null 2>&1")

    def test_escaped_child_returns_under_six_seconds(self):
        started = time.monotonic()
        code, output = _execute_scrubbed_shell(
            _ESCAPED_CHILD,
            cwd=tempfile.gettempdir(),
            timeout=3,
            config={"enable_v8e_shell_reaper": True, "v8e_shell_teardown_s": 3, "profile": "eval"},
        )
        elapsed = time.monotonic() - started
        self.assertEqual(code, 124)
        self.assertIn("[Timed out after 3s]", output)
        self.assertLess(elapsed, 6.0, "reaper returned after %.1fs" % elapsed)

    def test_normal_command_keeps_exit_code_and_output(self):
        code, output = _execute_scrubbed_shell(
            "printf 'hello-v8e'",
            cwd=tempfile.gettempdir(),
            timeout=10,
            config={"enable_v8e_shell_reaper": True, "profile": "eval"},
        )
        self.assertEqual(code, 0)
        self.assertIn("hello-v8e", output)

    def test_large_output_keeps_head_and_tail(self):
        code, output = _execute_scrubbed_shell(
            "python3 -c \"print('H'*70000); print('T'*200000)\"",
            cwd=tempfile.gettempdir(),
            timeout=20,
            config={"enable_v8e_shell_reaper": True, "profile": "eval"},
        )
        self.assertEqual(code, 0)
        self.assertIn("middle output omitted", output)
        self.assertTrue(output.startswith("H") or "H" in output[:100])

    def test_cancel_raises_within_three_seconds(self):
        class _Cancel:
            def __init__(self):
                self._at = time.monotonic() + 0.4

            def is_set(self):
                return time.monotonic() >= self._at

        started = time.monotonic()
        with self.assertRaises(ToolError):
            _execute_scrubbed_shell(
                "sleep 30",
                cwd=tempfile.gettempdir(),
                timeout=20,
                cancel=_Cancel(),
                config={"enable_v8e_shell_reaper": True, "profile": "eval"},
            )
        self.assertLess(time.monotonic() - started, 3.0)

    def test_switch_off_still_runs_a_fast_command(self):
        code, output = _execute_scrubbed_shell(
            "printf 'legacy'",
            cwd=tempfile.gettempdir(),
            timeout=10,
            config={"enable_v8e_shell_reaper": False, "profile": "eval"},
        )
        self.assertEqual(code, 0)
        self.assertIn("legacy", output)
        self.assertNotIn("[teardown", output)


if __name__ == "__main__":
    unittest.main()
