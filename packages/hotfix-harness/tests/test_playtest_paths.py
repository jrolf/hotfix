"""Write permissions and file locations (December 24 playtest)."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from hotfix_harness.config import HOME_FOLDER_CHOICE
from hotfix_harness.conversation.engine import SessionEngine
from hotfix_harness.roles.strategist import _derive_builder_lease_from_scout_map
from hotfix_harness.tools.common import ToolError, check_path_lease, rewrite_shell_tmp_to_scratch


class AbsoluteLeaseTests(unittest.TestCase):
    def setUp(self):
        """Make an empty workspace; leases are compared against its real path."""
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.cwd = os.path.realpath(workspace.name)

    def test_a_full_path_inside_the_workspace_allows_the_file(self):
        """Naming the file, or the workspace, by full path is a real lease."""
        for allowed in (os.path.join(self.cwd, "primes.py"), self.cwd):
            check_path_lease("primes.py", [allowed], cwd=self.cwd)

    def test_a_full_path_outside_the_workspace_allows_nothing_here(self):
        """A lease somewhere else on disk does not open the workspace."""
        with self.assertRaises(ToolError):
            check_path_lease("primes.py", ["/somewhere/else/primes.py"], cwd=self.cwd)

    def test_a_contract_with_no_named_paths_covers_the_workspace(self):
        """Without a scout map to narrow it, a builder may write anywhere inside."""
        derived = _derive_builder_lease_from_scout_map(None, self.cwd)

        self.assertEqual(derived["allowed_paths"], ["**"])

    def test_dot_slash_and_dot_directories_keep_their_meaning(self):
        """``./src/**`` is ``src/**``, and ``.github/**`` keeps its dot."""
        check_path_lease("src/a.py", ["./src/**"], cwd=self.cwd)
        check_path_lease(".github/ci.json", [".github/**"], cwd=self.cwd)


class HomeFolderGuardTests(unittest.TestCase):
    def setUp(self):
        """Point the home folder at an empty temporary directory."""
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.home = os.path.realpath(workspace.name)
        patched = mock.patch.dict(os.environ, {"HOME": self.home})
        patched.start()
        self.addCleanup(patched.stop)
        self.config = {"profile": "interactive"}

    def write_check(self, rel_path, cwd=None, config=None):
        """Run the write guard the way ``write`` and ``edit`` call it."""
        check_path_lease(rel_path, ["**"], cwd=cwd or self.home, config=config or self.config)

    def test_a_loose_file_at_home_is_refused_until_the_person_agrees(self):
        """A named folder is fine at once; a loose file needs the person's choice."""
        with self.assertRaisesRegex(ToolError, "LOCATION_NEEDED"):
            self.write_check("primes.py")
        self.write_check("demo/primes.py")
        self.write_check("@scratch/primes.py")

        self.write_check("primes.py", config=dict(self.config, home_writes_ok=True))

    def test_a_project_folder_is_unaffected(self):
        """A directory below home is a place the person chose."""
        project = os.path.join(self.home, "project")
        os.mkdir(project)

        self.write_check("primes.py", cwd=project)


class HomeConsentTests(unittest.TestCase):
    def test_consent_counts_only_as_an_answer_to_a_card_that_offered_it(self):
        """The same words typed out of nowhere grant nothing."""
        pending = {"choices": [{"id": HOME_FOLDER_CHOICE, "label": HOME_FOLDER_CHOICE}]}
        for suspended in (False, True):
            memory = mock.Mock()
            memory.is_suspended.return_value = suspended
            memory.get_suspension.return_value = {"pending": pending}
            session = SimpleNamespace(memory=memory, config={})

            SessionEngine._apply_home_consent(SimpleNamespace(session=session), HOME_FOLDER_CHOICE)

            self.assertEqual(session.config.get("home_writes_ok", False), suspended)


class ShellScratchTests(unittest.TestCase):
    def test_an_existing_host_file_is_not_redirected(self):
        """Reading a real ``/tmp`` file still works; a new probe goes to scratch."""
        with tempfile.NamedTemporaryFile(dir="/tmp") as existing:
            command = "cat %s > /tmp/hotfix-not-there.txt" % existing.name
            rewritten = rewrite_shell_tmp_to_scratch(command, "/var/scratch", keep_existing=True)

        self.assertEqual(rewritten, "cat %s > /var/scratch/hotfix-not-there.txt" % existing.name)


if __name__ == "__main__":
    unittest.main()
