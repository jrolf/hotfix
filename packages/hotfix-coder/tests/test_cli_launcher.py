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
            stack.enter_context(mock.patch.object(cli, "_launch_choice", return_value=({"build": None, "id": ""}, None)))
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
        """Patch the launch decision to return ``build`` / ``error``."""
        from hotfix_harness import generations

        choice = {"build": build, "id": "hfx-v7b", "error": error}
        return mock.patch.object(generations, "resolve_launch_build", return_value=choice)

    def _route_ok(self):
        """Keep the redirect tests from completing the developer's real catalog."""
        from hotfix_harness import generations

        return mock.patch.object(generations, "prepare_generation_route", return_value="")

    def test_target_build_receives_the_original_args_without_the_flag(self):
        build = {"id": "hotfix-v7b", "bin": "/forge/hotfix-v7b/bin/hotfix"}
        with self._resolve(build=build), self._route_ok(), mock.patch.object(cli.os, "execv") as execv:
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

    def test_modes_a_pinned_generation_refuses_stay_on_the_installed_host(self):
        from hotfix_harness import generations

        choice = {"build": {"id": "hotfix-neo-03a", "bin": "/forge/hotfix"}, "id": "neo-03a", "error": ""}
        for args in (["--mode", "rpc"], ["--mode=rpc"], ["--team", "lean-32k"]):
            with self.subTest(args=args), self._route_ok(), \
                    mock.patch.object(generations, "resolve_launch_build", return_value=choice), \
                    mock.patch.object(cli.os, "execv") as execv:
                self.assertIsNone(cli.exec_launch_build("", args))
                execv.assert_not_called()
                cli.exec_launch_build("neo-03a", args)
                execv.assert_called_once()

    def test_generation_is_a_management_subcommand(self):
        self.assertIn("generation", cli.MANAGEMENT_SUBCOMMANDS)


class HostedLaunchTests(unittest.TestCase):
    """A Neo V7 launch hosts another generation under this interface instead of execing it."""

    BUILD = {"id": "hotfix-v8d", "bin": "/forge/hotfix-v8d/bin/hotfix", "pythonpath": "/forge/hotfix-v8d/src"}

    def _run_cli(self, argv, error="", open_error=None):
        """Run ``cli.main(argv)`` on a tty with ``hfx-v8d`` as the launch target.

        Returns the patched ``open_engine``, ``launch_neo_v7``, ``build_session``,
        and ``execv`` mocks plus the exit code.
        """
        from hotfix_harness import generations

        choice = {"build": None if error else self.BUILD, "id": "hfx-v8d", "error": error}
        engine = _fake_engine()
        calls = {}
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(generations, "resolve_launch_build", return_value=choice))
            stack.enter_context(mock.patch.object(generations, "forged_manifest_for", return_value=None))
            calls["open"] = stack.enter_context(
                mock.patch.object(cli, "open_engine", return_value=engine, side_effect=open_error)
            )
            calls["build"] = stack.enter_context(
                mock.patch.object(cli, "build_session", return_value=engine.session)
            )
            stack.enter_context(mock.patch.object(cli, "SessionEngine", return_value=engine))
            stack.enter_context(mock.patch.object(cli, "exec_pending_switch"))
            stack.enter_context(mock.patch.object(cli, "check_model_readiness", return_value={"ready": True}))
            stack.enter_context(mock.patch.object(cli, "classify_turn_failure", return_value=None))
            stack.enter_context(mock.patch.object(cli.sys.stdin, "isatty", return_value=True))
            stack.enter_context(mock.patch.object(cli.sys.stdout, "isatty", return_value=True))
            calls["launch"] = stack.enter_context(mock.patch.object(neo_v7_app, "launch_neo_v7"))
            calls["execv"] = stack.enter_context(mock.patch.object(cli.os, "execv"))
            calls["rc"] = cli.main(argv)
        return calls

    def test_a_pinned_generation_is_hosted_not_execed(self):
        calls = self._run_cli(["--model", "m9", "--resume", "abc"])

        self.assertEqual(0, calls["rc"])
        calls["execv"].assert_not_called()
        calls["build"].assert_not_called()
        self.assertEqual("hfx-v8d", calls["open"].call_args[0][0])
        self.assertEqual("abc", calls["open"].call_args[1]["resume"])
        overrides = calls["open"].call_args[1]["overrides"]
        self.assertEqual("m9", overrides["default_model"])
        # The hosted tree supplies its own profile defaults.
        self.assertNotIn("profile", overrides)
        self.assertTrue(callable(calls["launch"].call_args[1]["open_engine"]))

    def test_headless_runs_still_exec_the_generation(self):
        calls = self._run_cli(["-p", "hi"])

        calls["execv"].assert_called_once()
        calls["open"].assert_not_called()

    def test_a_stale_pin_starts_the_installed_harness(self):
        calls = self._run_cli([], error="hfx-v8d is not installed.")

        self.assertEqual(0, calls["rc"])
        calls["open"].assert_not_called()
        calls["build"].assert_called_once()
        calls["launch"].assert_called_once()

    def test_a_pin_that_fails_to_start_falls_back(self):
        calls = self._run_cli([], open_error=ValueError("The HFX-V8D harness stopped while starting."))

        self.assertEqual(0, calls["rc"])
        calls["build"].assert_called_once()

    def test_a_flag_that_fails_to_start_is_an_error(self):
        calls = self._run_cli(["--harness", "hfx-v8d"], open_error=ValueError("broken"))

        self.assertEqual(2, calls["rc"])
        calls["build"].assert_not_called()
        calls["launch"].assert_not_called()

    def test_the_opener_adds_what_is_in_use_now_to_the_launch_settings(self):
        with mock.patch.object(cli, "open_engine") as open_engine:
            opener = cli._generation_opener("/work", {"default_model": "launch", "bare": True})
            opener("hfx-v7a", resume="s1", workspace="/other", carry={"default_model": "now"})

        open_engine.assert_called_once_with(
            "hfx-v7a", "/other", overrides={"default_model": "now", "bare": True}, resume="s1",
            session_id="default", sessions_dir="",
        )
