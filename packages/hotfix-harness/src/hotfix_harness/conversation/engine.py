"""``SessionEngine``: the one conversation object every TFC client drives.

The REPL, the Textual TUI, and the JSONL RPC server are all thin views over this engine.
It owns:

- the live ``StrategistSession`` (memory, mode, tools, specialists),
- the session id and durable persistence (``tfc.conversation.store``),
- a background turn worker with a follow-up queue and abort,
- answering a pending ``ask_user`` question,
- event fan-out to any number of listeners,
- the shared slash commands (``/ask``, ``/agent``, ``/auto``, ``/sessions`` ...).

Events listeners receive are the session's own telemetry (``agent_start``,
``message_update``, ``tool_execution_start`` / ``_end``, ``tfc_*``,
``extension_ui_request``, ``agent_settled``) plus the engine's turn and session events:

```text
tfc_user_message  {text}                       before a turn starts
tfc_turn_result   {reply, suspended, aborted, error, mode, changed_files,
                   metrics, turn_cost_usd}       after a turn ends (always, even on error)
queue_update      {steering, followUp}          a follow-up was queued or the queue cleared
mode_changed      {mode}
session_changed   {sessionId, title}            new or resumed conversation
harness_switch    {target, bin, sessionId, mode} the person chose another TFC build (see switch_harness)
workspace_changed {cwd, previousCwd, sessionId} the conversation moved to another directory (see
                                                set_workspace and /cd); same session id and memory
```

Every event the engine fans out also carries an identity block, stamped once by the
engine before any listener sees it:

```text
event_id    16-character ThoughtFlow EventStamp; sorts by wall-clock time
ts          float Unix time, for ordering inside one second
local_time  "YYYY-MM-DD HH:MM:SS" in the machine's local zone
session_id  the conversation the event belongs to
turn_index  the turn in progress (0 before the first turn)
```

Clients render these; they never hold conversation state of their own. The same stamped
records are appended to ``<session id>.events.jsonl`` (see ``store.append_events``), which
is what makes a single stamp enough to point another agent at one moment in one
conversation.
"""

import json
import os
import sys
import threading
import time

from hotfix_harness.config import (
    assert_policy_safe_provider,
    list_tfc_harnesses,
    normalize_harness_id,
    save_user_settings,
)
from hotfix_harness.conversation import store
from hotfix_harness.conversation.turns import (
    MODES,
    PLAN_APPROVAL_KIND,
    PLAN_BUILD_CHOICE,
    normalize_mode,
    session_title,
    visible_messages,
)
from hotfix_harness.llm_factory import THINKING_LEVELS, list_catalog_models
from hotfix_harness.conversation.themes import THEMES, next_theme, normalize_theme, theme_ids

HELP_TEXT = "\n".join([
    "Commands:",
    "  /agent                act on requests without asking (the default)",
    "  /plan                 research, ask, and propose a plan before any change",
    "  /build                approve the proposed plan and build it in agent mode",
    "  /auto                 answer questions; change files only when asked to",
    "  /ask                  read-only questions and explanations",
    "  /mode                 show the current mode",
    "  /cd [path]            show or switch the working directory; the conversation carries over",
    "  /pwd                  print the working directory",
    "  /model [id]           pick or switch the active model (e.g. /model z-ai/glm-5.3)",
    "  /thinking [level]     show or set thinking effort (off, minimal, low, medium, high, xhigh, max)",
    "  /theme [name|next]    pick or switch the color theme (12 built in)",
    "  /harness [version]    list or switch the ThoughtFlow Coder build (e.g. /harness v4c); the conversation carries over",
    "  /keys                 show API credentials and where to set them (Ctrl+K in the full-screen interface)",
    "  /copy                 copy the whole conversation as Markdown (full-screen interface)",
    "  /sessions             list saved sessions for this workspace",
    "  /resume [id]          resume a saved session (latest other one when no id)",
    "  /new                  start a fresh session",
    "  /abort                stop the running turn",
    "  /quit                 leave",
    "Anything else is sent to the Strategist (including skill commands such as /review).",
])


def _runtime_identity():
    """Return the harness-side facts every export and Settings screen shows.

    Every value is read from the loaded modules rather than restated here, so the
    numbers can never disagree with what is actually running. Client-side facts (the
    coder's version, Textual's version) are deliberately absent: this package must not
    import a package that depends on it, so the client passes its own facts in
    (``export_metadata_bundle(client_versions=...)``) instead.
    """
    facts = {
        "python": "%s %s" % (sys.implementation.name, ".".join(str(part) for part in sys.version_info[:3])),
        "platform": sys.platform,
    }
    try:
        from hotfix_harness import HARNESS_GENERATION, HARNESS_ID, __version__ as harness_version

        facts["harness_version"] = str(harness_version)
        facts["harness_generation"] = str(HARNESS_GENERATION)
        facts["harness_id"] = str(HARNESS_ID)
    except Exception:  # pragma: no cover - the harness is this package
        facts["harness_version"] = ""
        facts["harness_generation"] = ""
        facts["harness_id"] = ""
    try:
        import thoughtflow

        facts["thoughtflow_version"] = str(getattr(thoughtflow, "__version__", "") or "")
    except Exception:  # pragma: no cover - defensive
        facts["thoughtflow_version"] = ""
    return facts


class SessionEngine:
    """Drive one ``StrategistSession`` conversation for any client.

    ``sessions_dir`` enables persistence: the session is saved after every turn and
    mode change. ``None`` (the default, used by unit tests and library callers) keeps
    everything in memory.

    Example::

        engine = SessionEngine(session, sessions_dir=store.default_sessions_dir())
        engine.add_listener(print)
        engine.submit("What does calc.py do?")
        engine.wait_idle()
        engine.set_mode("ask")
    """

    def __init__(self, session, sessions_dir=None):
        self.session = session
        session._bound_engine = self
        self.sessions_dir = sessions_dir
        self.listeners = []
        self.turns = 0
        self.created_at = time.time()
        self.last_result = None
        # Set by ``switch_harness``; the entry point execs the target build after the client exits.
        self.pending_switch = None
        # Set by ``request_workspace`` from inside a turn; applied at the turn boundary.
        self._pending_workspace = None
        self._lock = threading.Lock()
        self._running = False
        self._queue = []
        self._idle = threading.Event()
        self._idle.set()
        # The event log is appended from the turn worker and from specialist threads, so
        # one lock serializes the writes. ``_reasoning`` holds this turn's thinking deltas
        # until the turn boundary coalesces them into a single log record.
        self._log_lock = threading.Lock()
        self._reasoning = []
        self._turn_index = 0

        # Abort needs a cancel event shared by the Strategist and every specialist.
        if session.cancel_event is None:
            cancel_ev = threading.Event()
            session.cancel_event = cancel_ev
            session.gateway.cancel_event = cancel_ev

        # A process-level placeholder id becomes a real, unique conversation id.
        if str(session.session_id or "") in ("", "default"):
            session.reset_conversation(store.new_session_id(), memory=session.memory)

        session.set_event_emitter(self._dispatch, stream_events=True)

    # ------------------------------------------------------------------ events

    def add_listener(self, fn):
        """Register ``fn(event_dict)`` for every engine and session event; return ``fn``."""
        self.listeners.append(fn)
        return fn

    def remove_listener(self, fn):
        if fn in self.listeners:
            self.listeners.remove(fn)

    def _dispatch(self, event):
        """Stamp one event with its identity block, fan it out, and log it.

        Every listener sees the same stamped record, so the ``event_id`` a person reads
        in the interface is the same string that indexes the event log. The legacy
        ``tfc_*`` mirror shares that identity on purpose: it is the same event under an
        older name, and giving it a second stamp would make one moment look like two.
        """
        stamped = self._identity(event)
        self._fanout_event(stamped)
        typ = stamped.get("type")
        if (
            isinstance(typ, str)
            and typ.startswith("hotfix_")
            and typ != "hotfix_user_message"
            and not stamped.get("_mirrored_legacy")
        ):
            legacy = dict(stamped)
            legacy["type"] = "tfc_" + typ[len("hotfix_") :]
            legacy["_legacy_alias"] = True
            self._fanout_event(legacy)
        self._record_event(stamped)

    def _identity(self, event):
        """Return ``event`` stamped with ``event_id``, ``ts``, ``local_time``, and turn context.

        A caller that already stamped an event keeps its stamp (see
        ``store.stamp_event``), which is what lets a log-only record carry the identity
        of the moment it describes instead of inventing a second one.
        """
        return store.stamp_event(
            event,
            session_id=str(getattr(self.session, "session_id", "") or ""),
            turn_index=self._turn_index,
        )

    def _record_event(self, event):
        """Append one stamped event to the session log, dropping the parts that would drown it.

        Streaming ``message_update`` deltas are fanned out but not persisted: a turn emits
        thousands of them and the same text is already in the turn result. Reasoning is
        captured once per turn as a coalesced record instead (see ``_flush_reasoning``),
        which is the forensic value without the volume. ``tfc_*`` records are skipped as
        well, because every one of them is the same moment as a ``hotfix_*`` record under
        an older name (the engine's own mirror, or a session emitter's). A logging failure
        never breaks a turn, because a conversation matters more than its log.
        """
        if not self.sessions_dir or event.get("_legacy_alias"):
            return
        typ = str(event.get("type") or "")
        if typ == "message_update" or typ.startswith("tfc_"):
            return
        try:
            with self._log_lock:
                store.append_events(
                    self.sessions_dir,
                    self.session.cwd,
                    self.session.session_id,
                    [event],
                )
        except (OSError, TypeError, ValueError) as exc:
            sys.stderr.write("hotfix: event log write failed: %s\n" % exc)

    def _collect_reasoning(self, event):
        """Remember a strategist reasoning delta so the turn can log its thinking at once."""
        if int(event.get("hop") or 0) != 0:
            return
        if str(event.get("channel") or "") != "thinking":
            return
        delta = str(event.get("delta") or "")
        if delta:
            self._reasoning.append(delta)

    def _flush_reasoning(self):
        """Write this turn's thinking to the log as one stamped record, then clear it.

        Log only, never fanned out: clients already draw reasoning from the live deltas,
        and inventing a new event type for them would mean every client had to learn to
        ignore it. The record is what lets another agent read what the strategist actually
        considered at a given ``event_id`` instead of only what it said.
        """
        text = "".join(self._reasoning)
        self._reasoning = []
        if not text.strip() or not self.sessions_dir:
            return None
        record = self._identity({
            "type": "hotfix_reasoning",
            "hop": 0,
            "chars": len(text),
            "text": text,
        })
        try:
            with self._log_lock:
                store.append_events(
                    self.sessions_dir,
                    self.session.cwd,
                    self.session.session_id,
                    [record],
                )
        except (OSError, TypeError, ValueError) as exc:
            sys.stderr.write("hotfix: reasoning log write failed: %s\n" % exc)
        return record

    def _fanout_event(self, event):
        """Deliver one event record to all listeners."""
        if str(event.get("type") or "") == "message_update":
            self._collect_reasoning(event)
        for fn in list(self.listeners):
            try:
                fn(event)
            except Exception as exc:  # pragma: no cover - defensive
                sys.stderr.write("tfc: event listener failed: %s\n" % exc)

    # ------------------------------------------------------------------ turns

    def is_running(self):
        with self._lock:
            return self._running

    def submit(self, text):
        """Start a turn in the background, or queue it as a follow-up when one is running.

        Returns ``{"accepted": True}`` or ``{"queued": True, "queue": [...]}``.
        """
        message = str(text or "").strip()
        if not message:
            raise ValueError("Empty message.")
        message = self._apply_plan_approval(message)
        with self._lock:
            if self._running:
                if getattr(self.session, "profile", "") == "interactive" and hasattr(self.session, "push_steering"):
                    self.session.push_steering(message)
                    steered = True
                    queued = None
                else:
                    self._queue.append(message)
                    queued = list(self._queue)
                    steered = False
            else:
                self._running = True
                self._idle.clear()
                queued = None
                steered = False
        if steered:
            self._dispatch({"type": "steering_queued", "text": message})
            return {"steered": True, "text": message}
        if queued is not None:
            self._dispatch({"type": "queue_update", "steering": queued, "followUp": []})
            return {"queued": True, "queue": queued}
        worker = threading.Thread(target=self._worker, args=(message,), daemon=True)
        worker.start()
        return {"accepted": True}

    def run_turn_sync(self, text):
        """Run one turn on the calling thread and return its result dict.

        Used by one-shot ``-p`` prompts and tests. Raises ``RuntimeError`` when a
        background turn is already running.
        """
        with self._lock:
            if self._running:
                raise RuntimeError("A turn is already running.")
            self._running = True
            self._idle.clear()
        try:
            return self._run_one(str(text or "").strip())
        finally:
            with self._lock:
                self._running = False
                self._idle.set()

    def wait_idle(self, timeout=None):
        """Block until no turn is running (or ``timeout`` seconds pass); return True when idle."""
        return self._idle.wait(timeout)

    def _worker(self, message):
        """Run ``message`` and then every queued follow-up, unless the turn was aborted."""
        current = message
        while current is not None:
            self._run_one(current)
            with self._lock:
                aborted = self.session.cancel_event.is_set()
                if not aborted and hasattr(self.session, "drain_steering"):
                    leftover = self.session.drain_steering()
                    if leftover:
                        self._queue.extend(leftover)
                if self._queue and not aborted:
                    current = self._queue.pop(0)
                else:
                    current = None
                    self._running = False
                    self._idle.set()

    def _run_one(self, message):
        """Run exactly one Strategist turn, persist it, and emit ``tfc_turn_result``."""
        self.session.cancel_event.clear()
        if hasattr(self.session, "intercept_pending_answer"):
            message = self.session.intercept_pending_answer(message)
        cost_before = self.session.aggregate_metrics()["total_cost_usd"]
        started_at = time.monotonic()
        # Every event of this turn reports the same 1-based ``turn_index``, from the person's
        # message through the turn result, so one number identifies the turn in the log.
        self._turn_index = self.turns + 1
        self._reasoning = []
        self._dispatch({"type": "hotfix_user_message", "text": message})

        error = ""
        try:
            result = self.session.run_turn(message)
        except Exception as exc:
            error = str(exc)
            result = {"reply": "", "suspended": False, "metrics": {}, "changed_files": []}

        self.turns += 1
        cost_after = self.session.aggregate_metrics()["total_cost_usd"]
        result = dict(result)
        result["error"] = error
        result["aborted"] = bool(self.session.cancel_event.is_set())
        result["turn_cost_usd"] = max(0.0, float(cost_after) - float(cost_before))
        self.last_result = result
        self.save()
        # The thinking record lands before the turn result so a log read top to bottom
        # shows what the strategist considered, then what it concluded.
        self._flush_reasoning()

        self._dispatch({
            "type": "hotfix_turn_result",
            "reply": result.get("reply") or "",
            "suspended": bool(result.get("suspended")),
            "aborted": result["aborted"],
            "error": error,
            "mode": self.session.mode,
            "changed_files": list(result.get("changed_files") or []),
            "metrics": result.get("metrics") or {},
            "turn_cost_usd": result["turn_cost_usd"],
            # Wall time for the turn. Carried on the event so a redrawn session can print the
            # same elapsed figure the live footer showed, without storing a second place.
            "elapsed_s": int(time.monotonic() - started_at),
        })
        # A turn that asked to move workspaces moves here, after its reply is saved and
        # dispatched, so that turn is complete in the transcript before the new workspace
        # takes over. Only an idle engine reaches a boundary mid-queue.
        self._apply_pending_workspace()
        return result

    def plan_pending(self):
        """Return the pending plan approval's path, or ``""`` when no plan awaits approval."""
        memory = self.session.memory
        if not memory.is_suspended():
            return ""
        pending = (memory.get_suspension() or {}).get("pending") or {}
        if pending.get("kind") != PLAN_APPROVAL_KIND:
            return ""
        return str(pending.get("plan_path") or "(plan)")

    def _apply_plan_approval(self, message):
        """Switch to agent mode when ``message`` approves a pending plan; return the message.

        Every client answers through ``submit`` (the REPL and TUI directly, RPC through
        ``answer``), so this one check makes "Build it" (or ``/build``) mean the same thing
        everywhere. The person's visible message is always "Build it"; the plan itself is
        already in memory from the ``propose_plan`` call. Only an idle engine can hold a
        pending plan, so the mode switch never lands mid-turn.
        """
        approves = message.lower() in (PLAN_BUILD_CHOICE.lower(), "/build")
        if not approves or not self.plan_pending() or self.is_running():
            return message
        self.set_mode("agent")
        return PLAN_BUILD_CHOICE

    def abort(self):
        """Stop the running turn at the next safe point and drop queued follow-ups."""
        self.session.cancel_event.set()
        with self._lock:
            self._queue.clear()
        self._dispatch({"type": "queue_update", "steering": [], "followUp": []})

    def clear_queue(self):
        """Drop queued follow-ups and return them."""
        with self._lock:
            cleared = list(self._queue)
            self._queue.clear()
        self._dispatch({"type": "queue_update", "steering": [], "followUp": []})
        return cleared

    def answer(self, value, request_id=None):
        """Answer the pending ``ask_user`` question; the answer runs as the next turn.

        In the interactive profile the answer is simply the person's next message (the
        turn loop resolves the suspension). The eval profile keeps the V4a behavior:
        resolve here and send a labeled answer prompt.
        """
        text = str(value if value is not None else "").strip()
        if self.session.profile != "interactive":
            if self.session.memory.is_suspended():
                self.session.memory.resolve_suspension(decision=value)
            return self.submit("User answered dialog: %s" % text)
        return self.submit(text)

    # ------------------------------------------------------------------ modes and sessions

    def set_mode(self, mode):
        """Switch the session mode, persist it, and emit ``mode_changed``."""
        name = self.session.set_mode(normalize_mode(mode))
        self.save()
        self._dispatch({"type": "mode_changed", "mode": name})
        return name

    def list_models(self):
        """Return all policy-safe models from the workspace and user catalogs."""
        return list_catalog_models()

    def parse_model_target(self, raw):
        """Resolve a user-supplied model target into ``(provider, model_id)``.

        Accepts ``provider/model`` (when the prefix names a known provider such as
        ``openrouter``, ``ai-server-01``, or ``ai-server-mbp``), a bare catalog model id
        (such as ``deepseek/deepseek-v4.1-flash-1017``), or any custom model id on the
        current provider.
        """
        text = str(raw or "").strip()
        if not text:
            raise ValueError("Model id is required.")
        catalog = self.list_models()
        known_providers = set(item["provider"] for item in catalog)
        known_providers.update(("openrouter", "ai-server-01", "ai-server-mbp"))

        if "/" in text:
            head, rest = text.split("/", 1)
            if head in known_providers and rest:
                return head, rest

        for item in catalog:
            if item["id"] == text:
                return item["provider"], item["id"]

        current_provider = self.session.config.get("default_provider") or "openrouter"
        return current_provider, text

    def set_model(self, provider, model, persist=None):
        """Switch the active provider and model id, persist when enabled, and emit ``model_changed``.

        Validates against the workspace model-serving policy before mutating config.
        ``persist`` defaults to True when session persistence is enabled (real user runs)
        and False for in-memory unit-test engines.
        """
        prov = str(provider or "").strip()
        mod = str(model or "").strip()
        if not prov or not mod:
            raise ValueError("Both provider and model id are required.")
        assert_policy_safe_provider(prov, model_id=mod, config=self.session.config)
        self.session.config["default_provider"] = prov
        self.session.config["default_model"] = mod
        should_persist = bool(self.sessions_dir) if persist is None else bool(persist)
        if should_persist:
            save_user_settings(
                {"default_provider": prov, "default_model": mod},
                policy_config=self.session.config,
            )
        self._dispatch({"type": "model_changed", "provider": prov, "model": mod})
        return {"provider": prov, "model": mod}

    def set_theme(self, name, persist=None):
        """Switch the interface color theme, persist when enabled, and emit ``theme_changed``.

        ``name`` may be a theme id, label, or ``next`` (cycle). Returns the theme id.
        """
        target = next_theme(self.session.config.get("theme") or "slate-paper") if str(name).strip().lower() == "next" else normalize_theme(name)
        self.session.config["theme"] = target
        should_persist = bool(self.sessions_dir) if persist is None else bool(persist)
        if should_persist:
            save_user_settings({"theme": target})
        self._dispatch({"type": "theme_changed", "theme": target})
        return target

    def switch_harness(self, name):
        """Choose another conversational TFC build to continue this conversation in.

        Saves the session, persists ``default_harness`` so the global ``tfc`` launcher keeps
        the choice, records ``pending_switch`` (``{id, bin, session_id, mode}``), and emits
        ``harness_switch``. The client then exits and ``tfc.__main__`` execs the target's
        launcher with ``--resume``; the conversation, mode, model, theme, and credentials all
        live in shared ``~/.tfc`` files, so nothing is lost. Raises ``ValueError`` for an
        unknown or non-conversational build and ``RuntimeError`` while a turn runs.

        ``latest`` clears the pin (the launcher then starts the highest runnable build).
        """
        self._require_idle()
        wanted = normalize_harness_id(name)
        if wanted == "latest":
            if self.sessions_dir:
                save_user_settings({"default_harness": "latest"})
            self.pending_switch = None
            return {"id": "latest", "switched": False}
        builds = list_tfc_harnesses(home_dir=getattr(self.session, "home_dir", None))
        target = None
        if wanted != "latest":
            for build in builds:
                if build["id"] == wanted:
                    target = build
            if target is None:
                known = ", ".join(build["version"] for build in builds) or "none found"
                raise ValueError("Unknown ThoughtFlow Coder build %r. Available: %s." % (name, known))
        elif builds:
            target = builds[-1]
        if target is None:
            raise ValueError("No runnable ThoughtFlow Coder builds found.")
        if self.sessions_dir:
            save_user_settings({"default_harness": wanted})
        if target["active"]:
            return {"id": target["id"], "switched": False}
        saved = self.save()
        self.pending_switch = {
            "id": target["id"],
            "bin": target["bin"],
            "pythonpath": target.get("pythonpath") or "",
            "session_id": self.session.session_id if saved else "",
            "mode": self.session.mode,
        }
        self._dispatch({
            "type": "harness_switch",
            "target": target["id"],
            "bin": target["bin"],
            "pythonpath": target.get("pythonpath") or "",
            "sessionId": self.pending_switch["session_id"],
            "mode": self.pending_switch["mode"],
        })
        return {"id": target["id"], "switched": True}

    def transcript_markdown(self):
        """Return the whole visible conversation as Markdown (``## YOU`` / ``## HOTFIX`` sections)."""
        sections = []
        for message in self.visible_messages():
            heading = "YOU" if message["role"] == "user" else "HOTFIX"
            sections.append("## %s\n\n%s" % (heading, str(message["content"]).strip()))
        return "\n\n".join(sections) + ("\n" if sections else "")

    def log_events(self, limit=None):
        """Return this session's stamped event log, oldest first (empty without persistence).

        The log is read from disk rather than kept in memory on purpose: what a person
        exports or searches must be the same record a later run or another agent reads.
        """
        if not self.sessions_dir:
            return []
        return store.load_events(
            self.sessions_dir,
            self.session.cwd,
            self.session.session_id,
            limit=limit,
        )

    def events_log_path(self):
        """Return the path of this session's event log, or ``""`` when persistence is off."""
        if not self.sessions_dir:
            return ""
        return store.events_log_path(self.sessions_dir, self.session.cwd, self.session.session_id)

    def turn_event(self, turn_index):
        """Return the logged ``hotfix_turn_result`` event for ``turn_index``, or ``None``.

        This is what the interface reads back to print the stamp under a finished reply,
        including after a resume when the footer is redrawn from history: the log, not a
        widget, remembers which stamp belongs to which turn.
        """
        wanted = int(turn_index or 0)
        if wanted <= 0:
            return None
        for event in self.log_events():
            if event.get("type") != "hotfix_turn_result":
                continue
            if int(event.get("turn_index") or 0) == wanted:
                return event
        return None

    def export_metadata_bundle(self, client_versions=None):
        """Return one JSON-serializable bundle of everything this run knows about itself.

        This is the "copy the whole thing" surface: versions, session identity, the live
        configuration with credentials redacted, aggregate metrics, the full ThoughtFlow
        ``MEMORY`` payload, and the stamped event log. ``transcript_markdown`` stays the
        human reading copy; this is the machine copy an agent or a bug report can consume.

        ``client_versions`` is an optional dict of facts only the calling client knows
        (the coder's version, Textual's version). The harness cannot import the coder,
        because the coder depends on the harness, so the client supplies them here.

        Example::

            bundle = engine.export_metadata_bundle()
            bundle["format"]              # "hotfix-export/1"
            bundle["events"][-1]["event_id"]   # the newest stamp in the session
        """
        identity = _runtime_identity()
        for key, value in dict(client_versions or {}).items():
            if value:
                identity[str(key)] = str(value)
        config = dict(self.session.config or {})
        try:
            memory = json.loads(self.session.memory.to_json())
        except Exception as exc:  # pragma: no cover - a broken memory must not break export
            memory = {"error": "%s: %s" % (type(exc).__name__, exc)}
        try:
            aggregate = self.session.aggregate_metrics()
        except Exception as exc:  # pragma: no cover - defensive
            aggregate = {"error": "%s: %s" % (type(exc).__name__, exc)}
        state = self.state()
        return {
            "format": store.METADATA_EXPORT_FORMAT,
            "exported_at": store.local_time(),
            "exported_at_unix": time.time(),
            "versions": identity,
            "session": {
                "session_id": str(self.session.session_id or ""),
                "cwd": str(self.session.cwd or ""),
                "title": state.get("title") or "",
                "mode": str(self.session.mode or ""),
                "profile": str(getattr(self.session, "profile", "") or ""),
                "turns": int(self.turns),
                "created_at": float(self.created_at),
                "suspended": bool(state.get("suspended")),
                "plan_pending": state.get("planPending") or "",
                "config": store.redact_secrets(config),
                "record_path": self._record_path_hint(),
                "events_path": self.events_log_path(),
            },
            "metrics": store.redact_secrets(aggregate),
            "last_result": store.redact_secrets(dict(self.last_result or {})),
            "memory": memory,
            "events": self.log_events(),
        }

    def export_metadata_json(self, indent=2, client_versions=None):
        """Return :meth:`export_metadata_bundle` as a JSON string ready for a clipboard."""
        bundle = self.export_metadata_bundle(client_versions=client_versions)
        return json.dumps(bundle, indent=indent, sort_keys=True, default=str)

    def _record_path_hint(self):
        """Return the session record path when persistence is on, else ``""``."""
        if not self.sessions_dir:
            return ""
        return store.session_record_path(self.sessions_dir, self.session.cwd, self.session.session_id)

    def set_thinking_level(self, level, persist=None):
        """Switch the default thinking effort level, persist when enabled, and emit ``thinking_level_changed``.

        Valid levels are ``THINKING_LEVELS`` (``off``, ``minimal``, ``low``, ``medium``,
        ``high``, ``xhigh``, ``max``). Sets ``thinking_explicit`` so an explicit ``off``
        overrides per-role defaults instead of falling back to ``role_reasoning_effort``.
        """
        lvl = str(level or "").strip().lower()
        if lvl not in THINKING_LEVELS:
            raise ValueError("Thinking level must be one of: %s" % ", ".join(THINKING_LEVELS))
        self.session.config["default_thinking_level"] = lvl
        self.session.config["thinking_explicit"] = True
        should_persist = bool(self.sessions_dir) if persist is None else bool(persist)
        if should_persist:
            save_user_settings({"default_thinking_level": lvl})
        self._dispatch({"type": "thinking_level_changed", "level": lvl})
        return lvl

    def _require_idle(self):
        if self.is_running():
            raise RuntimeError("Stop the running turn first.")

    # ------------------------------------------------------------------ workspace

    def _resolve_workspace_path(self, path):
        """Return the absolute, real path of ``path`` as a workspace, or raise ``ValueError``.

        A relative path resolves against the current workspace rather than the process
        working directory, so ``/cd ../sibling`` means what the person sees on screen. An
        empty value, a missing path, and a regular file are refused before any session
        wiring is touched, so a typo can never leave the engine half-switched.
        """
        raw = str(path or "").strip()
        if not raw:
            raise ValueError("A workspace path is required.")
        expanded = os.path.expanduser(raw)
        if not os.path.isabs(expanded):
            expanded = os.path.join(self.session.cwd, expanded)
        target = os.path.realpath(os.path.abspath(expanded))
        if not os.path.exists(target):
            raise ValueError("Workspace path does not exist: %s" % target)
        if not os.path.isdir(target):
            raise ValueError("Workspace path is not a directory: %s" % target)
        return target

    def _switch_workspace(self, target):
        """Move the conversation to ``target``: build a session there and carry memory over.

        The new directory needs its own project state (policy, hooks, registry, MCP,
        work graph), which is exactly what ``build_session`` wires. Doing that by hand,
        field by field, would leave one of them pointed at the old folder the first time a
        new directory-bound attribute appears. The conversation itself travels: the same
        session id, the same ``MEMORY`` object, and the person's mode, model, provider,
        theme, and thinking level.
        """
        previous = self.session
        same_workspace = os.path.realpath(previous.cwd) == target
        session_id = previous.session_id
        if same_workspace:
            return {"cwd": target, "changed": False, "sessionId": session_id}

        memory = previous.memory
        mode = previous.mode
        config = dict(previous.config)
        cancel_event = previous.cancel_event
        # Persist the transcript under the workspace it was written in before the move, so
        # the old folder keeps its history even though the conversation continues elsewhere.
        self.save()

        from hotfix_harness.session_factory import build_session

        fresh = build_session(
            cwd=target,
            config=config,
            session_id=session_id,
            emit_event=self._dispatch,
            cancel_event=cancel_event,
            stream_events=bool(previous.stream_events),
            team_config=getattr(previous, "team_config", None),
            hermetic_team=bool(getattr(previous, "hermetic_team", False)),
            home_dir=getattr(previous, "home_dir", None),
        )
        # ``reset_conversation`` adopts the live memory, points the epoch archive at the
        # carried session id, and re-applies the person's mode on the new policy overlay.
        fresh.reset_conversation(session_id, memory=memory, mode=mode)
        # One model factory per conversation. ``build_session`` resolves a fresh one from
        # config, which would re-resolve the model (and, in a test, drop the scripted client
        # for a live one). Carrying it keeps "same model, same provider" true by identity.
        fresh.llm_builder = previous.llm_builder
        fresh.gateway.llm_builder = previous.llm_builder
        fresh._bound_engine = self
        self.session = fresh

        # The old wiring owns live MCP connections and a background connect thread. The
        # person's servers are per-session state, and the new session has already loaded
        # the specs for the new directory, so the old clients are closed rather than left
        # open for a session nothing drives.
        old_manager = getattr(previous, "mcp_manager", None)
        if old_manager is not None and hasattr(old_manager, "close_all"):
            try:
                old_manager.close_all()
            except Exception:
                pass

        self._dispatch({
            "type": "workspace_changed",
            "cwd": target,
            "previousCwd": previous.cwd,
            "sessionId": session_id,
        })
        return {"cwd": target, "changed": True, "sessionId": session_id}

    def set_workspace(self, path):
        """Switch the live session to another directory and return ``{cwd, changed, sessionId}``.

        Refused while a turn is running, because swapping the session under a running agent
        would strand it on a session the engine no longer drives. ``/cd`` typed at the prompt
        is always idle; the Depth-0 ``set_workspace`` tool runs inside a turn and goes
        through ``request_workspace`` instead.
        """
        self._require_idle()
        target = self._resolve_workspace_path(path)
        return self._switch_workspace(target)

    def request_workspace(self, path):
        """Move to ``path`` now when idle, or at the end of the running turn.

        This is the entry point the Strategist uses from inside its own turn. The request
        is recorded and applied at the turn boundary, after the reply is persisted and
        dispatched, so the transcript of the turn that asked for the move is complete
        before the new workspace takes over. Returns the resolved directory.
        """
        target = self._resolve_workspace_path(path)
        if not self.is_running():
            self._switch_workspace(target)
            return target
        with self._lock:
            self._pending_workspace = target
        return target

    def _apply_pending_workspace(self):
        """Apply a workspace request recorded during a turn; a no-op when none is pending."""
        with self._lock:
            target = self._pending_workspace
            self._pending_workspace = None
        if not target:
            return
        try:
            self._switch_workspace(target)
        except Exception as exc:  # pragma: no cover - defensive
            self._dispatch({"type": "workspace_changed", "cwd": self.session.cwd, "error": str(exc)})

    def new_session(self):
        """Start a fresh conversation (same workspace, same mode) and return its id."""
        self._require_idle()
        session_id = store.new_session_id()
        self.session.reset_conversation(session_id)
        self.turns = 0
        self.created_at = time.time()
        self._dispatch({"type": "session_changed", "sessionId": session_id, "title": ""})
        return session_id

    def load_session(self, session_id):
        """Resume a saved conversation by id and return its metadata dict."""
        self._require_idle()
        if not self.sessions_dir:
            raise RuntimeError("Session persistence is not enabled for this engine.")
        meta, memory = store.load_session(self.sessions_dir, self.session.cwd, session_id)
        self.session.reset_conversation(meta["session_id"], memory=memory, mode=meta["mode"])
        self.turns = meta["turns"]
        self.created_at = meta["created_at"] or time.time()
        self._dispatch({"type": "session_changed", "sessionId": meta["session_id"], "title": meta["title"]})
        self._dispatch({"type": "mode_changed", "mode": self.session.mode})
        return meta

    def list_sessions(self):
        """Return saved sessions for this workspace, newest first (empty without persistence)."""
        if not self.sessions_dir:
            return []
        return store.list_sessions(self.sessions_dir, self.session.cwd)

    def save(self):
        """Persist the conversation when persistence is on and something has been said."""
        if not self.sessions_dir:
            return None
        if not visible_messages(self.session.memory):
            return None
        return store.save_session(
            self.sessions_dir,
            self.session.cwd,
            self.session.session_id,
            self.session.memory,
            title=session_title(self.session.memory),
            mode=self.session.mode,
            turns=self.turns,
            created_at=self.created_at,
        )

    def visible_messages(self):
        """Return the person-visible transcript derived from session memory."""
        return visible_messages(self.session.memory)

    def state(self):
        """Return a small status dict for clients (ids, mode, profile, busy flags)."""
        with self._lock:
            running = self._running
            queued = list(self._queue)
        return {
            "sessionId": self.session.session_id,
            "title": session_title(self.session.memory),
            "mode": self.session.mode,
            "profile": self.session.profile,
            "running": running,
            "queued": queued,
            "turns": self.turns,
            "suspended": bool(self.session.memory.is_suspended()),
            "planPending": self.plan_pending(),
        }

    # ------------------------------------------------------------------ slash commands

    def handle_slash(self, text):
        """Run a built-in slash command shared by the REPL and the TUI.

        Returns ``None`` when ``text`` is not a built-in (so skill commands such as
        ``/review`` still go to the Strategist), else ``{"output": str, "quit": bool}``.
        """
        stripped = str(text or "").strip()
        if not stripped.startswith("/"):
            return None
        parts = stripped.split()
        name = parts[0][1:].lower()
        arg = parts[1] if len(parts) > 1 else ""

        if name in ("quit", "exit"):
            return {"output": "", "quit": True}
        if name == "help":
            return {"output": HELP_TEXT, "quit": False}
        if name in MODES:
            return {"output": "Mode: %s" % self.set_mode(name), "quit": False}
        if name == "mode":
            if arg:
                try:
                    return {"output": "Mode: %s" % self.set_mode(arg), "quit": False}
                except ValueError as exc:
                    return {"output": str(exc), "quit": False}
            return {"output": "Mode: %s" % self.session.mode, "quit": False}
        if name == "model":
            return {"output": self._model_command(parts[1:]), "quit": False}
        if name == "theme":
            return {"output": self._theme_command(arg), "quit": False}
        if name == "harness":
            return {"output": self._harness_command(arg), "quit": bool(self.pending_switch)}
        if name == "keys":
            return {"output": self._keys_command(), "quit": False}
        if name == "copy":
            return {"output": "Copying needs the full-screen interface (run plain `tfc` on a terminal).", "quit": False}
        if name in ("thinking", "think"):
            return {"output": self._thinking_command(arg), "quit": False}
        if name == "build" and not self.plan_pending():
            # With a plan pending, /build falls through to ``submit``, which approves it.
            return {"output": "No plan is waiting for approval. Use /plan and describe the work first.", "quit": False}
        if name == "cd":
            return {"output": self._cd_command(stripped[len("/cd"):].strip()), "quit": False}
        if name == "pwd":
            return {"output": os.path.realpath(self.session.cwd), "quit": False}
        if name == "abort":
            self.abort()
            return {"output": "Aborting the running turn.", "quit": False}
        if name == "sessions":
            return {"output": self._format_sessions(), "quit": False}
        if name == "new":
            try:
                return {"output": "New session %s" % self.new_session(), "quit": False}
            except RuntimeError as exc:
                return {"output": str(exc), "quit": False}
        if name == "resume":
            return {"output": self._resume_command(arg), "quit": False}
        return None

    def _cd_command(self, arg):
        """Handle ``/cd``: report the current directory, or switch to ``arg`` in place.

        A bare ``/cd`` answers where the session is, because a person who typed it alone is
        asking. ``~`` expands, a relative path resolves against the current workspace, and a
        switch keeps the conversation: same session id, same memory, same mode and model.
        The reported path is the real path, the same spelling a switch returns, so the two
        commands never disagree about a symlinked home or a ``/private`` prefix.
        """
        if not arg:
            return os.path.realpath(self.session.cwd)
        try:
            result = self.set_workspace(arg)
        except (ValueError, RuntimeError) as exc:
            return "Could not switch workspace: %s" % exc
        if not result.get("changed"):
            return "Already in %s." % result["cwd"]
        return "Workspace: %s (conversation carried over)" % result["cwd"]

    def _format_sessions(self):
        rows = self.list_sessions()
        if not rows:
            return "No saved sessions for this workspace."
        lines = []
        for row in rows[:20]:
            marker = "*" if row["session_id"] == self.session.session_id else " "
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["updated_at"]))
            lines.append("%s %s  %s  %-5s  %s" % (marker, row["session_id"], stamp, row["mode"], row["title"]))
        return "\n".join(lines)

    def _resume_command(self, session_id):
        target = session_id
        if not target:
            for row in self.list_sessions():
                if row["session_id"] != self.session.session_id:
                    target = row["session_id"]
                    break
        if not target:
            return "No other saved session to resume."
        try:
            meta = self.load_session(target)
        except (OSError, RuntimeError, ValueError) as exc:
            return "Could not resume %s: %s" % (target, exc)
        return "Resumed %s (%s, mode %s)" % (meta["session_id"], meta["title"] or "untitled", self.session.mode)

    def _model_command(self, args):
        """Handle ``/model``: list catalog models when bare, or switch to the given model."""
        if not args:
            current_prov = self.session.config.get("default_provider") or "?"
            current_mod = self.session.config.get("default_model") or "?"
            lines = ["Active model: %s/%s" % (current_prov, current_mod), "Available models:"]
            for item in self.list_models():
                marker = "*" if (item["provider"] == current_prov and item["id"] == current_mod) else " "
                lines.append("  %s %s/%s  (%s)" % (marker, item["provider"], item["id"], item["name"]))
            lines.append("Switch with: /model <provider/id> or /model <id>")
            return "\n".join(lines)
        target = " ".join(args).strip()
        try:
            prov, mod = self.parse_model_target(target)
            res = self.set_model(prov, mod)
        except ValueError as exc:
            return "Could not switch model: %s" % exc
        return "Model: %s/%s" % (res["provider"], res["model"])

    def _harness_command(self, arg):
        """Handle ``/harness``: list builds when bare, or switch to ``arg`` (``v4c``, ``tfc-v4b``, ``latest``)."""
        if not arg:
            lines = ["Conversational ThoughtFlow Coder builds:"]
            for build in list_tfc_harnesses():
                marker = "*" if build["active"] else " "
                lines.append("  %s %s" % (marker, build["version"]))
            lines.append("Switch with: /harness <version> (or /harness latest)")
            return "\n".join(lines)
        try:
            result = self.switch_harness(arg)
        except (ValueError, RuntimeError) as exc:
            return "Could not switch: %s" % exc
        if not result["switched"]:
            return "Already running %s." % result["id"]
        return "Switching to %s ..." % result["id"]

    def _keys_command(self):
        """Handle ``/keys`` outside the full-screen interface: a redacted status table and where to edit."""
        from hotfix_harness.sovereignty.credentials import credentials_help_text

        return credentials_help_text(cwd=self.session.cwd)

    def _theme_command(self, arg):
        """Handle ``/theme``: list themes when bare, or switch to ``arg`` (an id or ``next``)."""
        current = self.session.config.get("theme") or "slate-paper"
        if not arg:
            lines = ["Active theme: %s" % current, "Themes:"]
            for theme_id in theme_ids():
                marker = "*" if theme_id == current else " "
                lines.append("  %s %s  (%s)" % (marker, theme_id, THEMES[theme_id]["label"]))
            lines.append("Switch with: /theme <id> or /theme next")
            return "\n".join(lines)
        try:
            return "Theme: %s" % self.set_theme(arg)
        except ValueError as exc:
            return str(exc)

    def _thinking_command(self, arg):
        """Handle ``/thinking``: show the current effort level or switch to ``arg``."""
        if not arg:
            current = self.session.config.get("default_thinking_level") or "off"
            return "Thinking: %s  (levels: %s)" % (current, ", ".join(THINKING_LEVELS))
        try:
            lvl = self.set_thinking_level(arg)
        except ValueError as exc:
            return str(exc)
        return "Thinking: %s" % lvl
