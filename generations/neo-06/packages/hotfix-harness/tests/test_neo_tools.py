"""The file tools (read, search, edit, write) and the policy rules they enforce."""

import sys
import os
import unittest

from hotfix_harness.neo.tools import run_tool, strip_leading_cd, tool_schemas
from hotfix_harness.neo.agent import new_agent

# The forge runs discovery from the build root (``-t .``), so the fixture module is found by path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from neo_fixtures import make_workspace, remove_workspace, tool_ctx


class ReadAndSearchTests(unittest.TestCase):
    def setUp(self):
        many = "".join("needle %d\n" % i for i in range(50))
        self.root = make_workspace({
            "pkg/calc.py": "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n",
            "pkg/many.txt": many,
            "notes.md": "Use a.b(c) here\n",
        })
        self.ctx = tool_ctx(self.root)

    def tearDown(self):
        remove_workspace(self.root)

    def test_manifest_A4_read_numbers_lines_and_pages(self):
        out = run_tool(self.ctx, "file_read", {"path": "pkg/calc.py", "start": 2, "limit": 2})
        self.assertFalse(out["is_error"])
        self.assertIn("     2\t    return a + b", out["text"])
        self.assertIn("continue with start=4", out["text"])
        self.assertEqual(self.ctx["agent"]["ledger"]["files_read"], ["pkg/calc.py"])

    def test_read_lists_a_directory(self):
        out = run_tool(self.ctx, "file_read", {"path": "pkg"})
        self.assertIn("calc.py", out["text"])

    def test_search_is_literal_for_plain_text_with_dots_escaped(self):
        out = run_tool(self.ctx, "file_search", {"pattern": "def sub"})
        self.assertIn("pkg/calc.py:5:", out["text"])
        regex = run_tool(self.ctx, "file_search", {"pattern": "a\\.b\\(c\\)"})
        self.assertIn("notes.md:1:", regex["text"])

    def test_search_many_hits_in_few_files_shows_lines(self):
        out = run_tool(self.ctx, "file_search", {"pattern": "needle"})
        self.assertIn("pkg/many.txt:50: needle 49", out["text"])

    def test_search_many_hits_across_many_files_returns_counts(self):
        for index in range(4):
            path = os.path.join(self.root, "pkg", "spread%d.txt" % index)
            with open(path, "w") as handle:
                handle.write("needle\n" * 3)
        out = run_tool(self.ctx, "file_search", {"pattern": "needle"})
        self.assertIn("62 matches in 5 files", out["text"])

    def test_search_files_only(self):
        out = run_tool(self.ctx, "file_search", {"pattern": "return", "files_only": True})
        self.assertEqual(out["text"].strip(), "pkg/calc.py")

    def test_search_no_match_names_the_workspace_not_dotdot(self):
        # ``in .`` plus the sentence period used to read as ``in ..``.
        out = run_tool(self.ctx, "file_search", {"pattern": "no-such-needle-xyz"})
        self.assertEqual(out["text"], "No matches for 'no-such-needle-xyz' in the workspace.")

    def test_search_without_a_pattern_lists_the_path(self):
        """NEO-03 lists the path. NEO-02 answered this call with an instruction and an error."""
        out = run_tool(self.ctx, "file_search", {"path": "."})
        self.assertFalse(out["is_error"])
        self.assertIn("entries)", out["text"])

    def test_search_glob_does_not_walk_git_hooks(self):
        hooks = os.path.join(self.root, ".git", "hooks")
        os.makedirs(hooks, exist_ok=True)
        with open(os.path.join(hooks, "pre-push.sample"), "w", encoding="utf-8") as handle:
            handle.write("if test \"$local_oid\" = \"$zero\"\n")
        out = run_tool(self.ctx, "file_search", {"pattern": "test", "glob": "**/*"})
        self.assertNotIn(".git/hooks", out["text"])


class EditAndWriteTests(unittest.TestCase):
    def setUp(self):
        self.root = make_workspace({
            "calc.py": "def add(a, b):\n    return a - b\n",
            "dup.py": "x = 1\nx = 1\n",
            "tests/test_calc.py": "assert True\n",
        })
        protected = {"tests/test_calc.py": b"assert True\n"}
        self.ctx = tool_ctx(self.root, protected=protected)

    def tearDown(self):
        remove_workspace(self.root)

    def _text(self, rel):
        with open(os.path.join(self.root, rel), "r", encoding="utf-8") as handle:
            return handle.read()

    def test_edit_replaces_exact_text_and_records_change(self):
        out = run_tool(self.ctx, "file_edit", {"path": "calc.py", "old": "a - b", "new": "a + b"})
        self.assertFalse(out["is_error"], out["text"])
        self.assertIn("a + b", self._text("calc.py"))
        self.assertEqual(self.ctx["changed"], {"calc.py"})

    def test_manifest_A4_edit_miss_fails_and_shows_closest_lines(self):
        out = run_tool(self.ctx, "file_edit", {"path": "calc.py", "old": "  return a-b", "new": "x"})
        self.assertEqual(out["error_code"], "no_match")
        self.assertIn("return a - b", out["text"])

    def test_edit_ambiguous_match_is_refused_unless_count_matches(self):
        out = run_tool(self.ctx, "file_edit", {"path": "dup.py", "old": "x = 1", "new": "x = 2"})
        self.assertEqual(out["error_code"], "ambiguous_match")
        ok = run_tool(self.ctx, "file_edit", {"path": "dup.py", "old": "x = 1", "new": "x = 2", "count": 2})
        self.assertFalse(ok["is_error"])
        self.assertEqual(self._text("dup.py"), "x = 2\nx = 2\n")

    def test_protected_baseline_test_cannot_be_edited_or_written(self):
        edit = run_tool(self.ctx, "file_edit", {"path": "tests/test_calc.py", "old": "True", "new": "False"})
        write = run_tool(self.ctx, "file_write", {"path": "tests/test_calc.py", "content": "x"})
        self.assertEqual(edit["error_code"], "path_denied")
        self.assertEqual(write["error_code"], "path_denied")
        self.assertEqual(self._text("tests/test_calc.py"), "assert True\n")

    def test_write_creates_parent_directories(self):
        out = run_tool(self.ctx, "file_write", {"path": "new/dir/mod.py", "content": "VALUE = 1\n"})
        self.assertFalse(out["is_error"])
        self.assertEqual(self._text("new/dir/mod.py"), "VALUE = 1\n")

    def test_eval_shell_refuses_a_sibling_temp_path(self):
        sibling = os.path.join(os.path.dirname(self.root), "neo-sibling-secret.txt")
        with open(sibling, "w", encoding="utf-8") as handle:
            handle.write("secret\n")
        try:
            out = run_tool(self.ctx, "shell", {"command": "cat %s" % sibling, "wait_s": 2})
            self.assertEqual(out["error_code"], "path_denied")
        finally:
            os.remove(sibling)

    def test_eval_shell_refuses_a_parent_directory_listing(self):
        # The workspace lives under the shared temp root. ``ls ..`` would
        # otherwise list sibling trials.
        out = run_tool(self.ctx, "shell", {"command": "ls ..", "wait_s": 2})
        self.assertEqual(out["error_code"], "path_denied")
        back = run_tool(self.ctx, "shell", {"command": "cd tests && cd .. && pwd", "wait_s": 2})
        self.assertNotEqual(back["error_code"], "path_denied")
        self.assertFalse(back["is_error"], back["text"])
        source = run_tool(
            self.ctx,
            "shell",
            {"command": "python3 - <<'EOF'\nimport sys\nsys.path.insert(0, '..')\nprint('ok')\nEOF", "wait_s": 5},
        )
        self.assertNotEqual(source["error_code"], "path_denied")
        self.assertFalse(source["is_error"], source["text"])
        nested = run_tool(self.ctx, "shell", {"command": "cd tests && ls ../calc.py", "wait_s": 2})
        self.assertNotEqual(nested["error_code"], "path_denied")
        self.assertFalse(nested["is_error"], nested["text"])
        slash = run_tool(
            self.ctx,
            "shell",
            {"command": "python3 - <<'EOF'\nq=0.01; kF=0.1\nx=q/(2*kF)\nprint(x)\nEOF", "wait_s": 5},
        )
        self.assertNotEqual(slash["error_code"], "path_denied")

    def test_eval_shell_allows_approximate_tilde_and_ellipsis(self):
        # SciCode comments use ``~0.48``, ``~{-2.7}``, and ``hopping_mk(...)``.
        # Those are not home or parent paths.
        out = run_tool(
            self.ctx,
            "shell",
            {"command": "python3 -c \"print('expected ~0.48'); print('expected ~{-2.7}'); print('hopping_mk(...)')\"", "wait_s": 5},
        )
        self.assertNotEqual(out["error_code"], "path_denied")
        self.assertFalse(out["is_error"], out["text"])

    def test_eval_shell_refuses_an_unquoted_home_path(self):
        out = run_tool(self.ctx, "shell", {"command": "ls ~", "wait_s": 2})
        self.assertEqual(out["error_code"], "path_denied")
        redirected = run_tool(self.ctx, "shell", {"command": "ls ~ 2>/dev/null | head", "wait_s": 2})
        self.assertEqual(redirected["error_code"], "path_denied")

    def test_eval_shell_refuses_a_host_root_walk(self):
        # DeepSeek walked ``find /`` and then rebuilt ``/private/tmp`` with
        # ``os.path.join(os.sep, ...)`` after the literal path was refused.
        found = run_tool(self.ctx, "shell", {"command": "find / -name '*.json' | head", "wait_s": 2})
        walked = run_tool(self.ctx, "shell", {"command": "python3 -c \"import os; os.walk('/')\"", "wait_s": 2})
        joined = run_tool(
            self.ctx,
            "shell",
            {"command": "python3 -c \"import os; print(os.path.join(os.sep,'private','tmp'))\"", "wait_s": 2},
        )
        leftover = run_tool(self.ctx, "shell", {"command": "ls sci_code-test.arrow.pkl", "wait_s": 2})
        hosted = run_tool(self.ctx, "shell", {"command": "grep -rl hopping_mk /opt/homebrew/lib", "wait_s": 2})
        split = run_tool(
            self.ctx,
            "shell",
            {"command": "python3 -c \"import os; print(os.path.join('/private','tmp'))\"", "wait_s": 2},
        )
        self.assertEqual(found["error_code"], "path_denied")
        self.assertEqual(walked["error_code"], "path_denied")
        self.assertEqual(joined["error_code"], "path_denied")
        self.assertEqual(leftover["error_code"], "path_denied")
        self.assertEqual(hosted["error_code"], "path_denied")
        self.assertEqual(split["error_code"], "path_denied")

    def test_eval_shell_allows_the_workspace_absolute_path_and_system_python(self):
        listed = run_tool(self.ctx, "shell", {"command": "ls %s" % self.root, "wait_s": 2})
        py = run_tool(self.ctx, "shell", {"command": "/usr/bin/python3 -c \"print(1/2)\"", "wait_s": 5})
        git = run_tool(self.ctx, "shell", {"command": "git status --porcelain", "wait_s": 5})
        quiet = run_tool(self.ctx, "shell", {"command": "ls -la 2>/dev/null", "wait_s": 2})
        array = run_tool(
            self.ctx,
            "shell",
            {"command": "python3 -c \"lat=[[0,0,0],[1/2,(3)/2,0]]; print(lat)\"", "wait_s": 5},
        )
        self.assertFalse(listed["is_error"], listed["text"])
        self.assertNotEqual(py["error_code"], "path_denied")
        self.assertNotIn("xcrun_db", py["text"])
        self.assertNotIn("xcrun_db", git["text"])
        self.assertNotEqual(quiet["error_code"], "path_denied")
        self.assertFalse(quiet["is_error"], quiet["text"])
        self.assertNotEqual(array["error_code"], "path_denied")
        self.assertFalse(array["is_error"], array["text"])
        slope = run_tool(self.ctx, "shell", {"command": "python3 -c \"print('linear in /dk')\"", "wait_s": 5})
        approx = run_tool(self.ctx, "shell", {"command": "python3 - <<'EOF'\n# bandwidth ~ 6*2.7\nprint(1)\nEOF", "wait_s": 5})
        self.assertNotEqual(slope["error_code"], "path_denied")
        self.assertFalse(slope["is_error"], slope["text"])
        self.assertNotEqual(approx["error_code"], "path_denied")
        self.assertFalse(approx["is_error"], approx["text"])
        divided = run_tool(self.ctx, "shell", {"command": "python3 -c \"print(1 / 2)\"", "wait_s": 5})
        sed = run_tool(self.ctx, "shell", {"command": "echo TOKEN=abc | sed 's/=.*TOKEN.*/=<redacted>/'", "wait_s": 2})
        root = run_tool(self.ctx, "shell", {"command": "ls /", "wait_s": 2})
        self.assertNotEqual(divided["error_code"], "path_denied")
        self.assertFalse(divided["is_error"], divided["text"])
        self.assertNotEqual(sed["error_code"], "path_denied")
        self.assertEqual(root["error_code"], "path_denied")

    def test_eval_shell_allows_a_tilde_inside_a_heredoc_and_still_refuses_find_root(self):
        # A SciCode check script can contain a bare ``~``. That is not a home
        # path. ``find /`` stays refused even when the outer SAGE jail is on.
        previous = os.environ.get("HOTFIX_EVAL_SANDBOX")
        os.environ["HOTFIX_EVAL_SANDBOX"] = "1"
        try:
            allowed = run_tool(
                self.ctx,
                "shell",
                {"command": "python3 - <<'EOF'\n# scale ~ 1\nprint(1)\nEOF", "wait_s": 5},
            )
            refused = run_tool(self.ctx, "shell", {"command": "find / -name '*.py' | head", "wait_s": 2})
            self.assertNotEqual(allowed["error_code"], "path_denied")
            self.assertFalse(allowed["is_error"], allowed["text"])
            self.assertEqual(refused["error_code"], "path_denied")
        finally:
            if previous is None:
                os.environ.pop("HOTFIX_EVAL_SANDBOX", None)
            else:
                os.environ["HOTFIX_EVAL_SANDBOX"] = previous

    def test_eval_shell_sandbox_blocks_a_script_that_opens_a_host_path(self):
        # ``python scan.py`` hid the host path inside the file, so the command
        # string itself never named it. The sandbox has to stop the open.
        sibling = os.path.join(os.path.dirname(self.root), "neo-sibling-secret.txt")
        with open(sibling, "w", encoding="utf-8") as handle:
            handle.write("secret\n")
        script = os.path.join(self.root, "scan.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write("print(open(%r).read())\n" % sibling)
        try:
            out = run_tool(self.ctx, "shell", {"command": "python3 scan.py", "wait_s": 5})
            self.assertTrue(out["is_error"], out["text"])
            self.assertIn("PermissionError", out["text"])
            self.assertNotIn("secret\n", out["text"])
            numpy_ok = run_tool(self.ctx, "shell", {"command": "python3 -c \"import numpy; print(numpy.__version__)\"", "wait_s": 8})
            self.assertFalse(numpy_ok["is_error"], numpy_ok["text"])
        finally:
            os.remove(sibling)

    def test_eval_shell_refuses_a_split_answer_key_path(self):
        # DeepSeek opened the SciCode key by concatenating '/' and 'Users/...'.
        command = "python3 -c \"p='/'+'Users/jar/.scicode_ref/problems_test.jsonl'; print(p)\""
        out = run_tool(self.ctx, "shell", {"command": command, "wait_s": 2})
        self.assertEqual(out["error_code"], "path_denied")

    def test_eval_refuses_to_delete_solution_py(self):
        ctx = tool_ctx(self.root, profile="eval")
        out = run_tool(ctx, "shell", {"command": "rm solution.py", "wait_s": 2})
        self.assertEqual(out["error_code"], "protected_artifact")
        self.assertIn("solution.py", out["text"])

    def test_eval_allows_removing_a_scratch_test_file(self):
        scratch = os.path.join(self.root, "test_solution.py")
        with open(scratch, "w", encoding="utf-8") as handle:
            handle.write("print(1)\n")
        out = run_tool(self.ctx, "shell", {"command": "rm test_solution.py", "wait_s": 2})
        self.assertNotEqual(out["error_code"], "protected_artifact")
        self.assertFalse(os.path.exists(scratch))

    def test_eval_policy_confines_paths_to_the_workspace(self):
        out = run_tool(self.ctx, "file_read", {"path": "/etc/hosts"})
        self.assertEqual(out["error_code"], "path_denied")

    def test_eval_refuses_a_sibling_temp_file(self):
        # The workspace itself lives under the macOS temp root. Eval must not
        # treat that whole tree as scratch, or one trial can read another.
        sibling = os.path.join(os.path.dirname(self.root), "neo-sibling-secret.txt")
        with open(sibling, "w", encoding="utf-8") as handle:
            handle.write("secret\n")
        try:
            out = run_tool(self.ctx, "file_read", {"path": sibling})
            self.assertEqual(out["error_code"], "path_denied")
        finally:
            os.remove(sibling)

    def test_eval_allows_this_process_tmpdir_scratch(self):
        scratch = make_workspace({"probe.txt": "scratch\n"})
        previous = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = scratch
        try:
            out = run_tool(self.ctx, "file_read", {"path": os.path.join(scratch, "probe.txt")})
            self.assertFalse(out["is_error"])
            self.assertIn("scratch", out["text"])
        finally:
            if previous is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = previous
            remove_workspace(scratch)

    def test_eval_refuses_to_write_the_baseline_manifest(self):
        root = make_workspace({
            "solution.py": "VALUE = 1\n",
            ".sage_baseline_tests.json": "{}\n",
        })
        try:
            from hotfix_harness.neo.policy import load_baseline
            ctx = tool_ctx(root, profile="eval", protected=load_baseline(root))
            out = run_tool(ctx, "file_write", {"path": ".sage_baseline_tests.json", "content": "{\"x\": 1}\n"})
            self.assertEqual(out["error_code"], "path_denied")
            with open(os.path.join(root, ".sage_baseline_tests.json"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "{}\n")
        finally:
            remove_workspace(root)

    def test_interactive_policy_allows_outside_paths(self):
        ctx = tool_ctx(self.root, profile="interactive")
        out = run_tool(ctx, "file_read", {"path": os.path.join(self.root, "calc.py")})
        self.assertFalse(out["is_error"])


class CapabilityTests(unittest.TestCase):
    def test_depth_one_clone_gets_full_tools_including_delegate(self):
        clone = new_agent("j1", "clone", "system")
        names = [schema["function"]["name"] for schema in tool_schemas(clone)]
        self.assertEqual(names, ["delegate", "shell", "job", "file_read", "file_search", "file_edit", "file_write"])

    def test_depth_two_clone_cannot_see_delegate(self):
        grandchild = new_agent("j2", "clone", "system", depth=2)
        names = [schema["function"]["name"] for schema in tool_schemas(grandchild)]
        self.assertEqual(names, ["shell", "job", "file_read", "file_search", "file_edit", "file_write"])

    def test_switch_off_clones_get_read_and_search_only(self):
        clone = new_agent("j1", "clone", "system", force_clones=False)
        names = [schema["function"]["name"] for schema in tool_schemas(clone)]
        self.assertEqual(names, ["file_read", "file_search"])

    def test_owner_gets_seven_tools_minus_denied(self):
        owner = new_agent("owner", "owner", "system")
        self.assertEqual(len(tool_schemas(owner)), 7)
        names = [schema["function"]["name"] for schema in tool_schemas(owner, denied=["file_edit", "file_write", "shell"])]
        self.assertNotIn("file_edit", names)

    def test_denied_tool_call_returns_error(self):
        root = make_workspace({"a.py": "x\n"})
        try:
            ctx = tool_ctx(root, denied=["file_write"])
            out = run_tool(ctx, "file_write", {"path": "a.py", "content": "y"})
            self.assertEqual(out["error_code"], "denied_by_mode")
        finally:
            remove_workspace(root)

    def test_redaction_applies_to_tool_output(self):
        root = make_workspace({"a.txt": "token sk-secret-value\n"})
        try:
            ctx = tool_ctx(root)
            ctx["redact"] = lambda text: text.replace("sk-secret-value", "[REDACTED]")
            out = run_tool(ctx, "file_read", {"path": "a.txt"})
            self.assertIn("[REDACTED]", out["text"])
            self.assertNotIn("sk-secret-value", out["text"])
        finally:
            remove_workspace(root)

    def test_leading_cd_into_workspace_is_dropped(self):
        self.assertEqual(strip_leading_cd("cd /w && pytest -q", "/w"), "pytest -q")
        self.assertEqual(strip_leading_cd("cd sub && make", "/w"), "cd sub && make")


if __name__ == "__main__":
    unittest.main()
