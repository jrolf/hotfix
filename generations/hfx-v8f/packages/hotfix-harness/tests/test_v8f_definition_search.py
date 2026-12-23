"""F2: a definition-shaped grep returns the symbol span and body."""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, merge_config
from hotfix_harness.tools.search import make_grep_tool


_MOD = '''def parse_row(line):
    parts = line.split(",")
    name = parts[0]
    value = parts[1]
    return name, value
'''


class V8FDefinitionSearchTests(unittest.TestCase):
    """Definition lookups prepend the body; ordinary greps do not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        with open(os.path.join(self.root, "mod.py"), "w") as handle:
            handle.write(_MOD)

    def tearDown(self):
        self.tmp.cleanup()

    def _grep(self, enabled=True):
        cfg = merge_config(DEFAULT_CONFIG, {"enable_v8f_definition_search": enabled})
        return make_grep_tool({"cwd": self.root, "config": cfg})

    def test_definition_pattern_starts_with_span_and_body(self):
        out = self._grep(True).fn(pattern="def parse_row")
        self.assertTrue(out.startswith("## Definition:"), out[:120])
        self.assertIn("parse_row at mod.py:", out)
        self.assertIn("parts = line.split", out)

    def test_bare_name_has_no_definition_block(self):
        out = self._grep(True).fn(pattern="parse_row")
        self.assertNotIn("## Definition:", out)

    def test_switch_off_has_no_definition_block(self):
        out = self._grep(False).fn(pattern="def parse_row")
        self.assertNotIn("## Definition:", out)
