"""Play foundations: isolated copies of the workspace."""

import os
import tempfile
import unittest

from hotfix_harness.plays.isolate import IsolatedCopy, apply_winner


def _write(root, name, text):
    """Write ``text`` to ``name`` under ``root``."""
    path = os.path.join(root, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _read(root, name):
    """Return the text of ``name`` under ``root``."""
    with open(os.path.join(root, name), "r", encoding="utf-8") as handle:
        return handle.read()


class PlayFoundationTests(unittest.TestCase):
    """The shared play machinery isolates a branch from the real workspace."""

    def test_two_branches_edit_the_same_file_in_isolation(self):
        """Neither branch sees the other's change, and the real workspace stays put."""
        root = tempfile.mkdtemp()
        _write(root, "app.py", "value = 0\n")
        first = IsolatedCopy(root, "one")
        second = IsolatedCopy(root, "two")
        try:
            _write(first.cwd, "app.py", "value = 1\n")
            _write(second.cwd, "app.py", "value = 2\n")
            self.assertEqual(_read(first.cwd, "app.py"), "value = 1\n")
            self.assertEqual(_read(second.cwd, "app.py"), "value = 2\n")
            self.assertEqual(_read(root, "app.py"), "value = 0\n")
            changed = first.finish()
            self.assertEqual(changed[0]["path"], "app.py")
            self.assertEqual(_read(root, "app.py"), "value = 0\n")
            apply_winner(root, changed)
            self.assertEqual(_read(root, "app.py"), "value = 1\n")
        finally:
            first.close()
            second.close()


if __name__ == "__main__":
    unittest.main()
