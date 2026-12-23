"""F5: container path alias, trailing-path recovery, and the wider language list."""

import os
import tempfile
import unittest

from hotfix_harness.index.symbols import SOURCE_EXTENSIONS
from hotfix_harness.tools.common import ToolError, resolve_workspace_path


class V8FContainerAliasTests(unittest.TestCase):
    """The resolver maps container paths and recovers a real trailing suffix."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        mirror = os.path.join(self.root, "container_workdir")
        os.makedirs(mirror)
        with open(os.path.join(mirror, "filter.py"), "w") as handle:
            handle.write("print('filter')\n")
        pkg = os.path.join(self.root, "pkg")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "mod.py"), "w") as handle:
            handle.write("VALUE = 1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _cfg(self, **extra):
        cfg = {
            "profile": "eval",
            "enable_v8f_container_alias": True,
            "v8f_container_workdir": "/app",
        }
        cfg.update(extra)
        return cfg

    def test_container_prefix_maps_onto_mirror(self):
        abs_path, label = resolve_workspace_path(
            self.root,
            "/app/filter.py",
            config=self._cfg(),
        )
        self.assertEqual(label, "container_workdir/filter.py")
        self.assertTrue(abs_path.endswith(os.path.join("container_workdir", "filter.py")))

    def test_wrong_leading_folder_recovers_trailing_file(self):
        abs_path, label = resolve_workspace_path(
            self.root,
            "/wrong/pkg/mod.py",
            config=self._cfg(),
        )
        self.assertEqual(label, "pkg/mod.py")
        self.assertTrue(os.path.isfile(abs_path))

    def test_one_component_remainder_still_raises(self):
        with open(os.path.join(self.root, "mod.py"), "w") as handle:
            handle.write("X = 1\n")
        with self.assertRaises(ToolError):
            resolve_workspace_path(self.root, "/elsewhere/mod.py", config=self._cfg())

    def test_etc_passwd_still_raises(self):
        with self.assertRaises(ToolError):
            resolve_workspace_path(self.root, "/etc/passwd", config=self._cfg())

    def test_switch_off_raises_on_container_path(self):
        with self.assertRaises(ToolError):
            resolve_workspace_path(
                self.root,
                "/app/filter.py",
                config=self._cfg(enable_v8f_container_alias=False),
            )

    def test_scala_is_a_source_extension(self):
        self.assertIn(".scala", SOURCE_EXTENSIONS)
