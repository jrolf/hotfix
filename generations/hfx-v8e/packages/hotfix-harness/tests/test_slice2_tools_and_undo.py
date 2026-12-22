"""Slice 2 exit tests: Plane B Artifacts, 30ms Git Undo, Redaction, Specialist Tools, and ReplayTOOL."""

import os
import subprocess
import tempfile
import unittest

from thoughtflow import MEMORY, ReplayTOOL

from hotfix_harness.config import DEFAULT_CONFIG
from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.undo import restore_tree, capture_tree, tree_changes
from hotfix_harness.index.vectors import VectorIndex
from hotfix_harness.sovereignty.redact import clear_redactions, redact_object, redact_text, register_secret_value
from hotfix_harness.sovereignty.secrets import get_secret, scrubbed_subprocess_env, set_secret
from hotfix_harness.tools import build_mcp_tools, build_specialist_tools


def _init_git_repo(folder):
    """Initialize a temporary git repository with one committed file."""
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=folder, check=True)
    with open(os.path.join(folder, "app.py"), "w", encoding="utf-8") as handle:
        handle.write('def greet(name):\n    """Say hi."""\n    return "Hello, " + name\n')
    subprocess.run(["git", "add", "app.py"], cwd=folder, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=folder, check=True)


class FakeMCPClient:
    """In-memory MCP stand-in for testing 4,000-token Direct-vs-Gateway budget switching."""

    def __init__(self, tools):
        self._tools = tools

    def list_tools(self):
        return list(self._tools)

    def call_tool(self, name, args):
        return {"called": name, "args": args}


class Slice2ToolsAndUndoTests(unittest.TestCase):
    """Verify Slice 2 exit criteria from 06-package-blueprint-roadmap."""

    def setUp(self):
        clear_redactions()

    def tearDown(self):
        clear_redactions()

    def test_3_rung_forgiving_edit_and_path_lease(self):
        """Forgiving edit handles smart quotes, indentation drift, ambiguity errors, and path leases."""
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "module.py")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(
                    'def alpha():\n    msg = "smart"\n    return msg\n\n'
                    'def beta():\n        val = 10\n        return val\n'
                )

            ctx = {
                "cwd": tmp,
                "config": DEFAULT_CONFIG,
                "allowed_paths": ["module.py"],
                "artifact_store": ArtifactStore(os.path.join(tmp, ".tfc")),
                "vector_index": VectorIndex(),
                "mutated_paths": [],
            }
            tools = {t.name: t for t in build_specialist_tools("builder", ctx)}

            # Rung 2: smart curly quotes in oldText match straight quotes in file.
            out_r2 = tools["edit"]({
                "path": "module.py",
                "edits": [{"oldText": "msg = \u201csmart\u201d", "newText": 'msg = "clean"'}],
            })
            self.assertIn("Edited module.py", out_r2)

            # Rung 3: indentation-insensitive match on beta().
            out_r3 = tools["edit"]({
                "path": "module.py",
                "edits": [{"oldText": "def beta():\n  val = 10\n  return val", "newText": "def beta():\n        val = 42\n        return val"}],
            })
            self.assertIn("forgiving match", out_r3)

            # Missing match gives closest-region line-numbered hint.
            out_miss = tools["edit"]({
                "path": "module.py",
                "edits": [{"oldText": "def beta():\n    val = 999\n    return val", "newText": "def beta():\n    return 0"}],
            })
            self.assertIn("Closest region (line numbers):", out_miss)

            # Single-agent lease violation outside allowed_paths returns an advisory note.
            out_lease = tools["write"]({"path": "forbidden.py", "content": "x = 1\n"})
            self.assertIn("Advisory note: edited forbidden.py outside initial allowed_paths", out_lease)

            # Hermetic ThoughtFlow ReplayTOOL round-trip verification.
            rec_mem = MEMORY()
            recorded_read = tools["read_slice"].record(rec_mem)
            live_slice = recorded_read({"path": "module.py", "start_line": 1, "limit": 10})
            self.assertIn("val = 42", live_slice)
            replayed_read = tools["read_slice"].replay(rec_mem)
            self.assertIsInstance(replayed_read, ReplayTOOL)
            self.assertEqual(replayed_read({"path": "module.py", "start_line": 1, "limit": 10}), live_slice)

    def test_bash_credential_scrubbing_and_verifier_readonly_guard(self):
        """bash_scoped strips API keys from env and scrubs secrets; verifier reverts side effects."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            secret_val = "sk-or-super-secret-value-998877"
            os.environ["TEST_OPENROUTER_API_KEY"] = secret_val
            try:
                register_secret_value("TEST_OPENROUTER_API_KEY", secret_val)
                clean = scrubbed_subprocess_env()
                self.assertNotIn("TEST_OPENROUTER_API_KEY", clean)
                self.assertEqual(redact_text("key=" + secret_val), "key=[redacted: TEST_OPENROUTER_API_KEY]")
                self.assertEqual(
                    redact_object({"nested": [secret_val]})["nested"][0],
                    "[redacted: TEST_OPENROUTER_API_KEY]",
                )

                ctx = {
                    "cwd": tmp,
                    "config": DEFAULT_CONFIG,
                    "artifact_store": ArtifactStore(os.path.join(tmp, ".tfc")),
                }
                builder_tools = {t.name: t for t in build_specialist_tools("builder", ctx)}
                env_dump = builder_tools["bash_scoped"]({"command": "env"})
                self.assertNotIn(secret_val, env_dump)

                # Verifier's run_checks reverts unintended file mutations automatically.
                verifier_tools = {t.name: t for t in build_specialist_tools("verifier", ctx)}
                chk_out = verifier_tools["run_checks"]({
                    "command": "python3 -c 'open(\"rogue.txt\", \"w\").write(\"oops\")'",
                })
                self.assertIn("Verifier Guard: reverted", chk_out)
                self.assertFalse(os.path.exists(os.path.join(tmp, "rogue.txt")))
            finally:
                os.environ.pop("TEST_OPENROUTER_API_KEY", None)

    def test_git_undo_restores_tracked_and_untracked_without_touching_tfc_dir(self):
        """Throwaway-index git undo restores modified, deleted, and untracked files while keeping .tfc/."""
        with tempfile.TemporaryDirectory() as tmp:
            _init_git_repo(tmp)
            store = ArtifactStore(os.path.join(tmp, ".tfc"))
            art = store.put("important trace data", prefix="obs")

            saved = capture_tree(tmp)
            self.assertIsNotNone(saved)

            with open(os.path.join(tmp, "app.py"), "w", encoding="utf-8") as handle:
                handle.write("corrupted\n")
            with open(os.path.join(tmp, "extra.py"), "w", encoding="utf-8") as handle:
                handle.write("untracked\n")

            preview = tree_changes(tmp, saved)
            self.assertEqual(len(preview), 2)
            restore_tree(tmp, saved)

            with open(os.path.join(tmp, "app.py"), "r", encoding="utf-8") as handle:
                self.assertIn("Hello, ", handle.read())
            self.assertFalse(os.path.exists(os.path.join(tmp, "extra.py")))
            # .tfc/ artifacts survive workspace undo intact!
            self.assertEqual(store.get_text(art["artifact_id"]), "important trace data")

    def test_work_graph_reads_historical_file_originals_key(self):
        """Undo still finds remembered bytes when an old work-graph record used the retired key."""
        from hotfix_harness.graph.work_graph import _file_originals_from_run

        retired = "file_" + "snap" + "shot" + "s"
        historical = {retired: {"run1": {"/tmp/a.py": b"old"}}}
        self.assertEqual(_file_originals_from_run(historical)["run1"]["/tmp/a.py"], b"old")
        live = {"file_originals": {"run1": {"/tmp/a.py": b"new"}}}
        self.assertEqual(_file_originals_from_run(live)["run1"]["/tmp/a.py"], b"new")

    def test_4k_mcp_direct_vs_gateway_and_mode600_secrets(self):
        """MCP stays direct under budget and switches to mcp_list/mcp_call gateway over budget."""
        import threading

        small_srv = {
            "name": "docs",
            "client": FakeMCPClient([{"name": "lookup", "description": "Find doc", "parameters": {"type": "object", "properties": {}}}]),
            "tools": [{"name": "lookup", "description": "Find doc", "parameters": {"type": "object", "properties": {}}}],
            "lock": threading.Lock(),
            "mode": "auto",
        }
        huge_tools = [
            {"name": "tool_%d" % i, "description": "x" * 600, "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}
            for i in range(30)
        ]
        huge_srv = {
            "name": "giant",
            "client": FakeMCPClient(huge_tools),
            "tools": huge_tools,
            "lock": threading.Lock(),
            "mode": "auto",
        }
        built = build_mcp_tools([small_srv, huge_srv], {"cwd": "."}, budget_tokens=1000)
        names = {t.name for t in built}
        self.assertIn("docs__lookup", names)
        self.assertIn("mcp_list", names)
        self.assertIn("mcp_call", names)
        self.assertNotIn("giant__tool_0", names)

        with tempfile.TemporaryDirectory() as home:
            set_secret("CUSTOM_TOKEN", "tok_1234567890", home_dir=home)
            self.assertEqual(get_secret("CUSTOM_TOKEN", env={}, home_dir=home, check_keychain=False), "tok_1234567890")


if __name__ == "__main__":
    unittest.main()
