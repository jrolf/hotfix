"""Headless CLI for hotfix-harness (``hotfix-harness`` / ``python -m hotfix_harness``).

Same flags as earlier generations, so the SAGE adapter and scripts need no
changes. ``--mode json`` prints one JSON object per line: the build identity
first, then every session event, then ``{"type": "turn_result", ...}``.
"""

import argparse
import json
import os
import signal
import sys
import threading

from hotfix_harness import __version__
from hotfix_harness.config import load_config
from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
from hotfix_harness.conversation.store import default_sessions_dir
from hotfix_harness.session_factory import (
    MANAGEMENT_SUBCOMMANDS,
    build_session,
    handle_management_subcommand,
    resolve_resume_target,
)


def run_self_check(cwd, config):
    """Run a zero-LLM structural self-check: provider policy, kernel imports, and session wiring."""
    checks = []
    state = {"ok": True}

    def _rec(name, passed, detail=""):
        if not passed:
            state["ok"] = False
        checks.append({"check": name, "passed": bool(passed), "detail": str(detail)})

    try:
        from hotfix_harness.config import assert_policy_safe_provider

        assert_policy_safe_provider(config.get("default_provider") or "openrouter", config=config)
        _rec("policy_safe_provider", True, str(config.get("default_provider")))
    except Exception as exc:
        _rec("policy_safe_provider", False, str(exc))

    try:
        from hotfix_harness.neo.agent import run_agent
        from hotfix_harness.neo.session import NeoSession

        _rec("core_imports", bool(run_agent and NeoSession), "NeoSession and run_agent importable")
    except Exception as exc:
        _rec("core_imports", False, str(exc))

    try:
        session = build_session(cwd=cwd, config=config, session_id="self-check")
        _rec("session_wiring", session is not None, "profile=%s" % session.profile)
        session.close()
    except Exception as exc:
        _rec("session_wiring", False, str(exc))

    from hotfix_harness.ext.version_forge import inspect_build_identity

    return {
        "ok": state["ok"],
        "version": __version__,
        "build_identity": inspect_build_identity(),
        "cwd": cwd,
        "checks": checks,
    }


def build_arg_parser():
    """Build the argparse parser for ``hotfix-harness``."""
    parser = argparse.ArgumentParser(prog="hotfix-harness", description="Hotfix harness (NEO family): headless coding agent")
    parser.add_argument("prompt_words", nargs="*", help="Prompt text (or use -p).")
    parser.add_argument("-p", "--print", dest="print_prompt", help="Run one prompt headlessly and exit.")
    parser.add_argument("--mode", choices=["text", "json", "rpc"], default="text", help="Output mode.")
    parser.add_argument("--cwd", default=os.getcwd(), help="Target workspace directory.")
    parser.add_argument("--provider", help="Override default provider.")
    parser.add_argument("--model", help="Override default model id.")
    parser.add_argument("--thinking", help="Override default thinking level.")
    parser.add_argument("--name", default="", help="Accepted for compatibility; unused.")
    parser.add_argument("--cap-tokens", type=int, help="Override per_agent_context_cap_tokens.")
    parser.add_argument("--monolithic", action="store_true", help="Accepted for compatibility; NEO has one loop.")
    parser.add_argument("--bare", action="store_true", help="Ignore project .hotfix/ extensions.")
    parser.add_argument("--team", help="Not supported in NEO-01A.")
    parser.add_argument("--overlay-project", action="store_true", help="Not supported in NEO-01A.")
    parser.add_argument("--self-check", action="store_true", help="Verify wiring without calling an LLM.")
    parser.add_argument("--session", default="default", help="Session identifier.")
    parser.add_argument("--profile", choices=["interactive", "eval"], default="interactive")
    from hotfix_harness.conversation.modes import LEGACY_MODES, mode_ids

    parser.add_argument("--session-mode", dest="session_mode", choices=list(mode_ids()) + list(LEGACY_MODES))
    parser.add_argument("--resume", nargs="?", const="latest", default=None, help="Resume a saved session.")
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    return parser


def _config_from_args(args, cwd):
    """Return the layered config for the parsed CLI flags."""
    overrides = {}
    if args.profile == "interactive":
        overrides.update(INTERACTIVE_CONFIG)
    else:
        overrides["profile"] = "eval"
    if args.session_mode:
        overrides["session_mode"] = args.session_mode
    if args.provider:
        overrides["default_provider"] = args.provider
    if args.model:
        overrides["default_model"] = args.model
    if args.thinking:
        overrides["default_thinking_level"] = args.thinking
    if args.cap_tokens:
        overrides["per_agent_context_cap_tokens"] = int(args.cap_tokens)
    if args.bare:
        overrides["bare"] = True
    # This entry point runs one prompt and exits: no question cards, no follow-up turn.
    overrides["one_shot"] = True
    return load_config(cwd=cwd, overrides=overrides)


def main(argv=None):
    """CLI entrypoint; returns the process exit code."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    cwd = os.path.abspath(os.getcwd())

    if raw_args and raw_args[0] in MANAGEMENT_SUBCOMMANDS:
        rc = handle_management_subcommand(raw_args, cwd=cwd, config=load_config(cwd=cwd))
        if rc is not None:
            return rc

    parser = build_arg_parser()
    args = parser.parse_args(raw_args)
    if args.version:
        print("hotfix-harness %s" % __version__)
        return 0
    if args.mode == "rpc":
        sys.stderr.write("hotfix-harness: --mode rpc is not supported by NEO-01A; use --mode json.\n")
        return 2
    if args.team:
        sys.stderr.write("hotfix-harness: --team is not supported by NEO-01A.\n")
        return 2

    cwd = os.path.abspath(args.cwd)
    config = _config_from_args(args, cwd)

    if args.self_check:
        report = run_self_check(cwd=cwd, config=config)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["ok"] else 1

    cancel_ev = threading.Event()
    try:
        signal.signal(signal.SIGTERM, lambda *_: cancel_ev.set())
    except (ValueError, OSError):
        pass

    emitter = None
    if args.mode == "json":
        from hotfix_harness.ext.version_forge import inspect_build_identity

        def _json_emit(event):
            sys.stdout.write(json.dumps(event, sort_keys=True, default=str) + "\n")
            sys.stdout.flush()

        emitter = _json_emit
        _json_emit({"type": "hotfix_build_identity", **inspect_build_identity()})

    session = build_session(
        cwd=cwd,
        config=config,
        session_id=args.session,
        emit_event=emitter,
        cancel_event=cancel_ev,
        stream_events=(args.mode == "json"),
    )
    engine = SessionEngine(session, sessions_dir=default_sessions_dir())
    if emitter is not None:
        engine.add_listener(emitter)
    if args.resume:
        target = resolve_resume_target(engine, args.resume)
        if not target:
            sys.stderr.write("hotfix-harness: no saved session to resume for %s\n" % cwd)
            return 1
        engine.load_session(target)
        if args.session_mode:
            engine.set_mode(args.session_mode)

    prompt_text = args.print_prompt or (" ".join(args.prompt_words).strip() if args.prompt_words else "")
    if not prompt_text:
        parser.print_help()
        return 2

    try:
        out = engine.run_turn_sync(prompt_text)
        if args.mode == "json":
            sys.stdout.write(json.dumps({"type": "turn_result", **out}, sort_keys=True, default=str) + "\n")
            sys.stdout.flush()
        else:
            print(out.get("reply") or "")
        return 0
    finally:
        engine.close()


if __name__ == "__main__":
    sys.exit(main())
