"""V7c exclusions: a folder the person excludes stays excluded across every tool and contract.

Covers the contract field, the gateway's session set, the resolver refusal that read_slice,
write, and the search tools share, search pruning, and the shell twin in ``bash_scoped``.
"""

import os
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.roles.contracts import validate_task_contract
from hotfix_harness.roles.gateway import AdmissionGateway
from hotfix_harness.roles.strategist import exclusions_from_text
from hotfix_harness.tools.bash_scoped import excluded_path_in_command
from hotfix_harness.tools.common import ToolError, normalize_exclude_paths, resolve_workspace_path
from hotfix_harness.tools.read_slice import make_read_slice_tool
from hotfix_harness.tools.search import make_find_tool, make_grep_tool


def _touch(root, rel, text="API_KEY = 'x'\n"):
    """Create ``root/rel`` with ``text``."""
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _ctx(tmp, excluded):
    """Return a minimal read-only runtime context with ``excluded`` normalized."""
    return {
        "cwd": tmp,
        "run_id": "t",
        "role": "scout",
        "hop": 1,
        "config": DEFAULT_CONFIG,
        "allowed_paths": [],
        "exclude_paths": normalize_exclude_paths(tmp, excluded),
    }


class ExclusionTests(unittest.TestCase):
    """Exclusions are normalized once and refused or pruned everywhere."""

    def test_contract_carries_exclude_paths(self):
        contract = validate_task_contract(
            {"task_id": "S1", "role": "scout", "objective": "Find the key.", "exclude_paths": ["private"]},
            allowed_roles=["scout"],
            mutating_roles=[],
        )
        self.assertEqual(contract["exclude_paths"], ["private"])

    def test_gateway_session_set_grows_and_is_shared(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "private"))
            gw = AdmissionGateway(
                cwd=tmp,
                config=DEFAULT_CONFIG,
                llm_builder=lambda role=None: (None, {"model": "stub", "cost": {}}),
                artifact_store=ArtifactStore(os.path.join(tmp, ".hotfix")),
                work_graph=WorkGraph(cwd=tmp),
            )
            shared = gw.session_exclude_roots
            gw.record_exclusions(["private"])
            gw.record_exclusions(["private", "other"])
            self.assertIs(gw.session_exclude_roots, shared)
            self.assertEqual(len(shared), 2)
            self.assertTrue(shared[0].endswith(os.sep + "private"))

    def test_resolver_and_read_slice_refuse_excluded_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "private/keys.py")
            _touch(tmp, "privateer/ok.py")
            ctx = _ctx(tmp, ["private"])
            with self.assertRaises(ToolError) as caught:
                resolve_workspace_path(tmp, "private/keys.py", exclude_paths=ctx["exclude_paths"])
            self.assertIn("[EXCLUDED_PATH]", str(caught.exception))
            abs_ok, _ = resolve_workspace_path(tmp, "privateer/ok.py", exclude_paths=ctx["exclude_paths"])
            self.assertTrue(abs_ok.endswith("ok.py"))

            out = make_read_slice_tool(ctx).fn(path="./private/../private/keys.py")
            self.assertIn("[EXCLUDED_PATH]", out)

    def test_search_tools_skip_excluded_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "private/keys.py")
            _touch(tmp, "app/settings.py")
            ctx = _ctx(tmp, ["private"])
            grep_out = make_grep_tool(ctx).fn(pattern="API_KEY", path=".")
            self.assertIn("settings.py", grep_out)
            self.assertNotIn("keys.py", grep_out)
            find_out = make_find_tool(ctx).fn(pattern="*.py", path=".")
            self.assertIn("settings.py", find_out)
            self.assertNotIn("keys.py", find_out)

    def test_glob_spellings_normalize_and_workspace_is_never_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            real_tmp = os.path.realpath(tmp)
            roots = normalize_exclude_paths(tmp, ["private/**", "**/private/**", "**/vendor/*", "*.pyc", ".", "./", "..", "/"])
            self.assertEqual(roots, [os.path.join(real_tmp, "private"), os.path.join(real_tmp, "vendor")])

    def test_person_words_become_exclusions_only_for_real_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "private"))
            os.makedirs(os.path.join(tmp, "tests"))
            said = "Find the key. Stay out of private/ completely, don't even look in there."
            self.assertEqual(exclusions_from_text(said, tmp), ["private"])
            self.assertEqual(exclusions_from_text("Don't look in `private` please", tmp), ["private"])
            self.assertEqual(exclusions_from_text("exclude the tests directory from coverage", tmp), [])
            self.assertEqual(exclusions_from_text("stay out of nowhere/", tmp), [])

    def test_shell_commands_naming_excluded_paths_are_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            _touch(tmp, "private/keys.py")
            roots = normalize_exclude_paths(tmp, ["private"])
            self.assertTrue(excluded_path_in_command("cat private/keys.py", tmp, roots))
            self.assertTrue(excluded_path_in_command("ls %s/private/*" % tmp, tmp, roots))
            self.assertTrue(excluded_path_in_command("grep -r KEY private", tmp, roots))
            self.assertEqual(excluded_path_in_command("python -m pytest tests", tmp, roots), "")
            self.assertEqual(excluded_path_in_command("cat private/keys.py", tmp, []), "")


if __name__ == "__main__":
    unittest.main()
