"""neo-06 variants stamp from the working folder and resolve to that folder."""

import json
import os
import shutil
import tempfile
import unittest

from hotfix_harness.ext.version_forge import (
    read_generation_folder,
    stamp_variant_build,
    variant_parent_id,
)
from hotfix_harness.generations import checkout_generation_folder


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
PARENT = os.path.join(REPO_ROOT, "generations", "neo-06")


class Neo06VariantTests(unittest.TestCase):
    """A 06 variant is the neo-06 tree with a stamp, not a second source tree."""

    def test_variant_resolves_to_the_neo06_folder(self):
        """Each 06 variant id names neo-06 as its parent folder."""
        if not os.path.isdir(PARENT):
            self.skipTest("generations/neo-06 is not in this checkout")
        for profile_id in ("neo-06a", "neo-06b", "neo-06c"):
            self.assertEqual(variant_parent_id(profile_id), "neo-06")
            folder = checkout_generation_folder(profile_id)
            self.assertEqual(os.path.basename(folder), "neo-06")

    def test_stamp_reports_the_variant_id(self):
        """Stamping a copy of neo-06 makes the tree declare the variant id."""
        if not os.path.isdir(PARENT):
            self.skipTest("generations/neo-06 is not in this checkout")
        with tempfile.TemporaryDirectory() as tmp:
            for profile_id, label in (("neo-06a", "NEO-06A"), ("neo-06b", "NEO-06B"), ("neo-06c", "NEO-06C")):
                copy = os.path.join(tmp, profile_id)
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

    def test_05_variants_still_resolve_to_neo05(self):
        """Generalizing the parent lookup must not break the 05 variants."""
        parent = os.path.join(REPO_ROOT, "generations", "neo-05")
        if not os.path.isdir(parent):
            self.skipTest("generations/neo-05 is not in this checkout")
        self.assertEqual(variant_parent_id("neo-05a"), "neo-05")
        folder = checkout_generation_folder("neo-05a")
        self.assertEqual(os.path.basename(folder), "neo-05")
        doc = read_generation_folder(parent)
        self.assertEqual(doc["id"], "neo-05")


if __name__ == "__main__":
    unittest.main()
