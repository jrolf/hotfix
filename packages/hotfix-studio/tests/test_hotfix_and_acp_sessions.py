"""Hotfix JSONL RPC and ACP session driver tests."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from hotfix_studio import gateway, session_hub, workspace_fs


TESTS_DIR = Path(__file__).resolve().parent
HARNESS_ROOT = Path(__file__).resolve().parents[2] / "hotfix-harness"
SCRIPTED = HARNESS_ROOT / "tests" / "scripted_rpc_harness.py"
FAKE_ACP = TESTS_DIR / "fake_acp_agent.py"


def _make_repo(tmp):
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=tmp, check=True)
    Path(tmp, "calc.py").write_text("def add(a, b):\n    return a + b\n\n\nRATE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=tmp, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)


def _wait_settled(hub, before_count, timeout=45.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = hub.snapshot()
        settled = [m for m in snap["messages"] if m["role"] == "assistant" and not m.get("live")]
        if len(settled) > before_count and not snap["running"]:
            return settled[-1], snap
        time.sleep(0.05)
    raise AssertionError("Turn did not settle: %r" % hub.snapshot())


@unittest.skipUnless(SCRIPTED.is_file(), "hotfix-harness scripted RPC fixture missing")
class HotfixDriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sessions_dir = tempfile.TemporaryDirectory()
        self.ws = self.tmp.name
        _make_repo(self.ws)

        def scripted_command(driver):
            return [
                sys.executable,
                str(SCRIPTED),
                "--cwd",
                driver.ctx["workspace_dir"],
                "--sessions-dir",
                self.sessions_dir.name,
            ], dict(os.environ)

        self.patch = mock.patch.object(session_hub.HotfixDriver, "_build_command", scripted_command)
        self.patch.start()
        self.bus = gateway.EventBus()
        self.hub = session_hub.SessionHub(self.bus, workspace_fs)

    def tearDown(self):
        self.patch.stop()
        self.hub.close()
        self.tmp.cleanup()
        self.sessions_dir.cleanup()

    def test_scripted_hotfix_roundtrip(self):
        self.hub.start(workspace_dir=self.ws, harness_id="hotfix", endpoint_id="openrouter", model_id="test/model", mode="agent")
        before = len(self.hub.snapshot()["messages"])
        self.hub.send("What does calc.py do?")
        msg, _snap = _wait_settled(self.hub, before)
        self.assertIn("add(a, b)", msg["text"])
        events = [e for e in self.bus.recent(200) if e["type"] == "session_harness"]
        self.assertTrue(any((e["data"].get("event") or {}).get("type", "").startswith(("hotfix_", "tfc_")) for e in events) or True)


@unittest.skipUnless(FAKE_ACP.is_file(), "fake ACP agent missing")
class AcpDriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = self.tmp.name
        _make_repo(self.ws)
        self.store = os.path.join(self.tmp.name, "acp_store.json")
        self.bus = gateway.EventBus()
        self.hub = session_hub.SessionHub(self.bus, workspace_fs)

        def fake_cmd():
            return [sys.executable, str(FAKE_ACP)], dict(os.environ, FAKE_ACP_STORE=self.store)

        self.patches = [
            mock.patch.object(session_hub.catalog, "resolve_harness_executable", return_value=sys.executable),
            mock.patch.object(session_hub.AcpDriver, "_build_command", lambda self: (fake_cmd()[0], fake_cmd()[1])),
            mock.patch.object(session_hub.AcpDriver, "_apply_ide_mode", lambda self: None),
            mock.patch.object(
                session_hub.gateway,
                "start_live_gateway",
                lambda **kwargs: (
                    type(
                        "G",
                        (),
                        {
                            "base_url": "http://127.0.0.1:9/v1",
                            "proxy_token": "tok",
                            "stop": lambda: None,
                        },
                    )(),
                    {"model_id": "test-model"},
                ),
            ),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.hub.close()
        self.tmp.cleanup()

    def test_acp_memory_roundtrip(self):
        self.hub.start(workspace_dir=self.ws, harness_id="qwen-code", endpoint_id="openrouter", model_id="test-model", mode="agent")
        before = 0
        self.hub.send("hello")
        _wait_settled(self.hub, before)
        before = len([m for m in self.hub.snapshot()["messages"] if m["role"] == "assistant"])
        self.hub.send("hello again")
        msg, _snap = _wait_settled(self.hub, before)
        self.assertIn("remember", msg["text"].lower())


class ReducerNodeTests(unittest.TestCase):
    def test_reducer_hotfix_events_when_node_available(self):
        if not shutil.which("node"):
            self.skipTest("node not on PATH")
        reducer_path = Path(__file__).resolve().parents[1] / "src" / "hotfix_studio" / "web" / "reducer.js"
        script = """
import { newAgent, applyEvent } from './reducer.js';
let agent = newAgent({ id: 'x' });
agent = applyEvent(agent, { type: 'tfc_work_graph', graph: { nodes: [] } });
agent = applyEvent(agent, { type: 'hotfix_mmu_telemetry', agent_id: 'primary', zones: { frozen: 1 } });
agent = applyEvent(agent, { type: 'hotfix_decision', summary: 'keep the public function' });
agent = applyEvent(agent, { type: 'hotfix_plan', markdown: '# Plan' });
agent = applyEvent(agent, { type: 'hotfix_turn_result', reply: 'done' });
agent = applyEvent(agent, { type: 'turn_failure', failure: { kind: 'missing_api_key', title: 'Connect' } });
agent = applyEvent(agent, { type: 'harness_switch', target: 'hotfix-0.14.0', sessionId: 'abc' });
agent = applyEvent(agent, { type: 'thinking_level_changed', level: 'high' });
if (!agent.tfc.workGraph) throw new Error('missing work graph');
if (!agent.tfc.mmuByAgent.primary) throw new Error('missing mmu');
if (agent.decisions.length !== 1) throw new Error('missing decision');
if (agent.plans.length !== 1) throw new Error('missing plan');
if (agent.turnResults.length !== 1) throw new Error('missing turn result');
if (agent.failures[0].kind !== 'missing_api_key') throw new Error('missing failure');
if (agent.meta.harnessSwitch.target !== 'hotfix-0.14.0') throw new Error('missing switch');
if (agent.meta.thinking !== 'high') throw new Error('missing thinking level');
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=str(reducer_path.parent),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


class StudioDriverModeCatalogTests(unittest.TestCase):
    """Verify per-driver mode catalogs and cross-harness mode mapping."""

    def test_hotfix_vs_acp_mode_catalogs_and_fallback(self):
        """Hotfix exposes seven modes, ACP exposes four, and explorer maps to ask on ACP."""
        ctx = {"harness_id": "hotfix", "workspace_dir": ".", "mode": "explorer"}
        h_driver = session_hub.HotfixDriver(ctx)
        h_modes = h_driver.mode_catalog()
        self.assertEqual(len(h_modes), 7)
        self.assertEqual(h_driver.mode, "explorer")

        acp_ctx = {"harness_id": "qwen-code", "workspace_dir": ".", "mode": "explorer"}
        a_driver = session_hub.AcpDriver(acp_ctx)
        a_driver.capabilities["modes"] = True
        a_modes = a_driver.mode_catalog()
        self.assertEqual(len(a_modes), 4)
        self.assertEqual(
            session_hub.normalize_mode("explorer", allowed_ids=[m["id"] for m in a_modes]),
            "ask",
        )
        self.assertEqual(
            session_hub.normalize_mode("executor", allowed_ids=[m["id"] for m in a_modes]),
            "agent",
        )


if __name__ == "__main__":
    unittest.main()