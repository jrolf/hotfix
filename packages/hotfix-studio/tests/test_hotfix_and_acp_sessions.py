"""Studio driver catalog tests and optional Node reducer checks.

The live Hotfix JSONL RPC roundtrip and ACP fake-agent session were removed from
the unit battery. Those drivers start child processes and wait for turns to
settle. What remains is the cheap mode-catalog mapping and the optional reducer
script.
"""

import shutil
import subprocess
import unittest
from pathlib import Path

from hotfix_studio import session_hub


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
