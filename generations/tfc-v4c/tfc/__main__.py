"""CLI entrypoint for ThoughtFlow Coder V4b (``tfc`` / ``python -m tfc``).

Every interactive client here (REPL, ``-p``, ``--tui``, ``--mode rpc``) drives one
``tfc.conversation.SessionEngine`` in the ``interactive`` profile unless ``--profile eval``.
"""

import argparse
import getpass
import json
import os
import sys
import threading

from tfc import __version__
from tfc.config import load_config
from tfc.conversation import INTERACTIVE_CONFIG, SessionEngine
from tfc.conversation.store import default_sessions_dir
from tfc.graph.worktree import WorktreeManager
from tfc.llm_factory import build_dm, build_embed, build_llm
from tfc.roles.strategist import StrategistSession
from tfc.schedule import ChronService, InboxStore
from tfc.sovereignty import (
    AuditLedger,
    CapabilityGate,
    delete_secret,
    is_repo_trusted,
    list_secret_names,
    register_env_secrets,
    revoke_repo_trust,
    set_secret,
    trust_repo,
)


def make_runtime_llm_builder(config):
    """Return a ``llm_builder(role=...) -> (llm, model_spec)`` closure from ``config``."""

    def _builder(role=None):
        return build_llm(config, role=role or "strategist")

    return _builder


def _build_session(
    cwd,
    config,
    session_id="default",
    emit_event=None,
    cancel_event=None,
    stream_events=False,
    team_config=None,
    hermetic_team=False,
):
    """Wire ``StrategistSession`` with ``AuditLedger``, ``CapabilityGate``, ``WorktreeManager``, and ``EMBED``."""
    register_env_secrets()
    ledger = AuditLedger()
    cap_gate = CapabilityGate(ledger=ledger)
    wt_mgr = WorktreeManager(cwd=cwd)
    trusted = is_repo_trusted(cwd)

    resolved_team = team_config
    if resolved_team is not None:
        from tfc.team import apply_team_to_runtime_config

        config = apply_team_to_runtime_config(config, resolved_team)

    llm_builder = make_runtime_llm_builder(config)
    dm_client = None
    if config.get("decision_provider"):
        root_llm, _ = llm_builder(role="strategist")
        dm_client = build_dm(root_llm, config=config)
    embed_client = build_embed(config)

    from tfc.ext.tools_loader import load_all_mcp_specs

    bare = bool(config.get("bare"))
    mcp_servers = list(config.get("mcp_servers") or [])
    if not bare and not hermetic_team:
        mcp_servers.extend(load_all_mcp_specs(cwd=cwd, trusted=trusted, bare=False))

    return StrategistSession(
        cwd=cwd,
        llm_builder=llm_builder,
        config=config,
        session_id=session_id,
        dm=dm_client,
        embed_model=embed_client,
        mcp_servers=mcp_servers,
        capability_gate=cap_gate,
        worktree_manager=wt_mgr,
        trusted=trusted,
        emit_event=emit_event,
        cancel_event=cancel_event,
        stream_events=stream_events,
        team_config=resolved_team,
        hermetic_team=bool(hermetic_team),
    )


def _handle_subcommand(argv, cwd, config):
    """Execute ``secrets``, ``trust``, ``inbox``, ``chron``, or ``ledger`` management commands."""
    sub = argv[0]
    rest = argv[1:]

    if sub == "secrets":
        action = rest[0] if rest else "list"
        if action == "list":
            for name in list_secret_names():
                print(name)
            return 0
        if action == "set" and len(rest) >= 2:
            val = rest[2] if len(rest) >= 3 else getpass.getpass("Secret value for %s: " % rest[1])
            set_secret(rest[1], val)
            print("Saved secret %s (mode 0600)." % rest[1])
            return 0
        if action == "delete" and len(rest) >= 2:
            removed = delete_secret(rest[1])
            print("Deleted %s." % rest[1] if removed else "Not found: %s" % rest[1])
            return 0
        sys.stderr.write("Usage: tfc secrets [list | set <NAME> [VALUE] | delete <NAME>]\n")
        return 2

    if sub == "trust":
        action = rest[0] if rest else "status"
        ledger = AuditLedger()
        if action == "status":
            print(json.dumps({"cwd": cwd, "trusted": is_repo_trusted(cwd)}))
            return 0
        if action == "grant":
            real = trust_repo(cwd, ledger=ledger)
            print("Trusted repository: %s" % real)
            return 0
        if action == "revoke":
            revoke_repo_trust(cwd, ledger=ledger)
            print("Revoked trust for: %s" % cwd)
            return 0
        sys.stderr.write("Usage: tfc trust [status | grant | revoke]\n")
        return 2

    if sub == "inbox":
        inbox = InboxStore()
        action = rest[0] if rest else "list"
        if action == "list":
            print(json.dumps(inbox.list_items(), indent=2, sort_keys=True))
            return 0
        if action == "reply" and len(rest) >= 3:
            item_id = rest[1]
            answer = " ".join(rest[2:])

            def _resume_runner(mem, decision):
                item = inbox.get_item(item_id)
                sess = _build_session(item["cwd"], config, session_id=item["session_id"])
                sess.memory = mem
                out = sess.run_turn("User answered suspended question: %s" % decision)
                return {"memory": sess.memory, "turn": out}

            res = inbox.resolve_item(item_id, answer, _resume_runner)
            print(json.dumps({"resolved": res["item"]["item_id"], "status": res["item"]["status"]}, indent=2))
            return 0
        sys.stderr.write("Usage: tfc inbox [list | reply <ITEM_ID> <ANSWER>]\n")
        return 2

    if sub == "chron":
        svc = ChronService(cwd=cwd, llm_builder=make_runtime_llm_builder(config), config=config)
        action = rest[0] if rest else "list"
        if action == "list":
            print(json.dumps(svc.list_jobs(), indent=2, sort_keys=True))
            return 0
        if action == "add" and len(rest) >= 3:
            name = rest[1]
            prompt = rest[2]
            every = int(rest[3]) if len(rest) >= 4 else 3600
            rec = svc.add_durable_job(name=name, prompt=prompt, every=every)
            print(json.dumps(rec, indent=2, sort_keys=True))
            return 0
        if action == "run" and len(rest) >= 2:
            out = svc.fire_now(rest[1])
            print(json.dumps(out.get("chron_result"), indent=2, sort_keys=True))
            return 0
        sys.stderr.write("Usage: tfc chron [list | add <NAME> <PROMPT> [EVERY_SEC] | run <NAME>]\n")
        return 2

    if sub == "ledger":
        verdict = AuditLedger().verify_chain()
        print(json.dumps(verdict, indent=2, sort_keys=True))
        return 0 if verdict["valid"] else 1

    if sub == "import":
        from tfc.ext.importer import apply_import, diff_imports, scan_external_configs

        action = rest[0] if rest else "scan"
        scope = "both"
        force = False
        idx = 1
        while idx < len(rest):
            tok = rest[idx]
            if tok == "--scope" and idx + 1 < len(rest):
                scope = rest[idx + 1]
                idx += 2
            elif tok == "--force":
                force = True
                idx += 1
            else:
                idx += 1
        if action == "scan":
            print(json.dumps(scan_external_configs(cwd=cwd, scope=scope), indent=2, sort_keys=True))
            return 0
        if action == "apply":
            print(json.dumps(apply_import(cwd=cwd, scope=scope, force=force), indent=2, sort_keys=True))
            return 0
        if action == "diff":
            print(json.dumps(diff_imports(cwd=cwd, scope=scope), indent=2, sort_keys=True))
            return 0
        sys.stderr.write("Usage: tfc import [scan | apply | diff] [--scope user|project|both] [--force]\n")
        return 2

    if sub == "evolve":
        from tfc.ext.evolution import evolution_status, rollback_last_evolution

        engine_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        action = rest[0] if rest else "status"
        if action == "status":
            print(json.dumps(evolution_status(engine_root), indent=2, sort_keys=True))
            return 0
        if action == "rollback":
            res = rollback_last_evolution(engine_root)
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0 if res.get("ok") else 1
        sys.stderr.write("Usage: tfc evolve [status | rollback]\n")
        return 2

    if sub == "team":
        from tfc.team import (
            diff_team_configs,
            export_team_config,
            resolve_team_config,
            validate_team_config,
        )

        action = rest[0] if rest else "show"
        trusted = is_repo_trusted(cwd)
        if action == "show":
            print(json.dumps(resolve_team_config(cwd=cwd, trusted=trusted), indent=2, sort_keys=True))
            return 0
        if action == "export":
            delta = "--delta" in rest[1:]
            out_path = None
            idx = 1
            while idx < len(rest):
                if rest[idx] in ("-o", "--output") and idx + 1 < len(rest):
                    out_path = rest[idx + 1]
                    idx += 2
                else:
                    idx += 1
            exported = export_team_config(cwd=cwd, trusted=trusted, delta=delta)
            payload = json.dumps(exported, indent=2, sort_keys=True) + "\n"
            if out_path:
                with open(out_path, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                print("Exported portable team config to %s" % out_path)
            else:
                sys.stdout.write(payload)
            return 0
        if action == "validate" and len(rest) >= 2:
            try:
                resolved = resolve_team_config(team_path=rest[1], cwd=cwd, trusted=trusted)
                verdict = validate_team_config(resolved)
                print(json.dumps(verdict, indent=2, sort_keys=True))
                return 0 if verdict["ok"] else 1
            except Exception as exc:
                print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": []}, indent=2, sort_keys=True))
                return 1
        if action == "diff" and len(rest) >= 3:
            ta = resolve_team_config(team_path=rest[1], cwd=cwd, trusted=trusted)
            tb = resolve_team_config(team_path=rest[2], cwd=cwd, trusted=trusted)
            print(json.dumps(diff_team_configs(ta, tb), indent=2, sort_keys=True))
            return 0
        sys.stderr.write("Usage: tfc team [show | export [--delta] [--output PATH] | validate PATH | diff A B]\n")
        return 2

    return None


def run_self_check(cwd, config):
    """Run a zero-LLM structural self-check verifying imports, config, policy, and session wiring."""
    checks = []
    ok = True

    def _rec(name, passed, detail=""):
        nonlocal ok
        if not passed:
            ok = False
        checks.append({"check": name, "passed": bool(passed), "detail": str(detail)})

    try:
        from tfc.config import assert_policy_safe_provider
        assert_policy_safe_provider(config.get("default_provider") or "openrouter")
        _rec("policy_safe_provider", True, str(config.get("default_provider")))
    except Exception as exc:
        _rec("policy_safe_provider", False, str(exc))

    try:
        from tfc.mmu.compiler import compile_four_zone_frame
        from tfc.roles.strategist import StrategistSession
        _rec("core_imports", True, "StrategistSession and compile_four_zone_frame importable")
    except Exception as exc:
        _rec("core_imports", False, str(exc))

    try:
        sess = _build_session(cwd=cwd, config=config, session_id="self-check")
        _rec("session_wiring", sess is not None, "bare=%s" % bool(config.get("bare")))
    except Exception as exc:
        _rec("session_wiring", False, str(exc))

    return {"ok": ok, "version": __version__, "cwd": cwd, "checks": checks}


def build_arg_parser():
    """Build the top-level ``argparse.ArgumentParser`` for ``tfc``."""
    parser = argparse.ArgumentParser(prog="tfc", description="ThoughtFlow Coder V4b (conversational 50k harness)")
    parser.add_argument("prompt_words", nargs="*", help="Prompt text or management subcommand.")
    parser.add_argument("-p", "--print", dest="print_prompt", help="Run one prompt headlessly and exit.")
    parser.add_argument("--mode", choices=["text", "json", "rpc"], default="text", help="Output/protocol mode.")
    parser.add_argument("--cwd", default=os.getcwd(), help="Target workspace directory.")
    parser.add_argument("--provider", help="Override active provider (openrouter, ai-server-01, ai-server-mbp).")
    parser.add_argument("--model", help="Override active model ID.")
    parser.add_argument("--thinking", help="Override default thinking level (off, minimal, low, medium, high).")
    parser.add_argument("--tools", help="Optional tool restriction (e.g. read,grep,find,ls for read-only Studio mode).")
    parser.add_argument("--name", default="", help="Optional display name for Studio sessions.")
    parser.add_argument("--cap-tokens", type=int, help="Override per_agent_context_cap_tokens (default 50000).")
    parser.add_argument("--monolithic", action="store_true", help="Disable thin-strategist delegation (Monolithic-50k ablation).")
    parser.add_argument("--bare", action="store_true", help="Disable all .tfc/ extensions (rules, skills, agents, tools, hooks, MCP) for deterministic runs.")
    parser.add_argument("--team", help="Boot hermetically from a portable team.json constitution.")
    parser.add_argument("--overlay-project", action="store_true", help="When used with --team, layer trusted project .tfc/ extensions on top of team.json.")
    parser.add_argument("--self-check", action="store_true", help="Verify imports, policy, and session wiring without calling any LLM, then exit.")
    parser.add_argument("--session", default="default", help="Session identifier (a fresh id is minted for 'default').")
    parser.add_argument(
        "--profile",
        choices=["interactive", "eval"],
        default="interactive",
        help="Turn loop: interactive (Strategist owns every reply; default) or eval (V4a behavior exactly).",
    )
    parser.add_argument(
        "--session-mode",
        dest="session_mode",
        choices=["agent", "plan", "auto", "ask"],
        help="Starting session mode (plan and ask are read-only). Defaults to agent, or the resumed session's mode.",
    )
    parser.add_argument(
        "--resume",
        nargs="?",
        const="latest",
        default=None,
        help="Resume the latest saved session for this workspace, or the given session id.",
    )
    parser.add_argument("--tui", action="store_true", help="Launch optional Textual 3-pane workbench.")
    parser.add_argument(
        "--repl",
        action="store_true",
        help="Use the scrolling terminal REPL instead of the full-screen interface (the default on a terminal).",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit.")
    return parser


def main(argv=None):
    """Main CLI entrypoint."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    cwd = os.path.abspath(os.getcwd())

    # Dispatch management subcommands before flag parsing when first token is a subcommand.
    if raw_args and raw_args[0] in ("secrets", "trust", "inbox", "chron", "ledger", "import", "evolve", "team"):
        cfg = load_config(cwd=cwd)
        rc = _handle_subcommand(raw_args, cwd=cwd, config=cfg)
        if rc is not None:
            return rc

    parser = build_arg_parser()
    args = parser.parse_args(raw_args)
    if args.version:
        print("tfc %s" % __version__)
        return 0

    cwd = os.path.abspath(args.cwd)
    # V4b: user-facing entry points run the interactive profile unless --profile eval.
    # Profile defaults go first so every explicit flag below still wins.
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
    if args.monolithic:
        overrides["force_strategist_delegation"] = False
    if args.bare:
        overrides["bare"] = True

    config = load_config(cwd=cwd, overrides=overrides)
    team_cfg = None
    hermetic_team = False
    if args.team:
        from tfc.team import resolve_team_config

        team_cfg = resolve_team_config(team_path=args.team, cwd=cwd, trusted=is_repo_trusted(cwd))
        hermetic_team = not bool(args.overlay_project)

    if args.self_check:
        report = run_self_check(cwd=cwd, config=config)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["ok"] else 1

    if args.mode == "rpc":
        from tfc.studio.rpc_server import run_stdio_rpc_server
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

    session = _build_session(
        cwd=cwd,
        config=config,
        session_id=args.session,
        emit_event=emitter,
        cancel_event=cancel_ev,
        stream_events=(args.mode == "json"),
        team_config=team_cfg,
        hermetic_team=hermetic_team,
    )

    # Every client below drives the same SessionEngine: one conversation, one event stream.
    engine = SessionEngine(session, sessions_dir=default_sessions_dir())
    if emitter is not None:
        engine.add_listener(emitter)
    if args.resume:
        target = resolve_resume_target(engine, args.resume)
        if not target:
            sys.stderr.write("tfc: no saved session to resume for %s\n" % cwd)
            return 1
        engine.load_session(target)
        if args.session_mode:
            engine.set_mode(args.session_mode)

    if args.tui:
        from tfc.tui.app import launch_tui
        launch_tui(engine)
        exec_pending_switch(engine, cwd)
        return 0

    prompt_text = args.print_prompt or (" ".join(args.prompt_words).strip() if args.prompt_words else "")
    if prompt_text:
        out = engine.run_turn_sync(prompt_text)
        if out.get("suspended"):
            InboxStore().enqueue_suspended(session.memory, cwd=cwd, session_id=session.session_id)
        if args.mode == "json":
            sys.stdout.write(json.dumps({"type": "turn_result", **out}, sort_keys=True, default=str) + "\n")
            sys.stdout.flush()
        else:
            print(out.get("reply") or "")
        return 0

    # Plain `tfc` on a real terminal opens the full-screen interface when Textual is
    # installed; --repl (or a pipe, or a missing Textual) gets the scrolling REPL.
    if not args.repl and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            from tfc.tui.interface import launch_interface
        except ImportError:
            launch_interface = None
        if launch_interface is not None:
            launch_interface(engine)
            exec_pending_switch(engine, cwd)
            return 0

    from tfc.conversation.terminal import run_repl
    rc = run_repl(engine)
    exec_pending_switch(engine, cwd)
    return rc


def switch_argv(pending, cwd):
    """Return the argv that continues the conversation in the build named by ``pending``.

    ``pending`` is ``SessionEngine.pending_switch``. The session id is only passed when the
    session was actually saved (an empty conversation has nothing to resume).

    Example::

        >>> switch_argv({"bin": "/x/bin/tfc", "session_id": "s1", "mode": "agent"}, "/w")
        ['/x/bin/tfc', '--cwd', '/w', '--session-mode', 'agent', '--resume', 's1']
    """
    argv = [pending["bin"], "--cwd", cwd, "--session-mode", pending["mode"]]
    if pending.get("session_id"):
        argv.extend(["--resume", pending["session_id"]])
    return argv


def exec_pending_switch(engine, cwd):
    """Replace this process with the TFC build chosen by ``/harness`` (no-op when none was chosen).

    Runs after the client has exited and the terminal is restored, so the new build starts
    on a clean screen and resumes the same saved conversation.
    """
    pending = getattr(engine, "pending_switch", None)
    if not pending:
        return
    argv = switch_argv(pending, cwd)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(argv[0], argv)


def resolve_resume_target(engine, resume):
    """Return the session id ``--resume`` refers to (``"latest"`` = newest saved), or ``""``."""
    if resume and resume != "latest":
        return str(resume)
    rows = engine.list_sessions()
    if rows:
        return rows[0]["session_id"]
    return ""


if __name__ == "__main__":
    sys.exit(main())
