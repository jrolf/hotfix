"""CSV export checks."""

import unittest

from lantern.export import to_csv
from lantern.models import Task


class ExportTests(unittest.TestCase):
    def test_csv_has_a_header_and_one_row(self):
        text = to_csv([Task("T1", "Lock", tags=["house"])])
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], "id,title,status,priority,due,tags")
        self.assertTrue(lines[1].startswith("T1,Lock,"))
