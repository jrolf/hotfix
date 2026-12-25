"""Shared session wiring for harness CLI, RPC server, and hotfix-coder clients."""

import getpass
import json
import os
import sys

from hotfix_harness.config import hotfix_home
from hotfix_harness.conversation.turns import resolve_profile
from hotfix_harness.tools.common import resolve_scratch_root
from hotfix_harness.llm_factory import (
    attach_config_holder,
    build_dm,
    build_embed,
    build_llm,
    config_from_holder,
)
from hotfix_harness.graph.worktree import WorktreeManager
from hotfix_harness.roles.strategist import StrategistSession
from hotfix_harness.schedule import ChronService, InboxStore
from hotfix_harness.sovereignty import (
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
    """Return ``llm_builder(role=...) -> (llm, model_spec)`` reading the live config.

    The dict starts as ``config`` and lives on ``builder._config_holder``.
    ``StrategistSession`` copies that dict into ``session.config`` and then
    points the holder at the copy. ``set_model`` and ``set_thinking_level``
    write the copy. The next call, including a specialist call through the
    same builder, resolves the provider and model from that copy.

    A builder injected by a test has no holder. ``bind_config_holder`` leaves
    it alone, so scripted conversations keep their fake client.

    Example::

        >>> builder = make_runtime_llm_builder({"default_provider": "anthropic",
        ...                                      "default_model": "claude-sonnet-5-5"})  # doctest: +SKIP
        >>> builder._config_holder["config"]["default_model"] = "claude-haiku-5-5"  # doctest: +SKIP
    """
    def _builder(role=None):
        live = config_from_holder(_builder, config)
        holder = getattr(_builder, "_config_holder", None) or {}
        return build_llm(
            live,
            role=role or "strategist",
            home_dir=holder.get("home_dir"),
            cwd=holder.get("cwd"),
        )

    attach_config_holder(_builder, config)
    return _builder


def build_session(
    cwd,
    config,
    session_id="default",
    emit_event=None,
    cancel_event=None,
    stream_events=False,
    team_config=None,
    hermetic_team=False,
    home_dir=None,
):
    """Wire ``StrategistSession`` with audit, capability, worktree, and optional MCP tools.

    ``home_dir`` pins the Hotfix home for this session. The default (``None``) means
    ``hotfix_home()``; a caller that already resolved a home (a workspace switch, a test
    with a throwaway home) passes it through so the new session reads the same versions
    tree, secrets store, and trust registry as the one it replaces.
    """
    register_env_secrets()
    hfx_home = home_dir or hotfix_home()
    ledger = AuditLedger(home_dir=hfx_home)
    cap_gate = CapabilityGate(ledger=ledger, grants_path=os.path.join(hfx_home, "capabilities.json"))
    wt_mgr = WorktreeManager(cwd=cwd)
    trusted = is_repo_trusted(cwd, home_dir=hfx_home)

    resolved_team = team_config
    if resolved_team is not None:
        from hotfix_harness.team import apply_team_to_runtime_config

        config = apply_team_to_runtime_config(config, resolved_team)

    # A person's session gets its own scratch folder under the Hotfix home, so probes
    # and proactive work never land in whatever directory they launched from. The eval
    # profile keeps whatever its runner configured.
    if resolve_profile(config) == "interactive" and resolve_scratch_root(config=config) is None:
        scratch_name = os.path.basename(str(session_id)) or "default"
        config = dict(config, scratch_root=os.path.join(hfx_home, "scratch", scratch_name))

    llm_builder = make_runtime_llm_builder(config)
    dm_client = None
    if config.get("decision_provider"):
        root_llm, _ = llm_builder(role="strategist")
        dm_client = build_dm(root_llm, config=config)
    embed_client = build_embed(config)

    from hotfix_harness.ext.tools_loader import load_all_mcp_specs

    bare = bool(config.get("bare"))
    mcp_servers = list(config.get("mcp_servers") or [])
    if not bare and not hermetic_team:
        mcp_servers.extend(load_all_mcp_specs(cwd=cwd, home_dir=hfx_home, trusted=trusted, bare=False))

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
        home_dir=hfx_home,
        trusted=trusted,
        emit_event=emit_event,
        cancel_event=cancel_event,
        stream_events=stream_events,
        team_config=resolved_team,
        hermetic_team=bool(hermetic_team),
    )


def switch_argv(pending, cwd):
    """Return argv to continue the conversation in another installed Hotfix build."""
    argv = [pending["bin"], "--cwd", cwd, "--session-mode", pending["mode"]]
    if pending.get("session_id"):
        argv.extend(["--resume", pending["session_id"]])
    return argv


def resolve_resume_target(engine, resume):
    """Return the session id ``--resume`` refers to (``latest`` = newest saved), or ``""``."""
    rows = engine.list_sessions()
    if resume and resume != "latest":
        from hotfix_harness.conversation import store

        resolved = store.resolve_session_ref(rows, resume)
        if resolved.get("session_id"):
            return resolved["session_id"]
        if resolved.get("ambiguous"):
            # Callers that only check for a non-empty id would load the wrong
            # session. Return the raw ref only when nothing matched, so an old
            # exact id that is not in the listing still tries to load.
            names = []
            for row in resolved["ambiguous"]:
                names.append("%s (%s)" % (row.get("session_id"), row.get("name") or row.get("title") or ""))
            raise ValueError("Ambiguous session %s: %s" % (resume, "; ".join(names)))
        return str(resume)
    if rows:
        return rows[0]["session_id"]
    return ""


# First words that ``hotfix`` and ``hotfix-harness`` route to
# ``handle_management_subcommand`` instead of treating as a prompt. Both CLIs
# read this one tuple so a new subcommand cannot reach one entry point and
# silently become a model prompt in the other.
MANAGEMENT_SUBCOMMANDS = (
    "secrets",
    "trust",
    "inbox",
    "chron",
    "ledger",
    "migrate-tfc",
    "import",
    "evolve",
    "team",
    "generation",
    "connections",
)


def handle_management_subcommand(argv, cwd, config):
    """Execute secrets, trust, inbox, chron, ledger, migrate-tfc, generation, connections, and related commands."""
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
        sys.stderr.write("Usage: hotfix-harness secrets [list | set <NAME> [VALUE] | delete <NAME>]\n")
        return 2

    if sub == "migrate-tfc":
        from hotfix_harness.sovereignty.migrate import migrate_from_tfc

        report = migrate_from_tfc()
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report.get("ok") else 1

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
        sys.stderr.write("Usage: hotfix-harness trust [status | grant | revoke]\n")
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
                sess = build_session(item["cwd"], config, session_id=item["session_id"])
                sess.memory = mem
                out = sess.run_turn("User answered suspended question: %s" % decision)
                return {"memory": sess.memory, "turn": out}

            res = inbox.resolve_item(item_id, answer, _resume_runner)
            print(json.dumps({"resolved": res["item"]["item_id"], "status": res["item"]["status"]}, indent=2))
            return 0
        sys.stderr.write("Usage: hotfix-harness inbox [list | reply <ITEM_ID> <ANSWER>]\n")
        return 2

    if sub == "chron":
        svc = ChronService(cwd=cwd, llm_builder=make_runtime_llm_builder(config), config=config)
        action = rest[0] if rest else "list"
        if action == "list":
            print(json.dumps(svc.list_jobs(), indent=2, sort_keys=True))
            return 0
        if action == "add" and len(rest) >= 3:
            rec = svc.add_durable_job(name=rest[1], prompt=rest[2], every=int(rest[3]) if len(rest) >= 4 else 3600)
            print(json.dumps(rec, indent=2, sort_keys=True))
            return 0
        if action == "run" and len(rest) >= 2:
            out = svc.fire_now(rest[1])
            print(json.dumps(out.get("chron_result"), indent=2, sort_keys=True))
            return 0
        sys.stderr.write("Usage: hotfix-harness chron [list | add <NAME> <PROMPT> [EVERY_SEC] | run <NAME>]\n")
        return 2

    if sub == "ledger":
        verdict = AuditLedger().verify_chain()
        print(json.dumps(verdict, indent=2, sort_keys=True))
        return 0 if verdict["valid"] else 1

    if sub == "import":
        from hotfix_harness.ext.importer import apply_import, diff_imports, scan_external_configs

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
        sys.stderr.write("Usage: hotfix import [scan | apply | diff] [--scope user|project|both] [--force]\n")
        return 2

    if sub == "evolve":
        from hotfix_harness.ext.evolution import evolution_status, rollback_last_evolution

        engine_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        action = rest[0] if rest else "status"
        if action == "status":
            print(json.dumps(evolution_status(engine_root), indent=2, sort_keys=True))
            return 0
        if action == "rollback":
            res = rollback_last_evolution(engine_root)
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0 if res.get("ok") else 1
        sys.stderr.write("Usage: hotfix evolve [status | rollback]\n")
        return 2

    if sub == "team":
        from hotfix_harness.team import (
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
        sys.stderr.write("Usage: hotfix team [show | export [--delta] [--output PATH] | validate PATH | diff A B]\n")
        return 2

    if sub == "generation":
        return _generation_subcommand(rest)

    if sub == "connections":
        from hotfix_harness.certification import connections_command

        print(connections_command(rest, cwd=cwd, config=config))
        return 0

    return None


_GENERATION_USAGE = (
    "Usage: hotfix generation [list | forge <id> [--ref REF] [--repo DIR] [--force] | test <id> | use <id> | pack <id>]\n"
    "Every release ships all registered generations; exactly one is pinned and a plain `hotfix` runs it.\n"
    "  list    show every generation and local build, the pin (*), and what is running (>)\n"
    "  use     pin what a plain `hotfix` launch runs (`use default` goes back to the default)\n"
    "  forge   build a generation from a git ref into its folder (default ref: the branch named after it)\n"
    "  test    run a folder's self-check and unit tests; a forged build must pass before it can run\n"
    "  pack    write a Lambda layer zip and a wheel for one generation into ./dist-lite\n"
    "One launch without changing the pin: hotfix --harness <hfx-id>\n"
)


def _option_value(args, flag):
    """Return the value after ``flag`` in ``args`` (``--ref v7b``), or ``""`` when absent."""
    if flag in args:
        index = args.index(flag)
        if index + 1 < len(args):
            return args[index + 1]
    return ""


def _generation_subcommand(rest):
    """Run ``hotfix generation ...``: list, pin, forge, and test harness generations.

    This always runs in the installed Hotfix, before any pinned-build redirect,
    so a person can inspect or undo a pin even when the pinned build is broken.
    The rules live in ``hotfix_harness.generations`` (pin, listing, folders) and
    ``ext.version_forge`` (building and testing); this is only argument handling
    and printing.
    """
    from hotfix_harness import HARNESS_ID
    from hotfix_harness.config import list_tfc_harnesses, normalize_harness_id
    from hotfix_harness.ext.version_forge import activate_harness_version, forge_generation, test_harness_version
    from hotfix_harness.generations import (
        ensure_generation_folder,
        format_harness_listing,
        generation_folder_id,
        is_generation_id,
        save_harness_pin,
    )

    action = rest[0] if rest else "list"
    target = rest[1] if len(rest) >= 2 else ""

    if action == "list":
        print(format_harness_listing(list_tfc_harnesses(), hint="Pin with: hotfix generation use <id>"))
        return 0

    if action in ("-h", "--help", "help") or not target:
        sys.stdout.write(_GENERATION_USAGE)
        return 0 if action in ("-h", "--help", "help") else 2

    if action == "forge":
        default_ref = target.lower()[len("hfx-"):] if target.lower().startswith("hfx-") else target
        result = forge_generation(
            target,
            ref=_option_value(rest, "--ref") or default_ref,
            repo_dir=_option_value(rest, "--repo") or None,
            overwrite="--force" in rest,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result.get("ok") else 1

    build_id = normalize_harness_id(target)
    folder_id = generation_folder_id(build_id) if is_generation_id(build_id) else build_id

    if action == "pack":
        from hotfix_harness import __version__
        from hotfix_lite.pack import pack_generation

        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".."))
        # A source checkout has generations/ beside packages/. An installed wheel
        # does not, so pack then uses the current directory as the checkout.
        if not os.path.isdir(os.path.join(repo_root, "generations")):
            repo_root = os.getcwd()
        generation_id = build_id if is_generation_id(build_id) else target
        manifest = pack_generation(
            repo_root,
            generation_id,
            os.path.join(os.getcwd(), "dist-lite"),
            HARNESS_ID,
            __version__,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0

    if action == "test":
        if is_generation_id(build_id):
            folder_id = generation_folder_id(build_id)
        if not folder_id.startswith("hotfix-"):
            sys.stderr.write("%s is not a side-by-side build.\n" % target)
            return 2
        report = test_harness_version(folder_id, timeout_s=720)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report.get("ok") else 1

    if action == "use":
        if is_generation_id(build_id):
            if build_id != HARNESS_ID:
                folder = ensure_generation_folder(build_id)
                if not folder.get("ok"):
                    sys.stderr.write(folder.get("error", "Could not pin %s." % build_id) + "\n")
                    return 1
            save_harness_pin(build_id)
            print("A plain `hotfix` launch now runs %s." % build_id)
            return 0
        if not build_id.startswith("hotfix-"):
            sys.stderr.write("Unknown generation %r.\n" % target)
            return 2
        result = activate_harness_version(build_id)
        if not result.get("ok"):
            sys.stderr.write(result.get("error", "Could not pin %s." % build_id) + "\n")
            return 1
        print("A plain `hotfix` launch now runs %s (%s)." % (build_id, result.get("pythonpath")))
        return 0

    sys.stderr.write(_GENERATION_USAGE)
    return 2
