"""CLI entrypoint for the Hotfix terminal client (``hotfix`` / ``hfx``)."""

import argparse
import importlib
import json
import os
import sys
import threading
import uuid

from hotfix_coder import __version__
from hotfix_coder.engine_client import open_engine
from hotfix_coder.onboarding import (
    check_model_readiness,
    classify_turn_failure,
    discover_ready_routes,
    format_cli_readiness_help,
    format_plain_failure,
    list_local_provider_options,
    run_cli_doctor,
    run_cli_removal,
    run_cli_setup_wizard,
    run_cli_update,
)
from hotfix_harness.__main__ import run_self_check
from hotfix_harness.config import load_config
from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.conversation.store import default_sessions_dir
from hotfix_harness.schedule import InboxStore
from hotfix_harness.session_factory import (
    MANAGEMENT_SUBCOMMANDS,
    build_session,
    handle_management_subcommand,
    resolve_resume_target,
    switch_argv,
)
from hotfix_harness.sovereignty import is_repo_trusted


# Subcommand -> package for the Neo interfaces that run on a live ``SessionEngine``.
# Each package exposes ``app.main(argv)`` (``--shots`` captures) and
# ``app.launch_<package>(engine)``. A new Neo version is one more line here.
ENGINE_BOUND_NEO = {
    "neo-v5": "neo_v5",
    "neo-v6": "neo_v6",
    "neo-v7": "neo_v7",
}


def _version_line(choice=None):
    """Return the one-line version banner: generation badge plus both package versions.

    ``choice`` is this launch's ``_launch_choice`` result, so the badge names the
    generation that would run. The package numbers are always the installed ones:
    a generation folder keeps the numbers it was preserved with, and those would
    not tell a person which Hotfix release they have.
    """
    from hotfix_harness import HARNESS_GENERATION
    from hotfix_harness.generations import generation_entry

    label = HARNESS_GENERATION
    if choice and choice.get("build") is not None:
        entry = generation_entry(choice["id"]) or {}
        label = entry.get("label") or str(choice["id"]).upper()
    return "Hotfix %s (hotfix-harness %s, hotfix-coder %s)" % (
        label,
        _harness_version(),
        __version__,
    )


def _harness_version():
    """Return the harness package version the running process imported."""
    from hotfix_harness import __version__ as harness_version

    return harness_version


def _dispatch_studio(rest):
    """Invoke the optional hotfix-studio entry point."""
    try:
        from importlib.metadata import entry_points
    except ImportError:
        entry_points = None
    if entry_points is not None:
        eps = entry_points()
        group = eps.select(group="hotfix.subcommands") if hasattr(eps, "select") else eps.get("hotfix.subcommands", [])
        for ep in group:
            if ep.name == "studio":
                fn = ep.load()
                return fn(rest)
    try:
        from hotfix_studio.cli import main as studio_main
    except ImportError:
        sys.stderr.write(
            "Hotfix Studio is not installed (likely opted out with --without-studio). "
            "Install it with: pip install hotfix-studio\n"
        )
        return 1
    return studio_main(rest)


def exec_pending_switch(engine, cwd):
    """Exec another Hotfix build after ``/harness`` switch (no-op when none pending)."""
    pending = getattr(engine, "pending_switch", None)
    if not pending:
        return
    argv = switch_argv(pending, cwd)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(argv[0], argv)


def _strip_hyperlog(args):
    """Return ``args`` without the Hyperlog launch flag."""
    from hotfix_coder.hyperlog.bundle import strip_hyperlog_flag

    return strip_hyperlog_flag(args)


def _hyperlog_wanted(args, launch_args):
    """Return True when this session launch should start Hyperlog."""
    from hotfix_coder.hyperlog.bundle import opted_in
    from hotfix_harness.config import hotfix_home

    if getattr(args, "hyperlog", False):
        return True
    return opted_in(launch_args, hotfix_home())


def _start_hyperlog(args, launch_args, cwd):
    """Start the Hyperlog sidecar for this launch and return the session dict."""
    from hotfix_coder.hyperlog.bundle import start_session
    from hotfix_coder.onboarding import detect_install_method
    from hotfix_harness.config import hotfix_home, load_config

    config = load_config(cwd=cwd)
    provider = str(config.get("default_provider") or "")
    harness = ""
    try:
        choice, _rc = _launch_choice(getattr(args, "harness", "") or "")
        harness = str((choice or {}).get("id") or "")
    except Exception:
        harness = ""
    versions = {
        "hotfix_version": __version__,
        "harness_version": _harness_version(),
        "harness": harness,
        "install_path": sys.executable,
        "install_method": detect_install_method(),
        "provider": provider,
        "model": str(config.get("default_model") or ""),
        "key_present": bool(provider),
    }
    return start_session(hotfix_home(), cwd, launch_args, versions)


def _finish_hyperlog(session):
    """Stop the recorder and print the zip path a person can send."""
    if not session:
        return
    from hotfix_coder.hyperlog.bundle import finish_session

    zip_path = finish_session(session)
    if zip_path:
        sys.stderr.write("Diagnostics record: %s\n" % zip_path)
        sys.stderr.write("Review the README and redaction report before sending.\n")
        sys.stderr.write("Do not send ~/.hotfix/secrets.json or environment files.\n")
    else:
        sys.stderr.write("Hyperlog record: %s\n" % session.get("record_dir"))
        sys.stderr.write("No zip was written. Run hotfix hyperlog pack.\n")


def _without_option(args, flag):
    """Return ``args`` with ``flag VALUE`` and ``flag=VALUE`` removed.

    The target build may predate ``--harness`` and would reject it, and the
    choice has already been made by the time its argv is built.
    """
    kept = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg == flag:
            skip_next = True
            continue
        if arg.startswith(flag + "="):
            continue
        kept.append(arg)
    return kept


def _launch_choice(requested):
    """Return ``(choice, exit_code)`` for this launch, reporting a target that cannot run.

    ``choice`` is a ``generations.resolve_launch_build`` result. ``exit_code`` is
    2 when an explicit ``--harness`` cannot be honored and ``None`` otherwise: a
    pin that cannot be honored only warns, because a stale or broken pin must
    never lock a person out of Hotfix.
    """
    from hotfix_harness.generations import resolve_launch_build

    choice = resolve_launch_build(requested or "")
    if choice.get("notice"):
        sys.stderr.write("hotfix: %s\n" % choice["notice"])
    if not choice["error"]:
        return choice, None
    if requested:
        sys.stderr.write("hotfix: %s\n" % choice["error"])
        return choice, 2
    sys.stderr.write("hotfix: %s Starting the installed harness.\n" % choice["error"])
    return choice, None


def _is_hosted_launch(args, neo_package):
    """True when this launch opens Neo V7, the one surface that hosts other harnesses.

    A hosted launch keeps the installed interface on screen and runs a pinned
    generation's harness under it (see ``engine_client``). Every other surface
    (headless, JSON, RPC, REPL, classic, the workbench, team runs) execs the
    generation's own folder, unchanged.
    """
    if neo_package not in (None, "neo_v7"):
        return False
    other_surface = (
        args.version or args.self_check or args.team or args.tui
        or args.repl or args.plain or args.classic
        or args.print_prompt or args.prompt_words
        or args.mode in ("json", "rpc")
        or args.profile != "interactive"
    )
    if other_surface or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False

    # A side-by-side build runs its own tree only, so it keeps the exec path.
    from hotfix_harness.generations import forged_manifest_for

    if forged_manifest_for(None) is not None:
        return False

    # Without its dependencies Neo V7 falls back to the REPL, which cannot host.
    try:
        importlib.import_module("hotfix_coder.neo_v7.app")
    except ImportError:
        return False
    return True


def _generation_opener(cwd, client_overrides):
    """Return the function Neo V7 calls to open another harness.

    It takes ``(generation_id, resume="", workspace="", carry=None,
    session_id="default")``.

    The interface calls it to switch harness mid-conversation. It reapplies this
    launch's settings, then ``carry`` (the model and mode in use right now, which
    are newer than any launch flag), in the current ``workspace``. ``session_id``
    names the new session when there is nothing to ``resume``.
    """
    def opener(generation_id, resume="", workspace="", carry=None, session_id="default", sessions_dir=""):
        overrides = dict(client_overrides)
        overrides.update(carry or {})
        return open_engine(
            generation_id,
            workspace or cwd,
            overrides=overrides,
            resume=resume,
            session_id=session_id,
            sessions_dir=sessions_dir,
        )

    return opener


def _launch_flag(args, flag):
    """Return the value of ``flag`` or ``flag=VALUE`` in ``args``, or ``""``."""
    for index, arg in enumerate(args):
        if arg == flag and index + 1 < len(args):
            return args[index + 1]
        prefix = flag + "="
        if arg.startswith(prefix):
            return arg[len(prefix):]
    return ""


def _launch_route_problem(build, launch_args):
    """Return a refusal sentence when ``build`` cannot call this launch's model, else ``""``.

    ``--provider`` and ``--model`` on the launch win over the saved defaults,
    the same way a hosted open does. The check runs before ``os.execv`` so a
    folder that cannot reach the model never starts.
    """
    from hotfix_harness.generations import prepare_generation_route

    cwd = os.path.abspath(_launch_flag(launch_args, "--cwd") or os.getcwd())
    overrides = {}
    provider = _launch_flag(launch_args, "--provider")
    model = _launch_flag(launch_args, "--model")
    if provider:
        overrides["default_provider"] = provider
    if model:
        overrides["default_model"] = model
    config = load_config(cwd=cwd, overrides=overrides)
    return prepare_generation_route(build, config, cwd=cwd)


def _host_mode(generation_id, launch_args):
    """Return the launch mode ``generation_id`` leaves to the installed host, or ``""``.

    A registry row lists in ``host_modes`` the modes its frozen tree refuses
    (``rpc``, ``team``). The installed package still serves them.
    """
    from hotfix_harness.generations import generation_entry

    # The real parser is used so abbreviations and ``--flag=value`` read the same.
    args, _unknown = build_arg_parser().parse_known_args(launch_args)
    host_modes = (generation_entry(generation_id) or {}).get("host_modes") or []
    if args.team and "team" in host_modes:
        return "team"
    if args.mode == "rpc" and "rpc" in host_modes:
        return "rpc"
    return ""


def exec_launch_build(requested, launch_args):
    """Exec a side-by-side harness build when one is requested or pinned.

    ``requested`` is the ``--harness`` value (empty when absent, so the
    ``default_harness`` pin decides) and ``launch_args`` is this launch's
    original argv, forwarded unchanged apart from ``--harness``. The rules
    live in ``generations.resolve_launch_build``; this function only acts.

    Returns ``None`` to keep running the built-in harness, or an exit code when
    an explicit ``--harness`` cannot be honored (see ``_launch_choice``). On
    success it never returns, because ``os.execv`` replaces this process.
    """
    choice, rc = _launch_choice(requested)
    if rc is not None:
        return rc
    build = choice["build"]
    if build is None:
        return None
    # Only the pin yields here. An explicit ``--harness`` runs exactly what was
    # asked for, so the generation's own refusal is the answer.
    host_mode = "" if requested else _host_mode(choice["id"], launch_args)
    if host_mode:
        sys.stderr.write(
            "hotfix: %s does not support %s mode. Starting the installed harness.\n" % (choice["id"], host_mode)
        )
        return None
    problem = _launch_route_problem(build, launch_args)
    if problem:
        if requested:
            sys.stderr.write("hotfix: %s\n" % problem)
            return 2
        sys.stderr.write("hotfix: %s Starting the installed harness.\n" % problem)
        return None
    argv = [build["bin"]] + _without_option(launch_args, "--harness")
    # The folder runs its own Coder tree, so this install's skills travel by environment.
    from hotfix_coder.skills.capabilities import CODER_ROOT, client_identity_dirs, client_skill_dirs

    os.environ["HOTFIX_SKILL_DIRS"] = os.pathsep.join(client_skill_dirs())
    os.environ["HOTFIX_IDENTITY_DIRS"] = os.pathsep.join(client_identity_dirs())
    os.environ["HOTFIX_CODER_ROOT"] = CODER_ROOT
    # Its agent can call ``hotfix routines``, but has no window to show an approval card.
    from hotfix_coder.routines.launcher import prepare_agent_shell

    prepare_agent_shell("headless")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(argv[0], argv)
    return None


def build_arg_parser():
    """Build the argparse parser for ``hotfix``."""
    parser = argparse.ArgumentParser(prog="hotfix", description="Hotfix coding agent (TUI, REPL, RPC)")
    parser.add_argument("prompt_words", nargs="*", help="Prompt text or management subcommand.")
    parser.add_argument("-p", "--print", dest="print_prompt", help="Run one prompt headlessly and exit.")
    parser.add_argument("--mode", choices=["text", "json", "rpc"], default="text")
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--provider")
    parser.add_argument("--model")
    parser.add_argument("--thinking")
    parser.add_argument("--tools")
    parser.add_argument("--name", default="")
    parser.add_argument("--cap-tokens", type=int)
    parser.add_argument("--monolithic", action="store_true")
    parser.add_argument("--bare", action="store_true")
    parser.add_argument("--team")
    parser.add_argument("--overlay-project", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--session", default="default")
    parser.add_argument("--profile", choices=["interactive", "eval"], default="interactive")
    from hotfix_harness.conversation.modes import LEGACY_MODES, mode_ids

    parser.add_argument(
        "--session-mode",
        dest="session_mode",
        choices=list(mode_ids()) + list(LEGACY_MODES),
    )
    parser.add_argument("--resume", nargs="?", const="latest", default=None)
    parser.add_argument("--tui", action="store_true", help="Launch the 3-pane Textual workbench.")
    parser.add_argument("--classic", action="store_true", help="Launch the classic full-screen interface.")
    parser.add_argument("--repl", action="store_true", help="Use the scrolling terminal REPL.")
    parser.add_argument("--plain", action="store_true", help="Plain output (alias for --repl on a TTY).")
    parser.add_argument("--version", action="store_true")
    parser.add_argument(
        "--harness",
        default="",
        help="Run one launch on a side-by-side harness generation (neo-01c) without changing the pin.",
    )
    parser.add_argument(
        "--hyperlog",
        action="store_true",
        help="Record a local Hyperlog diagnostic bundle for this launch.",
    )
    return parser


def _dispatch_removal(mode, rest):
    """Parse ``hotfix uninstall`` / ``hotfix nuke`` flags and run the shared removal planner.

    ``--dry-run`` prints the plan and changes nothing. ``--yes`` performs it. A terminal
    without ``--yes`` asks the operator to type the mode name. Any other flag is rejected
    so a typo cannot turn a dry run into a purge.
    """
    if any(flag in rest for flag in ("-h", "--help")):
        if mode == "nuke":
            print(
                "Usage: hotfix nuke [--yes] [--dry-run]\n"
                "Remove the Hotfix program and delete ~/.hotfix (credentials, settings, and chats).\n"
                "A reinstall after nuke starts like a first install."
            )
        else:
            print(
                "Usage: hotfix uninstall [--yes] [--dry-run]\n"
                "Remove the Hotfix program and leave ~/.hotfix in place.\n"
                "A later install wakes up with the same credentials and chat history."
            )
        return 0
    known = {"--yes", "--dry-run"}
    unknown = [flag for flag in rest if flag not in known]
    if unknown:
        sys.stderr.write("Unknown option: %s\n" % unknown[0])
        return 2
    return run_cli_removal(mode=mode, yes="--yes" in rest, dry_run="--dry-run" in rest)


def _launch_names(home):
    """Return ``(harness_names, coder_names)`` that ``hotfix launch`` can open."""
    from hotfix_harness.ext.version_forge import list_forged_versions
    from hotfix_harness.generations import load_registry

    harnesses = [row["id"] for row in load_registry()["generations"]]
    coders = []
    for row in list_forged_versions(home_dir=home):
        name = str(row.get("id") or "")[len("hotfix-"):]
        if not name:
            continue
        harnesses.append(name)
        if os.path.isdir(os.path.join(row.get("pythonpath") or "", "hotfix_coder")):
            coders.append(name)
    return harnesses, coders


def _dispatch_launch(rest):
    """Run ``hotfix launch [--harness NAME] [--coder NAME] [other flags]``.

    Without ``--coder`` this is a normal launch on the named harness; the pin
    does not change. With ``--coder NAME`` the custom Coder under
    ``~/.hotfix/versions/hotfix-NAME`` replaces this process. The installed
    package and the frozen folders are never edited.

    Example::

        hotfix launch --harness myfork --coder myfork
    """
    from hotfix_harness.config import hotfix_home
    from hotfix_harness.ext.version_forge import versions_root
    from hotfix_harness.generations import bundles_dir

    if any(flag in rest for flag in ("-h", "--help")):
        print("Usage: hotfix launch [--harness NAME] [--coder NAME] [other flags]")
        return 0
    harness = _launch_flag(rest, "--harness")
    coder = _launch_flag(rest, "--coder")
    others = _without_option(_without_option(rest, "--harness"), "--coder")
    home = hotfix_home()
    harnesses, coders = _launch_names(home)
    unknown_harness = harness and harness not in harnesses and harness not in ["hotfix-%s" % n for n in harnesses]
    if unknown_harness or (coder and coder not in coders):
        sys.stderr.write(
            "hotfix: unknown %s %r.\nHarnesses: %s\nCoders: %s\n"
            % (
                "harness" if unknown_harness else "coder",
                harness if unknown_harness else coder,
                ", ".join(harnesses),
                ", ".join(coders) or "none (ask Hotfix to make a version)",
            )
        )
        return 2
    if harness and os.path.isdir(os.path.join(versions_root(home_dir=home), "hotfix-%s" % harness)):
        harness = "hotfix-%s" % harness
    if harness:
        others = others + ["--harness", harness]
    if not coder:
        return main(others)

    folder = os.path.join(versions_root(home_dir=home), "hotfix-%s" % coder)
    # Only the Coder comes from the version folder, so it gets a path of its own.
    coder_path = os.path.join(folder, "coder_path")
    link = os.path.join(coder_path, "hotfix_coder")
    os.makedirs(coder_path, exist_ok=True)
    if not os.path.islink(link):
        os.symlink(os.path.join(folder, "src", "hotfix_coder"), link)
    installed_bundles = bundles_dir()
    if installed_bundles:
        os.environ["HOTFIX_BUNDLES_DIR"] = installed_bundles
    os.environ["HOTFIX_CODER_NAME"] = coder
    inherited = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = coder_path + (os.pathsep + inherited if inherited else "")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, "-m", "hotfix_coder", "neo-v7"] + others)
    return 0


def _run_neo_v7(engine, opener, cwd):
    """Run Neo V7 with harness switching; return the exit code.

    The launcher returns the engine that was current when the window closed,
    which may not be the one it started with, so a pending exec switch is read
    from that one.
    """
    from hotfix_coder.neo_v7.app import launch_neo_v7

    final_engine = launch_neo_v7(engine, open_engine=opener)
    exec_pending_switch(final_engine, cwd)
    return 0


def main(argv=None):
    """Main CLI entrypoint."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    # Kept intact (Neo prefix included) so a pinned build receives exactly what was typed.
    launch_args = list(raw_args)
    cwd = os.path.abspath(os.getcwd())

    if raw_args and raw_args[0] == "launch":
        return _dispatch_launch(raw_args[1:])

    if raw_args and raw_args[0] == "studio":
        return _dispatch_studio(raw_args[1:])

    if raw_args and raw_args[0] == "neo-demo":
        from hotfix_coder.neo.app import main as neo_main
        return neo_main(raw_args[1:])

    if raw_args and raw_args[0] == "neo-v2":
        from hotfix_coder.neo_v2.app import main as neo_v2_main
        return neo_v2_main(raw_args[1:])

    if raw_args and raw_args[0] == "neo-v3":
        from hotfix_coder.neo_v3.app import main as neo_v3_main
        return neo_v3_main(raw_args[1:])

    if raw_args and raw_args[0] == "neo-v4":
        from hotfix_coder.neo_v4.app import main as neo_v4_main
        return neo_v4_main(raw_args[1:])

    # Engine-bound Neo interfaces share the normal session setup below and only swap
    # the final launcher. ``--shots`` runs the interface's own headless capture instead.
    neo_package = None
    if raw_args and raw_args[0] in ENGINE_BOUND_NEO:
        neo_package = ENGINE_BOUND_NEO[raw_args[0]]
        if "--shots" in raw_args[1:]:
            neo_app = importlib.import_module("hotfix_coder.%s.app" % neo_package)
            return neo_app.main(raw_args[1:])
        raw_args = raw_args[1:]

    if raw_args and raw_args[0] in ("setup", "onboard"):
        if any(flag in raw_args[1:] for flag in ("-h", "--help")):
            print("Usage: hotfix setup\nInteractive setup for OpenRouter API keys or local OpenAI-compatible model servers.")
            return 0
        cfg = load_config(cwd=cwd)
        res = run_cli_setup_wizard(config=cfg, cwd=cwd)
        return 0 if res.get("configured") else 1

    if raw_args and raw_args[0] in ("update", "upgrade"):
        if any(flag in raw_args[1:] for flag in ("-h", "--help")):
            print("Usage: hotfix update\nUpgrade hotfix-coder using the installer that owns this environment (uv, pipx, Homebrew, or pip).")
            return 0
        return run_cli_update(current_version=__version__)

    if raw_args and raw_args[0] == "doctor":
        if any(flag in raw_args[1:] for flag in ("-h", "--help")):
            print("Usage: hotfix doctor\nCheck Python version, PATH, secrets permissions, and active model connection.")
            return 0
        cfg = load_config(cwd=cwd)
        return run_cli_doctor(config=cfg, cwd=cwd, current_version=__version__)

    if raw_args and raw_args[0] == "hyperlog":
        from hotfix_coder.hyperlog.bundle import run_cli as run_hyperlog_cli
        from hotfix_harness.config import hotfix_home

        return run_hyperlog_cli(raw_args[1:], home_dir=hotfix_home())

    if raw_args and raw_args[0] in ("uninstall", "nuke"):
        return _dispatch_removal(raw_args[0], raw_args[1:])

    if raw_args and raw_args[0] in ("routines", "routine"):
        from hotfix_coder.routines.cli import main as routines_main

        return routines_main(raw_args[1:])

    if raw_args and raw_args[0] == "server":
        from hotfix_coder.server.cli import main as server_main

        return server_main(raw_args[1:])

    if raw_args and raw_args[0] == "app":
        from hotfix_coder.app_actions import run_app_cli

        return run_app_cli(raw_args[1:])

    if raw_args and raw_args[0] in MANAGEMENT_SUBCOMMANDS:
        cfg = load_config(cwd=cwd)
        rc = handle_management_subcommand(raw_args, cwd=cwd, config=cfg)
        if rc is not None:
            return rc

    parser = build_arg_parser()
    args = parser.parse_args(raw_args)
    # Older generation trees reject unknown flags. The recorder follows this
    # pid across ``os.execv``, so the flag can leave the forwarded argv.
    launch_args = _strip_hyperlog(launch_args)

    # Session launches only: setup, doctor, update, and management commands above
    # always run in the built-in install, so `hotfix generation use default` can
    # undo a pin even when the pinned build is broken. ``--version`` resolves the
    # launch without starting it, so it names the generation that would run.
    # Neo V7 does not exec: it hosts the chosen generation under this interface.
    if args.version:
        choice, rc = _launch_choice(args.harness)
        if rc is not None:
            return rc
        print(_version_line(choice))
        return 0

    hyperlog_session = None
    if not args.self_check and _hyperlog_wanted(args, launch_args):
        hyperlog_session = _start_hyperlog(args, launch_args, os.path.abspath(args.cwd))
        import atexit

        atexit.register(_finish_hyperlog, hyperlog_session)

    hosted = _is_hosted_launch(args, neo_package)
    hosted_id = ""
    if hosted:
        choice, rc = _launch_choice(args.harness)
        if choice["build"] is not None:
            hosted_id = choice["id"]
    else:
        rc = exec_launch_build(args.harness, launch_args)
    if rc is not None:
        return rc

    cwd = os.path.abspath(args.cwd)
    # What this launch adds on top of the profile. Kept apart from
    # ``INTERACTIVE_CONFIG`` because a hosted generation supplies its own.
    client_overrides = {}
    if args.profile == "interactive":
        # Client skills and key slots ride on the session config. Eval stays
        # untouched because this branch is interactive only.
        from hotfix_coder.skills.capabilities import client_session_settings

        client_overrides.update(client_session_settings())
    else:
        client_overrides["profile"] = "eval"
    if args.session_mode:
        client_overrides["session_mode"] = args.session_mode
    if args.provider:
        client_overrides["default_provider"] = args.provider
    if args.model:
        client_overrides["default_model"] = args.model
    if args.thinking:
        client_overrides["default_thinking_level"] = args.thinking
    if args.cap_tokens:
        client_overrides["per_agent_context_cap_tokens"] = int(args.cap_tokens)
    if args.monolithic:
        client_overrides["force_strategist_delegation"] = False
    if args.bare:
        client_overrides["bare"] = True
    if args.print_prompt or args.prompt_words or args.mode == "json":
        # Nobody can answer a card in a headless run, and clones must finish first.
        client_overrides["one_shot"] = True

    opener = _generation_opener(cwd, client_overrides) if hosted else None
    if hosted:
        # The agent's shell inherits this window's id, so its proposals come back here.
        # Set before the harness process starts, because that process copies it.
        from hotfix_coder.routines.launcher import prepare_agent_shell

        os.environ.pop("HOTFIX_RUN_ID", None)
        prepare_agent_shell(uuid.uuid4().hex[:12])
    if hosted_id:
        try:
            engine = open_engine(
                hosted_id, cwd, overrides=client_overrides, resume=args.resume, session_id=args.session,
            )
        except (OSError, ValueError) as exc:
            if args.harness:
                sys.stderr.write("hotfix: %s\n" % exc)
                return 2
            sys.stderr.write("hotfix: %s Starting the installed harness.\n" % exc)
        else:
            return _run_neo_v7(engine, opener, cwd)

    overrides = dict(INTERACTIVE_CONFIG) if args.profile == "interactive" else {}
    overrides.update(client_overrides)
    config = load_config(cwd=cwd, overrides=overrides)
    team_cfg = None
    hermetic_team = False
    if args.team:
        from hotfix_harness.team import resolve_team_config

        team_cfg = resolve_team_config(team_path=args.team, cwd=cwd, trusted=is_repo_trusted(cwd))
        hermetic_team = not bool(args.overlay_project)

    if args.self_check:
        report = run_self_check(cwd=cwd, config=config)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["ok"] else 1

    if args.mode == "rpc":
        from hotfix_harness.rpc.rpc_server import run_stdio_rpc_server

        return run_stdio_rpc_server(
            cwd=cwd,
            config=config,
            session_id=args.session,
            session_name=args.name,
            team_config=team_cfg,
            hermetic_team=hermetic_team,
            resume=args.resume,
        )

    cancel_ev = threading.Event()
    emitter = None
    if args.mode == "json":

        def _json_emit(ev):
            sys.stdout.write(json.dumps(ev, sort_keys=True) + "\n")
            sys.stdout.flush()

        emitter = _json_emit

    session = build_session(
        cwd=cwd,
        config=config,
        session_id=args.session,
        emit_event=emitter,
        cancel_event=cancel_ev,
        stream_events=(args.mode == "json"),
        team_config=team_cfg,
        hermetic_team=hermetic_team,
    )
    engine = SessionEngine(session, sessions_dir=default_sessions_dir())
    from hotfix_coder.environment_notice import wrap_engine_submit

    wrap_engine_submit(engine)
    if emitter is not None:
        engine.add_listener(emitter)
    if args.resume:
        try:
            target = resolve_resume_target(engine, args.resume)
        except ValueError as exc:
            sys.stderr.write("hotfix: %s\n" % exc)
            return 1
        if not target:
            sys.stderr.write("hotfix: no saved session to resume for %s\n" % cwd)
            return 1
        engine.load_session(target)
        if args.session_mode:
            engine.set_mode(args.session_mode)

    if args.tui:
        from hotfix_coder.workbench import launch_tui

        launch_tui(engine)
        exec_pending_switch(engine, cwd)
        return 0

    prompt_text = args.print_prompt or (" ".join(args.prompt_words).strip() if args.prompt_words else "")
    if prompt_text:
        readiness = check_model_readiness(engine, probe_local=True)
        if not readiness.get("ready", True):
            local_opts = list_local_provider_options(config=config, probe=True, cwd=cwd)
            found = discover_ready_routes(config=config, cwd=cwd, local_options=local_opts)
            if args.mode == "json":
                payload = {
                    "type": "turn_result",
                    "ok": False,
                    "error": readiness.get("headline") or "Model connection needed.",
                    "onboarding": readiness,
                }
                sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
                sys.stdout.flush()
            else:
                sys.stderr.write(format_cli_readiness_help(readiness, local_opts, found_routes=found) + "\n")
            return 1

        out = engine.run_turn_sync(prompt_text)
        if out.get("suspended"):
            InboxStore().enqueue_suspended(session.memory, cwd=cwd, session_id=session.session_id)
        failure = classify_turn_failure(
            reply=out.get("reply") or "",
            error=out.get("error") or "",
            config=config,
            cwd=cwd,
        )
        if args.mode == "json":
            sys.stdout.write(json.dumps({"type": "turn_result", **out}, sort_keys=True, default=str) + "\n")
            sys.stdout.flush()
            return 1 if failure is not None else 0
        if failure is not None:
            sys.stderr.write(format_plain_failure(failure) + "\n")
            return 1
        print(out.get("reply") or "")
        return 0

    if hosted:
        return _run_neo_v7(engine, opener, cwd)

    if neo_package:
        neo_app = importlib.import_module("hotfix_coder.%s.app" % neo_package)
        launch = getattr(neo_app, "launch_%s" % neo_package)
        launch(engine)
        exec_pending_switch(engine, cwd)
        return 0

    use_repl = args.repl or args.plain or not (sys.stdin.isatty() and sys.stdout.isatty())
    if not use_repl:
        launcher = None
        if args.classic:
            try:
                from hotfix_coder.interface import launch_interface as launcher
            except ImportError:
                launcher = None
        else:
            try:
                from hotfix_coder.neo_v7.app import launch_neo_v7 as launcher
            except ImportError:
                launcher = None
        if launcher is not None:
            launcher(engine)
            exec_pending_switch(engine, cwd)
            return 0
        use_repl = True

    from hotfix_coder.repl import run_repl

    rc = run_repl(engine)
    exec_pending_switch(engine, cwd)
    return rc


if __name__ == "__main__":
    sys.exit(main())