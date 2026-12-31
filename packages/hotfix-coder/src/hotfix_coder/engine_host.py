"""Engine host: serve one harness generation's ``SessionEngine`` over JSON lines.

The installed Hotfix runs this file by path in a child process whose ``PYTHONPATH`` starts with a generation folder. Every ``hotfix_harness`` import below therefore resolves to that folder's tree, and the interface in the parent process never mixes two trees. The parent half is ``hotfix_coder.engine_client``.

This file may import only the standard library and ``hotfix_harness``. It must not import ``hotfix_coder``: the host of a generation is the installed code talking to a frozen harness, and nothing else.

Protocol, one JSON object per line:

- parent -> child, first line: ``{"cwd", "overrides", "resume", "session_id"}``
- child -> parent, first reply: ``{"hello": {...}}``, or ``{"failed": text, "error_type": name}``
- parent -> child: ``{"id", "call", "args", "kwargs"}``
- child -> parent: ``{"id", "ok": true, "value"}`` or ``{"id", "ok": false, "error", "error_type"}``
- child -> parent, at any time: ``{"event": {...}}`` and ``{"session": {...}}``

The parent ends the session by closing the child's stdin.
"""

import os
import sys

# Run by path, Python puts this file's directory (the installed ``hotfix_coder``
# package) first on ``sys.path``, which would make its modules importable as
# top-level names and could shadow something the frozen tree expects. Drop it
# before anything else is imported.
if __name__ == "__main__":
    _HERE = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = [entry for entry in sys.path if os.path.realpath(entry or os.curdir) != _HERE]

import json
import threading
import time


# The hosted engine contract: every ``SessionEngine`` member the interface may
# call across the process boundary. ``add_listener`` and ``remove_listener`` are
# not here because listeners live in the parent. A generation may lack some of
# these (older trees do); the hello record says which ones it has, and the
# interface's ``hasattr`` guards then behave as they would in process.
ENGINE_MEMBERS = (
    "submit",
    "abort",
    "answer",
    "is_running",
    "state",
    "visible_messages",
    "log_events",
    "transcript_markdown",
    "export_metadata_json",
    "handle_slash",
    "set_mode",
    "set_model",
    "set_thinking_level",
    "set_name",
    "set_language",
    "list_models",
    "current_model",
    "parse_model_target",
    "list_sessions",
    "load_session",
    "new_session",
    "save",
    "fork",
    "rewind",
    "session_cost_known",
    "mask_secrets",
    "declare_client_capabilities",
    "note_next_steps_shown",
    "close",
    "list_capabilities",
    "list_checkpoints",
    "preview_restore",
    "restore_files",
)

# What a current mode is called by a tree that predates it (HFX-V7A knows only
# auto, agent, plan, and ask). ``ask`` is read-only, so a mode with no older
# counterpart never gains write access by being switched to an older harness.
OLDER_MODE_NAMES = {
    "coder": "agent",
    "planner": "plan",
    "thinker": "ask",
    "inventor": "ask",
    "explorer": "ask",
    "executor": "ask",
    "breaker": "ask",
}

# How long a running turn gets to stop after the parent closes the channel.
ABORT_WAIT_S = 2.0


def accept_current_mode_names(target):
    """Make ``target.set_mode`` understand mode names newer than its own tree.

    A saved conversation records the mode it was in, and the interface offers the
    current modes, so an older tree would otherwise refuse to resume it. The
    tree's own ``set_mode`` is tried first; only a refusal of a known current name
    is retried under the older one.
    """
    set_mode = getattr(target, "set_mode", None)
    if not callable(set_mode):
        return

    def tolerant(mode, *args, **kwargs):
        try:
            return set_mode(mode, *args, **kwargs)
        except ValueError:
            older = OLDER_MODE_NAMES.get(str(mode or "").strip().lower())
            if older is None:
                raise
            return set_mode(older, *args, **kwargs)

    target.set_mode = tolerant


def build_engine(request):
    """Build a ``SessionEngine`` from whichever ``hotfix_harness`` is importable here.

    Args:
        request: ``{"cwd", "overrides", "resume", "session_id"}``. ``overrides``
            are the launch settings without ``INTERACTIVE_CONFIG``, which each
            tree supplies from its own code. ``resume`` is a session id, a
            session name, ``"latest"``, or ``""``.

    Returns:
        ``(engine, identity)`` where ``identity`` is ``{"harness_id",
        "harness_generation", "version"}`` read from the tree that was imported.

    Raises:
        ValueError: a named resume target does not exist.

    The parent also calls this to build the installed generation in process, so
    one code path decides how a switched-to engine is put together.
    """
    from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__
    from hotfix_harness.config import load_config
    from hotfix_harness.conversation import INTERACTIVE_CONFIG, SessionEngine
    from hotfix_harness.conversation.store import default_sessions_dir
    from hotfix_harness.session_factory import build_session, resolve_resume_target

    cwd = request["cwd"]
    launch_overrides = dict(request.get("overrides") or {})
    # Applied through ``set_mode`` below, where an older tree can take a newer name.
    launch_mode = launch_overrides.pop("session_mode", "")
    overrides = dict(INTERACTIVE_CONFIG)
    overrides.update(launch_overrides)
    config = load_config(cwd=cwd, overrides=overrides)

    session = build_session(
        cwd=cwd,
        config=config,
        session_id=request.get("session_id") or "default",
        cancel_event=threading.Event(),
    )
    # A routine's run keeps its session in its own folder, out of chat History.
    engine = SessionEngine(session, sessions_dir=request.get("sessions_dir") or default_sessions_dir())
    # Resuming goes through the session; the interface's mode button through the engine.
    accept_current_mode_names(session)
    accept_current_mode_names(engine)

    resume = request.get("resume") or ""
    if resume:
        target = resolve_resume_target(engine, resume)
        if not target:
            raise ValueError("No saved session to resume for %s." % cwd)
        engine.load_session(target)
    # A resumed record carries its own mode; an explicit mode still wins.
    if launch_mode:
        engine.set_mode(launch_mode)

    identity = {
        "harness_id": HARNESS_ID,
        "harness_generation": HARNESS_GENERATION,
        "version": __version__,
    }
    return engine, identity


def session_view(engine):
    """Return the plain fields of ``engine.session`` that the interface reads.

    The interface never calls into a session; it reads a few attributes (config,
    workspace, ids, mode, and which module built the model client, which decides
    whether readiness is checked).
    """
    session = engine.session
    builder = getattr(session, "llm_builder", None)
    return {
        "config": dict(getattr(session, "config", None) or {}),
        "cwd": getattr(session, "cwd", None),
        "home_dir": getattr(session, "home_dir", None),
        "session_id": str(getattr(session, "session_id", "") or ""),
        "mode": str(getattr(session, "mode", "") or ""),
        "llm_builder_module": str(getattr(builder, "__module__", "") or ""),
    }


def _write_line(channel, text):
    """Write one protocol line; the caller holds ``channel["lock"]``."""
    try:
        channel["writer"].write(text + "\n")
        channel["writer"].flush()
    except (OSError, ValueError):
        # The parent is gone. The read loop sees end of file and shuts down.
        pass


def _send(channel, record):
    """Encode ``record`` and write it, replacing an unreadable reply with an error."""
    try:
        text = json.dumps(record, default=str)
    except (TypeError, ValueError, RuntimeError) as exc:
        sys.stderr.write("engine host: could not encode a record: %s\n" % exc)
        if "id" not in record:
            return
        # A caller is waiting on this id, so it still needs an answer.
        text = json.dumps({
            "id": record["id"],
            "ok": False,
            "error": "The harness returned a value that could not be sent.",
            "error_type": "TypeError",
        })
    with channel["lock"]:
        _write_line(channel, text)


def _send_session_if_changed(channel, engine):
    """Send the session view when it differs from the last one sent.

    Built and written under the write lock so two threads can never put an older
    view after a newer one. A turn may be changing the config while it is read;
    that round is skipped and the next check catches up.
    """
    with channel["lock"]:
        try:
            text = json.dumps({"session": session_view(engine)}, default=str)
        except (TypeError, ValueError, RuntimeError):
            return
        if text == channel["session_text"]:
            return
        channel["session_text"] = text
        _write_line(channel, text)


def _hyperlog_mark(name, **facts):
    """Write one Hyperlog mark when the probe was loaded for this host."""
    marker = getattr(_answer, "hyperlog_mark", None)
    if marker is None:
        return
    try:
        marker(name, **facts)
    except Exception:
        pass


def _answer(channel, engine, request):
    """Run one requested engine call and reply with its value or its error."""
    reply = {"id": request.get("id")}
    name = request.get("call")
    _hyperlog_mark("call_begin", call=name, id=request.get("id"))
    try:
        if name not in ENGINE_MEMBERS:
            raise AttributeError("%s is not part of the hosted engine contract." % name)
        member = getattr(engine, name)
        value = member(*(request.get("args") or []), **(request.get("kwargs") or {}))
        reply["ok"] = True
        reply["value"] = value
    except Exception as exc:
        reply["ok"] = False
        reply["error"] = str(exc)
        reply["error_type"] = type(exc).__name__
    _hyperlog_mark(
        "call_end",
        call=name,
        id=request.get("id"),
        ok=bool(reply.get("ok")),
        error_type=reply.get("error_type") or "",
    )
    # The view goes first, so the caller reads fresh session state on return.
    _send_session_if_changed(channel, engine)
    _send(channel, reply)


def _shut_down(engine):
    """Stop a running turn and close the engine after the parent hangs up."""
    if engine.is_running():
        engine.abort()
        deadline = time.monotonic() + ABORT_WAIT_S
        while engine.is_running() and time.monotonic() < deadline:
            time.sleep(0.05)
    closer = getattr(engine, "close", None)
    if callable(closer):
        closer()


def serve(reader, writer, opener=build_engine):
    """Serve one engine until ``reader`` reaches end of file; return an exit code.

    Args:
        reader: text stream of protocol lines from the parent.
        writer: text stream of protocol lines to the parent.
        opener: ``build_engine``, or a fake for tests.
    """
    channel = {"writer": writer, "lock": threading.Lock(), "session_text": ""}
    first_line = reader.readline()
    if not first_line:
        return 0

    try:
        engine, identity = opener(json.loads(first_line))
    except Exception as exc:
        _send(channel, {"failed": str(exc) or type(exc).__name__, "error_type": type(exc).__name__})
        return 1

    hello = dict(identity)
    hello["members"] = [name for name in ENGINE_MEMBERS if callable(getattr(engine, name, None))]
    hello["session"] = session_view(engine)
    channel["session_text"] = json.dumps({"session": hello["session"]}, default=str)
    _send(channel, {"hello": hello})

    def forward(event):
        """Pass one engine event to the parent, preceded by any session change."""
        # Streaming deltas are too frequent to rebuild the view for, and never change it.
        if event.get("type") != "message_update":
            _send_session_if_changed(channel, engine)
        _send(channel, {"event": event})

    engine.add_listener(forward)

    for line in iter(reader.readline, ""):
        try:
            request = json.loads(line)
        except ValueError:
            continue
        # One thread per call, so ``abort`` gets through while another call blocks.
        worker = threading.Thread(target=_answer, args=(channel, engine, request), daemon=True)
        worker.start()

    _shut_down(engine)
    return 0


def claim_protocol_channel():
    """Take private copies of stdin and stdout for the protocol and return them.

    Afterwards file descriptor 0 reads ``os.devnull`` and descriptor 1 goes to
    stderr, so a stray ``print`` or a tool's subprocess can never write into the
    protocol or swallow a request from it. The copies are not inheritable.
    """
    reader = os.fdopen(os.dup(0), "r", encoding="utf-8")
    writer = os.fdopen(os.dup(1), "w", encoding="utf-8")
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.close(devnull)
    os.dup2(2, 1)
    return reader, writer


def load_hyperlog_probe():
    """Load the Hyperlog probe by path when the parent asked for a record.

    The host must not import ``hotfix_coder``. The probe file is standard
    library only, so loading it by path keeps that boundary.
    """
    path = os.environ.get("HOTFIX_HYPERLOG_PROBE") or ""
    if not path or not os.path.isfile(path):
        return None
    import importlib.util

    spec = importlib.util.spec_from_file_location("hotfix_hyperlog_probe", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.install(role="engine_host")
    _answer.hyperlog_mark = module.mark
    module.mark("serve_start")
    return module


def main():
    """Entry point of the child process."""
    load_hyperlog_probe()
    reader, writer = claim_protocol_channel()
    return serve(reader, writer)


if __name__ == "__main__":
    sys.exit(main())
