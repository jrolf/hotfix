"""Harness session hub for Hotfix Studio.

Ownership rule: the harness owns the conversation. The IDE never replays transcripts,
never injects history into prompts, and never answers on the harness's behalf. It
starts a long-lived harness process, forwards exactly what the person types, and
renders whatever the harness emits. Memory, questions, modes, and resumable sessions
all live inside the harness.

Three drivers cover every harness in the catalog (see catalog.SESSION_PROTOCOLS):

    JsonlDriver  Pi-style JSONL RPC (tfc-v4b, pi). One child per session, commands
                 and responses correlated by "id", events streamed on stdout.
    AcpDriver    Agent Client Protocol, JSON-RPC 2.0 over stdio (qwen-code). The IDE
                 plays the ACP client: it answers permission requests through a card
                 and serves fs/read_text_file and fs/write_text_file inside the
                 workspace jail.
    TaskDriver   Everything else. One one-shot invocation per message with no memory
                 between messages. The UI labels it "Task only" so nobody mistakes it
                 for a conversation.

Drivers translate native records into one small vocabulary of normalized events,
which SessionHub folds into a display transcript and publishes on the EventBus as
"session_<kind>" SSE events:

    started   {harness_id, protocol, label, session_id, mode, modes, capabilities}
    user      {text}                     the harness accepted a person's message
    text      {delta}                    streamed reply text
    step      {id, tool, action, args, status} tool call started ("running")
    step_end  {id, ok, tool, result, is_error} tool call finished
    thought   {delta}                    streamed reasoning text
    question  {id, title, options, kind} harness is waiting for an answer
    settled   {reply, suspended, aborted, error, changed_files}
    mode      {mode, native_mode}
    history   {messages}                 authoritative transcript from the harness
    notice    {level, text}
    harness   {event}                    pass-through of harness-specific events
                                         (TFC work graph, MMU telemetry, ...)
    closed    {reason}

The display transcript is a cache of what the harness said, rebuilt from "history"
whenever the harness can provide one (get_messages, session/load). It is never sent
back to the harness.
"""

import json
import os
from pathlib import Path
import subprocess
import threading
import uuid

from hotfix_harness.conversation.modes import canonical_mode, public_mode_catalog
from hotfix_harness.onboarding import classify_turn_failure

from hotfix_studio import catalog, gateway, vault_bridge
from hotfix_studio import task_runner


LEGACY_MODES = ["agent", "plan", "auto", "ask"]
MODES = LEGACY_MODES

LEGACY_FROM_CANONICAL = {
    "coder": "agent",
    "executor": "agent",
    "planner": "plan",
    "thinker": "ask",
    "inventor": "ask",
    "explorer": "ask",
    "breaker": "ask",
}

PROTOCOL_LABELS = {
    "jsonl": "Session",
    "acp": "Session",
    "task": "Task only",
}

# Endpoints tfc-v4b and pi resolve natively from PI-CODER/config/models.json. The IDE
# passes the endpoint id straight through as --provider; anything else is refused up
# front. Both launchers run the workspace policy guard before the harness starts.


# Conversational ThoughtFlow Coder builds that speak the JSONL RPC with sessions, modes, list, and load.
# Maps harness id -> fallback launcher when the catalog cannot resolve an executable.

# Persistent per-harness home folders, so a harness's own session store survives IDE
# restarts (qwen keeps sessions under $HOME/.qwen, pi under its agent dir).
HARNESS_HOMES_DIR = Path(vault_bridge.studio_dir()) / "homes"

# IDE mode -> qwen-code native permission mode. qwen also has "auto" (an LLM
# classifier) and "yolo"; the IDE keeps its four modes and shows the native name.
# qwen has no separate read-only "ask" mode, so ask and plan both map to its "plan".
ACP_MODE_MAP = {
    "ask": "plan",
    "plan": "plan",
    "auto": "default",
    "agent": "auto-edit",
}

ACP_NATIVE_TO_IDE = {
    "plan": "plan",
    "default": "auto",
    "auto": "auto",
    "auto-edit": "agent",
    "yolo": "agent",
}

# Pi extension UI methods that block until the client answers. notify, setStatus,
# setWidget, setTitle, and set_editor_text are fire-and-forget and need no card.
JSONL_DIALOG_METHODS = ("select", "confirm", "input", "editor")

# Harness-specific JSONL events forwarded to the Tasks and Context views untouched.
JSONL_PASSTHROUGH_PREFIXES = ("hotfix_", "tfc_", "queue_update", "compaction_", "auto_retry")


def normalize_mode(mode, allowed_ids=None):
    """Normalize ``mode`` against ``allowed_ids`` (defaults to ``LEGACY_MODES``)."""
    allowed = list(allowed_ids) if allowed_ids is not None else list(LEGACY_MODES)
    if not allowed:
        return "agent"
    value = str(mode or "").strip().lower()
    if value in allowed:
        return value
    cand = canonical_mode(value)
    if cand in allowed:
        return cand
    legacy = LEGACY_FROM_CANONICAL.get(cand)
    if legacy in allowed:
        return legacy
    return allowed[0]


def harness_protocol(harness_id):
    hid = str(harness_id or "").strip().lower()
    if hid == "hotfix":
        return "jsonl_hotfix"
    return catalog.SESSION_PROTOCOLS.get(hid, "task")


def harness_home(harness_id):
    """Return (and create) the persistent home folder for one harness."""
    vault_bridge.studio_dir()
    home = HARNESS_HOMES_DIR / str(harness_id)
    home.mkdir(parents=True, exist_ok=True)
    return home


def _preview_args(args):
    """Return a small string-valued copy of tool arguments for the chat card.

    Values longer than 4,000 characters are clipped. The full call still
    travels on the harness event for the event inspector.
    """
    if not isinstance(args, dict):
        return {}
    preview = {}
    for key, value in list(args.items())[:12]:
        if isinstance(value, str):
            text = value
        else:
            try:
                text = json.dumps(value)
            except TypeError:
                text = str(value)
        if len(text) > 4000:
            text = text[:4000]
        preview[str(key)] = text
    return preview


def _truncate(text, limit=200):
    """Collapse whitespace and trim text for single-line step cards."""
    return task_runner._truncate(text, limit)


def _content_text(content):
    """Join the text blocks of a Pi/ACP message content value into one string.

    Accepts a plain string, a list of {"type": "text", "text": ...} blocks, or a single
    block dict, and ignores thinking, image, and tool blocks.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    parts = []
    for block in content or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and block.get("text"):
            parts.append(str(block["text"]))
    return "\n".join(parts)


class _LineChild:
    """A long-lived harness child process speaking newline-delimited JSON.

    Owns spawning (in its own process group so stop kills grandchildren), a reader
    thread that splits stdout on LF only (both Pi and ACP forbid other separators),
    a bounded stderr tail for error messages, and serialized writes.
    """

    def __init__(self, cmd, cwd, env, on_record, on_exit):
        """Spawn cmd and start reading.

        on_record(dict) is called for every JSON object on stdout. on_exit(code,
        stderr_tail) is called once when stdout closes.
        """
        self._write_lock = threading.Lock()
        self._stderr_tail = []
        self._on_record = on_record
        self._on_exit = on_exit
        self.proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self):
        """Parse each stdout line as JSON and hand it to on_record."""
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line.startswith("{"):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                try:
                    self._on_record(record)
                except Exception as exc:
                    self._stderr_tail.append("driver error: %s\n" % exc)
        self.proc.stdout.close()
        code = self.proc.wait()
        self._on_exit(code, self.stderr_tail())

    def _read_stderr(self):
        """Keep the last ~80 stderr lines for diagnostics; never parse them."""
        for raw in self.proc.stderr:
            self._stderr_tail.append(raw.decode("utf-8", errors="replace"))
            if len(self._stderr_tail) > 100:
                del self._stderr_tail[:20]
        self.proc.stderr.close()

    def stderr_tail(self, limit=600):
        """Return the trailing stderr text, trimmed to limit characters."""
        return "".join(self._stderr_tail)[-limit:].strip()

    def alive(self):
        """Return True while the child process is running."""
        return self.proc.poll() is None

    def write(self, record):
        """Write one JSON record followed by LF. Raises RuntimeError if the child died."""
        data = (json.dumps(record) + "\n").encode("utf-8")
        with self._write_lock:
            if not self.alive():
                raise RuntimeError("Harness process has exited. " + self.stderr_tail(300))
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def close(self):
        """Close stdin (orderly shutdown request), then kill the group if it lingers."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            task_runner.kill_process_group(self.proc)


class _Pending:
    """Request/response correlation table shared by the JSONL and ACP drivers."""

    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = {}
        self._counter = 0

    def new_id(self, prefix=""):
        """Return a fresh request id (string with prefix, or int when prefix is empty)."""
        with self._lock:
            self._counter += 1
            if prefix:
                return "%s%d" % (prefix, self._counter)
            return self._counter

    def register(self, req_id):
        """Start waiting for req_id and return the slot dict."""
        slot = {"event": threading.Event(), "record": None}
        with self._lock:
            self._waiting[req_id] = slot
        return slot

    def resolve(self, req_id, record):
        """Deliver a response record; returns False if nobody was waiting for it."""
        with self._lock:
            slot = self._waiting.pop(req_id, None)
        if slot is None:
            return False
        slot["record"] = record
        slot["event"].set()
        return True

    def fail_all(self, message):
        """Wake every waiter with a synthetic error (used when the child exits)."""
        with self._lock:
            slots = list(self._waiting.values())
            self._waiting.clear()
        for slot in slots:
            slot["record"] = {"_child_exited": True, "error": message}
            slot["event"].set()




NATIVE_ENDPOINTS = ("openrouter", "ai-server-01", "ai-server-mbp")


class JsonlDriver:
    """Drives a harness that speaks Pi-style JSONL RPC (tfc-v4b, tfc-v4c and pi).

    All talk to their upstream model themselves, through their own guarded launchers
    and provider config, so no IDE gateway sits in between. The Context view gets
    tfc-v4b's per-call MMU telemetry from its event stream instead.
    """

    def __init__(self, ctx):
        """Store the session context; nothing is spawned until start()."""
        self.ctx = ctx
        self.harness_id = ctx["harness_id"]
        self.protocol = "jsonl"
        self.session_id = ""
        self.mode = normalize_mode(ctx.get("mode"))
        self.native_mode = ""
        self._pending = _Pending()
        self._child = None
        self._last_reply = ""
        self._closing = False
        is_pi = self.harness_id == "pi"
        self.capabilities = {
            "sessions": True,
            "list": is_pi,
            "load": is_pi,
            "modes": is_pi,
            "questions": True,
            "queue": True,
        }

    def _build_command(self):
        ws = str(self.ctx["workspace_dir"])
        model_id = str(self.ctx["model_id"])
        endpoint_id = str(self.ctx["endpoint_id"])
        if self.harness_id != "pi":
            raise ValueError("No JSONL driver configuration for harness %s." % self.harness_id)
        if endpoint_id not in NATIVE_ENDPOINTS:
            raise ValueError(
                "pi resolves models itself and supports only these endpoints: %s." % ", ".join(NATIVE_ENDPOINTS)
            )
        exe = catalog.resolve_harness_executable("pi", user_cfg=self.ctx.get("user_cfg"))
        if not exe:
            raise RuntimeError("pi CLI is not installed (set HOTFIX_PI_BIN or add pi to PATH).")
        cmd = [exe, "--mode", "rpc", "--provider", endpoint_id, "--model", model_id]
        return cmd, dict(os.environ)

    def start(self):
        """Spawn the harness, read its state, and emit "started" plus any history."""
        cmd, env = self._build_command()
        self._child = _LineChild(
            cmd,
            cwd=str(self.ctx["workspace_dir"]),
            env=env,
            on_record=self._on_record,
            on_exit=self._on_exit,
        )
        state = self.request("get_state", timeout=60)
        self.session_id = str(state.get("sessionId") or "")
        if state.get("mode"):
            self.mode = normalize_mode(state.get("mode"), allowed_ids=self._allowed_mode_ids())
            self.native_mode = str(state.get("mode"))
        self.ctx["emit"]("started", self._started_payload())
        self.refresh_history()

    def _allowed_mode_ids(self):
        """Return the mode IDs supported by this driver."""
        cat = self.mode_catalog()
        return [m["id"] for m in cat] if cat else list(LEGACY_MODES)

    def mode_catalog(self):
        """Return the mode catalog list of dicts for this driver."""
        if not self.capabilities.get("modes"):
            return []
        return [{"id": m, "label": m, "summary": "", "badge": ""} for m in LEGACY_MODES]

    def _started_payload(self):
        """Describe this session for the UI header."""
        return {
            "harness_id": self.harness_id,
            "protocol": self.protocol,
            "label": PROTOCOL_LABELS[self.protocol],
            "session_id": self.session_id,
            "mode": self.mode,
            "native_mode": self.native_mode,
            "modes": self.mode_catalog(),
            "capabilities": dict(self.capabilities),
        }

    def request(self, command_type, timeout=30, **fields):
        """Send one command, wait for its response, and return response["data"].

        Raises RuntimeError with the harness's error text when success is false.
        """
        req_id = self._pending.new_id("ide")
        slot = self._pending.register(req_id)
        record = {"id": req_id, "type": command_type}
        record.update(fields)
        self._child.write(record)
        if not slot["event"].wait(timeout):
            self._pending.resolve(req_id, None)
            raise RuntimeError("Harness did not answer %s within %ss." % (command_type, timeout))
        response = slot["record"] or {}
        if response.get("_child_exited"):
            raise RuntimeError(response.get("error") or "Harness exited.")
        if not response.get("success"):
            raise RuntimeError(str(response.get("error") or "%s failed." % command_type))
        data = response.get("data")
        return data if isinstance(data, dict) else {}

    def _on_record(self, rec):
        """Route one stdout record: responses to waiters, events to the hub."""
        rtype = str(rec.get("type") or "")
        emit = self.ctx["emit"]

        if rtype == "response":
            self._pending.resolve(rec.get("id"), rec)
            return

        if rtype == "message_start":
            msg = rec.get("message") or {}
            if msg.get("role") == "user":
                emit("user", {"text": _content_text(msg.get("content"))})
            return

        if rtype == "message_update":
            update = rec.get("assistantMessageEvent") or {}
            if update.get("type") == "text_delta" and update.get("delta"):
                emit("text", {"delta": str(update["delta"])})
            elif update.get("type") == "thinking_delta" and update.get("delta"):
                emit("thought", {"delta": str(update["delta"])})
            emit("harness", {"event": rec})
            return

        if rtype == "message_end":
            msg = rec.get("message") or {}
            if msg.get("role") == "assistant":
                text = _content_text(msg.get("content")).strip()
                if text:
                    self._last_reply = text
            return

        if rtype == "tool_execution_start":
            emit("harness", {"event": rec})
            # Specialist tool calls (hop > 0) stay on the work-graph stream. The
            # chat still records hop 0 so the person can see the tool that is running.
            if int(rec.get("hop") or 0) > 0:
                return
            emit(
                "step",
                {
                    "id": str(rec.get("toolCallId") or ""),
                    "tool": str(rec.get("toolName") or "tool"),
                    "action": _truncate(json.dumps(rec.get("args") or {})),
                    "args": _preview_args(rec.get("args")),
                    "status": "running",
                },
            )
            return

        if rtype == "tool_execution_end":
            emit("harness", {"event": rec})
            if int(rec.get("hop") or 0) > 0:
                return
            result = rec.get("result") or {}
            result_text = _content_text(result.get("content") if isinstance(result, dict) else "")
            emit(
                "step_end",
                {
                    "id": str(rec.get("toolCallId") or ""),
                    "ok": not rec.get("isError"),
                    "tool": str(rec.get("toolName") or "tool"),
                    "is_error": bool(rec.get("isError")),
                    "result": _truncate(result_text, 2000),
                },
            )
            return

        if rtype == "extension_ui_request":
            method = str(rec.get("method") or "")
            if method in JSONL_DIALOG_METHODS:
                emit(
                    "question",
                    {
                        "id": str(rec.get("id") or ""),
                        "title": str(rec.get("title") or rec.get("message") or "The harness has a question."),
                        "options": list(rec.get("options") or []),
                        "kind": method,
                    },
                )
            elif method == "notify":
                emit("notice", {"level": str(rec.get("notifyType") or "info"), "text": str(rec.get("message") or "")})
            return

        if rtype == "tfc_plan":
            # tfc-v4b plan mode: the proposed plan document, shown as a card in the chat.
            emit(
                "plan",
                {
                    "path": str(rec.get("path") or ""),
                    "title": str(rec.get("title") or ""),
                    "markdown": str(rec.get("markdown") or ""),
                },
            )
            return

        if rtype == "agent_settled":
            reply = self._last_reply
            self._last_reply = ""
            emit(
                "settled",
                {
                    "reply": reply,
                    "suspended": bool(rec.get("suspended")),
                    "aborted": bool(rec.get("aborted")),
                    "error": "",
                    "changed_files": rec.get("changedFiles"),
                },
            )
            return

        if rtype == "mode_changed":
            self.mode = normalize_mode(rec.get("mode"), allowed_ids=self._allowed_mode_ids())
            self.native_mode = str(rec.get("mode") or "")
            emit("mode", {"mode": self.mode, "native_mode": self.native_mode})
            emit("harness", {"event": rec})
            return

        if rtype in ("model_changed", "thinking_level_changed", "theme_changed"):
            emit("harness", {"event": rec})
            return

        if rtype == "session_changed":
            self.session_id = str(rec.get("sessionId") or rec.get("session_id") or self.session_id)
            emit("started", self._started_payload())
            return

        if rtype == "studio_notice":
            emit("notice", {"level": str(rec.get("level") or "info"), "text": str(rec.get("text") or "")})
            return

        if rtype == "harness_switch" and hasattr(self, "_handle_harness_switch"):
            emit("harness", {"event": rec})
            self._handle_harness_switch(rec)
            return

        if rtype.startswith(JSONL_PASSTHROUGH_PREFIXES):
            emit("harness", {"event": rec})

    def _on_exit(self, code, stderr_tail):
        """Fail outstanding requests and tell the hub the session is gone."""
        self._pending.fail_all("Harness exited with code %s. %s" % (code, stderr_tail))
        if not self._closing:
            self.ctx["emit"]("closed", {"reason": "Harness exited with code %s. %s" % (code, stderr_tail)})

    def send(self, text, running=False):
        """Forward the person's message verbatim. While a turn runs, queue it as a follow-up."""
        fields = {"message": text}
        if running:
            fields["streamingBehavior"] = "followUp"
        self.request("prompt", timeout=30, **fields)

    def stop(self):
        """Abort the current turn (the harness decides what that means)."""
        self.request("abort", timeout=30)

    def answer(self, request_id, value):
        """Answer an extension_ui_request. Pi sends no response record for this."""
        record = {"type": "extension_ui_response", "id": str(request_id)}
        if value is None:
            record["cancelled"] = True
        elif isinstance(value, bool):
            record["confirmed"] = value
        else:
            record["value"] = str(value)
        self._child.write(record)

    def set_mode(self, mode):
        """Ask the harness to switch mode; the harness confirms with mode_changed."""
        if not self.capabilities["modes"]:
            raise RuntimeError("%s has no ask/agent/auto modes." % self.harness_id)
        data = self.request("set_mode", mode=normalize_mode(mode, allowed_ids=self._allowed_mode_ids()))
        self.mode = normalize_mode(data.get("mode") or mode, allowed_ids=self._allowed_mode_ids())
        return self.mode

    def list_sessions(self):
        """Return the harness's saved sessions for this workspace."""
        if not self.capabilities["list"]:
            return []
        data = self.request("list_sessions")
        sessions = []
        for item in data.get("sessions") or []:
            sessions.append(
                {
                    "session_id": str(item.get("id") or item.get("sessionId") or ""),
                    "title": str(item.get("title") or ""),
                    "updated_at": item.get("updated_at") or item.get("updatedAt") or "",
                    "turns": item.get("turns") or 0,
                }
            )
        return sessions

    def load_session(self, session_id):
        """Switch the harness to a saved session and pull its transcript."""
        data = self.request("load_session", sessionId=str(session_id), timeout=60)
        self.session_id = str(data.get("sessionId") or session_id)
        self.ctx["emit"]("started", self._started_payload())
        self.refresh_history()

    def new_session(self):
        """Ask the harness for a fresh session."""
        data = self.request("new_session", timeout=60)
        self.session_id = str(data.get("sessionId") or "")
        if not self.session_id:
            state = self.request("get_state")
            self.session_id = str(state.get("sessionId") or "")
        self.ctx["emit"]("started", self._started_payload())
        self.ctx["emit"]("history", {"messages": []})

    def refresh_history(self):
        """Replace the display transcript with the harness's own get_messages."""
        data = self.request("get_messages", timeout=30)
        messages = []
        for msg in data.get("messages") or []:
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            text = _content_text(msg.get("content")).strip()
            if text:
                messages.append({"role": role, "text": text})
        self.ctx["emit"]("history", {"messages": messages})

    def close(self):
        """Shut the child down (closing stdin is the protocol's shutdown request)."""
        self._closing = True
        if self._child is not None:
            self._child.close()


class HotfixDriver(JsonlDriver):
    """JSONL RPC driver for ``python -m hotfix_harness --mode rpc``."""

    def __init__(self, ctx):
        ctx = dict(ctx)
        ctx["harness_id"] = "hotfix"
        super().__init__(ctx)
        self.harness_id = "hotfix"
        self.capabilities = {
            "sessions": True,
            "list": True,
            "load": True,
            "modes": True,
            "questions": True,
            "queue": True,
        }
        self.mode = normalize_mode(ctx.get("mode"), allowed_ids=self._allowed_mode_ids())

    def mode_catalog(self):
        """Return the seven-mode catalog from ``hotfix_harness``."""
        return public_mode_catalog()

    def _build_command(self):
        import sys
        ws = str(self.ctx["workspace_dir"])
        model_id = str(self.ctx["model_id"])
        endpoint_id = str(self.ctx["endpoint_id"])
        if endpoint_id not in NATIVE_ENDPOINTS:
            raise ValueError(
                "hotfix harness supports only these endpoints: %s" % ", ".join(NATIVE_ENDPOINTS)
            )
        cmd = [
            sys.executable,
            "-m",
            "hotfix_harness",
            "--mode",
            "rpc",
            "--cwd",
            ws,
            "--provider",
            endpoint_id,
            "--model",
            model_id,
            "--session-mode",
            self.mode,
        ]
        resume_id = str(self.ctx.get("resume_session_id") or "").strip()
        if resume_id:
            cmd.extend(["--resume", resume_id])
        env = dict(os.environ)
        forged_pp = str(self.ctx.get("forged_pythonpath") or "").strip()
        if forged_pp:
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = forged_pp + ((os.pathsep + existing_pp) if existing_pp else "")
        return cmd, env

    def _handle_harness_switch(self, rec):
        """Hot-restart the RPC child against a forged or sibling Hotfix version."""
        target = str(rec.get("target") or "")
        sid = str(rec.get("sessionId") or self.session_id or "")
        pp = str(rec.get("pythonpath") or "")
        if sid:
            self.ctx["resume_session_id"] = sid
            self.session_id = sid
        if pp:
            self.ctx["forged_pythonpath"] = pp
        if rec.get("mode"):
            self.mode = normalize_mode(rec.get("mode"), allowed_ids=self._allowed_mode_ids())
        old_child = self._child
        self._closing = True
        try:
            if old_child is not None:
                old_child.close()
        finally:
            self._closing = False
        self.start()
        self.ctx["emit"](
            "notice",
            {"level": "info", "text": "Switched active Hotfix runtime to %s." % (target or "selected version")},
        )


class AcpDriver:
    """Drives a harness over the Agent Client Protocol (qwen-code first).

    The IDE is the ACP client. Model traffic goes through a session-lived
    LiveTelemetryGateway, so the upstream key never reaches the harness: qwen sees only
    a loopback URL and an ephemeral proxy token.
    """

    def __init__(self, ctx):
        """Store context; spawn happens in start()."""
        self.ctx = ctx
        self.harness_id = ctx["harness_id"]
        self.protocol = "acp"
        self.session_id = ""
        self.mode = normalize_mode(ctx.get("mode"))
        self.native_mode = ""
        self._pending = _Pending()
        self._child = None
        self._gw = None
        self._closing = False
        self._reply_parts = []
        self._permission_requests = {}
        self._replay = None
        self.agent_caps = {}
        self.capabilities = {
            "sessions": True,
            "list": False,
            "load": False,
            "modes": False,
            "questions": True,
            "queue": False,
        }

    def _build_command(self):
        """Start the session gateway and return (cmd, env) for the ACP agent."""
        exe = catalog.resolve_harness_executable(self.harness_id, user_cfg=self.ctx["user_cfg"])
        if not exe:
            raise RuntimeError("Harness %s is not installed on this Mac." % self.harness_id)
        self._gw, target = gateway.start_live_gateway(
            endpoint_id=self.ctx["endpoint_id"],
            model_id=self.ctx["model_id"],
            event_bus=self.ctx["event_bus"],
            run_id="session_" + uuid.uuid4().hex[:8],
            max_turns=int(self.ctx["user_cfg"].get("max_turns_per_run") or 40) * 10,
            request_timeout_sec=180,
            target=catalog.resolve_target_spec(self.ctx["endpoint_id"], self.ctx["model_id"], user_cfg=self.ctx["user_cfg"]),
        )
        model_id = target["model_id"]
        home = harness_home(self.harness_id)
        env = task_runner.build_harness_child_env(
            self._gw.base_url,
            self._gw.proxy_token,
            extra_env={
                "HOME": str(home),
                "OPENAI_API_KEY": self._gw.proxy_token,
                "OPENAI_BASE_URL": self._gw.base_url,
                "OPENAI_MODEL": model_id,
                "NO_COLOR": "1",
            },
        )
        cmd = [exe, "--acp", "--auth-type", "openai", "--model", model_id]
        return cmd, env

    def start(self):
        """Spawn the agent, run initialize/authenticate, then open or load a session."""
        cmd, env = self._build_command()
        self._child = _LineChild(
            cmd,
            cwd=str(self.ctx["workspace_dir"]),
            env=env,
            on_record=self._on_record,
            on_exit=self._on_exit,
        )

        init = self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": True, "writeTextFile": True},
                    "terminal": False,
                },
            },
            timeout=60,
        )
        self.agent_caps = init.get("agentCapabilities") or {}
        session_caps = self.agent_caps.get("sessionCapabilities") or {}
        self.capabilities["list"] = "list" in session_caps
        self.capabilities["load"] = bool(self.agent_caps.get("loadSession"))
        method_ids = [str(m.get("id") or "") for m in init.get("authMethods") or []]
        if "openai" in method_ids:
            self.request("authenticate", {"methodId": "openai"}, timeout=30)

        resume_id = str(self.ctx.get("resume_session_id") or "").strip()
        if resume_id and self.capabilities["load"]:
            self.load_session(resume_id)
        else:
            self.new_session(announce=False)
        self.ctx["emit"]("started", self._started_payload())

    def mode_catalog(self):
        """Return the legacy four-mode catalog when ACP modes are supported."""
        if not self.capabilities.get("modes"):
            return []
        return [{"id": m, "label": m, "summary": "", "badge": ""} for m in LEGACY_MODES]

    def _started_payload(self):
        """Describe this session for the UI header."""
        return {
            "harness_id": self.harness_id,
            "protocol": self.protocol,
            "label": PROTOCOL_LABELS[self.protocol],
            "session_id": self.session_id,
            "mode": self.mode,
            "native_mode": self.native_mode,
            "modes": self.mode_catalog(),
            "capabilities": dict(self.capabilities),
        }

    def request(self, method, params, timeout=30):
        """Send a JSON-RPC request and return its result (timeout=None waits forever)."""
        req_id = self._pending.new_id()
        slot = self._pending.register(req_id)
        self._child.write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        if not slot["event"].wait(timeout):
            self._pending.resolve(req_id, None)
            raise RuntimeError("Harness did not answer %s within %ss." % (method, timeout))
        response = slot["record"] or {}
        if response.get("_child_exited"):
            raise RuntimeError(response.get("error") or "Harness exited.")
        if "error" in response:
            err = response.get("error") or {}
            raise RuntimeError(str(err.get("message") or err))
        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def _reply(self, req_id, result=None, error=None):
        """Answer a request the agent sent to us."""
        record = {"jsonrpc": "2.0", "id": req_id}
        if error is not None:
            record["error"] = {"code": -32603, "message": str(error)}
        else:
            record["result"] = result if result is not None else {}
        self._child.write(record)

    def _on_record(self, rec):
        """Route JSON-RPC traffic: responses, agent->client requests, notifications."""
        method = rec.get("method")
        if method is None:
            self._pending.resolve(rec.get("id"), rec)
            return
        if "id" in rec:
            threading.Thread(target=self._handle_agent_request, args=(rec,), daemon=True).start()
            return
        if method == "session/update":
            self._on_update((rec.get("params") or {}).get("update") or {})

    def _handle_agent_request(self, rec):
        """Serve fs reads/writes inside the workspace jail and route permission prompts."""
        req_id = rec.get("id")
        method = rec.get("method")
        params = rec.get("params") or {}
        try:
            if method == "session/request_permission":
                self._ask_permission(req_id, params)
                return
            if method == "fs/read_text_file":
                self._reply(req_id, {"content": self._read_text(params)})
                return
            if method == "fs/write_text_file":
                self._write_text(params)
                self._reply(req_id, {})
                return
            self._reply(req_id, error="Harness IDE does not implement %s." % method)
        except Exception as exc:
            self._reply(req_id, error=exc)

    def _jailed(self, abs_path):
        """Map an absolute path from the agent onto the workspace jail (or raise)."""
        root = Path(self.ctx["workspace_dir"]).expanduser().resolve()
        target = Path(str(abs_path or "")).expanduser().resolve()
        rel = target.relative_to(root)
        return self.ctx["wfs"].resolve_jailed_path(root, rel.as_posix())

    def _read_text(self, params):
        """Return file text, honoring ACP's optional 1-based line and limit."""
        target = self._jailed(params.get("path"))
        text = target.read_text(encoding="utf-8", errors="replace")
        line = params.get("line")
        limit = params.get("limit")
        if line is None and limit is None:
            return text
        lines = text.splitlines(keepends=True)
        start = max(0, int(line or 1) - 1)
        end = start + int(limit) if limit is not None else len(lines)
        return "".join(lines[start:end])

    def _write_text(self, params):
        """Write file text inside the workspace."""
        target = self._jailed(params.get("path"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(params.get("content") or ""), encoding="utf-8")

    def _ask_permission(self, req_id, params):
        """Show a permission card; the person's choice is sent back in answer()."""
        tool_call = params.get("toolCall") or {}
        options = []
        for opt in params.get("options") or []:
            options.append(str(opt.get("name") or opt.get("optionId") or ""))
        question_id = "perm_%s" % req_id
        self._permission_requests[question_id] = {
            "rpc_id": req_id,
            "options": list(params.get("options") or []),
        }
        title = str(tool_call.get("title") or tool_call.get("kind") or "The harness wants to run a tool.")
        self.ctx["emit"](
            "question",
            {"id": question_id, "title": "Allow: " + title, "options": options, "kind": "permission"},
        )

    def _on_update(self, update):
        """Translate session/update notifications into normalized events."""
        kind = update.get("sessionUpdate")
        emit = self.ctx["emit"]

        if self._replay is not None:
            # session/load replays the stored conversation as updates; collect it.
            if kind in ("user_message_chunk", "agent_message_chunk"):
                role = "user" if kind == "user_message_chunk" else "assistant"
                text = _content_text(update.get("content"))
                if self._replay and self._replay[-1]["role"] == role:
                    self._replay[-1]["text"] += text
                else:
                    self._replay.append({"role": role, "text": text})
            return

        if kind == "agent_message_chunk":
            text = _content_text(update.get("content"))
            if text:
                self._reply_parts.append(text)
                emit("text", {"delta": text})
            return

        if kind == "tool_call":
            emit(
                "step",
                {
                    "id": str(update.get("toolCallId") or ""),
                    "tool": str(update.get("kind") or "tool"),
                    "action": _truncate(update.get("title") or ""),
                    "status": "running",
                },
            )
            return

        if kind == "tool_call_update":
            status = str(update.get("status") or "")
            if status in ("completed", "failed"):
                emit("step_end", {"id": str(update.get("toolCallId") or ""), "ok": status == "completed"})
            return

        if kind == "current_mode_update":
            self.native_mode = str(update.get("currentModeId") or update.get("modeId") or "")
            # Several IDE modes can share one native mode (ask and plan both map to
            # "plan"), so keep the IDE mode when it already maps to what the agent reports.
            if ACP_MODE_MAP.get(self.mode) != self.native_mode:
                self.mode = ACP_NATIVE_TO_IDE.get(self.native_mode, self.mode)
            emit("mode", {"mode": self.mode, "native_mode": self.native_mode})
            return

        if kind == "plan":
            emit("harness", {"event": {"type": "acp_plan", "entries": update.get("entries") or []}})

    def _on_exit(self, code, stderr_tail):
        """Fail outstanding requests, free the gateway, and tell the hub the session is gone."""
        self._pending.fail_all("Harness exited with code %s. %s" % (code, stderr_tail))
        # The gateway lives exactly as long as the agent; an unexpected
        # exit would otherwise leave it listening until the IDE shuts down.
        self._stop_gateway()
        if not self._closing:
            self.ctx["emit"]("closed", {"reason": "Harness exited with code %s. %s" % (code, stderr_tail)})

    def _adopt_session(self, result):
        """Record the session id and native modes from session/new or session/load."""
        if result.get("sessionId"):
            self.session_id = str(result["sessionId"])
        modes = result.get("modes") or {}
        native_modes = [str(m.get("id") or "") for m in modes.get("availableModes") or []]
        self.native_mode = str(modes.get("currentModeId") or "")
        self.capabilities["modes"] = all(ACP_MODE_MAP[m] in native_modes for m in LEGACY_MODES)

    def _apply_ide_mode(self):
        """Push the IDE's mode into the agent when the agent offers the mapped modes."""
        if not self.capabilities["modes"]:
            return
        native = ACP_MODE_MAP[self.mode]
        if native != self.native_mode:
            self.request("session/set_mode", {"sessionId": self.session_id, "modeId": native})
            self.native_mode = native

    def new_session(self, announce=True):
        """Open a fresh ACP session in the workspace."""
        result = self.request(
            "session/new",
            {"cwd": str(self.ctx["workspace_dir"]), "mcpServers": []},
            timeout=60,
        )
        self._adopt_session(result)
        self._apply_ide_mode()
        if announce:
            self.ctx["emit"]("started", self._started_payload())
        self.ctx["emit"]("history", {"messages": []})

    def load_session(self, session_id):
        """Load a saved session; the agent replays it as updates, which become history."""
        if not self.capabilities["load"]:
            raise RuntimeError("%s cannot load saved sessions." % self.harness_id)
        self._replay = []
        try:
            result = self.request(
                "session/load",
                {"sessionId": str(session_id), "cwd": str(self.ctx["workspace_dir"]), "mcpServers": []},
                timeout=120,
            )
        finally:
            replay = self._replay or []
            self._replay = None
        self.session_id = str(session_id)
        self._adopt_session(result)
        self._apply_ide_mode()
        self.ctx["emit"]("started", self._started_payload())
        self.ctx["emit"]("history", {"messages": [m for m in replay if m["text"].strip()]})

    def list_sessions(self):
        """Return the agent's saved sessions for this workspace."""
        if not self.capabilities["list"]:
            return []
        result = self.request("session/list", {"cwd": str(self.ctx["workspace_dir"])})
        sessions = []
        for item in result.get("sessions") or []:
            sessions.append(
                {
                    "session_id": str(item.get("sessionId") or ""),
                    "title": str(item.get("title") or ""),
                    "updated_at": item.get("updatedAt") or "",
                    "turns": 0,
                }
            )
        return sessions

    def send(self, text, running=False):
        """Run one session/prompt in the background; settle when it returns."""
        if running:
            raise RuntimeError("%s handles one message at a time. Wait or stop first." % self.harness_id)
        self._reply_parts = []
        self.ctx["emit"]("user", {"text": text})
        threading.Thread(target=self._prompt_worker, args=(text,), daemon=True).start()

    def _prompt_worker(self, text):
        """Block on session/prompt (no timeout: the turn ends when the agent says so)."""
        error = ""
        stop_reason = ""
        try:
            result = self.request(
                "session/prompt",
                {"sessionId": self.session_id, "prompt": [{"type": "text", "text": text}]},
                timeout=None,
            )
            stop_reason = str(result.get("stopReason") or "")
        except Exception as exc:
            error = str(exc)
        self._permission_requests.clear()
        self.ctx["emit"](
            "settled",
            {
                "reply": "".join(self._reply_parts).strip(),
                "suspended": False,
                "aborted": stop_reason == "cancelled",
                "error": error,
                "changed_files": None,
            },
        )

    def stop(self):
        """session/cancel is a notification; the pending prompt returns "cancelled"."""
        self._child.write({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.session_id}})
        for question_id in list(self._permission_requests):
            self.answer(question_id, None)

    def answer(self, request_id, value):
        """Answer a permission card by option name or optionId (None cancels)."""
        pending = self._permission_requests.pop(str(request_id), None)
        if pending is None:
            raise RuntimeError("No permission request %s is waiting." % request_id)
        if value is None:
            self._reply(pending["rpc_id"], {"outcome": {"outcome": "cancelled"}})
            return
        chosen = ""
        for opt in pending["options"]:
            if str(value) in (str(opt.get("optionId")), str(opt.get("name"))):
                chosen = str(opt.get("optionId"))
                break
        if not chosen:
            raise RuntimeError("Unknown permission option: %s" % value)
        self._reply(pending["rpc_id"], {"outcome": {"outcome": "selected", "optionId": chosen}})

    def set_mode(self, mode):
        """Map the IDE mode onto the agent's native permission mode."""
        if not self.capabilities["modes"]:
            raise RuntimeError("%s does not expose matching modes." % self.harness_id)
        self.mode = normalize_mode(mode)
        self._apply_ide_mode()
        self.ctx["emit"]("mode", {"mode": self.mode, "native_mode": self.native_mode})
        return self.mode

    def close(self):
        """Shut the agent down and stop the gateway."""
        self._closing = True
        if self._child is not None:
            self._child.close()
        self._stop_gateway()

    def _stop_gateway(self):
        """Stop the live telemetry gateway once; safe to call from close and exit."""
        gw = self._gw
        self._gw = None
        if gw is not None:
            try:
                gw.stop()
            except Exception:
                pass


class TaskDriver:
    """One one-shot harness invocation per message, with no memory between messages.

    Deliberately honest: it forwards only the text typed for this message, and the
    UI labels the session "Task only".
    """

    def __init__(self, ctx):
        """Store context; there is no long-lived process."""
        self.ctx = ctx
        self.harness_id = ctx["harness_id"]
        self.protocol = "task"
        self.session_id = "task-" + uuid.uuid4().hex[:8]
        self.mode = "agent"
        self.native_mode = ""
        self._run_state = None
        self.capabilities = {
            "sessions": False,
            "list": False,
            "load": False,
            "modes": False,
            "questions": False,
            "queue": False,
        }

    def start(self):
        """Validate the harness and target, then announce."""
        catalog.resolve_target_spec(
            endpoint_id=self.ctx["endpoint_id"],
            model_id=self.ctx["model_id"],
            target=None,
        )
        if not catalog.resolve_harness_executable(self.harness_id, user_cfg=self.ctx["user_cfg"]):
            raise RuntimeError("Harness %s is not installed on this Mac." % self.harness_id)
        self.ctx["emit"](
            "started",
            {
                "harness_id": self.harness_id,
                "protocol": self.protocol,
                "label": PROTOCOL_LABELS[self.protocol],
                "session_id": self.session_id,
                "mode": self.mode,
                "native_mode": "",
                "modes": [],
                "capabilities": dict(self.capabilities),
            },
        )

    def send(self, text, running=False):
        """Start one task in the background."""
        if running:
            raise RuntimeError("A task is already running. Wait or stop first.")
        self._run_state = {"run_id": "task_" + uuid.uuid4().hex[:10], "cancel_requested": False, "proc": None}
        self.ctx["emit"]("user", {"text": text})
        threading.Thread(target=self._worker, args=(text, self._run_state), daemon=True).start()

    def _worker(self, text, run_state):
        """Run the harness once and settle with its final reply."""
        step_ids = []

        def _on_step(step):
            step_id = "s%d" % (len(step_ids) + 1)
            step_ids.append(step_id)
            self.ctx["emit"](
                "step",
                {"id": step_id, "tool": step.get("tool") or "tool", "action": step.get("action") or "", "status": "running"},
            )
            self.ctx["emit"]("step_end", {"id": step_id, "ok": bool(step.get("ok", True))})

        result = task_runner.run_task_once(
            harness_id=self.harness_id,
            workspace_dir=str(self.ctx["workspace_dir"]),
            prompt_text=text,
            endpoint_id=self.ctx["endpoint_id"],
            model_id=self.ctx["model_id"],
            event_bus=self.ctx["event_bus"],
            run_state=run_state,
            user_cfg=self.ctx.get("user_cfg") or {},
            target=None,
            on_step=_on_step,
        )
        self.ctx["emit"](
            "settled",
            {
                "reply": result["reply"],
                "suspended": False,
                "aborted": result["cancelled"],
                "error": result["error"],
                "changed_files": None,
            },
        )

    def stop(self):
        """Kill the running task's process group."""
        if self._run_state is None:
            return
        self._run_state["cancel_requested"] = True
        task_runner.kill_process_group(self._run_state.get("proc"))

    def answer(self, request_id, value):
        """Task-only harnesses cannot ask questions."""
        raise RuntimeError("Task-only harnesses cannot receive answers.")

    def mode_catalog(self):
        """Task-only harnesses have no modes."""
        return []

    def set_mode(self, mode):
        """Task-only harnesses have no modes."""
        raise RuntimeError("Task-only harnesses have no modes.")

    def list_sessions(self):
        """Task-only harnesses keep no sessions."""
        return []

    def load_session(self, session_id):
        """Task-only harnesses keep no sessions."""
        raise RuntimeError("Task-only harnesses keep no sessions.")

    def new_session(self):
        """Nothing to reset beyond the display transcript."""
        self.session_id = "task-" + uuid.uuid4().hex[:8]
        self.ctx["emit"]("history", {"messages": []})

    def close(self):
        """Stop any running task."""
        self.stop()


DRIVERS = {"jsonl_hotfix": HotfixDriver, "jsonl": JsonlDriver, "acp": AcpDriver, "task": TaskDriver}


class SessionHub:
    """Owns the one active harness session for the open workspace.

    Responsibilities, and nothing more: pick the driver for a harness, start and stop
    it, take a workspace checkpoint before each message (so any turn can be undone),
    fold normalized events into a display transcript, and publish them on the bus.
    """

    def __init__(self, event_bus, workspace_fs_module):
        """Create an idle hub bound to the IDE's EventBus and workspace_fs module."""
        self._bus = event_bus
        self._wfs = workspace_fs_module
        self._lock = threading.RLock()
        self.driver = None
        self.config = {}
        self._arena_slots = {}
        self._reset_display()

    def _reset_display(self):
        """Clear the display cache (not the harness's memory)."""
        self.messages = []
        self.running = False
        self.question = None
        self._live = None
        self._pending_checkpoints = []
        self._before_dirty = set()
        self.info = {}

    # Event folding.

    def _emit(self, kind, data):
        """Fold one normalized event into the display state and publish it."""
        data = dict(data or {})
        with self._lock:
            if kind == "started":
                self.info = dict(data)
            elif kind == "history":
                self.messages = list(data.get("messages") or [])
                self._live = None
            elif kind == "user":
                checkpoint_id = self._pending_checkpoints.pop(0) if self._pending_checkpoints else ""
                data["checkpoint_id"] = checkpoint_id
                self.messages.append({"role": "user", "text": data.get("text") or "", "checkpoint_id": checkpoint_id})
                self._live = {
                    "role": "assistant",
                    "text": "",
                    "thought": "",
                    "steps": [],
                    "live": True,
                    "started_at": data.get("ts") or 0,
                }
                self.running = True
            elif kind == "text":
                if self._live is not None:
                    self._live["text"] += data.get("delta") or ""
            elif kind == "thought":
                if self._live is not None:
                    self._live["thought"] = (self._live.get("thought") or "") + (data.get("delta") or "")
            elif kind == "step":
                if self._live is not None:
                    self._live["steps"].append(dict(data))
            elif kind == "step_end":
                if self._live is not None:
                    for step in self._live["steps"]:
                        if step.get("id") == data.get("id"):
                            step["status"] = "ok" if data.get("ok") else "error"
                            step["ok"] = bool(data.get("ok"))
                            step["is_error"] = bool(data.get("is_error")) or not data.get("ok")
                            if data.get("tool"):
                                step["tool"] = data.get("tool")
                            if data.get("result"):
                                step["result"] = data.get("result")
            elif kind == "plan":
                if self._live is not None:
                    self._live["plan"] = dict(data)
            elif kind == "question":
                self.question = dict(data)
            elif kind == "mode":
                self.info["mode"] = data.get("mode")
                self.info["native_mode"] = data.get("native_mode")
            elif kind == "settled":
                if data.get("changed_files") is None:
                    data["changed_files"] = self._changed_since_send()
                live = self._live or {"steps": [], "text": ""}
                reply = str(data.get("reply") or "").strip() or live["text"].strip()
                if not reply and data.get("error"):
                    reply = "Harness error: " + data["error"]
                data["reply"] = reply
                failure = classify_turn_failure(reply=reply, error=data.get("error") or "")
                if failure:
                    data["failure"] = failure
                self.messages.append(
                    {
                        "role": "assistant",
                        "text": reply,
                        "steps": live["steps"],
                        "thought": live.get("thought") or "",
                        "suspended": bool(data.get("suspended")),
                        "aborted": bool(data.get("aborted")),
                        "error": data.get("error") or "",
                        "failure": failure,
                        "changed_files": list(data.get("changed_files") or []),
                        "plan": live.get("plan"),
                        "started_at": live.get("started_at") or 0,
                    }
                )
                self._live = None
                self.running = bool(self._pending_checkpoints)
                if not data.get("suspended"):
                    self.question = None
            elif kind == "closed":
                self.running = False
                self.question = None
                self._live = None
        self._bus.publish("session_" + kind, data)

    def _changed_since_send(self):
        """Files dirty now that were not dirty before the message (for drivers that do not report)."""
        try:
            status = self._wfs.get_git_status(self.config.get("workspace_dir"))
        except Exception:
            return []
        now = [item["path"] for item in status.get("files") or []]
        return [path for path in now if path not in self._before_dirty]

    # Lifecycle.

    def start(self, workspace_dir, harness_id, endpoint_id, model_id, mode=None, resume_session_id=None):
        """Close any current session and start harness_id fresh (or resumed)."""
        self.close(reason="switch")
        protocol = harness_protocol(harness_id)
        user_cfg = vault_bridge.merge_user_config()
        default_mode = "coder" if str(harness_id) == "hotfix" else "agent"
        config = {
            "workspace_dir": str(Path(workspace_dir).expanduser().resolve()),
            "harness_id": str(harness_id),
            "endpoint_id": str(endpoint_id),
            "model_id": str(model_id),
            "mode": str(mode or default_mode),
            "protocol": protocol,
        }
        ctx = dict(config)
        ctx.update(
            {
                "user_cfg": user_cfg,
                "event_bus": self._bus,
                "wfs": self._wfs,
                "emit": self._emit,
                "resume_session_id": resume_session_id,
            }
        )
        driver_cls = DRIVERS.get(protocol)
        if driver_cls is None:
            raise ValueError('No driver for protocol %s' % protocol)
        driver = driver_cls(ctx)
        config["mode"] = driver.mode
        with self._lock:
            self._reset_display()
            self.config = config
            self.driver = driver
        try:
            driver.start()
        except Exception:
            with self._lock:
                self.driver = None
            driver.close()
            raise
        return self.snapshot()

    def ensure(self, workspace_dir, harness_id, endpoint_id, model_id, mode=None):
        """Start a session unless one already matches this workspace, harness, and model."""
        wanted = {
            "workspace_dir": str(Path(workspace_dir).expanduser().resolve()),
            "harness_id": str(harness_id),
            "endpoint_id": str(endpoint_id),
            "model_id": str(model_id),
        }
        current = {key: self.config.get(key) for key in wanted}
        if self.driver is not None and current == wanted:
            return self.snapshot()
        return self.start(mode=mode, **wanted)

    def _require(self):
        """Return the active driver or raise a friendly error."""
        if self.driver is None:
            raise RuntimeError("No harness session is running. Pick a harness and send a message.")
        return self.driver

    def send(self, text, pinned_files=None):
        """Checkpoint the workspace, then forward the message verbatim."""
        driver = self._require()
        clean = str(text or "").strip()
        if not clean:
            raise ValueError("Message cannot be empty.")
        pins = [str(p).strip() for p in (pinned_files or []) if str(p).strip()]
        if pins:
            # Pins are something the person chose to say, so they are sent visibly as
            # part of the message rather than smuggled into a hidden preamble.
            clean = "(Pinned files: %s)\n\n%s" % (", ".join(pins), clean)
        ws = self.config["workspace_dir"]
        checkpoint_id = self._wfs.create_checkpoint(ws, label="turn")
        if checkpoint_id:
            self._wfs.record_checkpoint(ws, checkpoint_id, label="turn")
        with self._lock:
            was_running = self.running
            if not was_running:
                try:
                    status = self._wfs.get_git_status(ws)
                    self._before_dirty = {item["path"] for item in status.get("files") or []}
                except Exception:
                    self._before_dirty = set()
            self._pending_checkpoints.append(checkpoint_id)
        try:
            driver.send(clean, running=was_running)
        except Exception:
            with self._lock:
                if checkpoint_id in self._pending_checkpoints:
                    self._pending_checkpoints.remove(checkpoint_id)
            raise
        return {"ok": True, "queued": was_running, "checkpoint_id": checkpoint_id}

    def stop(self):
        """Ask the harness to abort the running turn."""
        self._require().stop()
        return {"ok": True}

    def answer(self, request_id, value):
        """Send the person's answer to a harness question or permission card."""
        self._require().answer(request_id, value)
        with self._lock:
            if self.question and str(self.question.get("id")) == str(request_id):
                self.question = None
        self._bus.publish("session_answered", {"id": str(request_id)})
        return {"ok": True}

    def set_mode(self, mode):
        """Ask the harness to change mode."""
        driver = self._require()
        allowed = [m["id"] for m in driver.mode_catalog()]
        new_mode = driver.set_mode(normalize_mode(mode, allowed_ids=allowed or None))
        with self._lock:
            self.config["mode"] = new_mode
            self.info["mode"] = new_mode
        return {"ok": True, "mode": new_mode}

    def list_sessions(self):
        """List the harness's saved sessions for the workspace."""
        if self.driver is None:
            return []
        return self.driver.list_sessions()

    def load_session(self, session_id):
        """Resume a saved harness session."""
        self._require().load_session(session_id)
        return self.snapshot()

    def new_session(self):
        """Start a fresh conversation inside the same harness process."""
        self._require().new_session()
        return self.snapshot()

    def close(self, reason="closed"):
        """Stop the harness process, if any."""
        with self._lock:
            driver = self.driver
            self.driver = None
        if driver is not None:
            try:
                driver.close()
            except Exception:
                pass
            self._bus.publish("session_closed", {"reason": reason})

    def snapshot(self):
        """Return everything the UI needs to render the chat after a reload."""
        with self._lock:
            messages = list(self.messages)
            if self._live is not None:
                messages.append(dict(self._live))
            return {
                "active": self.driver is not None,
                "config": dict(self.config),
                "info": dict(self.info),
                "running": self.running,
                "question": dict(self.question) if self.question else None,
                "messages": messages,
                "arena_slots": list(self._arena_slots.keys()),
            }

    def arena_hub(self, slot_id):
        """Return (and lazily create) an isolated SessionHub for an Arena scratch slot."""
        key = str(slot_id or "").strip()
        if not key:
            raise ValueError("slot_id is required.")
        if key not in self._arena_slots:
            self._arena_slots[key] = SessionHub(self._bus, self._wfs)
        return self._arena_slots[key]

    def close_arena_slot(self, slot_id):
        hub = self._arena_slots.pop(str(slot_id or ""), None)
        if hub is not None:
            hub.close(reason="arena_discarded")
        return {"ok": True}