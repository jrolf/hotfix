"""V7a launch-anywhere guards: the terminal works from any directory on the machine.

A person starts `hotfix` wherever they happen to be. Most directories can hold the
small amount of project-scoped state Hotfix keeps (traces, plans, a work graph,
the legacy `.tfc` mirror), but some cannot: the filesystem root, `/System`, any
read-only mount, and a path that does not exist. Before this guard, a launch from
`/` died on the first `makedirs` with `Read-only file system: '/.hotfix'`.

The rule these tests pin: a workspace that can hold state gets its own `.hotfix`;
any other directory silently borrows a deterministic scratch directory under the
Hotfix home. Launch location never decides whether the terminal starts, and it
never decides where the harness source lives, because that is package-derived.
"""

import os
import tempfile
import unittest

from hotfix_harness.config import (
    hotfix_home,
    is_unscoped_home_cwd,
    is_writable_workspace,
    project_hotfix_dir,
    project_legacy_tfc_dir,
    unavailable_workspace_dir,
)
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools.introspect import format_harness_identity_block


class _NoopLLM:
    """A model stand-in, so a session can be constructed without a network."""

    def call(self, memory):
        memory.add_msg("assistant", "ok")
        return memory


def _session(cwd, home):
    """Build an interactive Strategist over ``cwd`` with an isolated Hotfix home.

    ``HOTFIX_HOME`` is set for the duration of the call because the state-directory
    helpers resolve the Hotfix home from the environment, the same way a real launch
    does. Without it the scratch directory would land in the developer's own home and
    the test would be measuring the machine rather than the rule.
    """
    saved = os.environ.get("HOTFIX_HOME")
    os.environ["HOTFIX_HOME"] = home
    try:
        return StrategistSession(
            cwd=cwd,
            config={"profile": "interactive"},
            home_dir=home,
            llm_builder=lambda role=None, **kw: (_NoopLLM(), {"model": "stub", "cost": {}}),
        )
    finally:
        if saved is None:
            os.environ.pop("HOTFIX_HOME", None)
        else:
            os.environ["HOTFIX_HOME"] = saved


class WritabilityTests(unittest.TestCase):
    def test_read_only_locations_are_recognised(self):
        read_only = [path for path in ("/", "/System/Library", "/usr/local") if os.path.isdir(path)]
        if not read_only:
            self.skipTest("this platform has no known read-only system directory")
        for path in read_only:
            self.assertFalse(is_writable_workspace(path), path)

    def test_a_temporary_directory_is_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(is_writable_workspace(tmp))

    def test_a_missing_path_is_judged_by_its_nearest_existing_ancestor(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "not", "created", "yet")
            self.assertTrue(is_writable_workspace(missing))


class StateDirectoryTests(unittest.TestCase):
    def test_a_writable_workspace_gets_its_own_state_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(project_hotfix_dir(tmp), os.path.join(tmp, ".hotfix"))
            self.assertEqual(project_legacy_tfc_dir(tmp), os.path.join(tmp, ".tfc"))

    def test_the_root_directory_borrows_a_deterministic_scratch_directory(self):
        if os.access("/", os.W_OK):
            self.skipTest("this account can write to the filesystem root")
        state = project_hotfix_dir("/")
        self.assertFalse(state.startswith("/.hotfix"), state)
        self.assertIn(os.path.join("workspaces", "_root"), state)
        # Stable across calls, so a second launch finds the same traces and plans.
        self.assertEqual(state, project_hotfix_dir("/"))
        # The legacy mirror must not point somewhere that cannot be created.
        self.assertEqual(project_legacy_tfc_dir("/"), state)

    def test_distinct_read_only_workspaces_do_not_share_one_scratch_directory(self):
        if os.access("/", os.W_OK):
            self.skipTest("this account can write to the filesystem root")
        one = unavailable_workspace_dir("/")
        two = unavailable_workspace_dir("/System/Library")
        self.assertNotEqual(one, two)
        self.assertTrue(one.startswith(hotfix_home()))
        self.assertTrue(two.startswith(hotfix_home()))

    def test_the_home_directory_still_uses_the_home_scratch(self):
        home = os.path.expanduser("~")
        self.assertTrue(is_unscoped_home_cwd(home))
        expected = os.path.join(hotfix_home(), "workspaces", "_home_scratch")
        self.assertEqual(project_hotfix_dir(home), expected)


class LaunchTests(unittest.TestCase):
    def test_a_session_starts_from_the_root_directory(self):
        """The launch that used to raise OSError now builds a working session."""
        if os.access("/", os.W_OK):
            self.skipTest("this account can write to the filesystem root")
        with tempfile.TemporaryDirectory() as home:
            session = _session("/", home)
            block = format_harness_identity_block(session)

        self.assertIn("workspaces", block)
        state_lines = [line for line in block.split("\n") if line.startswith("workspace_cwd:")]
        self.assertEqual(len(state_lines), 1)
        # The state directory is a scratch folder under the Hotfix home, not a root-level
        # path that cannot be created. The project_hotfix_dir value is the text after the
        # final ": " on that line, so compare it exactly rather than by substring.
        state_dir = state_lines[0].rsplit(": ", 1)[-1]
        self.assertTrue(state_dir.endswith(os.path.join("workspaces", "_root")), state_dir)
        self.assertNotEqual(state_dir, os.path.join(os.sep, ".hotfix"))
        self.assertIn("HOTFIX-HOST", block)

    def test_source_location_does_not_depend_on_the_launch_directory(self):
        """A session started anywhere still reports the real harness source root."""
        if os.access("/", os.W_OK):
            self.skipTest("this account can write to the filesystem root")
        with tempfile.TemporaryDirectory() as home:
            blocks = []
            for cwd in ("/", os.path.expanduser("~"), tempfile.gettempdir()):
                blocks.append(format_harness_identity_block(_session(cwd, home)))

        source_lines = []
        for block in blocks:
            source_lines.extend(line for line in block.split("\n") if line.startswith("active_build_source"))
        self.assertEqual(len(source_lines), 3)
        for line in source_lines:
            self.assertIn("hotfix_harness", line)
            # The source root is the installed package, never a scratch state directory.
            self.assertNotIn("workspaces", line)

    def test_reading_own_source_works_from_the_root_directory(self):
        if os.access("/", os.W_OK):
            self.skipTest("this account can write to the filesystem root")
        with tempfile.TemporaryDirectory() as home:
            tools = {tool.name: tool for tool in _session("/", home).build_strategist_tools()}
            output = tools["read_slice"].fn(path="@self/__init__.py", start_line=1, end_line=3)

        self.assertIn("@self/__init__.py", output)
        self.assertIn("harness", output)
        self.assertNotIn("Error", output[:20])


if __name__ == "__main__":
    unittest.main()
