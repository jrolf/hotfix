"""V7a rebase guards: working delegation, single-source identity, and default-harness wiring.

These three properties are the foundation the rest of V7a rests on, and each one
was broken in the two manual sessions this release responds to:

- ``delegate_task`` declined every contract (24 of 24) because the V6a decision
  spine judged the contract and defaulted to stop. The rebase deletes that code,
  and this test drives repeated delegations through the real tool to prove the
  contract reaches the specialist and comes back as a quarantined verdict.
- The agent could not name its own generation, because the badge was a
  hardcoded constant in ``introspect`` while the package version lived
  elsewhere. Now one module declares the badge and every surface reads it.
- ``default_harness`` never named the built-in build, so the launcher could
  not resolve its own install. The aliases below make every spelling of the
  built-in harness land on it.

The fake model never touches the network.
"""

import json
import os
import subprocess
import tempfile
import unittest

from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__
from hotfix_harness.config import DEFAULT_CONFIG, normalize_harness_id
from hotfix_harness.generations import default_generation_id
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools.introspect import (
    build_self_introspection_report,
    format_harness_identity_block,
)


def _init_git_repo(root):
    """Initialize a throwaway git repo so workspace tools see a real checkout."""
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)


class _VerdictLLM:
    """Answer every role with a well-formed specialist verdict.

    The Strategist never calls this fake for the delegation path itself: the
    contracts go straight to the gateway, which asks the builder supplied by
    ``llm_builder`` for one client per specialist run.
    """

    service = "openai"
    model = "stub/v7a"

    def __init__(self):
        self.calls = []

    def chat(self, messages, tools=None, **kwargs):
        self.calls.append(messages)
        return {
            "role": "assistant",
            "content": json.dumps({
                "status": "completed",
                "summary": "Inspected the target module.",
                "artifacts_written": [],
                "uncertainties": [],
            }),
            "tool_calls": [],
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }

    def call(self, memory):
        memory.add_msg("assistant", "ok")
        return memory


class DelegationIsNotDeclinedTests(unittest.TestCase):
    """Ten consecutive delegations must each reach a specialist and return a verdict."""

    def test_ten_consecutive_delegations_reach_the_specialist(self):
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as home:
            _init_git_repo(ws)
            with open(os.path.join(ws, "app.py"), "w", encoding="utf-8") as handle:
                handle.write("RATE = 1\n")
            subprocess.run(["git", "add", "app.py"], cwd=ws, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=ws, check=True)

            llm = _VerdictLLM()
            session = StrategistSession(
                cwd=ws,
                config={"profile": "interactive"},
                home_dir=home,
                llm_builder=lambda role=None, **kw: (llm, {"model": "stub", "cost": {}}),
            )
            tools = {tool.name: tool for tool in session.build_strategist_tools()}
            delegate = tools["delegate_task"]

            for index in range(10):
                output = delegate.fn(assignments=[{
                    "task_id": "T%d" % index,
                    "role": "scout",
                    "objective": "Inspect app.py constants (pass %d)." % index,
                    "allowed_paths": ["app.py"],
                }])
                self.assertNotIn("Delegation declined", output)
                self.assertNotIn("Error:", output)
                self.assertIn("<specialist_data", output)


class IdentityIsSingleSourceTests(unittest.TestCase):
    """The badge, the slug, and the package version come from one module."""

    def test_identity_block_names_one_active_build(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = StrategistSession(
                cwd=cwd,
                config={"profile": "interactive"},
                home_dir=home,
                llm_builder=lambda role=None, **kw: (_VerdictLLM(), {"model": "stub", "cost": {}}),
            )
            block = format_harness_identity_block(session)

            self.assertIn(HARNESS_GENERATION, block)
            self.assertIn(HARNESS_ID, block)
            self.assertIn("hotfix-harness %s" % __version__, block)
            # One active build, named with its source path, and an explicit
            # statement about everything else on disk.
            self.assertIn("active_build_source (@self/):", block)
            self.assertIn("other_builds_on_disk:", block)
            self.assertNotIn("installed_versions:", block)

    def test_introspection_reports_generation_and_runtime(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            session = StrategistSession(
                cwd=cwd,
                config={"profile": "interactive"},
                home_dir=home,
                llm_builder=lambda role=None, **kw: (_VerdictLLM(), {"model": "stub", "cost": {}}),
            )
            summary = build_self_introspection_report(session, section="summary")
            identity = summary["identity"]

            self.assertEqual(identity["harness_generation"], HARNESS_GENERATION)
            self.assertEqual(identity["harness_id"], HARNESS_ID)
            self.assertEqual(identity["harness_version"], __version__)
            self.assertTrue(identity["active_build_source"])

            runtime = build_self_introspection_report(session, section="runtime")
            self.assertTrue(runtime["python_executable"])
            self.assertIn("version", runtime["thoughtflow"])

    def test_no_stale_identity_constant_remains(self):
        from hotfix_harness.tools import introspect

        self.assertFalse(hasattr(introspect, "HARNESS_CANONICAL_ID"))


class DefaultHarnessTests(unittest.TestCase):
    """V7A stays an absolute id, and a new install runs the registry default."""

    def test_v7a_stays_an_absolute_id(self):
        self.assertEqual(normalize_harness_id("hfx-v7a"), "hfx-v7a")
        self.assertEqual(normalize_harness_id("HFX-V7A"), "hfx-v7a")

    def test_default_aliases_resolve_to_the_registry_default(self):
        for name in ("hotfix", "hfx", "default", "latest", ""):
            self.assertEqual(normalize_harness_id(name), "neo-04a", name)

    def test_default_config_and_registry_point_at_neo_03a(self):
        self.assertEqual(normalize_harness_id(DEFAULT_CONFIG["default_harness"]), "neo-04a")
        self.assertEqual(default_generation_id(), "neo-04a")


if __name__ == "__main__":
    unittest.main()
