"""Unit tests for V3 Sovereign Self-Evolution (Ring 1 verbal/UI approval + Ring 2 shadow worktree)."""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness.ext.capabilities import CapabilityManager, is_human_approval_message, read_capabilities_ledger
from hotfix_harness.ext.evolution import (
    check_constitutional_guard,
    cleanup_shadow_worktree,
    create_shadow_worktree,
    promote_shadow_worktree,
    rollback_last_evolution,
    verify_shadow_worktree,
)
from hotfix_harness.roles.registry import AgentRegistry


class V3SelfEvolutionTests(unittest.TestCase):
    """Verify Ring 1 approval security + hot reload and Ring 2 shadow-worktree promote & rollback."""

    def test_ring1_verbal_and_ui_approval_security_and_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            tfc_home = os.path.join(tmp, "home_tfc")
            proj = os.path.join(tmp, "proj")
            os.makedirs(tfc_home)
            os.makedirs(proj)

            mgr = CapabilityManager(cwd=proj, home_dir=tfc_home, trusted=True)

            # Reject invalid syntax via AST validation, while stdlib builtins like eval are allowed.
            bad = mgr.stage_proposal("tool", "broken", "def run(: syntax_err", scope="project")
            self.assertFalse(bad["ok"])

            # Stage valid custom agent capability.
            agent_md = "---\nname: doc-helper\ndescription: Doc helper\ntools: [read, grep]\nmutating: false\n---\n\nCheck docs.\n"
            staged = mgr.stage_proposal("agent", "doc-helper", agent_md, scope="project", rationale="Need doc helper")
            self.assertTrue(staged["ok"])
            pid = staged["proposal_id"]

            # Forged or missing human_turn_token MUST fail closed!
            self.assertFalse(mgr.commit_proposal(pid, human_turn_token=None)["ok"])
            self.assertFalse(mgr.commit_proposal(pid, human_turn_token="htok_forged123")["ok"])
            self.assertFalse(os.path.exists(staged["target_path"]))

            # Non-approval user prompts (even mentioning the word 'approve') do NOT mint a token.
            self.assertIsNone(mgr.mint_human_turn_token("Can you explain what that agent would do?"))
            self.assertIsNone(mgr.mint_human_turn_token("Can you approve my design?"))
            self.assertFalse(mgr.commit_proposal(pid, human_turn_token=mgr.active_human_turn_token())["ok"])

            # Explicit verbal approval on the human turn mints a valid token and installs + logs SHA-256.
            self.assertTrue(is_human_approval_message("Yes, install it please!"))
            tok = mgr.mint_human_turn_token("Yes, install it please!")
            self.assertIsNotNone(tok)
            committed = mgr.commit_proposal(pid, human_turn_token=tok)
            self.assertTrue(committed["ok"])
            self.assertEqual(committed["installed"]["approved_via"], "verbal_human_turn")
            self.assertTrue(os.path.isfile(staged["target_path"]))

            # Ledger recorded SHA-256 and AgentRegistry hot-reloads the new agent immediately.
            ledger = read_capabilities_ledger(os.path.join(proj, ".tfc"))
            self.assertEqual(len(ledger), 1)
            self.assertEqual(ledger[0]["sha256"], staged["sha256"])

            reg = AgentRegistry(cwd=proj, home_dir=tfc_home, trusted=True, bare=False)
            self.assertIn("doc-helper", reg.list_names(include_dormant=False))

            # Studio UI approval path also works for a second proposal.
            staged2 = mgr.stage_proposal("rule", "style-note", "---\nalways: true\n---\n\nKeep code lean.\n", scope="project")
            self.assertTrue(staged2["ok"])
            ui_res = mgr.commit_proposal(staged2["proposal_id"], approved_via_ui=True)
            self.assertTrue(ui_res["ok"])
            self.assertEqual(ui_res["installed"]["approved_via"], "studio_ui")

    def test_ring2_constitutional_guard_shadow_promote_and_rollback(self):
        # 1. Constitutional guard blocks protected paths (evolution.py and version_forge.py).
        self.assertEqual(
            check_constitutional_guard(["hotfix_harness/ext/evolution.py", "hotfix_harness/ext/version_forge.py", "hotfix_harness/prompt/frontmatter.py"]),
            ["hotfix_harness/ext/evolution.py", "hotfix_harness/ext/version_forge.py"],
        )

        # 2. End-to-end shadow worktree promote + rollback on an isolated temp git repo.
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "engine_repo")
            os.makedirs(os.path.join(repo, "tfc"))
            # Minimal stub tfc package that supports `python -m hotfix_harness --self-check --bare`
            with open(os.path.join(repo, "tfc", "__init__.py"), "w", encoding="utf-8") as handle:
                handle.write("__version__ = '0.3.0'\n")
            with open(os.path.join(repo, "tfc", "__main__.py"), "w", encoding="utf-8") as handle:
                handle.write("import sys\nprint('{\"ok\": true}')\nsys.exit(0)\n")
            with open(os.path.join(repo, "tfc", "helper.py"), "w", encoding="utf-8") as handle:
                handle.write("VALUE = 1\n")

            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "initial"], cwd=repo, check=True)

            # A) Shadow edit to a constitutional file MUST be rejected.
            wt_bad = create_shadow_worktree(repo, label="bad")
            try:
                os.makedirs(os.path.join(wt_bad["worktree_dir"], "tfc", "ext"), exist_ok=True)
                with open(os.path.join(wt_bad["worktree_dir"], "tfc", "ext", "evolution.py"), "w", encoding="utf-8") as handle:
                    handle.write("# tampered\n")
                ver_bad = verify_shadow_worktree(wt_bad["worktree_dir"], repo, run_tests=False)
                self.assertFalse(ver_bad["ok"])
                self.assertIn("hotfix_harness/ext/evolution.py", ver_bad["constitutional_violations"])
            finally:
                cleanup_shadow_worktree(wt_bad["worktree_dir"], repo, branch=wt_bad["branch"])

            # B) Safe shadow edit promotes atomically, updates live repo, and rolls back cleanly.
            wt_ok = create_shadow_worktree(repo, label="good")
            with open(os.path.join(wt_ok["worktree_dir"], "tfc", "helper.py"), "w", encoding="utf-8") as handle:
                handle.write("VALUE = 2\n")
            prom = promote_shadow_worktree(wt_ok["worktree_dir"], repo, branch=wt_ok["branch"], summary="Bump VALUE to 2", run_tests=False)
            self.assertTrue(prom["ok"], msg=str(prom))
            with open(os.path.join(repo, "tfc", "helper.py"), encoding="utf-8") as handle:
                self.assertIn("VALUE = 2", handle.read())

            rb = rollback_last_evolution(repo)
            self.assertTrue(rb["ok"], msg=str(rb))
            with open(os.path.join(repo, "tfc", "helper.py"), encoding="utf-8") as handle:
                self.assertIn("VALUE = 1", handle.read())


if __name__ == "__main__":
    unittest.main()
