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
steering_queued   {text}                        a message sent mid-turn (interactive profile) is
                                                waiting for the Strategist
steering_applied  {text}                        the Strategist took the steer (session telemetry)
hotfix_steer_reply {text, decision, steers}     the Strategist answered a steer while tools or
                                                specialists kept running; decision is "continue"
                                                or "recall" (specialists stopped, turn goes on).
                                                The reply streams first as message_update deltas
                                                with channel "steer" (session telemetry)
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
import re
import sys
import threading
import time

from hotfix_harness.config import (
    HOME_FOLDER_CHOICE,
    assert_policy_safe_provider,
    is_local_provider,
    list_tfc_harnesses,
    normalize_harness_id,
    save_user_settings,
)
from hotfix_harness.conversation import store
from hotfix_harness.conversation.modes import (
    LEGACY_MODES,
    get_mode_spec,
    public_mode_catalog,
)
from hotfix_harness.conversation.turns import (
    MODES,
    MODE_SWITCH_ID,
    MODE_STAY_ID,
    PLAN_APPROVAL_KIND,
    PLAN_BUILD_CHOICE,
    PLAN_BUILD_ID,
    add_control_record,
    normalize_mode,
    plan_message_approves,
    rewind_memory,
    session_title,
    visible_messages,
)
from hotfix_harness.llm_factory import (
    THINKING_LEVELS,
    bind_config_holder,
    list_catalog_models,
    load_models_catalog,
    normalize_thinking_level,
    provider_base_url,
    providers_available_to_session,
    resolve_model_spec,
    resolve_thinking,
)
from hotfix_harness.conversation.themes import THEMES, next_theme, normalize_theme, theme_ids

HELP_TEXT = "\n".join([
    "Commands:",
    "  /coder                Collaborate and execute. (default)",
    "  /thinker              Discuss and understand. (read only)",
    "  /planner              Clarify and organize. (plan only)",
    "  /inventor             Imagine and create.",
    "  /explorer             Investigate and discover.",
    "  /executor             Execute without interruption.",
    "  /breaker              Challenge and strengthen.",
    "  /build                approve the proposed plan and build it in Executor mode",
    "  /mode [name]          list all modes or switch to a named mode",
    "  /cd [path]            show or switch the working directory; the conversation carries over",
    "  /pwd                  print the working directory",
    "  /model [id]           pick or switch the active model (e.g. /model claude-sonnet-5-5)",
    "  /thinking [level]     show or set thinking effort (off, minimal, low, medium, high, xhigh, max)",
    "  /theme [name|next]    pick or switch the color theme (12 built in)",
    "  /harness [version]    list or switch the ThoughtFlow Coder build (e.g. /harness v4c); the conversation carries over",
    "  /keys                 show API credentials and where to set them (Ctrl+K in the full-screen interface)",
    "  /copy                 copy the whole conversation as Markdown (full-screen interface)",
    "  /sessions             list saved sessions for this workspace",
    "  /resume [id]          resume a saved session (latest other one when no id)",
    "  /new                  start a fresh session",
    "  /rename [name]        name this session, or clear the name",
    "  /abort                stop the running turn",
    "  /quit                 leave",
    "Skill and agent commands such as /review go to Hotfix; other slash words are not sent.",
    "Anything else is sent to Hotfix.",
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


# A slash word that looks like a command, so pasted paths such as /usr/lib still reach the model.
_COMMAND_RE = re.compile(r"^/[a-z][a-z0-9_-]*$")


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
        session.on_background_done = self._wake
        self.session_name = ""

    # ------------------------------------------------------------------ events

    def add_listener(self, fn):
        """Register ``fn(event_dict)`` for every engine and session event; return ``fn``."""
        self.listeners.append(fn)
        return fn

    def declare_client_capabilities(self, capabilities):
        """Record what the attached interface can show, so the agent only offers what is real.

        ``capabilities`` is an iterable of names. Today the only one is ``"next_steps"``:
        the client renders ``hotfix_next_steps`` as clickable chips, which is what lets the
        Strategist mount ``suggest_next_steps``. A client that declares nothing (the REPL,
        ``--plain``, RPC, older interfaces) never gets the tool, so the agent can never
        believe it offered options nobody sees. Takes effect from the next turn's tool
        list and survives a workspace switch (see ``set_workspace``).

        Example: ``engine.declare_client_capabilities(["next_steps"])`` from Neo V7's launch.
        """
        self.session.client_capabilities = set(capabilities or ())

    def note_next_steps_shown(self, steps):
        """Log that the interface actually drew next-step chips (``hotfix_next_steps_shown``).

        The harness emits ``hotfix_next_steps`` when the agent offers steps; this is the
        client's receipt that they reached the screen. Log only, never fanned out (like the
        coalesced reasoning record), so a trace can tell "offered" from "seen" without every
        client having to learn a new event.
        """
        record = self._identity({
            "type": "hotfix_next_steps_shown",
            "steps": [str(step) for step in steps or []],
        })
        self._record_event(record)
        return record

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
        if getattr(self.session, "profile", "") == "interactive":
            from hotfix_harness.sovereignty import vault

            # Replace any vault value in every listener-bound and logged event.
            stamped = vault.mask_object(stamped)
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
        # The model may quote a key it saw (a shell `od` of a key file, say). The log
        # keeps the thinking, with every registered or vaulted secret replaced.
        redact = getattr(self.session, "redact", None)
        if redact is not None:
            text = redact(text)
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
        if getattr(self.session, "profile", "") == "interactive" and not self._pending_secret_input():
            # Mask before the text reaches memory, the event log, or any listener.
            message = self.mask_secrets(message)
        message = self._apply_plan_approval(message)
        message = self._apply_mode_switch_approval(message)
        self._apply_home_consent(message)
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

    def _pending_secret_input(self):
        """Return True when the open card is a masked key prompt (its value is saved straight to the secrets file)."""
        memory = self.session.memory
        if not memory.is_suspended():
            return False
        pending = (memory.get_suspension() or {}).get("pending") or {}
        return pending.get("kind") == "secret_input"

    def mask_secrets(self, text):
        """Replace pasted keys in ``text`` with ``hfx-secret-XXXX`` references and return the safe text.

        The value stays in the harness vault. One control line names each reference and its
        likely service. A client calls this on paste so the screen never shows the key.
        """
        from hotfix_harness.sovereignty import vault

        masked, items = vault.mask_text(str(text or ""), self.session.config.get("secret_patterns"))
        if items:
            masked = masked + "\n" + vault.control_line(items)
        return masked

    def _wake(self, notice):
        """Start a follow-up turn for clones that finished after the reply, when idle.

        When a turn is already running, its owner receives the receipts as
        notices, so there is nothing to start.
        """
        with self._lock:
            if self._running:
                return
            self._running = True
            self._idle.clear()
        worker = threading.Thread(target=self._worker, args=(notice, True), daemon=True)
        worker.start()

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
            message = str(text or "").strip()
            if getattr(self.session, "profile", "") == "interactive":
                message = self.mask_secrets(message)
            return self._run_one(message)
        finally:
            with self._lock:
                self._running = False
                self._idle.set()

    def wait_idle(self, timeout=None):
        """Block until no turn is running (or ``timeout`` seconds pass); return True when idle."""
        return self._idle.wait(timeout)

    def _worker(self, message, wake=False):
        """Run ``message`` and then every queued follow-up, unless the turn was aborted."""
        current = message
        while current is not None:
            self._run_one(current, wake=wake)
            wake = False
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

    def _run_one(self, message, wake=False):
        """Run exactly one Strategist turn, persist it, and emit ``tfc_turn_result``.

        A ``wake`` turn is started by the harness, not the person: it announces
        itself with ``hotfix_wake`` and does not count as a person turn.
        """
        self.session.cancel_event.clear()
        if hasattr(self.session, "intercept_pending_answer") and not wake:
            message = self.session.intercept_pending_answer(message)
        cost_before = self.session.aggregate_metrics()["total_cost_usd"]
        started_at = time.monotonic()
        # Every event of this turn reports the same 1-based ``turn_index``, from the person's
        # message through the turn result, so one number identifies the turn in the log.
        self._turn_index = self.turns if wake else self.turns + 1
        self._reasoning = []
        kind = "hotfix_wake" if wake else "hotfix_user_message"
        self._dispatch({"type": kind, "text": message})

        error = ""
        try:
            if wake:
                result = self.session.run_turn(message, internal=True)
            else:
                result = self.session.run_turn(message)
        except Exception as exc:
            error = str(exc)
            result = {"reply": "", "suspended": False, "metrics": {}, "changed_files": []}

        if not wake:
            self.turns += 1
        cost_after = self.session.aggregate_metrics()["total_cost_usd"]
        result = dict(result)
        result["error"] = error
        result["aborted"] = bool(self.session.cancel_event.is_set())
        result["turn_cost_usd"] = max(0.0, float(cost_after) - float(cost_before))
        result["session_cost_known"] = self.session_cost_known()
        result["turn_cost_known"] = result["session_cost_known"]
        self.last_result = result
        self.save()
        self._finish_approved_plan(result)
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
            "turn_cost_known": result["turn_cost_known"],
            "session_cost_known": result["session_cost_known"],
            "wake": wake,
            # Wall time for the turn. Carried on the event so a redrawn session can print the
            # same elapsed figure the live footer showed, without storing a second place.
            "elapsed_s": int(time.monotonic() - started_at),
        })
        # A turn that asked to move workspaces moves here, after its reply is saved and
        # dispatched, so that turn is complete in the transcript before the new workspace
        # takes over. Only an idle engine reaches a boundary mid-queue.
        self._apply_pending_workspace()
        return result

    # ------------------------------------------------------------------ file checkpoints

    def list_capabilities(self):
        """Return the skills, rules, tools, agents, and MCP servers in use, with their sources."""
        listing = getattr(self.session, "list_capabilities", None)
        return listing() if listing is not None else {}

    def list_checkpoints(self):
        """Return ``[{id, created, label}]`` for this conversation and folder, newest first."""
        store = getattr(self.session, "checkpoints", None)
        return store.listing() if store is not None else []

    def preview_restore(self, checkpoint_id):
        """Return the files a restore would change, with a warning about later edits."""
        store = getattr(self.session, "checkpoints", None)
        if store is None:
            raise ValueError("This session keeps no file checkpoints.")
        return store.preview(str(checkpoint_id or ""))

    def restore_files(self, checkpoint_id):
        """Put the files back to a checkpoint. Messages are not undone; that is a different action."""
        store = getattr(self.session, "checkpoints", None)
        if store is None:
            raise ValueError("This session keeps no file checkpoints.")
        if self.is_running():
            raise RuntimeError("Wait for the running turn to finish, or stop it, before restoring files.")
        done = store.restore(str(checkpoint_id or ""))
        paths = ", ".join(row["path"] for row in done["restored"]) or "nothing"
        add_control_record(
            self.session.memory,
            "The person restored files to an earlier checkpoint. Changed: %s. Read them again before relying on them." % paths,
            "files_restored",
        )
        return done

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
        """Switch to executor mode when ``message`` approves a pending plan; return the message.

        Every client answers through ``submit`` (the REPL and TUI directly, RPC through
        ``answer``), so this one check makes "Approve and build", "Build this plan", "Build it", or ``/build``
        mean the same thing everywhere. Only an idle engine can hold a pending plan, so
        the mode switch never lands mid-turn.
        """
        approves = plan_message_approves(message)
        plan_path = self.plan_pending()
        if not approves or not plan_path or self.is_running():
            return message
        self.set_mode("executor")
        # Remember that this Executor stretch is an approved plan, so the turn
        # that finishes the plan can hand the session back to Coder.
        self.session._plan_build_active = True
        add_control_record(
            self.session.memory,
            "The user approved the plan at %s. Treat it as the implementation brief: "
            "follow its steps, honor its decisions and acceptance criteria, and report deviations."
            % plan_path,
            "plan_approved",
        )
        return PLAN_BUILD_CHOICE

    def _apply_home_consent(self, message):
        """Allow loose home-folder files when ``message`` picks that choice on an open card.

        Only the answer to a question that offered the choice counts, so the same words
        typed out of nowhere change nothing.
        """
        memory = self.session.memory
        if message != HOME_FOLDER_CHOICE or not memory.is_suspended():
            return
        pending = (memory.get_suspension() or {}).get("pending") or {}
        offered = [row.get("label") for row in pending.get("choices") or [] if isinstance(row, dict)]
        if HOME_FOLDER_CHOICE in offered:
            self.session.config["home_writes_ok"] = True

    def _apply_mode_switch_approval(self, message):
        """Switch mode when ``message`` accepts a pending ``offer_mode_switch`` card."""
        memory = self.session.memory
        if not memory.is_suspended() or self.is_running():
            return message
        pending = (memory.get_suspension() or {}).get("pending") or {}
        if pending.get("kind") != "mode_switch":
            return message
        switch_choice = str(pending.get("switch_choice") or "")
        stay_choice = str(pending.get("stay_choice") or "")
        target_mode = str(pending.get("target_mode") or "")
        text = message.strip()
        accepted = text.lower() in (MODE_SWITCH_ID, switch_choice.strip().lower())
        if target_mode and accepted:
            self.set_mode(target_mode)
            prompting = str(pending.get("prompting_request") or "").strip()
            # The person accepted the switch so the request that prompted the
            # offer can be carried out, not so the agent waits for a new task.
            carry = "The user accepted switching to %s." % target_mode
            if prompting:
                carry += " Carry out the request that prompted this offer: %s" % prompting
            add_control_record(self.session.memory, carry, "mode_switch_accepted")
            return switch_choice or message
        # Stay, Esc, and any new typed message all count as declining this target.
        declined = list(self.session.config.get("_declined_mode_targets") or [])
        if target_mode and target_mode not in declined:
            declined.append(target_mode)
            self.session.config["_declined_mode_targets"] = declined
        add_control_record(
            self.session.memory,
            "The user stayed in the current mode. Do the work here as well as this mode allows, "
            "and do not offer %s again in this session." % (target_mode or "that switch"),
            "mode_switch_declined",
        )
        # A typed stay keeps the stay label. A new message stays itself, so the
        # agent reads what the person actually asked.
        if text.lower() in (MODE_STAY_ID, stay_choice.strip().lower()):
            return stay_choice or message
        return message

    def _finish_approved_plan(self, result):
        """Switch Executor back to Coder when an approved plan's turn has finished."""
        if getattr(self.session, "profile", "") != "interactive":
            return
        if not getattr(self.session, "_plan_build_active", False):
            return
        if result.get("suspended") or result.get("aborted") or result.get("error"):
            return
        if self.session.mode != "executor":
            self.session._plan_build_active = False
            return
        self.session._plan_build_active = False
        self.set_mode("coder")
        self._dispatch({
            "type": "hotfix_notice",
            "text": "Plan finished. Switched to Coder.",
        })

    def abort(self, shown_text=None):
        """Stop the running turn and any background clones, and drop queued follow-ups.

        ``shown_text`` is the reply the person can already see. When it is given,
        the saved assistant message keeps that text instead of unseen model output.
        """
        if shown_text is not None:
            self.session.interrupted_reply = shown_text
        self.session.cancel_event.set()
        if hasattr(self.session, "stop_background"):
            self.session.stop_background("aborted by the person")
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
        # A click sends the choice id. Resolve it to the card's label.
        text = self._label_for_choice(text)
        return self.submit(text)

    def _label_for_choice(self, value):
        """Return the pending choice label for ``value`` when ``value`` is a choice id."""
        memory = self.session.memory
        if not memory.is_suspended():
            return value
        pending = (memory.get_suspension() or {}).get("pending") or {}
        wanted = str(value or "").strip()
        for choice in pending.get("choices") or []:
            if isinstance(choice, dict) and str(choice.get("id") or "") == wanted:
                return str(choice.get("label") or wanted)
        if wanted == PLAN_BUILD_ID:
            return PLAN_BUILD_CHOICE
        return value

    # ------------------------------------------------------------------ modes and sessions

    def set_escalation_posture(self, posture):
        """Set the V8D escalation posture on the live session.

        ``posture`` is ``auto``, ``fast``, or ``deep``. Unknown values become ``auto``.
        The posture applies to later turns until the person changes it. Latch state
        itself is per-turn and never carries over. Returns the stored posture.
        """
        # NEO-01A seam: the V8D strategist is not adopted; the posture is stored but unused.
        wanted = str(posture or "auto").strip().lower()
        if wanted not in ("auto", "fast", "deep"):
            wanted = "auto"
        self.session.config["escalation_posture"] = wanted
        gateway = getattr(self.session, "gateway", None)
        if gateway is not None and isinstance(getattr(gateway, "config", None), dict):
            gateway.config["escalation_posture"] = wanted
        self.save()
        self._dispatch({
            "type": "escalation_posture_changed",
            "posture": wanted,
        })
        return wanted

    def set_mode(self, mode):
        """Switch the session mode, persist it, and emit ``mode_changed``."""
        name = self.session.set_mode(normalize_mode(mode, profile=self.session.profile))
        self.save()
        spec = get_mode_spec(name)
        self._dispatch({
            "type": "mode_changed",
            "mode": name,
            "label": spec["label"],
            "summary": spec["summary"],
            "badge": spec["badge"],
        })
        return name

    def set_language(self, language):
        """Set the active reply language on ``self.session`` without touching config files."""
        code = str(language or "").strip() or None
        self.session.language = code
        return code

    def list_models(self):
        """Return picker rows for providers this session can actually call.

        The serving policy still applies (``list_catalog_models`` drops banned local
        backends and disallowed ports). On top of that, a provider is listed only
        when it is set up: it is the current route, it is a cloud provider with a
        saved key, or it is a local server the person saved. A setup that connected
        only Anthropic therefore lists Anthropic models. OpenRouter stays out until
        ``OPENROUTER_API_KEY`` is saved.

        The connect flow (adding a provider that has no key yet) uses
        ``list_catalog_models`` directly so it can still name that provider's models.
        This method is the session picker.

        See ``list_catalog_models`` for the row keys (``cost``, ``contextWindow``,
        ``base_url``, ``is_local``, ``api`` and the identity fields).
        """
        config = self.session.config
        cwd = getattr(self.session, "cwd", None)
        home_dir = getattr(self.session, "home_dir", None)
        rows = list_catalog_models(home_dir=home_dir, config=config, cwd=cwd)
        allowed = providers_available_to_session(config, home_dir=home_dir, cwd=cwd)
        visible = []
        for row in rows:
            if str(row.get("provider") or "") in allowed:
                visible.append(row)
        return visible

    def current_model(self):
        """Return the active model as one plain dict every client can render.

        This is the single source of truth for "what model is this session on". The
        interface chip, the rail, the welcome line, and ``model_changed`` events all read
        it, so they can never disagree with ``session.config`` the way attribute probes on
        the session object did.

        Keys: ``provider``, ``model``, ``name`` (catalog display name, else the id),
        ``provider_name``, ``base_url``, and ``is_local``.

        Example::

            >>> engine.current_model()   # doctest: +SKIP
            {'provider': 'anthropic', 'model': 'claude-sonnet-5-5', 'name': 'Claude Sonnet 5.5',
             'provider_name': 'Anthropic', 'base_url': 'https://api.anthropic.com', 'is_local': False}
        """
        config = self.session.config
        provider_id = str(config.get("default_provider") or "openrouter")
        model_id = str(config.get("default_model") or "")
        catalog = load_models_catalog(cwd=getattr(self.session, "cwd", None))
        entry = catalog.get(provider_id) or {}
        base_url = provider_base_url(provider_id, entry)
        display_name = model_id
        for candidate in entry.get("models") or []:
            if isinstance(candidate, dict) and candidate.get("id") == model_id:
                display_name = str(candidate.get("name") or model_id)
                break
        view = {
            "provider": provider_id,
            "model": model_id,
            "name": display_name,
            "provider_name": str(entry.get("name") or provider_id),
            "base_url": base_url,
            "is_local": is_local_provider(provider_id, base_url),
        }
        thinking = self.thinking_view()
        view["thinking_effective"] = thinking["thinking_effective"]
        view["thinking_levels"] = list(thinking["thinking_levels"])
        view["thinking_reason"] = thinking["thinking_reason"]
        view["certified"] = bool(thinking.get("certified"))
        return view

    def thinking_view(self):
        """Return the thinking level the next interactive call will send.

        Keys: ``thinking_effective``, ``thinking_levels``, ``thinking_reason``,
        and ``certified``. Eval sessions still report ``default_thinking_level``
        as the effective level, because that profile does not use the per-model
        ladder.
        """
        config = self.session.config
        if str(getattr(self.session, "profile", "") or config.get("profile") or "") != "interactive":
            level = str(config.get("default_thinking_level") or "off")
            return {
                "thinking_effective": level,
                "thinking_levels": list(THINKING_LEVELS),
                "thinking_reason": "eval",
                "certified": False,
            }
        try:
            spec = resolve_model_spec(
                config,
                home_dir=None,
                cwd=getattr(self.session, "cwd", None),
            )
        except Exception:
            spec = {}
        levels = list(spec.get("thinking_levels") or [])
        remembered_map = config.get("model_thinking") or {}
        remembered = None
        if isinstance(remembered_map, dict):
            key = "%s/%s" % (spec.get("provider") or "", spec.get("model") or "")
            remembered = remembered_map.get(key)
        resolved = resolve_thinking({"thinking_levels": levels}, remembered)
        return {
            "thinking_effective": resolved["level"],
            "thinking_levels": levels,
            "thinking_reason": resolved["reason"],
            "certified": bool(spec.get("certified")),
        }

    def parse_model_target(self, raw):
        """Resolve a user-supplied model target into ``(provider, model_id)``.

        Precedence, first match wins:

        1. ``provider/model`` when the head names a catalog provider
           (``anthropic/claude-sonnet-5-5``, ``ai-server-01/default``).
        2. An exact model id on the current provider, so a person on OpenRouter typing
           ``qwen/qwen4-35b-a3b`` stays on OpenRouter.
        3. A bare id (no slash) while the current provider is local stays on that local
           server, because local servers serve whatever names they were loaded with.
        4. An id that exactly one catalog provider owns goes to that provider.
        5. A vendor slug (``mlx/qwen4``, ``x-ai/grok-5``) goes to OpenRouter when the
           current provider is local (a vendor slug is OpenRouter's naming), otherwise it
           stays on the current provider.
        6. Anything else stays on the current provider.
        """
        text = str(raw or "").strip()
        if not text:
            raise ValueError("Model id is required.")
        catalog = load_models_catalog(cwd=getattr(self.session, "cwd", None))
        known_providers = set(catalog.keys())
        known_providers.update(("openrouter", "ai-server-01", "ai-server-mbp"))

        if "/" in text:
            head, rest = text.split("/", 1)
            if head in known_providers and rest:
                return head, rest

        current = self.current_model()
        current_provider = current["provider"]
        owners = []
        for provider_id, entry in catalog.items():
            for candidate in (entry or {}).get("models") or []:
                if isinstance(candidate, dict) and candidate.get("id") == text:
                    owners.append(provider_id)
                    break

        if current_provider in owners:
            return current_provider, text
        if "/" not in text and current["is_local"]:
            return current_provider, text
        if len(owners) == 1:
            return owners[0], text
        if "/" in text and current["is_local"]:
            return "openrouter", text
        return current_provider, text

    def set_model(self, provider, model, persist=None):
        """Switch the active provider and model id, persist when enabled, and emit ``model_changed``.

        Validates against the workspace model-serving policy before mutating config,
        including the provider's resolved base URL, so the ``allowed_local_ports`` rule
        applies to a switch exactly as it applies to the catalog listing.
        ``persist`` defaults to True when session persistence is enabled (real user runs)
        and False for in-memory unit-test engines. The ``model_changed`` event carries the
        full ``current_model()`` dict under ``current``.
        """
        prov = str(provider or "").strip()
        mod = str(model or "").strip()
        if not prov or not mod:
            raise ValueError("Both provider and model id are required.")
        catalog = load_models_catalog(cwd=getattr(self.session, "cwd", None))
        base_url = provider_base_url(prov, catalog.get(prov) or {})
        assert_policy_safe_provider(prov, base_url=base_url or None, model_id=mod, config=self.session.config)
        self.session.config["default_provider"] = prov
        self.session.config["default_model"] = mod
        should_persist = bool(self.sessions_dir) if persist is None else bool(persist)
        if should_persist:
            save_user_settings(
                {"default_provider": prov, "default_model": mod},
                policy_config=self.session.config,
            )
        current = self.current_model()
        self._dispatch({"type": "model_changed", "provider": prov, "model": mod, "current": current})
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
        """Pin another harness and continue this conversation in it.

        ``name`` is a generation (``hfx-v7b``, or ``default`` for the default
        generation), a locally forged build (``hotfix-0.6.1-exp``), or a legacy
        ``tfc-`` build. The choice is saved as the pin first, through the one pin
        writer, so it is also what the next plain ``hotfix`` launch runs.

        When the target is not the running harness, the session is saved,
        ``pending_switch`` is recorded (``{id, bin, pythonpath, session_id, mode}``),
        and ``harness_switch`` is emitted. The client exits and execs ``bin`` with
        ``--resume``; conversation, mode, model, theme, and credentials live in
        shared ``~/.hotfix`` files, so nothing is lost. Which ``bin`` that is:

        - from the installed Hotfix to a generation: that generation's folder,
          unpacked from this release's bundle on first use;
        - from inside a generation folder to any generation: the folder's
          ``bin/hotfix-home``, so the installed Hotfix reads the new pin and
          launches it (one folder never runs another folder's code);
        - a forged or legacy build: its own launcher, as listed.

        Raises ``ValueError`` for a target that cannot run here and
        ``RuntimeError`` while a turn runs.
        """
        from hotfix_harness import HARNESS_ID
        from hotfix_harness.generations import (
            default_generation_id,
            ensure_generation_folder,
            home_launcher,
            list_generations,
            save_harness_pin,
        )

        self._require_idle()
        wanted = normalize_harness_id(name)
        home_dir = getattr(self.session, "home_dir", None)
        target = None
        if wanted.startswith("hfx-"):
            known = [row["id"] for row in list_generations(home_dir=home_dir)]
            if wanted not in known:
                raise ValueError("Unknown harness generation %r. Available: %s." % (name, ", ".join(known)))
            if wanted == HARNESS_ID:
                target = {"id": wanted, "bin": "", "pythonpath": "", "active": True}
            elif home_launcher():
                target = {"id": wanted, "bin": home_launcher(), "pythonpath": "", "active": False}
            elif wanted == default_generation_id():
                # A generation branch checkout run directly (not from a folder) is
                # itself the install, so there is no separate default to exec;
                # the pin moves and the installed Hotfix honors it next launch.
                target = {"id": wanted, "bin": "", "pythonpath": "", "active": True}
            else:
                folder = ensure_generation_folder(wanted, home_dir=home_dir)
                if not folder.get("ok"):
                    raise ValueError(folder.get("error") or "%s cannot run here." % wanted)
                row = folder["row"]
                target = {"id": wanted, "bin": row["bin"], "pythonpath": row["pythonpath"], "active": False}
        else:
            builds = list_tfc_harnesses(home_dir=home_dir)
            for build in builds:
                if build["id"] == wanted:
                    target = build
            if target is None:
                known = ", ".join(build["id"] for build in builds) or "none found"
                raise ValueError("Unknown harness build %r. Available: %s." % (name, known))
        if self.sessions_dir:
            save_harness_pin(wanted, home_dir=home_dir)
        if target["active"]:
            self.pending_switch = None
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
        from hotfix_harness.sovereignty import vault

        bundle = {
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
        return vault.mask_object(bundle)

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
        interactive = str(getattr(self.session, "profile", "") or self.session.config.get("profile") or "") == "interactive"
        if interactive:
            lvl = normalize_thinking_level(level)
            view = self.thinking_view()
            levels = list(view.get("thinking_levels") or [])
            if not levels:
                raise ValueError("No thinking level is certified for this model.")
            if lvl not in levels:
                raise ValueError("Thinking level must be one of: %s" % ", ".join(levels))
            current = self.current_model()
            key = "%s/%s" % (current.get("provider") or "", current.get("model") or "")
            remembered = dict(self.session.config.get("model_thinking") or {})
            remembered[key] = lvl
            self.session.config["model_thinking"] = remembered
            should_persist = bool(self.sessions_dir) if persist is None else bool(persist)
            if should_persist:
                save_user_settings({"model_thinking": remembered})
            self._dispatch({"type": "thinking_level_changed", "level": lvl})
            return lvl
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
        # The carried builder's holder still points at the previous session's
        # config. Point it at the new session so a later model switch writes the
        # dict the next call reads. A scripted builder has no holder.
        bind_config_holder(
            fresh.llm_builder,
            fresh.config,
            home_dir=getattr(fresh, "home_dir", None),
            cwd=fresh.cwd,
        )
        # The same interface is still attached, so what it declared it can show carries over.
        fresh.client_capabilities = set(getattr(previous, "client_capabilities", None) or ())
        fresh.language = getattr(previous, "language", None)
        fresh._bound_engine = self
        fresh.on_background_done = self._wake
        previous.stop_background("workspace changed")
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

    def set_name(self, name):
        """Save the session name (up to 60 characters) and emit ``session_changed``.

        An empty name clears it, and the header goes back to showing the date.
        """
        self.session_name = store._clean_name(name)
        saved = self.save()
        # A rename before the first message still has to land on disk.
        if saved is None and self.sessions_dir:
            store.save_session(
                self.sessions_dir,
                self.session.cwd,
                self.session.session_id,
                self.session.memory,
                title=session_title(self.session.memory),
                mode=self.session.mode,
                turns=self.turns,
                created_at=self.created_at,
                name=self.session_name,
            )
        self._dispatch({
            "type": "session_changed",
            "sessionId": self.session.session_id,
            "title": session_title(self.session.memory),
            "name": self.session_name,
        })
        return self.session_name

    def new_session(self):
        """Start a fresh conversation (same workspace, same mode) and return its id."""
        self._require_idle()
        session_id = store.new_session_id()
        self.session.reset_conversation(session_id)
        self.session_name = ""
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
        self.session_name = meta.get("name") or ""
        self.created_at = meta["created_at"] or time.time()
        self._dispatch({"type": "session_changed", "sessionId": meta["session_id"], "title": meta["title"]})
        spec = get_mode_spec(self.session.mode)
        self._dispatch({
            "type": "mode_changed",
            "mode": self.session.mode,
            "label": spec["label"],
            "summary": spec["summary"],
            "badge": spec["badge"],
        })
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

    def rewind(self, turn_index):
        """Undo person message ``turn_index`` (1-based) and everything after it; return a summary.

        The Strategist memory is rebuilt from the events recorded before that message
        (see ``turns.rewind_memory``), so the next message continues from the previous
        reply as if the removed exchanges never happened. Only an idle engine can
        rewind. The rewound conversation is saved (even when nothing is left, so a
        resumed session never resurrects removed turns), and a ``session_rewound`` event
        is dispatched so every client and the event log record the moment.

        Workspace files are not touched: Undo removes conversation, not edits.

        Returns ``{"turn_index", "removed_text", "turns"}``. Raises ``ValueError`` when
        ``turn_index`` does not name a person message.
        """
        self._require_idle()
        rebuilt, removed_text = rewind_memory(self.session.memory, turn_index)
        if rebuilt is None:
            raise ValueError("No person message %r to undo." % (turn_index,))
        self.session.memory = rebuilt
        remaining = [m for m in visible_messages(rebuilt) if m["role"] == "user"]
        self.turns = len(remaining)
        self._turn_index = self.turns
        if self.sessions_dir:
            store.save_session(
                self.sessions_dir,
                self.session.cwd,
                self.session.session_id,
                rebuilt,
                title=session_title(rebuilt),
                mode=self.session.mode,
                turns=self.turns,
                created_at=self.created_at,
            )
        self._dispatch({
            "type": "session_rewound",
            "turn_index": int(turn_index),
            "turns": self.turns,
            "removed_chars": len(removed_text),
        })
        return {"turn_index": int(turn_index), "removed_text": removed_text, "turns": self.turns}

    def fork(self, turn_index):
        """Save a copy of the conversation through exchange ``turn_index`` as a new session.

        ``turn_index`` is 1-based and counts person messages, like ``rewind``. The copy
        holds that message, its reply, and everything before it (the memory is rebuilt
        from the recorded events, so tools, variables, and suspensions come along), under
        a fresh session id and memory id titled ``Fork: <title>``. This session is not
        changed, and a turn may still be running here: the cut always falls before the
        next person message, so a running exchange never leaks into the copy.

        A client opens the copy with ``--resume <session_id>`` (Neo opens it in a new
        terminal window). Dispatches ``session_forked``. Returns ``{"session_id",
        "turns", "title"}``. Raises ``ValueError`` when ``turn_index`` does not name a
        person message or when sessions are not being saved (nothing could resume it).
        """
        if not self.sessions_dir:
            raise ValueError("Sessions are not being saved, so a fork could not be resumed.")
        memory = self.session.memory
        target = int(turn_index)
        person_turns = [m for m in visible_messages(memory) if m["role"] == "user"]
        if target < 1 or target > len(person_turns):
            raise ValueError("No person message %r to fork from." % (turn_index,))
        if target == len(person_turns):
            events = list(memory.get_events())
        else:
            through, _next_text = rewind_memory(memory, target + 1)
            events = list(through.get_events())
        # No memory_id: the copy gets its own, so traces never confuse the two sessions.
        forked = type(memory).from_events(events, objects=dict(memory.objects))
        fork_id = store.new_session_id()
        title = "Fork: " + (session_title(forked) or "conversation")
        store.save_session(
            self.sessions_dir,
            self.session.cwd,
            fork_id,
            forked,
            title=title,
            mode=self.session.mode,
            turns=target,
        )
        self._dispatch({
            "type": "session_forked",
            "turn_index": target,
            "fork_session_id": fork_id,
            "turns": target,
        })
        return {"session_id": fork_id, "turns": target, "title": title}

    def close(self):
        """End the session: stop jobs and clones and drop every unsaved key reference."""
        if getattr(self.session, "profile", "") == "interactive":
            from hotfix_harness.sovereignty.vault import clear_vault

            clear_vault()
        self.session.close()

    def session_cost_known(self):
        """True when every call so far had a known price.

        Before the first call this follows the active model's price table, so an
        unpriced custom connection does not open on ``$0.0000``.
        """
        totals = getattr(self.session, "totals", {})
        if totals.get("unknown_price_calls"):
            return False
        if totals.get("calls"):
            return True
        try:
            spec = resolve_model_spec(self.session.config, cwd=getattr(self.session, "cwd", None))
        except Exception:
            return False
        return bool(spec.get("cost"))

    def state(self):
        """Return a small status dict for clients (ids, mode, profile, busy flags)."""
        with self._lock:
            running = self._running
            queued = list(self._queue)
        thinking = self.thinking_view()
        return {
            "sessionId": self.session.session_id,
            "title": session_title(self.session.memory),
            "mode": self.session.mode,
            "mode_catalog": public_mode_catalog(),
            "profile": self.session.profile,
            "running": running,
            "queued": queued,
            "turns": self.turns,
            "suspended": bool(self.session.memory.is_suspended()),
            "planPending": self.plan_pending(),
            "suspension": self._pending_suspension(),
            "name": self.session_name,
            "thinking_effective": thinking["thinking_effective"],
            "thinking_levels": list(thinking["thinking_levels"]),
            "thinking_reason": thinking["thinking_reason"],
            "certified": bool(thinking.get("certified")),
        }

    def _pending_suspension(self):
        """Return ``{id, reason, pending}`` for the open question card, or ``None``.

        A resumed session reads this to redraw the card.
        """
        memory = self.session.memory
        if not memory.is_suspended():
            return None
        suspension = memory.get_suspension() or {}
        return {key: suspension.get(key) for key in ("id", "reason", "pending")}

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
        if name == "status" and hasattr(self.session, "status_text"):
            # NEO-01A seam: the job table answers /status at once, with no model call.
            return {"output": self.session.status_text(), "quit": False}
        if name == "rename":
            return {"output": self._rename_command(stripped[len("/rename"):].strip()), "quit": False}
        if name != "auto" and (name in MODES or name in LEGACY_MODES):
            return {"output": self._format_mode_switch(self.set_mode(name)), "quit": False}
        if name == "mode":
            if arg:
                return {"output": self._format_mode_switch(self.set_mode(arg)), "quit": False}
            return {"output": self._format_mode_list(), "quit": False}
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
        if self._is_unknown_command(parts[0].lower()):
            return {"output": "Unknown command. Type /help.", "quit": False}
        return None

    def _is_unknown_command(self, word):
        """Return True when ``word`` is a slash command nothing will understand.

        Only an interactive session refuses, so a typo never costs a model call.
        Skills, agents, and ``/build`` still pass through.
        """
        if getattr(self.session, "profile", "") != "interactive" or not _COMMAND_RE.match(word):
            return False
        if word == "/build":
            return False
        knows = getattr(self.session, "extras", {}).get("knows_command")
        return knows is None or not knows(word[1:])

    def _format_mode_switch(self, mode_id):
        """Format the confirmation line for a mode switch."""
        spec = get_mode_spec(mode_id)
        line = "Mode: %s - %s" % (spec["label"], spec["summary"])
        if spec["badge"]:
            line += " (%s)" % spec["badge"]
        return line

    def _format_mode_list(self):
        """Format all available modes with summaries and mark the active mode."""
        lines = ["Modes:"]
        for spec in public_mode_catalog():
            mark = "*" if spec["id"] == self.session.mode else " "
            badge = " (%s)" % spec["badge"] if spec["badge"] else ""
            lines.append("  %s %-10s %s%s" % (mark, spec["id"], spec["summary"], badge))
        return "\n".join(lines)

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
        """Handle ``/harness``: list harnesses when bare, or pin and switch to ``arg`` (``hfx-v7b``)."""
        from hotfix_harness.generations import format_harness_listing

        if not arg:
            return format_harness_listing(list_tfc_harnesses(home_dir=getattr(self.session, "home_dir", None)))
        try:
            result = self.switch_harness(arg)
        except (ValueError, RuntimeError) as exc:
            return "Could not switch: %s" % exc
        if not result["switched"]:
            return "Already running %s; it is pinned for the next launch." % result["id"]
        return "Switching to %s; it is pinned for the next launch ..." % result["id"]

    def _keys_command(self):
        """Handle ``/keys`` outside the full-screen interface: a redacted status table and where to edit."""
        from hotfix_harness.sovereignty.credentials import credentials_help_text

        return credentials_help_text(cwd=self.session.cwd)

    def _rename_command(self, name):
        """Handle ``/rename``: save ``name``, or clear it when ``name`` is empty."""
        saved = self.set_name(name)
        if saved:
            return "Session named %s" % saved
        return "Session name cleared."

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
            view = self.thinking_view()
            current = view.get("thinking_effective") or "NA"
            levels = list(view.get("thinking_levels") or [])
            if not levels:
                levels = list(THINKING_LEVELS)
            return "Thinking: %s  (levels: %s)" % (current, ", ".join(levels))
        try:
            lvl = self.set_thinking_level(arg)
        except ValueError as exc:
            return str(exc)
        return "Thinking: %s" % lvl
