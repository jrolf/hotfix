"""V7c Part A: scope before search ("survey, prune, target") in grep, find, and ls.

Each test builds a small throwaway tree and calls the tool function the way an agent
would. They pin the V7c contract from docs/HOTFIX_V7C_MASTER_PLAN.md section A1-A4:
literal auto-detection, counts-first broad greps, teaching overflow notes, gitignore-aware
find with pruning and depth limits, survey mode, and enforced exclusions.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.mmu.tokens import default_calibrator
from hotfix_harness.tools.common import normalize_exclude_paths
from hotfix_harness.tools.search import (
    _new_walk_state,
    _walk_bounded,
    make_find_tool,
    make_grep_tool,
    make_ls_tool,
    pattern_is_literal,
)


def _write(root, rel, text="x\n"):
    """Create ``root/rel`` (and its folders) holding ``text``."""
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as handle:
        handle.write(text)
    return full


def _ctx(cwd, config=None, exclude=None):
    """Build the minimal runtime context the search tools read."""
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(config or {})
    return {
        "cwd": cwd,
        "config": cfg,
        "artifact_store": ArtifactStore(os.path.join(cwd, ".hotfix")),
        "calibrator": default_calibrator(),
        "exclude_paths": normalize_exclude_paths(cwd, exclude or []),
    }


class V7cGrepTests(unittest.TestCase):
    """grep: literal detection, counts first on broad searches, and overflow that teaches."""

    def test_pattern_is_literal(self):
        """Only metacharacter-free patterns are treated as literals."""
        self.assertTrue(pattern_is_literal("OPENAI_API_KEY"))
        self.assertTrue(pattern_is_literal("api key"))
        self.assertFalse(pattern_is_literal("foo.bar"))
        self.assertFalse(pattern_is_literal("def .*_handler"))
        self.assertFalse(pattern_is_literal("a|b"))

    def test_broad_directory_content_search_returns_counts_first(self):
        """More matching files than the threshold answers with counts and a next call."""
        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(25):
                _write(tmp, "pkg_a/mod_%02d.py" % idx, "NEEDLE = %d\nNEEDLE again\n" % idx)
            for idx in range(3):
                _write(tmp, "pkg_b/mod_%d.py" % idx, "NEEDLE = %d\n" % idx)
            grep = make_grep_tool(_ctx(tmp))

            broad = grep.fn(pattern="NEEDLE")
            self.assertIn("[Broad search:", broad)
            self.assertIn("Top files:", broad)
            self.assertIn("pkg_a/", broad)
            self.assertIn("Next: grep(pattern='NEEDLE', path='pkg_a')", broad)

            # A file_glob or a single file is already narrow: content comes back directly.
            narrow = grep.fn(pattern="NEEDLE", path="pkg_b")
            self.assertNotIn("[Broad search:", narrow)
            self.assertIn("pkg_b/mod_0.py:1:NEEDLE = 0", narrow)

    def test_content_search_with_no_matching_file_stops_after_count_pass(self):
        """A count pass with no hits answers immediately."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "a.py", "nothing here\n")
            grep = make_grep_tool(_ctx(tmp))
            self.assertEqual(grep.fn(pattern="ABSENT_TOKEN"), "(no matches for 'ABSENT_TOKEN')")

    def test_overflow_note_names_where_results_concentrate(self):
        """Hitting max_hits appends a per-folder distribution and the narrowing advice."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "deep/hot.py", "".join("HIT %d\n" % i for i in range(50)))
            grep = make_grep_tool(_ctx(tmp))
            out = grep.fn(pattern="HIT", max_hits=10)
            self.assertIn("[Showing the first 10 results", out)
            self.assertIn("deep/", out)
            self.assertIn("Narrow with path=<folder>", out)


class V7cFindTests(unittest.TestCase):
    """find: gitignore, cache pruning, depth, overflow distribution, and the wall cap."""

    def test_find_honors_gitignore_skips_caches_and_limits_depth(self):
        """Ignored and dependency folders never appear; max_depth=1 lists only top-level files."""
        if not shutil.which("rg"):
            self.skipTest("rg not installed; gitignore support rides on rg --files")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            _write(tmp, ".gitignore", "generated/\n")
            _write(tmp, "generated/out.py")
            _write(tmp, "node_modules/pkg/index.py")
            _write(tmp, "src/core.py")
            _write(tmp, "top.py")
            find = make_find_tool(_ctx(tmp))

            out = find.fn(pattern="*.py")
            self.assertIn("src/core.py", out)
            self.assertIn("top.py", out)
            self.assertNotIn("generated/out.py", out)
            self.assertNotIn("node_modules", out)

            shallow = find.fn(pattern="*.py", max_depth=1)
            self.assertIn("top.py", shallow)
            self.assertNotIn("src/core.py", shallow)

    def test_find_overflow_reports_distribution(self):
        """More matches than max_results ends with where the rest are."""
        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(30):
                _write(tmp, "alpha/f_%02d.txt" % idx)
            _write(tmp, "beta/one.txt")
            out = make_find_tool(_ctx(tmp)).fn(pattern="*.txt", max_results=5)
            self.assertIn("[Showing 5 of 31 matching files", out)
            self.assertIn("alpha/", out)

    def test_walk_stops_at_wall_cap_and_says_so(self):
        """A zero wall cap stops the bounded walk and records the timeout."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "a/b/c.txt")
            state = _new_walk_state()
            list(_walk_bounded(tmp, {"cwd": tmp}, state, wall_seconds=0))
            self.assertTrue(state["timed_out"])

    def test_nested_repos_pruned_only_for_home_searches(self):
        """A vendored clone under $HOME is skipped; inside a scoped workspace it is searched."""
        with tempfile.TemporaryDirectory() as home:
            _write(home, "clone/.git/HEAD", "ref: refs/heads/main\n")
            _write(home, "clone/vendored.py")
            _write(home, "mine/own.py")
            with mock.patch.dict(os.environ, {"HOME": home}):
                out = make_find_tool(_ctx(home)).fn(pattern="*.py")
                self.assertIn("mine/own.py", out)
                self.assertNotIn("vendored.py", out)
                self.assertIn("nested git repositories", out)

        with tempfile.TemporaryDirectory() as work:
            _write(work, "sub/.git/HEAD", "ref: refs/heads/main\n")
            _write(work, "sub/code.py")
            out = make_find_tool(_ctx(work)).fn(pattern="*.py")
            self.assertIn("sub/code.py", out)


class V7cSurveyTests(unittest.TestCase):
    """ls survey mode: counts, sizes, biggest first, and tags."""

    def test_survey_tags_and_orders_children(self):
        """Caches and clones are tagged, and the biggest folder is listed first."""
        with tempfile.TemporaryDirectory() as tmp:
            for idx in range(6):
                _write(tmp, "node_modules/p%d/index.js" % idx)
            _write(tmp, "src/app.py")
            _write(tmp, "vendor_clone/.git/HEAD", "ref\n")
            _write(tmp, "vendor_clone/lib.py")
            _write(tmp, "README.md", "hello\n")
            out = make_ls_tool(_ctx(tmp)).fn(survey=True)
            self.assertIn("[Survey:", out)
            self.assertIn("[dependency cache]", out)
            self.assertIn("nested git repo", out)
            self.assertLess(out.index("node_modules/"), out.index("src/"))
            self.assertIn("README.md", out)

            deep = make_ls_tool(_ctx(tmp)).fn(survey=True, depth=2)
            self.assertIn("    ", deep)
            self.assertIn("p0/", deep)

    def test_plain_ls_depth_two_lists_one_extra_level(self):
        """depth=2 without survey adds an indented level."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "pkg/inner.py")
            out = make_ls_tool(_ctx(tmp)).fn(depth=2)
            self.assertIn("pkg/", out)
            self.assertIn("  inner.py", out)


class V7cToolExclusionTests(unittest.TestCase):
    """Excluded roots are refused when named and pruned when walked."""

    def test_excluded_folder_is_refused_and_pruned(self):
        """grep, find, and ls never surface an excluded folder."""
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "secret_stash/keys.env", "API_KEY=abc\n")
            _write(tmp, "app/config.py", "API_KEY = load()\n")
            ctx = _ctx(tmp, exclude=["secret_stash"])

            named = make_grep_tool(ctx).fn(pattern="API_KEY", path="secret_stash")
            self.assertIn("[EXCLUDED_PATH]", named)

            broad = make_grep_tool(ctx).fn(pattern="API_KEY")
            self.assertIn("app/config.py", broad)
            self.assertNotIn("secret_stash", broad)

            found = make_find_tool(ctx).fn(pattern="*")
            self.assertNotIn("keys.env", found)

            survey = make_ls_tool(ctx).fn(survey=True)
            self.assertIn("excluded", survey)


class RootSurveyDefaultTests(unittest.TestCase):
    """A scout's root ``ls`` is a survey unless it explicitly asks for a plain listing."""

    def test_scout_root_ls_surveys_and_builder_does_not(self):
        from hotfix_harness.tools.search import make_ls_tool

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "src"))
            with open(os.path.join(tmp, "src", "a.py"), "w", encoding="utf-8") as handle:
                handle.write("A = 1\n")
            base = {"cwd": tmp, "config": DEFAULT_CONFIG, "allowed_paths": []}
            scout_out = make_ls_tool(dict(base, role="scout")).fn(path=".")
            self.assertTrue(scout_out.startswith("[Survey:"))
            plain_out = make_ls_tool(dict(base, role="scout")).fn(path=".", survey=False)
            self.assertFalse(plain_out.startswith("[Survey:"))
            sub_out = make_ls_tool(dict(base, role="scout")).fn(path="src")
            self.assertFalse(sub_out.startswith("[Survey:"))
            builder_out = make_ls_tool(dict(base, role="builder")).fn(path=".")
            self.assertFalse(builder_out.startswith("[Survey:"))


if __name__ == "__main__":
    unittest.main()
