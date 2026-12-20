"""Session names, 16-character ids, and resume by name or prefix."""

import os
import tempfile
import threading
import unittest

from thoughtflow import MEMORY

from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.conversation import store
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.session_factory import resolve_resume_target


def _engine(tmp, sessions_dir):
    """Return an interactive engine that saves sessions under ``sessions_dir``."""
    sess = StrategistSession(
        cwd=tmp,
        llm_builder=lambda role=None: (
            None,
            {"provider": "openrouter", "model": "scripted", "name": "Scripted", "cost": {}},
        ),
        config=dict(INTERACTIVE_CONFIG),
        cancel_event=threading.Event(),
        stream_events=False,
    )
    return SessionEngine(sess, sessions_dir=sessions_dir)


class SessionNameTests(unittest.TestCase):
    """Rename, persist, resume, and keep old dated ids loadable."""

    def test_new_id_is_sixteen_characters(self):
        sid = store.new_session_id()
        self.assertEqual(len(sid), 16)

    def test_rename_persists_and_clears(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            engine = _engine(tmp, home)
            engine.session.memory.add_msg("user", "Hello")
            engine.save()
            engine.set_name("Retry work")
            rows = engine.list_sessions()
            self.assertEqual(rows[0]["name"], "Retry work")
            engine.set_name("")
            self.assertEqual(engine.list_sessions()[0]["name"], "")
            self.assertEqual(engine.state()["name"], "")

    def test_resume_by_name_and_prefix(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            engine = _engine(tmp, home)
            engine.session.memory.add_msg("user", "Hello")
            engine.save()
            sid = engine.session.session_id
            engine.set_name("Alpha")
            engine.new_session()
            engine.session.memory.add_msg("user", "Other")
            engine.save()
            self.assertEqual(resolve_resume_target(engine, "Alpha"), sid)
            self.assertEqual(resolve_resume_target(engine, "Alp"), sid)
            self.assertEqual(resolve_resume_target(engine, sid), sid)
            self.assertEqual(engine.handle_slash("/resume Alpha")["output"].startswith("Resumed"), True)

    def test_ambiguous_prefix_lists_candidates(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            engine = _engine(tmp, home)
            engine.session.memory.add_msg("user", "One")
            engine.save()
            engine.set_name("Retry one")
            engine.new_session()
            engine.session.memory.add_msg("user", "Two")
            engine.save()
            engine.set_name("Retry two")
            with self.assertRaises(ValueError) as caught:
                resolve_resume_target(engine, "Retry")
            self.assertIn("Retry one", str(caught.exception))
            self.assertIn("Retry two", str(caught.exception))
            text = engine.handle_slash("/resume Retry")["output"]
            self.assertIn("Ambiguous", text)

    def test_old_dated_id_still_loads(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            mem = MEMORY()
            mem.add_msg("user", "Legacy")
            store.save_session(home, tmp, "20261203-142501-ab12cd", mem, title="Legacy", mode="coder", turns=1)
            engine = _engine(tmp, home)
            meta = engine.load_session("20261203-142501-ab12cd")
            self.assertEqual(meta["session_id"], "20261203-142501-ab12cd")
            self.assertEqual(engine.visible_messages()[0]["content"], "Legacy")

    def test_list_sorts_by_saved_time_not_id(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as home:
            mem = MEMORY()
            mem.add_msg("user", "Older")
            store.save_session(home, tmp, "zzzzzzzzzzzzzzzz", mem, title="Older", turns=1)
            store.save_session(home, tmp, "aaaaaaaaaaaaaaaa", mem, title="Newer", turns=1)
            rows = store.list_sessions(home, tmp)
            self.assertEqual(rows[0]["session_id"], "aaaaaaaaaaaaaaaa")
