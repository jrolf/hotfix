"""Unit tests for V3 Copy-On-Import isolation, precedence, secret redaction, and SHA-256 drift."""

import json
import os
import tempfile
import unittest

from hotfix_harness.ext.importer import apply_import, diff_imports, scan_external_configs
from hotfix_harness.prompt.rules import load_workspace_rules


class V3CopyOnImportTests(unittest.TestCase):
    """Verify Copy-On-Import precedence, normalization, secret scrubbing, and runtime isolation."""

    def _write(self, root, rel, text):
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_precedence_normalization_secret_redaction_and_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = os.path.join(tmp, "home")
            fake_tfc_home = os.path.join(tmp, "tfc_home")
            proj = os.path.join(tmp, "proj")
            os.makedirs(fake_home)
            os.makedirs(fake_tfc_home)
            os.makedirs(proj)

            # Collision: same skill in .cursor and .claude -> .cursor must win.
            self._write(
                proj,
                ".cursor/skills/review/SKILL.md",
                "---\nname: review\ndescription: >-\n  Cursor review skill\n  across lines.\n---\n\nUse cursor review.\n",
            )
            self._write(
                proj,
                ".claude/skills/review/SKILL.md",
                "---\nname: review\ndescription: Claude review skill\n---\n\nUse claude review.\n",
            )
            # Command without frontmatter -> unified skill with model_invocable: false.
            self._write(proj, ".cursor/commands/deslop.md", "Clean up AI-generated slop.\n\nDetails here.\n")
            # Rule .mdc with globs + native .tfc rule that must NOT be overwritten without --force.
            self._write(
                proj,
                ".cursor/rules/py.mdc",
                "---\ndescription: Python style\nglobs: [\"*.py\"]\n---\n\nNo type hints.\n",
            )
            self._write(
                proj,
                ".tfc/rules/py.md",
                "---\nalways: true\n---\n\nNative TFC rule wins.\n",
            )
            # MCP config with a literal secret token + a banned Ollama server.
            self._write(
                proj,
                ".cursor/mcp.json",
                json.dumps({
                    "mcpServers": {
                        "docs": {"command": "npx", "args": ["docs-mcp"], "env": {"API_KEY": "sk-secret1234567890"}},
                        "bad_ollama": {"command": "ollama", "args": ["serve"]},
                    }
                }),
            )

            # Runtime isolation check: .cursor/rules/py.mdc is NOT read directly; only .tfc/rules/py.md is.
            runtime_rules = load_workspace_rules(proj, home_dir=fake_tfc_home, bare=False, trusted=True)
            self.assertEqual([r["name"] for r in runtime_rules], ["py"])
            self.assertIn("Native TFC rule wins.", runtime_rules[0]["body"])

            # Scan
            scan = scan_external_configs(cwd=proj, scope="project", home_dir=fake_home, tfc_home_dir=fake_tfc_home)
            self.assertEqual(scan["summary"]["conflicts"], 1)
            self.assertEqual(scan["conflicts"][0]["winner"], "cursor")
            self.assertEqual(scan["conflicts"][0]["shadowed"], "claude")

            # Apply (without force -> native .tfc/rules/py.md is preserved)
            applied = apply_import(cwd=proj, scope="project", force=False, home_dir=fake_home, tfc_home_dir=fake_tfc_home)
            self.assertGreaterEqual(applied["summary"]["imported_count"], 3)
            self.assertTrue(any(s["rel_dest"] == "rules/py.md" for s in applied["skipped"]))
            # Project imports land in .hotfix (read first by the loaders), and the legacy
            # native .tfc rule is not shadowed by a copy there.
            self.assertFalse(os.path.exists(os.path.join(proj, ".hotfix", "rules", "py.md")))
            self.assertTrue(any("API_KEY" in w for w in applied["warnings"]))
            self.assertTrue(any("banned local backend" in w for w in applied["warnings"]))

            # Verify MCP secret was replaced with ${API_KEY} and ollama server dropped.
            with open(os.path.join(proj, ".hotfix", "mcp.json"), encoding="utf-8") as handle:
                mcp_out = json.load(handle)
            self.assertIn("docs", mcp_out["mcpServers"])
            self.assertNotIn("bad_ollama", mcp_out["mcpServers"])
            self.assertEqual(mcp_out["mcpServers"]["docs"]["env"]["API_KEY"], "${API_KEY}")

            # Verify SHA-256 diff lifecycle: in_sync -> upstream_changed -> diverged.
            d1 = diff_imports(cwd=proj, scope="project", home_dir=fake_home, tfc_home_dir=fake_tfc_home)
            self.assertGreater(d1["summary"]["in_sync"], 0)
            self.assertEqual(d1["summary"]["diverged"], 0)

            self._write(
                proj,
                ".cursor/commands/deslop.md",
                "Updated upstream deslop command.\n",
            )
            d2 = diff_imports(cwd=proj, scope="project", home_dir=fake_home, tfc_home_dir=fake_tfc_home)
            self.assertEqual(d2["summary"]["upstream_changed"], 1)

            with open(os.path.join(proj, ".hotfix", "skills", "deslop", "SKILL.md"), "a", encoding="utf-8") as handle:
                handle.write("\nLocal customization.\n")
            d3 = diff_imports(cwd=proj, scope="project", home_dir=fake_home, tfc_home_dir=fake_tfc_home)
            self.assertEqual(d3["summary"]["diverged"], 1)


if __name__ == "__main__":
    unittest.main()
