"""``hotfix server``: status, start, stop, logs, and doctor.

An agent's shell carries ``HOTFIX_RUN_ID``, ``HOTFIX_CLIENT_ID``, or
``HOTFIX_SERVER_TURN``. From there, turning the server on or off is refused.
A person in a terminal consents and confirms. ``hotfix_server`` is imported
inside functions, never at module top, so opening Hotfix Coder does not load
the server package.
"""

import argparse
import getpass
import os
import stat
import sys
import time


AGENT_REFUSAL = (
    "Only the person can turn the Hotfix server on. Ask them to run "
    "`hotfix server up` in a terminal."
)
AGENT_STOP_REFUSAL = (
    "Only the person can change the Hotfix server. Ask them to run the "
    "command in a terminal."
)
NO_TERMINAL = "hotfix server up needs an interactive terminal."
NO_WINDOW = (
    "This needs the person's approval, and no Hotfix Coder window is open to show it. "
    "Ask them to make this change in Hotfix Coder or with hotfix server in a terminal."
)
SHOWN = "Shown to the person. Stop and wait for their answer."


def caller_kind(environ=None):
    """Return ``agent`` when a Hotfix agent marker is set, otherwise ``person``."""
    environ = os.environ if environ is None else environ
    if environ.get("HOTFIX_RUN_ID") or environ.get("HOTFIX_CLIENT_ID") or environ.get("HOTFIX_SERVER_TURN"):
        return "agent"
    return "person"


def worker_argv():
    """Return the command the core uses to start one conversation worker."""
    return [sys.executable, "-m", "hotfix_coder", "server", "worker"]


def _home():
    """Return the Hotfix home without importing the server at module top."""
    from hotfix_server.store import hotfix_home

    return hotfix_home()


def _cmd_status(args):
    """Print whether the server is on, off, or not set up. Always exits 0."""
    from hotfix_server import client
    from hotfix_server import settings

    home = _home()
    if client.is_running(home):
        info = client.runtime(home)
        sys.stdout.write("Hotfix server: on\n")
        sys.stdout.write("port: %s\n" % info.get("port"))
        sys.stdout.write("pid: %s\n" % info.get("pid"))
        try:
            status = client.call("GET", "/v1/status", home_dir=home)
        except (client.ServerDown, client.ServerError):
            return 0
        budget = status.get("budget") or {}
        sys.stdout.write("uptime: %.0fs\n" % (status.get("uptime") or 0))
        sys.stdout.write("memory: %.1f MB total, %.1f MB core\n" % (
            budget.get("total_mb") or 0,
            budget.get("core_mb") or 0,
        ))
        sys.stdout.write("running turns: %s\n" % (status.get("running_turns") or 0))
        sys.stdout.write("queue depth: %s\n" % (status.get("queue_depth") or 0))
        bots = status.get("bots") or []
        sys.stdout.write("bots: %s\n" % len(bots))
        for bot in bots:
            sys.stdout.write(
                "  %s @%s %s %s\n"
                % (bot.get("id"), bot.get("username") or "", bot.get("mode") or "", bot.get("health") or "")
            )
        return 0
    if not settings.consent(home):
        sys.stdout.write("Hotfix server: not set up\n")
        return 0
    sys.stdout.write("Hotfix server: off\n")
    return 0


def _tail_core_log(home, lines=20):
    """Return the last lines of ``logs/core.log``, or an empty string."""
    from hotfix_server import store

    path = os.path.join(store.server_home(home), "logs", "core.log")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            rows = handle.read().splitlines()
    except OSError:
        return ""
    return "\n".join(rows[-lines:])


def _wait_running(home, wanted, seconds=10):
    """Wait up to ``seconds`` for ``is_running`` to become ``wanted``."""
    from hotfix_server import client

    deadline = time.time() + seconds
    while time.time() < deadline:
        if client.is_running(home) == wanted:
            return True
        time.sleep(0.2)
    return client.is_running(home) == wanted


def _agent_window(environ=None):
    """Return the Coder window id when an agent can propose, or ``""``."""
    environ = os.environ if environ is None else environ
    if caller_kind(environ) != "agent":
        return ""
    if environ.get("HOTFIX_RUN_ID") or environ.get("HOTFIX_SERVER_TURN"):
        return ""
    client_id = environ.get("HOTFIX_CLIENT_ID") or ""
    if not client_id or client_id == "headless":
        return ""
    return client_id


def _propose(kind, summary, extra=None, environ=None):
    """Write a proposal for the open window. Return True when it was shown."""
    client_id = _agent_window(environ)
    if not client_id:
        return False
    from hotfix_coder.server.proposals import save_proposal

    proposal = {"kind": kind, "summary": summary, "client_id": client_id}
    if extra:
        proposal.update(extra)
    save_proposal(proposal, _home())
    sys.stdout.write(SHOWN + "\n")
    return True


def cmd_up(args, input_fn=None, isatty_fn=None, environ=None):
    """Turn the server on after consent and a confirmation.

    There is no flag that skips the confirmation. ``input_fn`` and
    ``isatty_fn`` replace ``input`` and ``sys.stdin.isatty`` in tests.
    """
    from hotfix_server import client
    from hotfix_server import launcher
    from hotfix_server import settings
    import hotfix_server

    input_fn = input if input_fn is None else input_fn
    if isatty_fn is None:
        isatty_fn = sys.stdin.isatty
    if caller_kind(environ) == "agent":
        if _propose("up", "Turn the Hotfix server on.", environ=environ):
            return 0
        sys.stderr.write(AGENT_REFUSAL + "\n")
        return 1
    if not isatty_fn():
        sys.stderr.write(NO_TERMINAL + "\n")
        return 1
    home = _home()
    if client.is_running(home):
        sys.stdout.write("Hotfix server: already on\n")
        return 0
    if not settings.consent(home):
        for line in settings.CONSENT_LINES:
            sys.stdout.write(line + "\n")
        answer = input_fn("Type yes to accept: ")
        if str(answer).strip() != "yes":
            sys.stdout.write("Hotfix server: not started\n")
            return 1
        settings.record_consent(hotfix_server.__version__, time.time(), home)
    else:
        answer = input_fn("Turn the Hotfix server on? [y/N] ")
        if str(answer).strip().lower() not in ("y", "yes"):
            sys.stdout.write("Hotfix server: not started\n")
            return 1
    facts = launcher.entry_facts(home, worker_argv())
    launcher.turn_on(home, facts)
    if _wait_running(home, True, 10):
        sys.stdout.write("Hotfix server: on\n")
        return 0
    launcher.turn_off(home)
    sys.stderr.write("Hotfix server failed to start.\n")
    tail = _tail_core_log(home)
    if tail:
        sys.stderr.write(tail + "\n")
    return 1


def _cmd_up(args):
    """Argparse wrapper for ``up``."""
    return cmd_up(args)


def _refuse_agent(environ=None):
    """Return True after printing a refusal when the caller is an agent."""
    if caller_kind(environ) == "agent":
        sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
        return True
    return False


def _propose_or_refuse(kind, summary, extra=None, environ=None):
    """Propose a change from an agent window, or refuse. Return True when handled."""
    if caller_kind(environ) != "agent":
        return False
    if _propose(kind, summary, extra=extra, environ=environ):
        return True
    sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
    return True


def cmd_down(args, environ=None):
    """Ask the core to stop, wait, then remove the launch entry."""
    from hotfix_server import client
    from hotfix_server import launcher

    if caller_kind(environ) == "agent":
        if _propose("down", "Turn the Hotfix server off.", environ=environ):
            return 0
        sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
        return 1
    home = _home()
    if client.is_running(home):
        try:
            client.call("POST", "/v1/shutdown", home_dir=home)
        except (client.ServerDown, client.ServerError):
            pass
        _wait_running(home, False, 10)
    launcher.turn_off(home)
    sys.stdout.write("Hotfix server: off\n")
    return 0


def _cmd_down(args):
    """Argparse wrapper for ``down``."""
    return cmd_down(args)


def cmd_restart(args, environ=None):
    """Ask the core to recycle, then wait until it is running again."""
    from hotfix_server import client

    if _refuse_agent(environ):
        return 1
    home = _home()
    if not client.is_running(home):
        sys.stderr.write("Hotfix server: off\n")
        return 1
    client.call("POST", "/v1/restart", home_dir=home)
    # The keeper starts a fresh core at once after exit 75. Give it a moment
    # to drop, then wait for the new heartbeat.
    time.sleep(0.3)
    if _wait_running(home, True, 10):
        sys.stdout.write("Hotfix server: on\n")
        return 0
    sys.stderr.write("Hotfix server failed to restart.\n")
    return 1


def _cmd_restart(args):
    """Argparse wrapper for ``restart``."""
    return cmd_restart(args)


def _cmd_logs(args):
    """Print the tail of the core or keeper log."""
    from hotfix_server import client
    from hotfix_server import store

    home = _home()
    name = args.name or "core"
    lines = args.lines or 200
    if client.is_running(home):
        try:
            body = client.call(
                "GET",
                "/v1/logs?name=%s&lines=%s" % (name, lines),
                home_dir=home,
            )
            for line in body.get("lines") or []:
                sys.stdout.write(line + "\n")
            return 0
        except (client.ServerDown, client.ServerError):
            pass
    path = os.path.join(store.server_home(home), "logs", "%s.log" % name)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            rows = handle.read().splitlines()
    except OSError:
        rows = []
    for line in rows[-int(lines):]:
        sys.stdout.write(line + "\n")
    return 0


def _cmd_doctor(args):
    """Print one line each for the checks a person can run on this machine."""
    from hotfix_server import client
    from hotfix_server import launcher
    from hotfix_server import settings
    from hotfix_server import store

    home = _home()
    consent = settings.consent(home)
    sys.stdout.write("consent: %s\n" % ("yes" if consent else "no"))
    sys.stdout.write("launch entry: %s\n" % ("present" if launcher.launch_entry_present(home) else "absent"))
    info = client.runtime(home)
    keeper_pid = info.get("keeper_pid") or 0
    core_pid = info.get("pid") or 0
    sys.stdout.write("keeper pid: %s (%s)\n" % (keeper_pid, "alive" if client.process_alive(keeper_pid) else "dead"))
    sys.stdout.write("core pid: %s (%s)\n" % (core_pid, "alive" if client.process_alive(core_pid) else "dead"))
    age = client.heartbeat_age(home)
    if age is None:
        sys.stdout.write("heartbeat: missing\n")
    else:
        sys.stdout.write("heartbeat age: %.1fs\n" % age)
    health = "no"
    if client.is_running(home):
        try:
            body = client.call("GET", "/v1/health", home_dir=home)
            if body.get("ok"):
                health = "yes"
        except (client.ServerDown, client.ServerError):
            health = "no"
    sys.stdout.write("health: %s\n" % health)
    sys.stdout.write("port: %s\n" % (info.get("port") or "none"))
    token_path = os.path.join(store.server_home(home), "control.token")
    mode_text = "missing"
    try:
        mode = stat.S_IMODE(os.stat(token_path).st_mode)
        mode_text = oct(mode)
    except OSError:
        pass
    sys.stdout.write("token mode: %s\n" % mode_text)
    found = settings.problems(settings.load(home))
    if found:
        sys.stdout.write("settings: %s\n" % " ".join(found))
    else:
        sys.stdout.write("settings: ok\n")
    values = settings.load(home)
    core_mb = 0
    total_mb = 0
    queue_depth = 0
    bots = []
    if client.is_running(home):
        try:
            status = client.call("GET", "/v1/status", home_dir=home)
            budget = status.get("budget") or {}
            core_mb = budget.get("core_mb") or 0
            total_mb = budget.get("total_mb") or 0
            queue_depth = status.get("queue_depth") or 0
            bots = status.get("bots") or []
        except (client.ServerDown, client.ServerError):
            core_mb = 0
    sys.stdout.write(
        "memory: core %.1f MB (recycle %s, kill %s)\n"
        % (core_mb, values.get("core_recycle_mb"), values.get("core_kill_mb"))
    )
    sys.stdout.write(
        "memory: total %.1f MB (admit %s, trim %s, kill %s, cap %s)\n"
        % (
            total_mb,
            values.get("admit_line_mb"),
            values.get("trim_line_mb"),
            values.get("kill_line_mb"),
            values.get("total_cap_mb"),
        )
    )
    sys.stdout.write("queue depth: %s\n" % queue_depth)
    from hotfix_server import bots as bot_store

    disk_bots = bot_store.list_bots(home)
    if not disk_bots:
        sys.stdout.write("bots: none\n")
    for bot in disk_bots:
        token = store.read_secret(bot.get("token_slot") or "", home)
        token_state = "present" if token else "missing"
        cursor = bot_store.load_cursor(bot["id"], home)
        sys.stdout.write(
            "bot %s: token %s, health %s, mode %s\n"
            % (bot["id"], token_state, cursor.get("health") or "ok", cursor.get("mode") or "cold")
        )
    spend_path = os.path.join(store.server_home(home), "spend.json")
    spend = store.read_json(spend_path, default={})
    day = time.strftime("%Y-%m-%d")
    today = 0
    if isinstance(spend, dict):
        today = spend.get(day) or 0
    sys.stdout.write("spend today: %s\n" % today)
    sys.stdout.write("cpu budget: idle under 10 percent, design target under 1 percent\n")
    return 0


def _need_server():
    """Raise ``ValueError`` when the server is off."""
    from hotfix_server import client

    if not client.is_running(_home()):
        raise ValueError("The Hotfix server is off. Run hotfix server up first.")


def _cmd_bot(args):
    """Dispatch ``hotfix server bot ...``."""
    from hotfix_server import bots
    from hotfix_server import client
    from hotfix_server import store

    action = args.bot_command
    home = _home()
    if action == "list":
        if not client.is_running(home):
            rows = bots.list_bots(home)
            if not rows:
                sys.stdout.write("No bots.\n")
                return 0
            for bot in rows:
                sys.stdout.write("%s @%s\n" % (bot["id"], bot.get("username") or ""))
            return 0
        body = client.call("GET", "/v1/bots", home_dir=home)
        rows = body.get("bots") or []
        if not rows:
            sys.stdout.write("No bots.\n")
            return 0
        for bot in rows:
            sys.stdout.write(
                "%s @%s %s %s\n"
                % (bot.get("id"), bot.get("username") or "", bot.get("mode") or "", bot.get("health") or "")
            )
        return 0

    if caller_kind() == "agent":
        if action == "add":
            slot = args.token_slot or ""
            if _propose("bot_add", "Add a Telegram bot.", extra={"token_slot": slot, "folder": args.folder or ""}):
                return 0
        sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
        return 1
    _need_server()

    if action == "add":
        token = getpass.getpass("Telegram bot token: ")
        bot_id = bots.bot_id_from_token(token)
        slot = bots.token_slot(bot_id)
        from hotfix_harness.sovereignty.secrets import delete_secret
        from hotfix_harness.sovereignty.secrets import set_secret

        set_secret(slot, token, home)
        folder = args.folder or os.getcwd()
        folder = os.path.abspath(os.path.expanduser(folder))
        try:
            bot = client.call(
                "POST",
                "/v1/bots",
                {"token_slot": slot, "folder": folder},
                home_dir=home,
            )
        except (client.ServerError, client.ServerDown, ValueError) as exc:
            delete_secret(slot, home)
            raise ValueError(str(exc))
        sys.stdout.write("Added bot %s @%s\n" % (bot.get("id"), bot.get("username") or ""))
        return 0

    bot_id = args.bot_id
    if action == "remove":
        client.call("DELETE", "/v1/bots/%s" % bot_id, home_dir=home)
        sys.stdout.write("Removed bot %s\n" % bot_id)
        return 0
    if action == "pause":
        client.call("POST", "/v1/bots/%s/pause" % bot_id, home_dir=home)
        sys.stdout.write("Paused bot %s\n" % bot_id)
        return 0
    if action == "resume":
        client.call("POST", "/v1/bots/%s/resume" % bot_id, home_dir=home)
        sys.stdout.write("Resumed bot %s\n" % bot_id)
        return 0
    if action == "pair":
        body = client.call("POST", "/v1/bots/%s/pair" % bot_id, home_dir=home)
        sys.stdout.write("Pairing code: %s\n" % body.get("code"))
        sys.stdout.write("Expires in %s seconds.\n" % (body.get("ttl") or 600))
        return 0
    raise ValueError("Unknown bot command.")


def _ago(ts):
    """Return a short age string for a unix timestamp."""
    if not ts:
        return "never"
    delta = max(0, int(time.time() - float(ts)))
    if delta < 60:
        return "%ss ago" % delta
    if delta < 3600:
        return "%sm ago" % (delta // 60)
    return "%sh ago" % (delta // 3600)


def _cmd_chats(args):
    """Print one line per conversation."""
    from hotfix_server import bots
    from hotfix_server import chats
    from hotfix_server import client

    home = _home()
    bot_ids = []
    if args.bot_id:
        bot_ids = [args.bot_id]
    else:
        bot_ids = [bot["id"] for bot in bots.list_bots(home)]
    if client.is_running(home) and args.bot_id:
        body = client.call("GET", "/v1/bots/%s/chats" % args.bot_id, home_dir=home)
        rows = body.get("chats") or []
    else:
        rows = []
        for bot_id in bot_ids:
            rows.extend(chats.list_chats(bot_id, home))
    if not rows:
        sys.stdout.write("No chats.\n")
        return 0
    for chat in rows:
        member = chat.get("member") or {}
        sys.stdout.write(
            "%s %s in=%s out=%s last=%s turn=%s\n"
            % (
                chat.get("bot_id"),
                member.get("name") or chat.get("chat_id"),
                chat.get("messages_in") or 0,
                chat.get("messages_out") or 0,
                _ago(chat.get("last_message_ts")),
                chat.get("last_turn_state") or "",
            )
        )
    return 0


def _cmd_chat_show(args):
    """Print one conversation record."""
    from hotfix_server import chats
    from hotfix_server import client

    home = _home()
    if client.is_running(home):
        chat = client.call("GET", "/v1/chats/%s/%s" % (args.bot_id, args.chat_id), home_dir=home)
    else:
        chat = chats.load_chat(args.bot_id, args.chat_id, home)
        if chat is None:
            raise ValueError("Unknown chat.")
    sys.stdout.write("%s\n" % chat)
    return 0


def _cmd_chat_control(args):
    """Stop, start a new session, pause, or resume one conversation."""
    from hotfix_server import client

    if caller_kind() == "agent":
        sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
        return 1
    _need_server()
    home = _home()
    action = args.chat_command
    client.call(
        "POST",
        "/v1/chats/%s/%s/%s" % (args.bot_id, args.chat_id, action),
        home_dir=home,
    )
    sys.stdout.write("Chat %s %s: %s\n" % (args.bot_id, args.chat_id, action))
    return 0


def _cmd_key(args):
    """Dispatch ``hotfix server key ...``."""
    from hotfix_server import client

    action = args.key_command
    if action == "list":
        _need_server()
        body = client.call("GET", "/v1/keys", home_dir=_home())
        rows = body.get("keys") or []
        if not rows:
            sys.stdout.write("No keys.\n")
            return 0
        for row in rows:
            sys.stdout.write(
                "%s %s %s last %s\n"
                % (row.get("id"), row.get("label") or "", row.get("status"), row.get("last_used") or 0)
            )
        return 0
    if caller_kind() == "agent":
        if action == "mint":
            if _propose("key_mint", "Mint an API key.", extra={"label": args.label or ""}):
                return 0
        sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
        return 1
    _need_server()
    if action == "mint":
        body = client.call("POST", "/v1/keys", {"label": args.label or ""}, home_dir=_home())
        sys.stdout.write("Key (shown once): %s\n" % body.get("key"))
        record = body.get("record") or {}
        sys.stdout.write("id: %s\n" % record.get("id"))
        return 0
    if action == "revoke":
        client.call("DELETE", "/v1/keys/%s" % args.key_id, home_dir=_home())
        sys.stdout.write("Revoked %s\n" % args.key_id)
        return 0
    raise ValueError("Unknown key command.")


def _cmd_hook(args):
    """Dispatch ``hotfix server hook ...``."""
    from hotfix_server import client

    action = args.hook_command
    if action == "list":
        _need_server()
        body = client.call("GET", "/v1/hooks", home_dir=_home())
        rows = body.get("hooks") or []
        if not rows:
            sys.stdout.write("No hooks.\n")
            return 0
        for row in rows:
            sys.stdout.write("%s %s\n" % (row.get("id"), row.get("action") or "inbox"))
        return 0
    if caller_kind() == "agent":
        sys.stderr.write(AGENT_STOP_REFUSAL + "\n")
        return 1
    _need_server()
    if action == "add":
        client.call(
            "POST",
            "/v1/hooks",
            {
                "id": args.hook_id,
                "action": args.action,
                "routine_id": args.routine or "",
                "bot_id": args.bot or "",
                "chat_id": args.chat or "",
            },
            home_dir=_home(),
        )
        sys.stdout.write("Hook %s added.\n" % args.hook_id)
        return 0
    if action == "remove":
        client.call("DELETE", "/v1/hooks/%s" % args.hook_id, home_dir=_home())
        sys.stdout.write("Hook %s removed.\n" % args.hook_id)
        return 0
    raise ValueError("Unknown hook command.")


def _cmd_send(args):
    """Send one message to one conversation. Agents may do this."""
    from hotfix_server import client

    _need_server()
    client.call(
        "POST",
        "/v1/chats/%s/%s/send" % (args.bot_id, args.chat_id),
        {"text": args.text},
        home_dir=_home(),
    )
    sys.stdout.write("Sent.\n")
    return 0


def _cmd_worker(args):
    """Hidden worker entry. The core starts this; a person does not."""
    from hotfix_coder.server.worker import main as worker_main

    return worker_main([args.bot_id, args.chat_id])


def build_parser():
    """Return the ``hotfix server`` argument parser."""
    parser = argparse.ArgumentParser(prog="hotfix server")
    sub = parser.add_subparsers(dest="command")

    status = sub.add_parser("status", help="Show whether the Hotfix server is on.")
    status.set_defaults(handler=_cmd_status)

    up = sub.add_parser("up", help="Turn the Hotfix server on.")
    up.set_defaults(handler=_cmd_up)

    down = sub.add_parser("down", help="Turn the Hotfix server off.")
    down.set_defaults(handler=_cmd_down)

    restart = sub.add_parser("restart", help="Restart the Hotfix server.")
    restart.set_defaults(handler=_cmd_restart)

    logs = sub.add_parser("logs", help="Print the tail of a server log.")
    logs.add_argument("--name", default="core", choices=("core", "keeper"))
    logs.add_argument("--lines", type=int, default=200)
    logs.set_defaults(handler=_cmd_logs)

    doctor = sub.add_parser("doctor", help="Check consent, launch, heartbeat, and budget.")
    doctor.set_defaults(handler=_cmd_doctor)

    bot = sub.add_parser("bot", help="Add, list, or pair a Telegram bot.")
    bot_sub = bot.add_subparsers(dest="bot_command")
    bot_add = bot_sub.add_parser("add", help="Register a bot token from a hidden prompt.")
    bot_add.add_argument("--folder", default="")
    bot_add.set_defaults(handler=_cmd_bot)
    bot_list = bot_sub.add_parser("list", help="List registered bots.")
    bot_list.set_defaults(handler=_cmd_bot)
    for name in ("remove", "pause", "resume", "pair"):
        item = bot_sub.add_parser(name)
        item.add_argument("bot_id")
        item.set_defaults(handler=_cmd_bot)

    chats = sub.add_parser("chats", help="List conversations.")
    chats.add_argument("bot_id", nargs="?")
    chats.set_defaults(handler=_cmd_chats)

    chat = sub.add_parser("chat", help="Show one conversation.")
    chat_sub = chat.add_subparsers(dest="chat_command")
    chat_show = chat_sub.add_parser("show")
    chat_show.add_argument("bot_id")
    chat_show.add_argument("chat_id")
    chat_show.set_defaults(handler=_cmd_chat_show)
    for name in ("stop", "new", "pause", "resume"):
        item = chat_sub.add_parser(name)
        item.add_argument("bot_id")
        item.add_argument("chat_id")
        item.set_defaults(handler=_cmd_chat_control)

    key = sub.add_parser("key", help="Mint, list, or revoke an API key.")
    key_sub = key.add_subparsers(dest="key_command")
    key_mint = key_sub.add_parser("mint")
    key_mint.add_argument("--label", default="")
    key_mint.set_defaults(handler=_cmd_key)
    key_list = key_sub.add_parser("list")
    key_list.set_defaults(handler=_cmd_key)
    key_revoke = key_sub.add_parser("revoke")
    key_revoke.add_argument("key_id")
    key_revoke.set_defaults(handler=_cmd_key)

    hook = sub.add_parser("hook", help="Add, list, or remove a webhook.")
    hook_sub = hook.add_subparsers(dest="hook_command")
    hook_add = hook_sub.add_parser("add")
    hook_add.add_argument("hook_id")
    hook_add.add_argument("--action", default="inbox", choices=("inbox", "routine", "message"))
    hook_add.add_argument("--routine", default="")
    hook_add.add_argument("--bot", default="")
    hook_add.add_argument("--chat", default="")
    hook_add.set_defaults(handler=_cmd_hook)
    hook_list = hook_sub.add_parser("list")
    hook_list.set_defaults(handler=_cmd_hook)
    hook_remove = hook_sub.add_parser("remove")
    hook_remove.add_argument("hook_id")
    hook_remove.set_defaults(handler=_cmd_hook)

    send = sub.add_parser("send", help="Send one message to one conversation.")
    send.add_argument("bot_id")
    send.add_argument("chat_id")
    send.add_argument("text")
    send.set_defaults(handler=_cmd_send)

    worker = sub.add_parser("worker", help=argparse.SUPPRESS)
    worker.add_argument("bot_id")
    worker.add_argument("chat_id")
    worker.set_defaults(handler=_cmd_worker)

    return parser


def main(argv):
    """Run one ``hotfix server`` command and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        return args.handler(args)
    except (OSError, ValueError) as exc:
        sys.stderr.write("hotfix server: %s\n" % exc)
        return 1
