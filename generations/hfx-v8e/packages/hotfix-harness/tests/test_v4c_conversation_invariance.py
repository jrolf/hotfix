"""V4c conversation-invariance gate: benchmark enforcement must never reach a conversation.

V4c adds eval-only behavior (draft-first tool gating, forced drafts, reduced-thinking ceiling
retries, token-aware finishing, contract-aware verification). The conversational harness is a
product we keep, so this suite proves the seam holds:

- ``eval_enforcement`` defaults to False everywhere and ``INTERACTIVE_CONFIG`` pins it False.
- ``eval_enforced`` is False in any interactive session even if a stray override turns the
  umbrella flag on (the profile check is defense in depth).
- The scripted conversation from the V4b suite behaves byte-for-byte the same whether or not the
  stray flag is set: same visible transcript, same tools offered to the Strategist, same
  specialist task text, same model-visible wire messages.

Every V4c slice adds its own assertions here (its helper must be off in a conversation).
"""

import io
import json
import tempfile
import unittest

from hotfix_harness.config import DEFAULT_CONFIG, eval_enforced, merge_config
from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.rpc.rpc_server import StudioRPCServer

from tests.test_v4b_conversation import (
    CONVERSATION_SCRIPT,
    RPCClient,
    ScriptedConversationLLM,
    _final_reply,
    _make_repo,
    _make_session,
)


class EnforcementSeamTests(unittest.TestCase):
    """The umbrella flag is off by default and can never apply to an interactive session."""

    def test_default_and_interactive_configs_are_off(self):
        self.assertFalse(DEFAULT_CONFIG["eval_enforcement"])
        self.assertFalse(INTERACTIVE_CONFIG["eval_enforcement"])
        self.assertFalse(eval_enforced(DEFAULT_CONFIG))
        self.assertFalse(eval_enforced(merge_config(DEFAULT_CONFIG, INTERACTIVE_CONFIG)))

    def test_stray_flag_cannot_enable_enforcement_in_an_interactive_session(self):
        for mode in ("agent", "plan", "ask"):
            stray = dict(INTERACTIVE_CONFIG)
            stray["session_mode"] = mode
            stray["eval_enforcement"] = True
            merged = merge_config(DEFAULT_CONFIG, stray)
            self.assertEqual(merged["profile"], "interactive")
            self.assertFalse(eval_enforced(merged), "mode %s must not enforce" % mode)

    def test_eval_profile_enforces_only_when_asked(self):
        self.assertFalse(eval_enforced({"profile": "eval"}))
        self.assertTrue(eval_enforced({"profile": "eval", "eval_enforcement": True}))


def _run_scripted_conversation(extra_config):
    """Run the first four scripted turns and return everything a person or the model could see."""
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as sessions_dir:
        _make_repo(tmp)
        llm = ScriptedConversationLLM(CONVERSATION_SCRIPT)
        session = _make_session(tmp, llm, extra_config)
        out_buf = io.StringIO()
        rpc = RPCClient(StudioRPCServer(session=session, out_stream=out_buf, sessions_dir=sessions_dir), out_buf)
        replies = []
        for text in (
            "What does calc.py do?",
            "Does it handle floats?",
            "Set RATE to 2 in calc.py",
            "Why did you change only that line?",
        ):
            replies.append(_final_reply(rpc.turn(text)))
        messages = rpc.send({"type": "get_messages"})["data"]["messages"]
        # The temp directory name differs per run; mask it so wire text compares equal.
        wire = json.dumps([call["messages"] for call in llm.strategist_calls]).replace(tmp, "<WORKSPACE>")
        return {
            "replies": replies,
            "transcript": json.dumps(messages).replace(tmp, "<WORKSPACE>"),
            "offered_tools": [sorted(call["tools"]) for call in llm.strategist_calls],
            "specialist_tasks": json.loads(json.dumps(llm.specialist_tasks).replace(tmp, "<WORKSPACE>")),
            "strategist_wire": wire,
        }


class ScriptedConversationInvarianceTests(unittest.TestCase):
    """A stray ``eval_enforcement`` flag changes nothing a conversation can observe."""

    def test_scripted_conversation_is_identical_with_and_without_the_flag(self):
        baseline = _run_scripted_conversation(None)
        with_flag = _run_scripted_conversation({"eval_enforcement": True})
        self.assertEqual(baseline["replies"], with_flag["replies"])
        self.assertEqual(baseline["transcript"], with_flag["transcript"])
        self.assertEqual(baseline["offered_tools"], with_flag["offered_tools"])
        self.assertEqual(baseline["specialist_tasks"], with_flag["specialist_tasks"])
        self.assertEqual(baseline["strategist_wire"], with_flag["strategist_wire"])


if __name__ == "__main__":
    unittest.main()
