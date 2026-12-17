"""CLI launcher selection tests: bare ``hotfix`` vs ``--classic`` vs headless."""

from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest import mock

from hotfix_coder import cli
from hotfix_coder import interface as classic_interface
from hotfix_coder import repl as repl_mod
from hotfix_coder.neo_v7 import app as neo_v7_app


def _fake_engine():
    """Return a minimal engine stub that supports ``run_turn_sync`` for ``-p``."""
    session = SimpleNamespace(memory=None, session_id="s1", cwd="/tmp")
    engine = SimpleNamespace(session=session)
    engine.add_listener = mock.Mock()
    engine.run_turn_sync = mock.Mock(return_value={"reply": "ok", "error": "", "suspended": False})
    return engine


class DefaultLauncherTests(unittest.TestCase):
    """Verify which interface ``cli.main`` opens for default, classic, and headless invocations."""

    def _run_cli(self, argv, tty=True):
        """Run ``cli.main(argv)`` with mocked session wiring and launchers; return call counts."""
        engine = _fake_engine()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(cli, "build_session", return_value=engine.session))
            stack.enter_context(mock.patch.object(cli, "SessionEngine", return_value=engine))
            stack.enter_context(mock.patch.object(cli, "exec_pending_switch"))
            # A pin in the developer's own settings must not redirect these launches.
            stack.enter_context(mock.patch.object(cli, "exec_launch_build", return_value=None))
            stack.enter_context(mock.patch.object(cli, "check_model_readiness", return_value={"ready": True}))
            stack.enter_context(mock.patch.object(cli, "classify_turn_failure", return_value=None))
            stack.enter_context(mock.patch.object(cli.sys.stdin, "isatty", return_value=tty))
            stack.enter_context(mock.patch.object(cli.sys.stdout, "isatty", return_value=tty))
            neo_v7 = stack.enter_context(mock.patch.object(neo_v7_app, "launch_neo_v7"))
            classic = stack.enter_context(mock.patch.object(classic_interface, "launch_interface"))
            repl = stack.enter_context(mock.patch.object(repl_mod, "run_repl", return_value=0))
            rc = cli.main(argv)
        return rc, neo_v7.call_count, classic.call_count, repl.call_count, engine.run_turn_sync.call_count

    def test_bare_hotfix_on_tty_launches_neo_v7(self):
        rc, neo_v7, classic, repl, headless = self._run_cli([])
        self.assertEqual((rc, neo_v7, classic, repl, headless), (0, 1, 0, 0, 0))

    def test_classic_flag_launches_previous_interface(self):
        rc, neo_v7, classic, repl, headless = self._run_cli(["--classic"])
        self.assertEqual((rc, neo_v7, classic, repl, headless), (0, 0, 1, 0, 0))

    def test_repl_and_print_do_not_open_either_full_screen_ui(self):
        rc_repl, neo_v7_r, classic_r, repl_r, headless_r = self._run_cli(["--repl"])
        self.assertEqual((rc_repl, neo_v7_r, classic_r, repl_r, headless_r), (0, 0, 0, 1, 0))

        rc_p, neo_v7_p, classic_p, repl_p, headless_p = self._run_cli(["-p", "hi"])
        self.assertEqual((rc_p, neo_v7_p, classic_p, repl_p, headless_p), (0, 0, 0, 0, 1))


class LaunchBuildRedirectTests(unittest.TestCase):
    """``exec_launch_build`` execs a side-by-side generation, warns on a stale pin, fails a bad flag."""

    def _resolve(self, build=None, error=""):
        """Patch the forge's launch decision to return ``build`` / ``error``."""
        from hotfix_harness.ext import version_forge

        choice = {"build": build, "id": "hotfix-v7b", "error": error}
        return mock.patch.object(version_forge, "resolve_launch_build", return_value=choice)

    def test_target_build_receives_the_original_args_without_the_flag(self):
        build = {"id": "hotfix-v7b", "bin": "/forge/hotfix-v7b/bin/hotfix"}
        with self._resolve(build=build), mock.patch.object(cli.os, "execv") as execv:
            cli.exec_launch_build("hfx-v7b", ["neo-v7", "--harness", "hfx-v7b", "--repl", "--harness=x"])
        execv.assert_called_once_with(
            "/forge/hotfix-v7b/bin/hotfix",
            ["/forge/hotfix-v7b/bin/hotfix", "neo-v7", "--repl"],
        )

    def test_explicit_flag_that_cannot_run_is_an_error(self):
        with self._resolve(error="Harness build 'hotfix-v7b' is not installed."), \
                mock.patch.object(cli.os, "execv") as execv:
            rc = cli.exec_launch_build("hfx-v7b", ["--harness", "hfx-v7b"])
        self.assertEqual(rc, 2)
        execv.assert_not_called()

    def test_stale_pin_falls_back_to_the_builtin_harness(self):
        with self._resolve(error="Harness build 'hotfix-v7b' is not installed."), \
                mock.patch.object(cli.os, "execv") as execv:
            rc = cli.exec_launch_build("", [])
        self.assertIsNone(rc)
        execv.assert_not_called()

    def test_generation_is_a_management_subcommand(self):
        self.assertIn("generation", cli.MANAGEMENT_SUBCOMMANDS)
