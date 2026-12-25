"""F6: the stall scout runs beside the builder and delivers advice later."""

import os
import tempfile
import time
import unittest

from hotfix_harness.config import load_config
from hotfix_harness.roles.mmu_agent import MMUAgent
from hotfix_harness.roles.strategist import run_localization_stall


class _Gateway(object):
    """Minimal gateway that records emitted events."""

    def __init__(self, config):
        self.config = config
        self.events = []

    def _emit(self, payload):
        self.events.append(payload)


class _Session(object):
    """Stand-in strategist whose stall scout sleeps for one second."""

    def __init__(self, cwd, background=True):
        self.cwd = cwd
        self.config = {
            "enable_v8f_background_scout": background,
        }
        self.gateway = _Gateway(self.config)
        self.calls = 0

    def _run_stall_scout(self, task_id, objective, plan, read_paths=None):
        self.calls += 1
        time.sleep(1.0)
        return "- pkg/mod.py:1-4\nlook at pkg/mod.py"


class V8FBackgroundScoutTests(unittest.TestCase):
    """The builder does not wait, and advice arrives on the next drain."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "pkg"))
        with open(os.path.join(self.root, "pkg", "mod.py"), "w") as handle:
            handle.write("VALUE = 1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _agent(self, box):
        cfg = load_config(overrides={
            "bare": True,
            "enable_v8f_background_scout": True,
        })
        cfg["v8f_background_advice"] = box
        return MMUAgent(
            llm=None,
            tools=[],
            role_spec={"role": "builder", "hop": 1, "disposition": "Builder"},
            config=cfg,
        )

    def test_background_callback_returns_immediately(self):
        session = _Session(self.root, background=True)
        started = time.monotonic()
        text = run_localization_stall(session, "t1", "find the bug", {})
        elapsed = time.monotonic() - started
        self.assertEqual(text, "")
        self.assertLess(elapsed, 0.2)
        agent = self._agent(session.config["v8f_background_advice"])
        self.assertEqual(agent._pending_notices, [])
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not session.config["v8f_background_advice"]["done"]:
            time.sleep(0.05)
        self.assertTrue(session.config["v8f_background_advice"]["done"])
        agent._drain_background_advice()
        self.assertEqual(len(agent._pending_notices), 1)
        self.assertIn("pkg/mod.py", agent._pending_notices[0])

    def test_edited_path_drops_the_advice(self):
        session = _Session(self.root, background=True)
        run_localization_stall(session, "t1", "find the bug", {})
        deadline = time.monotonic() + 3.0
        box = session.config["v8f_background_advice"]
        while time.monotonic() < deadline and not box["done"]:
            time.sleep(0.05)
        agent = self._agent(box)
        agent.mutated_files.add("pkg/mod.py")
        agent._drain_background_advice()
        self.assertEqual(agent._pending_notices, [])

    def test_switch_off_blocks_for_the_scout(self):
        session = _Session(self.root, background=False)
        started = time.monotonic()
        text = run_localization_stall(session, "t1", "find the bug", {})
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertIn("pkg/mod.py", text)
