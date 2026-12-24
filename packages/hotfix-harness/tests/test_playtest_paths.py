"""Write permissions and file locations (December 24 playtest)."""

import os
import tempfile
import unittest

from hotfix_harness.roles.strategist import _derive_builder_lease_from_scout_map
from hotfix_harness.tools.common import ToolError, check_path_lease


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


if __name__ == "__main__":
    unittest.main()
