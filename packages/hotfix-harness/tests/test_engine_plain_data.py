"""Everything a ``SessionEngine`` getter returns is plain data.

The Neo V7 interface can run a generation's harness in a child process and talk to it in JSON lines (``hotfix_coder/engine_client.py``). That only works while these getters return dicts, lists, strings, numbers, and booleans, so a value that does not survive a JSON round trip fails here rather than in a person's session.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from conversation_fixtures import CONVERSATION_SCRIPT, ScriptedConversationLLM, _make_repo, _make_session
from hotfix_harness.conversation import SessionEngine


# The members of the hosted contract that take no argument and return a value.
GETTERS = (
    "is_running",
    "state",
    "visible_messages",
    "log_events",
    "transcript_markdown",
    "list_models",
    "current_model",
    "list_sessions",
    "session_cost_known",
    "save",
)


class PlainDataTests(unittest.TestCase):
    def test_every_getter_survives_a_json_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            with mock.patch.dict(os.environ, {"HOTFIX_HOME": home}):
                _make_repo(tmp)
                session = _make_session(tmp, ScriptedConversationLLM(CONVERSATION_SCRIPT))
                engine = SessionEngine(session, sessions_dir=os.path.join(tmp, "sessions"))
                # One finished turn, so the lists have rows in them.
                engine.run_turn_sync("Does it handle floats?")

                for name in GETTERS:
                    with self.subTest(member=name):
                        value = getattr(engine, name)()
                        self.assertEqual(value, json.loads(json.dumps(value)))


if __name__ == "__main__":
    unittest.main()
