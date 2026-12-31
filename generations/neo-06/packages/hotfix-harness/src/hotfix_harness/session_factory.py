"""Build a ``NeoSession`` for the headless CLI and the Coder TUI, and run management subcommands.

This is the one seam between the NEO kernel (``hotfix_harness.neo``, which
imports nothing else from the package) and the adopted Hotfix shell: model
construction and pricing (``llm_factory``), secret redaction
(``sovereignty``), mode cards (``prompt.assemble``), and the generation and
secrets subcommands both CLIs share.
"""

import getpass
import json
import os
import sys

from hotfix_harness.config import hotfix_home
from hotfix_harness.extras.build import build_extras
from hotfix_harness.llm_factory import attach_config_holder, build_llm, config_from_holder, price_usage
from hotfix_harness.neo import NeoSession
from hotfix_harness.prompt.assemble import load_mode_card
from hotfix_harness.prompt.skills import (
    BUILTIN_SKILLS_DIR,
    CATALOG_LIMIT,
    discover_extra_skills,
    format_progressive_skill_catalog,
    resolve_slash_invocation,
)
from hotfix_harness.schedule import InboxStore
from hotfix_harness.sovereignty import (
    AuditLedger,
    delete_secret,
    is_repo_trusted,
    list_secret_names,
    register_env_secrets,
    revoke_repo_trust,
    set_secret,
    trust_repo,
)
from hotfix_harness.sovereignty.redact import redact_text


def make_runtime_llm_builder(config):
    """Return ``llm_builder(role=...) -> (llm, model_spec)`` that reads the live config.

    The config dict lives on ``builder._config_holder``; the engine's
    ``set_model`` writes the session config and the next call resolves the new
    provider and model from it (same contract as earlier generations).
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


def _mode_card_loader(home_dir):
    """Return ``mode_card(mode)`` reading packaged or user-overridden mode cards."""
    def _load(mode):
        try:
            return load_mode_card(mode, home_dir=home_dir)
        except (OSError, ValueError):
            return ""

    return _load


def _client_skill_dirs(config):
    """Return the skill roots the client named, from ``skill_dirs`` or the environment.

    A hosted session gets them in its settings. A launch that execs this folder
    (``hotfix -p``) cannot carry settings, so the installed Hotfix passes the same
    roots in ``HOTFIX_SKILL_DIRS``, separated like ``PATH``.
    """
    named = list(config.get("skill_dirs") or [])
    from_env = os.environ.get("HOTFIX_SKILL_DIRS") or ""
    for root in from_env.split(os.pathsep):
        if root and root not in named:
            named.append(root)
    return named


def _skill_loader(cwd, config, home_dir):
    """Return the session's skill loader, or ``None`` when bare.

    Interactive sessions see the harness's skills, every root the client names
    (how Hotfix Coder layers its own on), the person's, and a trusted
    project's. Eval sees only the harness's. Files are read on each call, so a
    skill edited mid-session takes effect on the next turn.
    """
    if config.get("bare"):
        return None

    def _settings():
        interactive = str(config.get("profile") or "eval").lower() == "interactive"
        from hotfix_harness.neo.policy import policy_for
        deck = policy_for(config).get("skills_deck") or ("all" if interactive else "none")
        return {
            "cwd": cwd,
            "home_dir": home_dir,
            "trusted": is_repo_trusted(cwd, home_dir=home_dir),
            "skill_dirs": _client_skill_dirs(config),
            "interactive": interactive,
            "builtin_only": not interactive,
            "skills_deck": deck,
        }

    def _expand(message):
        settings = dict(_settings())
        settings.pop("skills_deck", None)
        invocation = resolve_slash_invocation(message, **settings)
        return invocation["expanded_prompt"] if invocation else message

    def _file(alias):
        return os.path.join(BUILTIN_SKILLS_DIR, alias.split("/", 1)[1], "SKILL.md")

    return {
        "catalog": lambda: format_progressive_skill_catalog(**_settings()),
        "expand": _expand,
        "find": lambda errors=None: discover_extra_skills(errors=errors, **_settings()),
        "file": _file,
        "limit": CATALOG_LIMIT,
    }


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
    """Return a ``NeoSession`` wired with the live model builder, pricing, redaction, and mode cards.

    ``team_config`` and ``hermetic_team`` are accepted for call-site
    compatibility with the engine's workspace switch and are ignored: NEO-01A
    has no team constitution.
    """
    register_env_secrets()
    hfx_home = home_dir or hotfix_home()
    llm_builder = make_runtime_llm_builder(config)
    session = NeoSession(
        cwd=cwd,
        config=config,
        llm_builder=llm_builder,
        session_id=session_id,
        emit_event=emit_event,
        cancel_event=cancel_event,
        stream_events=stream_events,
        price=price_usage,
        redact=redact_text,
        mode_card=_mode_card_loader(hfx_home),
        home_dir=hfx_home,
    )
    session.approved_hosts = set()
    session.trusted = is_repo_trusted(cwd, home_dir=hfx_home)
    session.extras = build_extras(session, session.cwd, config, hfx_home, skills=_skill_loader(cwd, config, hfx_home))
    from hotfix_harness.plays.branch import attach
    from hotfix_harness.plays.reconcile import finish

    session.extras["branch_attach"] = attach
    session.extras["branch_finish"] = finish
    session.team_config = team_config
    session.hermetic_team = bool(hermetic_team)
    return session


def switch_argv(pending, cwd):
    """Return argv to continue the conversation in another installed Hotfix build."""
    argv = [pending["bin"], "--cwd", cwd, "--session-mode", pending["mode"]]
    if pending.get("session_id"):
        argv.extend(["--resume", pending["session_id"]])
    return argv


def resolve_resume_target(engine, resume):
    """Return the session id ``--resume`` refers to (``latest`` = newest saved), or ``""``."""
    if resume and resume != "latest":
        return str(resume)
    rows = engine.list_sessions()
    if rows:
        return rows[0]["session_id"]
    return ""


# First words that ``hotfix`` and ``hotfix-harness`` route to
# ``handle_management_subcommand`` instead of treating as a prompt. The tuple
# matches earlier generations so a word that was a subcommand never silently
# becomes a model prompt; the ones NEO-01A does not carry say so.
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
)

_NOT_IN_NEO = ("chron", "evolve", "team")


def _import_command(rest, cwd):
    """Run ``hotfix import [scan | apply | diff] [--scope user|project|both] [--force]``."""
    from hotfix_harness.extras.importer import apply_import, diff_imports, scan_external_configs

    action = rest[0] if rest else "scan"
    scope = "both"
    if "--scope" in rest and rest.index("--scope") + 1 < len(rest):
        scope = rest[rest.index("--scope") + 1]
    if action == "scan":
        report = scan_external_configs(cwd=cwd, scope=scope)
    elif action == "apply":
        report = apply_import(cwd=cwd, scope=scope, force="--force" in rest)
    elif action == "diff":
        report = diff_imports(cwd=cwd, scope=scope)
    else:
        sys.stderr.write("Usage: hotfix import [scan | apply | diff] [--scope user|project|both] [--force]\n")
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def handle_management_subcommand(argv, cwd, config):
    """Execute secrets, trust, inbox, ledger, migrate-tfc, and generation commands; return an exit code."""
    sub = argv[0]
    rest = argv[1:]

    if sub in _NOT_IN_NEO:
        sys.stderr.write("`%s` is not part of NEO-01A. Run it from an HFX generation.\n" % sub)
        return 2

    if sub == "import":
        return _import_command(rest, cwd)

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
            print("Trusted repository: %s" % trust_repo(cwd, ledger=ledger))
            return 0
        if action == "revoke":
            revoke_repo_trust(cwd, ledger=ledger)
            print("Revoked trust for: %s" % cwd)
            return 0
        sys.stderr.write("Usage: hotfix-harness trust [status | grant | revoke]\n")
        return 2

    if sub == "inbox":
        action = rest[0] if rest else "list"
        if action == "list":
            print(json.dumps(InboxStore().list_items(), indent=2, sort_keys=True))
            return 0
        sys.stderr.write("Usage: hotfix-harness inbox list (NEO-01A never suspends a turn)\n")
        return 2

    if sub == "ledger":
        verdict = AuditLedger().verify_chain()
        print(json.dumps(verdict, indent=2, sort_keys=True))
        return 0 if verdict["valid"] else 1

    if sub == "generation":
        return _generation_subcommand(rest)

    return None


_GENERATION_USAGE = (
    "Usage: hotfix generation [list | forge <id> [--ref REF] [--repo DIR] [--force] | test <id> | use <id>]\n"
    "  list    show every generation and local build, the pin (*), and what is running (>)\n"
    "  use     pin what a plain `hotfix` launch runs (`use default` goes back to the default)\n"
    "  forge   build a generation from a git ref into its folder\n"
    "  test    run a folder's self-check and unit tests\n"
)


def _option_value(args, flag):
    """Return the value after ``flag`` in ``args``, or ``""`` when absent."""
    if flag in args:
        index = args.index(flag)
        if index + 1 < len(args):
            return args[index + 1]
    return ""


def _generation_subcommand(rest):
    """Run ``hotfix generation ...`` with the adopted pin, listing, forge, and test rules."""
    from hotfix_harness.config import list_tfc_harnesses, normalize_harness_id
    from hotfix_harness.ext.version_forge import activate_harness_version, forge_generation, test_harness_version
    from hotfix_harness.generations import (
        default_generation_id,
        ensure_generation_folder,
        format_harness_listing,
        generation_folder_id,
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
    folder_id = generation_folder_id(build_id) if build_id.startswith("hfx-") else build_id

    if action == "test":
        if not folder_id.startswith("hotfix-"):
            sys.stderr.write("%s is not a side-by-side build.\n" % target)
            return 2
        report = test_harness_version(folder_id, timeout_s=1800)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report.get("ok") else 1

    if action == "use":
        if build_id.startswith("hfx-"):
            if build_id != default_generation_id():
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
