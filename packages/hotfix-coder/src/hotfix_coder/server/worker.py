"""Headless worker: one conversation, one harness, JSON lines on a pipe.

The core starts this process with ``python -m hotfix_coder server worker <bot> <chat>``.
A turn goes in on stdin. A result comes out on stdout. The worker never talks
to Telegram.
"""

import json
import os
import sys
import time

from hotfix_server import bots
from hotfix_server import chats
from hotfix_server import store


KEY_REPLY = "This needs a key. Open Hotfix Coder to add it."
CONTINUE_WITHOUT_KEY = "Continue without that key."


def _write_result(result):
    """Write one JSON line to stdout and flush."""
    sys.stdout.write(json.dumps(result))
    sys.stdout.write("\n")
    sys.stdout.flush()


def _read_message():
    """Return the next JSON object from stdin, or ``None`` at end of input."""
    line = sys.stdin.readline()
    if not line:
        return None
    text = line.strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def open_chat_engine(bot, chat, role, open_engine=None):
    """Open the harness for this conversation, resuming when a session record exists."""
    from hotfix_coder.engine_client import open_engine as default_open
    from hotfix_coder.skills.capabilities import client_session_settings
    from hotfix_harness.conversation.store import session_record_path
    from hotfix_harness.generations import effective_pin

    opener = open_engine or default_open
    harness = bot.get("harness") or effective_pin()
    folder = os.path.expanduser(bot.get("folder") or os.getcwd())
    overrides = dict(client_session_settings())
    model = bot.get("model") or {}
    provider = model.get("provider") or ""
    model_name = model.get("model") or ""
    if provider and model_name:
        overrides["default_provider"] = provider
        overrides["default_model"] = model_name
    if role == "member":
        overrides["session_mode"] = bot.get("member_mode") or "ask"
    elif bot.get("mode"):
        overrides["session_mode"] = bot.get("mode")
    home = store.hotfix_home()
    sessions_dir = os.path.join(chats.chat_dir(bot["id"], chat["chat_id"], home), "session")
    os.makedirs(sessions_dir, exist_ok=True)
    sid = chats.session_id(chat)
    record = session_record_path(sessions_dir, folder, sid)
    kwargs = {
        "overrides": overrides,
        "sessions_dir": sessions_dir,
    }
    if record and os.path.exists(record):
        kwargs["resume"] = sid
    else:
        kwargs["session_id"] = sid
    return opener(harness, folder, **kwargs)


def _uses_local_model(bot):
    """Return True when this bot would load a model on this machine."""
    from hotfix_coder.routines import runner

    routine = {"model": bot.get("model") or {}}
    return runner._uses_local_model(routine)


def _wait_for_local_turn(work_dir, home_dir):
    """Hold the local-model lock, honoring the stop file. Return False when stopped."""
    from hotfix_coder.routines import runner

    return runner._wait_for_local_turn("server-turn", work_dir, home_dir)


def _question_reply(question):
    """Return the question followed by numbered options."""
    title = question.get("title") or "The agent asked a question."
    options = question.get("options") or []
    lines = [title]
    index = 1
    for option in options:
        if isinstance(option, dict):
            label = option.get("label") or option.get("title") or str(option)
        else:
            label = str(option)
        lines.append("%s. %s" % (index, label))
        index += 1
    return "\n".join(lines)


def run_turn(engine, message, work_dir, time_limit_s, first, bot, chat):
    """Run one turn and return a result dict for the pipe."""
    from hotfix_coder.routines import runner

    os.makedirs(work_dir, exist_ok=True)
    stop_path = os.path.join(work_dir, "stop")
    if os.path.exists(stop_path):
        os.remove(stop_path)

    text = message.get("text") or ""
    if first:
        member = (chat.get("member") or {}).get("name") or "a paired person"
        username = bot.get("username") or "bot"
        header = (
            "[Hotfix server: Telegram]\n"
            "This message came from %s through the Telegram bot @%s. "
            "Reply in plain text, short enough to read on a phone. Do not use tables.\n"
            "\n"
        ) % (member, username)
        text = header + text

    question = {"title": "", "options": [], "kind": ""}

    def _listen(event):
        if event.get("type") != "extension_ui_request":
            return
        question["title"] = event.get("title") or event.get("message") or ""
        question["options"] = event.get("options") or []
        question["kind"] = event.get("kind") or event.get("method") or ""

    engine.add_listener(_listen)
    try:
        found = runner.follow(
            engine,
            text,
            work_dir,
            {"time_limit_minutes": float(time_limit_s) / 60.0, "spend_limit_dollars": 0},
            time.monotonic(),
        )
    finally:
        remove = getattr(engine, "remove_listener", None)
        if callable(remove):
            remove(_listen)

    reset_session = False
    state = found.get("state") or "failed"
    reply = found.get("reply") or found.get("summary") or ""
    error = ""
    if state == "failed":
        error = found.get("summary") or reply
    if state == "needs_you" and question.get("kind") == "secret_input":
        follow_up = runner.follow(
            engine,
            CONTINUE_WITHOUT_KEY,
            work_dir,
            {"time_limit_minutes": float(time_limit_s) / 60.0, "spend_limit_dollars": 0},
            time.monotonic(),
        )
        reply = KEY_REPLY
        extra = follow_up.get("reply") or follow_up.get("summary") or ""
        if extra:
            reply = KEY_REPLY + "\n" + extra
        state = follow_up.get("state") or state
        if follow_up.get("state") == "needs_you" and question.get("kind") == "secret_input":
            reset_session = True
            try:
                engine.close()
            except Exception:
                pass
    elif state == "needs_you" and (question.get("title") or question.get("options")):
        reply = _question_reply(question)

    model = ""
    harness = ""
    session = getattr(engine, "session", None)
    config = getattr(session, "config", None) if session is not None else None
    if isinstance(config, dict):
        model = config.get("default_model") or ""
    harness = getattr(engine, "harness", "") or ""
    return chats.result_message(
        message.get("turn_id") or "",
        state if state in ("succeeded", "failed", "stopped", "needs_you") else "failed",
        reply,
        error,
        found.get("dollars"),
        found.get("changed_files") or [],
        model,
        harness,
        reset_session=reset_session,
    )


def main(argv):
    """Read turns from stdin until ``exit`` or end of input."""
    from hotfix_coder.routines.launcher import prepare_agent_shell
    from hotfix_harness.routines import invoke

    if len(argv) < 2:
        sys.stderr.write("usage: worker <bot id> <chat id>\n")
        return 1
    bot_id = argv[0]
    chat_id = argv[1]
    prepare_agent_shell("headless")
    os.environ["HOTFIX_SERVER_TURN"] = "1"
    try:
        os.nice(5)
    except (AttributeError, OSError):
        pass

    home = store.hotfix_home()
    bot = bots.load_bot(bot_id, home)
    chat = chats.load_chat(bot_id, chat_id, home)
    if bot is None or chat is None:
        sys.stderr.write("unknown bot or chat\n")
        return 1
    role = bots.role_of(bot, (chat.get("member") or {}).get("user_id"))
    work_dir = os.path.join(chats.chat_dir(bot_id, chat_id, home), "work")
    os.makedirs(work_dir, exist_ok=True)

    engine = None
    first = True
    try:
        while True:
            message = _read_message()
            if message is None:
                break
            kind = message.get("kind") or ""
            if kind == "exit":
                break
            if kind == "stop":
                with open(os.path.join(work_dir, "stop"), "w", encoding="utf-8"):
                    pass
                continue
            if kind != "turn":
                continue
            held_local = False
            try:
                if engine is None:
                    engine = open_chat_engine(bot, chat, role)
                if _uses_local_model(bot):
                    if not _wait_for_local_turn(work_dir, home):
                        result = chats.result_message(
                            message.get("turn_id") or "",
                            "stopped",
                            "Stopped by request.",
                            "",
                            None,
                            [],
                            "",
                            "",
                        )
                        _write_result(result)
                        continue
                    held_local = True
                result = run_turn(
                    engine,
                    message,
                    work_dir,
                    message.get("time_limit_s") or 600,
                    first,
                    bot,
                    chat,
                )
                first = False
                if result.get("reset_session"):
                    engine = None
                _write_result(result)
            except Exception as exc:
                result = chats.result_message(
                    message.get("turn_id") or "",
                    "failed",
                    "",
                    str(exc),
                    None,
                    [],
                    "",
                    "",
                )
                _write_result(result)
            finally:
                if held_local:
                    invoke.release_lock("local-model", home)
    finally:
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass
    return 0
