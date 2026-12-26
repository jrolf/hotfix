"""Environment notices Coder attaches for the agent and hides from the person.

These checks stay in process: a fake engine, no Textual, no hosted child.
"""

import unittest

from hotfix_coder.environment_notice import (
    NOTICE_HEADER,
    REATTACH_AFTER_TURNS,
    attach_environment_notice,
    format_environment_notice,
    strip_environment_notice,
    strip_environment_notices_from_transcript,
    wrap_engine_submit,
)


class FakeSession:
    """Session config used when the engine has no current_model method."""

    def __init__(self):
        self.config = {
            "default_provider": "openrouter",
            "default_model": "deepseek/deepseek-v4.1-flash-1017",
            "default_thinking_level": "high",
        }


class FakeEngine:
    """Minimal engine for notice attach and wrap checks."""

    def __init__(self):
        self.session = FakeSession()
        self.harness = {"id": "neo-01a", "label": "NEO-01A", "version": "0.1.0"}
        self.submitted = []

    def submit(self, text):
        if not str(text or "").strip():
            raise ValueError("Empty message.")
        self.submitted.append(text)
        return {"accepted": True}

    def current_model(self):
        return {
            "provider": self.session.config["default_provider"],
            "model": self.session.config["default_model"],
            "thinking_effective": self.session.config["default_thinking_level"],
        }


class EnvironmentNoticeTests(unittest.TestCase):
    def test_notice_names_harness_model_and_thinking(self):
        text = format_environment_notice(FakeEngine())

        self.assertTrue(text.startswith(NOTICE_HEADER))
        self.assertIn("NEO-01A (neo-01a)", text)
        self.assertIn("hotfix-harness 0.1.0", text)
        self.assertIn("hotfix-coder", text)
        self.assertIn("openrouter / deepseek/deepseek-v4.1-flash-1017", text)
        self.assertIn("Thinking: high", text)

    def test_first_submit_attaches_and_the_next_unchanged_submit_does_not(self):
        engine = FakeEngine()

        first = attach_environment_notice(engine, "hello")
        second = attach_environment_notice(engine, "again")

        self.assertTrue(first.startswith(NOTICE_HEADER))
        self.assertTrue(first.endswith("hello"))
        self.assertEqual("again", second)

    def test_model_change_attaches_a_fresh_notice(self):
        engine = FakeEngine()
        attach_environment_notice(engine, "hello")
        engine.session.config["default_model"] = "z-ai/glm-5.3"

        changed = attach_environment_notice(engine, "what model?")

        self.assertTrue(changed.startswith(NOTICE_HEADER))
        self.assertIn("z-ai/glm-5.3", changed)
        self.assertTrue(changed.endswith("what model?"))

    def test_thinking_change_attaches_a_fresh_notice(self):
        engine = FakeEngine()
        attach_environment_notice(engine, "hello")
        engine.session.config["default_thinking_level"] = "low"

        changed = attach_environment_notice(engine, "and thinking?")

        self.assertIn("Thinking: low", changed)

    def test_notice_reattaches_before_the_neo_carry_window_drops_it(self):
        engine = FakeEngine()
        attach_environment_notice(engine, "start")
        for index in range(REATTACH_AFTER_TURNS):
            attach_environment_notice(engine, "turn-%d" % index)

        later = attach_environment_notice(engine, "still here?")

        self.assertTrue(later.startswith(NOTICE_HEADER))
        self.assertTrue(later.endswith("still here?"))

    def test_strip_restores_the_person_text(self):
        engine = FakeEngine()
        attached = attach_environment_notice(engine, "hello")

        self.assertEqual("hello", strip_environment_notice(attached))
        self.assertEqual("plain", strip_environment_notice("plain"))

    def test_transcript_strip_hides_the_notice_and_keeps_the_person_turn(self):
        engine = FakeEngine()
        attached = attach_environment_notice(engine, "hello")
        markdown = "## YOU\n\n%s\n\n## HOTFIX\n\nHi.\n" % attached

        stripped = strip_environment_notices_from_transcript(markdown)

        self.assertNotIn(NOTICE_HEADER, stripped)
        self.assertIn("## YOU\n\nhello", stripped)
        self.assertIn("## HOTFIX\n\nHi.", stripped)

    def test_missing_optional_engine_methods_still_produce_a_notice(self):
        engine = FakeEngine()
        engine.current_model = None
        engine.harness = None

        text = format_environment_notice(engine)

        self.assertTrue(text.startswith(NOTICE_HEADER))
        self.assertIn("openrouter / deepseek/deepseek-v4.1-flash-1017", text)
        self.assertIn("Thinking: high", text)

    def test_wrap_attaches_on_submit_and_leaves_empty_text_alone(self):
        engine = FakeEngine()
        wrap_engine_submit(engine)

        engine.submit("hello")
        engine.submit("again")

        self.assertTrue(engine.submitted[0].startswith(NOTICE_HEADER))
        self.assertEqual("again", engine.submitted[1])
        with self.assertRaisesRegex(ValueError, "Empty message"):
            engine.submit("")

    def test_wrap_leaves_an_object_without_submit_alone(self):
        sentinel = object()

        self.assertIs(sentinel, wrap_engine_submit(sentinel))


if __name__ == "__main__":
    unittest.main()
