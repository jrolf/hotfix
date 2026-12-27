"""The text of the per-minute entry on each system. Nothing is installed."""

import os
import plistlib
import tempfile
import unittest

from hotfix_harness.routines import notify, store, waker


FACTS = {
    "label": "com.hotfix.routines",
    "argv": ["/opt/my python/bin/python", "/opt/hotfix/tick.py"],
    "environment": {"HOTFIX_HOME": "/home/ann/.hotfix", "PATH": "/usr/bin"},
    "log": "/home/ann/.hotfix/routines/tick.log",
}


class WakerTextTests(unittest.TestCase):
    """One entry, three systems."""

    def test_launch_agent(self):
        document = plistlib.loads(waker.launch_agent(FACTS).encode("utf-8"))
        self.assertEqual(document["ProgramArguments"], FACTS["argv"])
        self.assertEqual(document["StartInterval"], 60)
        self.assertTrue(document["AbandonProcessGroup"])

    def test_systemd_units(self):
        service, timer = waker.systemd_units(FACTS)
        self.assertIn('ExecStart="/opt/my python/bin/python" "/opt/hotfix/tick.py"', service)
        self.assertIn("KillMode=process", service)
        self.assertIn("OnCalendar=*-*-* *:*:00", timer)

    def test_crontab_line_is_replaced_and_removed_without_touching_others(self):
        mine = "0 1 * * * backup"
        once = waker.with_crontab_line(mine + "\n", FACTS, True)
        twice = waker.with_crontab_line(once, FACTS, True)
        self.assertEqual(once, twice)
        self.assertIn("'/opt/my python/bin/python'", twice)
        self.assertEqual(waker.with_crontab_line(twice, FACTS, False), mine + "\n")

    def test_windows_task_opens_no_window(self):
        self.assertIn(", 0, False", waker.windows_script(FACTS))
        argv = waker.windows_argv(FACTS, "C:\\h\\tick.vbs")
        self.assertEqual(argv[argv.index("/TR") + 1], 'wscript.exe "C:\\h\\tick.vbs"')

    def test_another_home_gets_its_own_label(self):
        self.assertEqual(waker.label(os.path.expanduser("~/.hotfix")), "com.hotfix.routines")
        self.assertNotEqual(waker.label("/tmp/other-home"), "com.hotfix.routines")

    def test_an_entry_deleted_outside_hotfix_reads_as_off(self):
        with tempfile.TemporaryDirectory() as home:
            path = os.path.join(home, "entry.plist")
            store.update_scheduler(lambda state: state.update({"entry": {"argv": [], "path": path}}), home)
            self.assertFalse(waker.is_on(home))
            open(path, "w").close()
            self.assertTrue(waker.is_on(home))

    def test_notifications_per_system(self):
        self.assertEqual(notify.notification_argv('Say "hi"', "b", "darwin")[2],
                         'display notification "b" with title "Say \\"hi\\""')
        self.assertIn("it''s", notify.notification_argv("it's", "b", "win32")[-1])
        self.assertEqual(notify.notification_argv("t", "b", "linux", which=lambda name: None), [])


if __name__ == "__main__":
    unittest.main()
