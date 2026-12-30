"""neo-05 variants stamp from the working folder and can be frozen into a temp tree."""

import json
import os
import shutil
import tempfile
import unittest

from hotfix_harness.ext.version_forge import read_generation_folder, stamp_variant_build


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
PARENT = os.path.join(REPO_ROOT, "generations", "neo-05")


class Neo05VariantTests(unittest.TestCase):
    """A variant is the neo-05 tree with a stamp, not a second source tree."""

    def test_stamp_reports_the_variant_id(self):
        """Stamping a copy of neo-05 makes the tree declare the variant id."""
        if not os.path.isdir(PARENT):
            self.skipTest("generations/neo-05 is not in this checkout")
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "build")
            shutil.copytree(PARENT, dest)
            for profile_id, label in (("neo-05a", "HFX-SPARK"), ("neo-05b", "HFX-FLAME"), ("neo-05c", "HFX-BLAZE")):
                copy = os.path.join(tmp, profile_id)
                if os.path.isdir(copy):
                    shutil.rmtree(copy)
                shutil.copytree(PARENT, copy)
                stamp_variant_build(copy, profile_id)
                init_path = os.path.join(copy, "packages", "hotfix-harness", "src", "hotfix_harness", "__init__.py")
                with open(init_path, "r", encoding="utf-8") as handle:
                    text = handle.read()
                self.assertIn('HARNESS_ID = "%s"' % profile_id, text)
                self.assertIn('HARNESS_GENERATION = "%s"' % label, text)
                stamp = os.path.join(copy, "packages", "hotfix-harness", "src", "hotfix_harness", "NEO_PROFILE.json")
                with open(stamp, "r", encoding="utf-8") as handle:
                    doc = json.load(handle)
                self.assertEqual(doc["profile"], profile_id)

    def test_freeze_variant_writes_a_readable_folder(self):
        """--variant writes a frozen folder that read_generation_folder accepts."""
        if not os.path.isdir(PARENT):
            self.skipTest("generations/neo-05 is not in this checkout")
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(REPO_ROOT, "scripts", "freeze_generation.py")
            proc = subprocess.run(
                [sys.executable, script, "--variant", "neo-05a", "--out-root", tmp, "--force"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            folder = os.path.join(tmp, "neo-05a")
            doc = read_generation_folder(folder)
            self.assertEqual(doc["id"], "neo-05a")
            self.assertEqual(doc["harness_id"], "neo-05a")
            self.assertFalse(doc.get("working"))


if __name__ == "__main__":
    unittest.main()
