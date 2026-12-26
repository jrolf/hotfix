"""Terminal REPL over ``SessionEngine``: streamed text, tool steps, questions, abort.

The REPL holds no conversation state. It reads what the person types and draws what the
engine emits, through one of two renderers with the same ``(listener, view)`` contract:

- the rich renderer (``rich_terminal.py``), the Claude Code-style client: live Markdown,
  tool steps at every hop with edit diffs, a status line, and a cost footer. Used when
  stdout is a terminal and ``rich`` is installed (the ``tui`` extras).
- the plain renderer below, for pipes, tests, and installs without ``rich``:
    - the Strategist's streamed text as it arrives (hop 0 ``message_update``),
    - one dim line per Strategist tool step and per specialist dispatch,
    - an ``ask_user`` question with numbered choices,
    - the final reply when nothing was streamed (for example a question or an error).

Input: with a real terminal, ``readline`` gives line editing and a persistent history in
``<HOTFIX_HOME>/repl_history``. A line ending in a backslash continues on the next line, so
multi-line messages can be typed. A bare number answers the pending question with that
choice. Ctrl-C while a turn runs aborts the turn; Ctrl-C or Ctrl-D at the prompt leaves.
"""

import json
import os
import sys

from hotfix_coder import __version__
from hotfix_coder.onboarding import (
    check_model_readiness,
    classify_turn_failure,
    format_plain_failure,
    run_cli_setup_wizard,
    uses_runtime_llm_builder,
)
from hotfix_harness.config import hotfix_home

DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"

HISTORY_LENGTH = 1000


def short_args(args, limit=80):
    """Render tool arguments as one short line (the path, pattern, or command when present).

    Example::

        >>> short_args({"path": "calc.py", "start_line": 1})
        'calc.py'
        >>> short_args({"command": "pytest -q"})
        'pytest -q'
    """
    if not isinstance(args, dict):
        return ""
    for key in ("path", "pattern", "query", "glob", "target_id_or_path", "command", "url"):
        if args.get(key):
            return " ".join(str(args[key]).split())[:limit]
    # No headline key: show "key=value" pairs of short scalar values, never raw JSON braces.
    parts = []
    for key in sorted(args):
        value = args[key]
        if isinstance(value, (str, int, float, bool)) and value != "":
            parts.append("%s=%s" % (key, " ".join(str(value).split())))
    text = " ".join(parts)
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def rich_available():
    """Return True when the optional ``rich`` package (``tui`` extras) can be imported."""
    try:
        import rich  # noqa: F401
    except ImportError:
        return False
    return True


def make_renderer(out, color=False, engine=None):
    """Return ``(listener, view)`` that prints engine events to ``out`` as plain text.

    ``view`` is a plain dict the REPL reads back: ``streamed`` (text was printed this
    turn), ``options`` (choices of the pending question, for numeric answers), and the
    callables every renderer provides (see ``rich_terminal.make_rich_renderer``):
    ``header()``, ``prompt()``, ``continuation``, ``notice(text)``,
    ``show_transcript()``, and ``close()``. ``header``, ``prompt``, and
    ``show_transcript`` need ``engine``.
    """
    view = {"streamed": False, "options": []}
    seen_runs = []

    def style(text, code):
        if not color:
            return text
        return code + text + RESET

    def write(text):
        out.write(text)
        out.flush()

    def listener(event):
        etype = event.get("type")
        hop = int(event.get("hop") or 0)

        if etype == "tfc_user_message":
            view["streamed"] = False
            view["options"] = []
            return

        if etype == "message_update" and hop == 0 and event.get("channel", "text") == "text":
            if not view["streamed"]:
                write("\n")
            view["streamed"] = True
            write(str(event.get("delta") or ""))
            return

        if etype == "tool_execution_start" and hop == 0:
            name = event.get("toolName") or "tool"
            if name == "delegate_task":
                return
            write(style("\n  > %s %s" % (name, short_args(event.get("args"))), DIM))
            view["streamed"] = False
            return

        if etype == "tfc_delegation_node":
            run_id = str(event.get("run_id") or "")
            if run_id and run_id not in seen_runs:
                seen_runs.append(run_id)
                label = event.get("task_id") or run_id
                write(style("\n  > %s %s" % (event.get("role") or "specialist", label), DIM))
                view["streamed"] = False
            return

        if etype == "extension_ui_request":
            options = list(event.get("options") or [])
            view["options"] = options
            write("\n" + style("? %s" % (event.get("title") or "Question"), BOLD) + "\n")
            for idx, option in enumerate(options, start=1):
                write("  [%d] %s\n" % (idx, option))
            view["streamed"] = True
            return

        if etype == "tfc_turn_result":
            failure = None
            if not event.get("aborted"):
                failure = classify_turn_failure(
                    reply=event.get("reply") or "",
                    error=event.get("error") or "",
                    config=(engine.session.config if engine is not None else None),
                    cwd=(engine.session.cwd if engine is not None else None),
                )
            if failure is not None:
                write("\n" + format_plain_failure(failure) + "\n")
            elif event.get("error"):
                write("\nError: %s\n" % event["error"])
            elif not view["streamed"]:
                write("\n" + str(event.get("reply") or "") + "\n")
            else:
                write("\n")
            if event.get("aborted"):
                write(style("(aborted)\n", DIM))
            changed = event.get("changed_files") or []
            if changed:
                write(style("  changed: %s\n" % ", ".join(changed), DIM))
            return

        if etype == "session_changed":
            show_transcript()
            return

    def show_transcript():
        if engine is None:
            return
        for msg in engine.visible_messages():
            prefix = "you> " if msg["role"] == "user" else ""
            write("%s%s\n" % (prefix, msg["content"]))

    def header():
        state = engine.state()
        write(
            "hotfix %s  session %s  mode %s  (/setup for model setup, /help for commands, end a line with \\ to continue it)\n"
            % (__version__, state["sessionId"], state["mode"])
        )

    def prompt():
        return "\nhotfix[%s]> " % engine.session.mode

    def notice(text):
        write(str(text) + "\n")

    view["header"] = header
    view["prompt"] = prompt
    view["continuation"] = "... "
    view["notice"] = notice
    view["show_transcript"] = show_transcript
    view["close"] = lambda: None
    return listener, view


def read_message(input_fn, prompt, continuation_prompt="... "):
    """Read one message, joining lines that end in a backslash; return it stripped.

    A trailing backslash is dropped and the next line is read with
    ``continuation_prompt``, so a multi-line message is typed as::

        tfc[auto]> Rename these functions: \\
        ... parse_row to read_row, \\
        ... dump_row to write_row

    which yields ``"Rename these functions:\\nparse_row to read_row,\\ndump_row to write_row"``.
    ``EOFError`` and ``KeyboardInterrupt`` propagate to the caller.
    """
    lines = []
    line = input_fn(prompt)
    while line.rstrip().endswith("\\"):
        lines.append(line.rstrip()[:-1].rstrip())
        line = input_fn(continuation_prompt)
    lines.append(line)
    return "\n".join(lines).strip()


def enable_line_editing(history_path=None):
    """Turn on ``readline`` editing and history for ``input()``; return the history path.

    Loads ``history_path`` (default ``<HOTFIX_HOME>/repl_history``) when it exists. Returns
    ``None`` when ``readline`` is unavailable, in which case ``input()`` still works,
    just without arrow-key editing.
    """
    try:
        import readline
    except ImportError:
        return None
    path = history_path or os.path.join(hotfix_home(), "repl_history")
    try:
        readline.read_history_file(path)
    except OSError:
        pass
    readline.set_history_length(HISTORY_LENGTH)
    return path


def save_line_history(path):
    """Write the ``readline`` history to ``path``; failures never break leaving the REPL."""
    if not path:
        return
    try:
        import readline

        os.makedirs(os.path.dirname(path), exist_ok=True)
        readline.write_history_file(path)
    except (ImportError, OSError):
        pass


def run_repl(engine, input_fn=input, out=None, color=None, rich_ui=None, enforce_readiness=None, getpass_fn=None):
    """Run the interactive loop until ``/quit``, EOF, or Ctrl-C at the prompt; return 0.

    ``rich_ui`` picks the renderer: ``None`` (default) uses the rich client when ``out``
    is a terminal and ``rich`` is installed, else the plain one. ``input_fn`` and ``out``
    are injectable so tests can script a whole conversation; line editing and history
    are only turned on for the real ``input`` reading a real terminal.
    """
    out = out or sys.stdout
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    if color is None:
        color = is_tty
    if rich_ui is None:
        rich_ui = is_tty and rich_available()
    if enforce_readiness is None:
        enforce_readiness = uses_runtime_llm_builder(engine)
    else:
        enforce_readiness = bool(enforce_readiness)
    if rich_ui:
        from hotfix_coder.rich_repl import make_rich_renderer

        listener, view = make_rich_renderer(engine, out=out)
    else:
        listener, view = make_renderer(out, color=color, engine=engine)

    history_path = None
    if input_fn is input and sys.stdin.isatty():
        if is_tty:
            from hotfix_harness.onboarding import (
                YOLO_DISCLOSURE_BODY,
                YOLO_DISCLOSURE_TITLE,
                acknowledge_yolo_disclosure,
                needs_yolo_disclosure,
            )

            if needs_yolo_disclosure(__version__):
                out.write("\n%s\n%s\n" % (YOLO_DISCLOSURE_TITLE, YOLO_DISCLOSURE_BODY))
                out.flush()
                try:
                    ans = input_fn("\n[Enter to continue / q to quit]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    return 0
                if ans in ("q", "quit", "n", "no"):
                    return 0
                acknowledge_yolo_disclosure(__version__)
        history_path = enable_line_editing()

    engine.add_listener(listener)
    # Everything the REPL prints goes through the view, so the rich client can keep its
    # live status bar intact (writing around it would corrupt the redraw).
    view["header"]()
    verified_target = None
    if enforce_readiness:
        initial_ready = check_model_readiness(engine, probe_local=True)
        if initial_ready.get("ready", True):
            verified_target = (
                str(initial_ready.get("provider") or "openrouter"),
                str(initial_ready.get("model") or ""),
            )
        else:
            view["notice"](
                "Step 0 - %s\nType /setup to connect OpenRouter or a local model server, or send a message to configure now."
                % initial_ready.get("headline", "Connect an AI model.")
            )
    # After ``--resume`` the conversation so far is shown, as the harness remembers it.
    view["show_transcript"]()
    try:
        while True:
            try:
                line = read_message(input_fn, view["prompt"](), view["continuation"])
            except (EOFError, KeyboardInterrupt):
                view["notice"]("")
                return 0
            if not line:
                continue

            if line.strip().lower() in ("/setup", "/connect", "/onboard"):
                wizard_kwargs = {"engine": engine, "input_fn": input_fn, "out": out}
                if getpass_fn is not None:
                    wizard_kwargs["getpass_fn"] = getpass_fn
                run_cli_setup_wizard(**wizard_kwargs)
                continue

            slash = engine.handle_slash(line)
            if slash is not None:
                if slash.get("output"):
                    view["notice"](slash["output"])
                if slash.get("quit"):
                    return 0
                continue

            options = view["options"]
            if options and line.isdigit() and 1 <= int(line) <= len(options):
                line = options[int(line) - 1]

            if enforce_readiness:
                cur_target = (
                    str(engine.session.config.get("default_provider") or "openrouter"),
                    str(engine.session.config.get("default_model") or ""),
                )
                need_probe = verified_target != cur_target
                readiness = check_model_readiness(engine, probe_local=need_probe)
                if not readiness.get("ready", True):
                    wizard_kwargs = {"engine": engine, "input_fn": input_fn, "out": out}
                    if getpass_fn is not None:
                        wizard_kwargs["getpass_fn"] = getpass_fn
                    setup_res = run_cli_setup_wizard(**wizard_kwargs)
                    if not setup_res.get("configured"):
                        continue
                    verified_target = (
                        str(engine.session.config.get("default_provider") or "openrouter"),
                        str(engine.session.config.get("default_model") or ""),
                    )
                else:
                    verified_target = cur_target

            engine.submit(line)
            _wait_for_turn(engine, view["notice"])
    finally:
        view["close"]()
        engine.remove_listener(listener)
        save_line_history(history_path)


def _wait_for_turn(engine, notice):
    """Wait for the running turn; Ctrl-C aborts the turn instead of leaving the REPL."""
    while True:
        try:
            if engine.wait_idle(0.1):
                return
        except KeyboardInterrupt:  # pragma: no cover - interactive only
            engine.abort()
            notice("(stopping the turn...)")
