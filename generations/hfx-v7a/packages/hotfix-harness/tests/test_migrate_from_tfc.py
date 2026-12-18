"""migrate_from_tfc preserves mode 0600 on secrets."""

import os
import stat
import tempfile
import unittest

from hotfix_harness.sovereignty.migrate import migrate_from_tfc


class MigrateFromTfcTests(unittest.TestCase):
    def test_secrets_stay_mode_0600(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dest:
            sec = os.path.join(src, "secrets.json")
            with open(sec, "w", encoding="utf-8") as handle:
                handle.write('{"API_KEY": "x"}\n')
            os.chmod(sec, stat.S_IMODE(0o600))
            report = migrate_from_tfc(source_home=src, dest_home=dest)
            self.assertTrue(report.get("ok"))
            out = os.path.join(dest, "secrets.json")
            self.assertTrue(os.path.isfile(out))
            mode = stat.S_IMODE(os.stat(out).st_mode)
            self.assertEqual(mode, 0o600)