"""WP-18: answering the host-approval card with Allow records the host for the session."""

import tempfile
import threading
import unittest

from hotfix_harness.conversation import INTERACTIVE_CONFIG
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.tools.service_request import make_service_request_tool


class HostApprovalResumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.sess = StrategistSession(
            cwd=tmp,
            llm_builder=lambda role=None: (None, {"provider": "openrouter", "model": "scripted", "name": "S", "cost": {}}),
            config=dict(INTERACTIVE_CONFIG),
            cancel_event=threading.Event(),
            stream_events=False,
            home_dir=tmp,
        )
        self.sent = []

        def suspend(question, choices=None, extra=None):
            self.sess.memory.suspend(reason=question, pending=dict(extra or {}))

        def opener(request, *args, **kwargs):
            self.sent.append(request)
            raise OSError("offline")

        self.tool = make_service_request_tool(self.sess, suspend, opener=opener)

    def _call(self, host):
        return self.tool.fn("nosuch", "GET", "http://%s/x" % host)

    def test_unapproved_host_suspends(self):
        out = self._call("a.example")
        self.assertIn("suspended", out)
        self.assertTrue(self.sess.memory.is_suspended())
        self.assertEqual(self.sent, [])

    def test_allow_records_host_and_second_call_proceeds(self):
        self._call("a.example")
        self.sess.intercept_pending_answer("Allow")
        self.assertIn("a.example", self.sess.approved_hosts)
        self.assertFalse(self.sess.memory.is_suspended())
        self._call("a.example")
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.sess.memory.is_suspended())

    def test_different_host_still_suspends(self):
        self._call("a.example")
        self.sess.intercept_pending_answer("Allow")
        out = self._call("b.example")
        self.assertIn("suspended", out)
        self.assertEqual(self.sent, [])
        self.assertNotIn("b.example", self.sess.approved_hosts)

    def test_deny_does_not_record(self):
        self._call("a.example")
        self.sess.intercept_pending_answer("Deny")
        self.assertFalse(getattr(self.sess, "approved_hosts", set()))


if __name__ == "__main__":
    unittest.main()
