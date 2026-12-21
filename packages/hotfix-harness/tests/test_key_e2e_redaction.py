"""End to end: a pasted key never reaches the model request or the saved session file."""

import glob
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from test_key_masking import PATTERNS, SERVICES, SHAPES
from test_v4b_conversation import _final

from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.sovereignty import vault
from hotfix_harness.sovereignty.redact import clear_redactions
from hotfix_harness.tools.secret_tools import make_store_secret_tool

KEY = SHAPES["github"][1]


class RecordingLLM:
    """Mock transport: records every outgoing request body and replies with plain text."""

    service = "openai"
    model = "recording"

    def __init__(self):
        self.bodies = []

    def chat(self, messages, tools=None, params=None, stream=False, cancel=None, **kwargs):
        self.bodies.append(json.dumps({"messages": messages, "tools": tools}, default=str))
        message = _final("Noted.")
        if not stream:
            return message
        return iter([{"type": "done", "message": message}])


def _engine(tmp, llm, **extra):
    cfg = dict(INTERACTIVE_CONFIG)
    cfg["secret_patterns"] = PATTERNS
    cfg["services"] = SERVICES
    cfg.update(extra)
    sess = StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (llm, {"provider": "openrouter", "model": "scripted", "name": "S", "cost": {}}),
        config=cfg,
        cancel_event=threading.Event(),
        stream_events=True,
        home_dir=tmp,
    )
    return SessionEngine(sess, sessions_dir=os.path.join(tmp, "sessions"))


def _wait_idle(engine, timeout=20):
    end = time.time() + timeout
    while engine._running and time.time() < end:
        time.sleep(0.02)
    assert not engine._running


class KeyEndToEndTests(unittest.TestCase):
    def setUp(self):
        vault.clear_vault()
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        vault.clear_vault()
        clear_redactions()

    def test_request_body_and_session_file_have_no_key(self):
        llm = RecordingLLM()
        engine = _engine(self.tmp, llm)
        engine.submit("my github token is " + KEY)
        _wait_idle(engine)
        ref = vault.mask_text(KEY, PATTERNS)[1][0]["ref"]
        make_store_secret_tool(engine.session).fn(ref, "GITHUB_TOKEN")
        engine.submit("thanks, now use it")
        _wait_idle(engine)
        engine.save()
        self.assertGreaterEqual(len(llm.bodies), 2)
        for body in llm.bodies:
            self.assertNotIn(KEY, body)
        self.assertIn("hfx-secret-", llm.bodies[0])
        files = glob.glob(os.path.join(self.tmp, "sessions", "**", "*"), recursive=True)
        files = [f for f in files if os.path.isfile(f)]
        self.assertTrue(files)
        for path in files:
            with open(path, encoding="utf-8", errors="replace") as handle:
                self.assertNotIn(KEY, handle.read())

    def test_close_clears_vault_in_interactive_profile(self):
        engine = _engine(self.tmp, RecordingLLM())
        engine.mask_secrets("token " + KEY)
        self.assertTrue(vault.has_items())
        engine.close()
        self.assertFalse(vault.has_items())

    def test_close_leaves_vault_in_eval_profile(self):
        engine = _engine(self.tmp, RecordingLLM())
        engine.session.profile = "eval"
        vault.vault_put("keepme")
        engine.close()
        self.assertTrue(vault.has_items())


if __name__ == "__main__":
    unittest.main()
