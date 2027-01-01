"""Carry out one run of a routine: Hotfix Coder without a screen.

``hotfix routines exec <run id>`` lands here in its own process. The run hosts the
pinned harness exactly as Neo does, sends one message, follows the events, and writes
down what happened. Nobody is watching, so every way out ends in a named state.
"""

from datetime import datetime
import os
import re
import time

from hotfix_harness.routines import invoke, store


POLL_S = 0.5
# How long an aborted session may take to wind down before the run is closed anyway.
ABORT_WAIT_S = 8.0
LOCAL_WAIT_S = 2.0
SUMMARY_CHARS = 400
_OUTCOME_RE = re.compile(r"^\W*OUTCOME:\s*([A-Za-z0-9_ -]+?)\W*$", re.IGNORECASE | re.MULTILINE)

# The end of what Hotfix adds in front of the prompt. ``clean_transcript`` cuts there.
LAST_HEADER_LINE = "End with a final message of one or two sentences that says what you did and what you found."

SOURCE_WORDS = {
    "schedule": "its schedule",
    "person": "the person, by hand",
    "cli": "the command line",
    "agent": "an agent",
    "routine": "another routine that just finished",
}


def compose_message(routine, record, now):
    """Return the one message a run sends: what this is, the prompt, and the input."""
    lines = [
        "[Hotfix routine: %s]" % routine["name"],
        "Started by %s. Local time is %s." % (
            SOURCE_WORDS.get(record.get("source"), "Hotfix"), now.strftime("%A, %B %d, %Y, %H:%M"),
        ),
        "Nobody is watching this run, so do not ask questions. Make reasonable choices and finish the work.",
        LAST_HEADER_LINE,
        "",
        routine["prompt"],
    ]
    # Said only when the prompt names outcomes. Otherwise a model invents one.
    if "outcome" in routine["prompt"].lower():
        lines += ["", "Put the outcome that applies alone on the last line, in the form OUTCOME: label."]
    if record.get("input"):
        lines += ["", "Input for this run:", record["input"]]
    return "\n".join(lines)


def read_reply(reply):
    """Return ``(summary, outcome)`` from a run's final message."""
    text = str(reply or "").strip()
    labels = _OUTCOME_RE.findall(text)
    outcome = labels[-1].strip().lower().replace(" ", "_") if labels else ""
    summary = _OUTCOME_RE.sub("", text).strip()
    if len(summary) > SUMMARY_CHARS:
        summary = summary[:SUMMARY_CHARS].rstrip() + "..."
    return summary, outcome


def live_line(event):
    """Return one readable log line for an event, or ``""`` for the ones not worth showing."""
    if event.get("type") != "tool_execution_start":
        return ""
    args = event.get("args") or {}
    detail = ""
    if isinstance(args, dict):
        detail = str(args.get("command") or args.get("path") or args.get("pattern") or args.get("task") or "")
    detail = " ".join(detail.split())
    return "%s  %s %s" % (time.strftime("%H:%M:%S"), event.get("toolName") or "tool", detail[:160])


def _overrides(routine):
    """Return the session settings one routine asks for."""
    from hotfix_coder.skills.capabilities import client_session_settings

    overrides = client_session_settings()
    overrides["session_mode"] = "executor"
    overrides["one_shot"] = True
    model = routine["model"]
    if model.get("provider") and model.get("model"):
        overrides["default_provider"] = model["provider"]
        overrides["default_model"] = model["model"]
    if routine["advanced"]["thinking"]:
        overrides["default_thinking_level"] = routine["advanced"]["thinking"]
        overrides["thinking_explicit"] = True
    return overrides


def _open(routine, record, folder):
    """Open the pinned harness for a run, with the session kept in the run's folder."""
    from hotfix_coder.engine_client import open_engine
    from hotfix_harness.generations import effective_pin

    return open_engine(
        effective_pin(),
        os.path.expanduser(routine["cwd"]),
        overrides=_overrides(routine),
        session_id=record["run_id"],
        sessions_dir=os.path.join(folder, "session"),
    )


def _uses_local_model(routine):
    """Return True when a run would load a model on this machine."""
    from hotfix_harness.config import is_local_provider, load_config
    from hotfix_harness.llm_factory import load_models_catalog

    provider = routine["model"].get("provider") or load_config().get("default_provider") or ""
    catalog = load_models_catalog()
    entry = (catalog.get("providers") or {}).get(provider) or {}
    return bool(is_local_provider(provider, entry.get("baseUrl") or ""))


def _wait_for_local_turn(run_id, folder, home_dir):
    """Hold the one local-model slot, waiting for the run that has it. Return False when stopped first.

    Two runs on local models would load two models and exhaust memory, so local runs
    go one at a time. The slot is a lock like a routine's own.
    """
    waiting = False
    while not invoke.take_lock("local-model", run_id, home_dir):
        if not waiting:
            store.append_run_event({"run_id": run_id, "state": "waiting"}, home_dir)
            waiting = True
        if os.path.exists(os.path.join(folder, "stop")):
            return False
        time.sleep(LOCAL_WAIT_S)
    invoke.set_lock_pid("local-model", run_id, os.getpid(), home_dir)
    return True


def follow(engine, message, folder, advanced, started):
    """Send ``message``, wait for the turn to end, and return what happened.

    The result has ``state``, ``summary``, ``outcome``, ``reply``, ``dollars``, and
    ``changed_files``. A stop request and the optional limits are checked twice a
    second.
    """
    seen = {"result": None, "dollars": 0.0, "priced": False}
    log_path = os.path.join(folder, "live.log")

    def _listen(event):
        kind = event.get("type")
        if kind == "hotfix_turn_result":
            seen["result"] = event
        elif kind == "hotfix_mmu_telemetry" and event.get("cost_usd") is not None:
            seen["dollars"] += float(event["cost_usd"])
            seen["priced"] = True
        line = live_line(event)
        if line:
            with open(log_path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    engine.add_listener(_listen)
    try:
        engine.submit(message)

        time_limit = float(advanced["time_limit_minutes"] or 0) * 60
        spend_limit = float(advanced["spend_limit_dollars"] or 0)
        stopped_by = ""
        abort_deadline = 0.0
        while engine.is_running():
            if stopped_by:
                if time.monotonic() > abort_deadline:
                    break
            else:
                if os.path.exists(os.path.join(folder, "stop")):
                    stopped_by = "Stopped by request."
                elif time_limit and time.monotonic() - started > time_limit:
                    stopped_by = "Stopped at the time limit of %g minutes." % advanced["time_limit_minutes"]
                elif spend_limit and seen["dollars"] > spend_limit:
                    stopped_by = "Stopped at the spend limit of $%.2f." % spend_limit
                if stopped_by:
                    engine.abort()
                    abort_deadline = time.monotonic() + ABORT_WAIT_S
            time.sleep(POLL_S)

        # Events arrive on another thread, so the last one can land just after the turn ends.
        settle = time.monotonic() + 2.0
        while seen["result"] is None and not stopped_by and time.monotonic() < settle:
            time.sleep(0.05)

        result = seen["result"] or {}
        reply = str(result.get("reply") or "")
        summary, outcome = read_reply(reply)
        found = {
            "reply": reply,
            "outcome": outcome,
            "dollars": round(seen["dollars"], 6) if seen["priced"] else None,
            "changed_files": list(result.get("changed_files") or []),
        }
        if stopped_by:
            found.update({"state": "stopped", "summary": stopped_by})
        elif result.get("error"):
            found.update({"state": "failed", "summary": str(result["error"])[:SUMMARY_CHARS]})
        elif result.get("suspended"):
            found.update({"state": "needs_you", "summary": summary or "The run stopped to ask a question."})
        elif not result:
            reason = getattr(engine, "stopped", "") or "The harness ended without a result."
            found.update({"state": "failed", "summary": reason})
        elif not reply.strip():
            found.update({"state": "failed", "summary": "The model returned no answer."})
        else:
            found.update({"state": "succeeded", "summary": summary})
        return found
    finally:
        # A long-lived engine calls follow once per turn. Leaving the listener
        # attached would stack one more callback on every later turn.
        remove = getattr(engine, "remove_listener", None)
        if callable(remove):
            remove(_listen)


def clean_transcript(text, steps=""):
    """Return a transcript for reading: without the standing header, and with the steps taken."""
    text = str(text or "")
    start = text.find("[Hotfix environment]")
    if start < 0:
        start = text.find("[Hotfix routine: ")
    end = text.find(LAST_HEADER_LINE)
    if 0 <= start < end:
        text = text[:start] + text[end + len(LAST_HEADER_LINE):].lstrip()
    if steps.strip():
        text = "%s\n\n## Steps\n\n```text\n%s\n```\n" % (text.rstrip(), steps.strip().replace("```", "'''"))
    return text


def _save_transcript(engine, folder):
    """Write the run's transcript as Markdown, when the harness can produce one."""
    try:
        text = engine.transcript_markdown()
    except Exception:
        # A stopped harness cannot answer. The session file is still in the folder.
        return
    steps = ""
    log_path = os.path.join(folder, "live.log")
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8") as handle:
            steps = handle.read()
    with open(os.path.join(folder, "transcript.md"), "w", encoding="utf-8") as handle:
        handle.write(clean_transcript(text, steps))


def start_followers(routine, record, home_dir=None, start=invoke.invoke, now=None):
    """Start every routine that is triggered by this one ending this way; return their results.

    A trigger with no delay starts at once, as before. A trigger with
    ``delay_minutes`` is queued on the scheduler instead: the due time is counted
    from the moment this run actually ended, so a late finish still waits the
    stated delay.
    """
    from datetime import timedelta

    now = now or datetime.now()
    ended = store.read_time(record.get("ended_at") or "") or now
    started = []
    queued = False
    for other in store.list_routines(home_dir):
        if not other["enabled"]:
            continue
        for trigger in other["triggers"]:
            if trigger["kind"] != "routine" or not trigger["enabled"] or trigger.get("after") != routine["id"]:
                continue
            wanted = str(trigger.get("on") or "always").lower().replace(" ", "_")
            if wanted not in ("always", record["state"], record.get("outcome") or ""):
                continue
            delay = 0
            try:
                delay = int(trigger.get("delay_minutes") or 0)
            except (TypeError, ValueError):
                delay = 0
            if delay >= 1:
                due = ended + timedelta(minutes=delay)
                store.queue_pending_start({
                    "routine_id": other["id"],
                    "trigger_id": trigger["id"],
                    "due": due.replace(microsecond=0).isoformat(),
                    "input": record.get("summary") or "",
                    "parent_run": record["run_id"],
                }, home_dir)
                queued = True
            else:
                started.append(start(
                    other["id"], "routine", source_ref=trigger["id"], input_text=record.get("summary") or "",
                    parent_run=record["run_id"], home_dir=home_dir,
                ))
            break
    if queued:
        store.refresh_next(now, home_dir)
    return started


def run(run_id, open_engine=_open, home_dir=None, uses_local=_uses_local_model, start=invoke.invoke):
    """Carry out one run and return its final record. ``open_engine`` is replaced in tests."""
    record = store.find_run(run_id, home_dir)
    if record is None:
        raise ValueError("There is no run named %s." % run_id)
    folder = store.run_dir(record["routine_id"], run_id, home_dir)
    routine = store.normalize_routine(store.read_json(os.path.join(folder, "routine.json"), {}))
    invoke.set_lock_pid(routine["id"], run_id, os.getpid(), home_dir)
    # Anything this run's agent starts is part of the same chain.
    os.environ["HOTFIX_RUN_ID"] = run_id

    started = time.monotonic()
    engine = None
    local = False
    try:
        local = uses_local(routine)
        if local and not _wait_for_local_turn(run_id, folder, home_dir):
            local = False
            found = {"state": "stopped", "summary": "Stopped before it started.", "outcome": ""}
        else:
            engine = open_engine(routine, record, folder)
            config = getattr(engine.session, "config", None) or {}
            model = "%s/%s" % (config.get("default_provider") or "", config.get("default_model") or "")
            store.append_run_event({"run_id": run_id, "state": "running", "model": model.strip("/")}, home_dir)
            message = compose_message(routine, record, datetime.now())
            found = follow(engine, message, folder, routine["advanced"], started)
            _save_transcript(engine, folder)
    except Exception as exc:
        found = {"state": "failed", "summary": str(exc)[:SUMMARY_CHARS] or type(exc).__name__, "outcome": ""}
    finally:
        if engine is not None:
            engine.close()
        if local:
            invoke.release_lock("local-model", home_dir)

    found["ended_at"] = store.stamp()
    found["seconds"] = round(time.monotonic() - started, 1)
    final = dict(store.find_run(run_id, home_dir) or record)
    final.update(found)
    store.write_json(os.path.join(folder, "run.json"), final)
    # The full reply stays in the run's folder. The ledger line stays short.
    change = {key: value for key, value in found.items() if key != "reply"}
    change["run_id"] = run_id
    store.append_run_event(change, home_dir)
    invoke.release_lock(routine["id"], home_dir)

    if final["state"] in store.PROBLEM_STATES:
        invoke.add_attention(1, home_dir)
    store.trim_transcripts(routine["id"], int(routine["advanced"]["transcripts"] or 0), home_dir)
    _notify(routine, final)
    # A run stopped by hand or by a limit is the end of its chain.
    if final["state"] != "stopped":
        start_followers(routine, final, home_dir, start)
    return final


def _notify(routine, record):
    """Post a desktop notification when the routine asks for one."""
    from hotfix_harness.routines import notify

    wanted = routine["notify"]
    if wanted == "never" or (wanted == "problems" and record["state"] not in store.PROBLEM_STATES):
        return
    notify.post("%s: %s" % (routine["name"], record["state"].replace("_", " ")), record.get("summary") or "")
