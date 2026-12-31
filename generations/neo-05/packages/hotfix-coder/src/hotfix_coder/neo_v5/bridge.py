"""Thread-safe bridge translating ``SessionEngine`` events into Neo V5 UI event dicts."""

import threading
import time

from hotfix_coder.repl import short_args
from hotfix_coder.rich_repl import edit_diff_lines

HIDDEN_TOOLS = frozenset({"_noop"})
SHELL_TOOLS = frozenset({"bash", "shell", "run_command"})


def _first_line(text, limit=140):
    """Return the first non-empty line of ``text``, truncated to ``limit`` chars."""
    for raw in str(text or "").splitlines():
        clean = raw.strip()
        if clean:
            return clean[:limit]
    return ""


def _lang_from_path(path):
    """Infer a syntax language tag from a file path."""
    ext = str(path or "").rsplit(".", 1)[-1].lower() if "." in str(path or "") else ""
    mapping = {
        "py": "python",
        "js": "javascript",
        "ts": "typescript",
        "tsx": "tsx",
        "json": "json",
        "md": "markdown",
        "sh": "bash",
        "tcss": "css",
        "css": "css",
        "html": "html",
    }
    return mapping.get(ext, ext or "text")


class EngineBridge:
    """Subscribe to ``SessionEngine`` and forward normalized UI dicts to the app thread.

    ``message_update`` text and thinking deltas are buffered off-thread behind a lock
    and drained on a 30ms UI timer so fast token streams never flood Textual's message
    queue. All other events are handed whole to ``app.call_from_thread``.
    """

    def __init__(self, engine, app):
        self._engine = engine
        self._app = app
        self._app_thread = threading.get_ident()
        self._lock = threading.Lock()
        self._text_buf = ""
        self._think_buf = ""
        self._tool_args = {}
        self._agent_costs = {}
        self._seen_runs = set()
        self._turn_started = 0.0
        self._turn_files = {}
        self._listener_attached = False

    def attach(self):
        """Register the engine listener on mount."""
        if self._engine is not None and not self._listener_attached:
            self._engine.add_listener(self._on_engine_event)
            self._listener_attached = True

    def detach(self):
        """Remove the engine listener on unmount."""
        if self._engine is not None and self._listener_attached:
            try:
                self._engine.remove_listener(self._on_engine_event)
            except Exception:
                pass
            self._listener_attached = False

    def drain(self):
        """Flush buffered text and thinking deltas on the app thread."""
        with self._lock:
            think_chunk = self._think_buf
            text_chunk = self._text_buf
            self._think_buf = ""
            self._text_buf = ""
        if think_chunk:
            self._emit_ui({"type": "thinking_delta", "delta": think_chunk})
        if text_chunk:
            self._emit_ui({"type": "prose_delta", "delta": text_chunk})

    def _on_engine_event(self, event):
        """Engine callback invoked on whichever thread produced ``event``."""
        if not isinstance(event, dict):
            return
        if event.get("type") == "message_update":
            if int(event.get("hop") or 0) == 0:
                channel = str(event.get("channel") or "text")
                delta = str(event.get("delta") or "")
                if delta:
                    with self._lock:
                        if channel == "thinking":
                            self._think_buf += delta
                        else:
                            self._text_buf += delta
            return

        if threading.get_ident() == self._app_thread:
            self._handle_engine_event(event)
            return
        try:
            self._app.call_from_thread(self._handle_engine_event, event)
        except RuntimeError:
            pass

    def _emit_ui(self, ui_event):
        """Deliver one normalized UI event dict to ``app._on_ui_event``."""
        try:
            self._app._on_ui_event(ui_event)
        except Exception as exc:
            self._app._log("bridge_err", "%s: %s" % (ui_event.get("type"), exc))

    def _flush_buffers(self):
        """Drain any pending prose/thinking deltas before a structural event."""
        self.drain()

    def _handle_engine_event(self, event):
        """Translate one engine event on the app thread."""
        etype = str(event.get("type") or "")
        hop = int(event.get("hop") or 0)

        if etype == "hotfix_user_message":
            self._tool_args.clear()
            self._agent_costs.clear()
            self._seen_runs.clear()
            self._turn_files.clear()
            self._turn_started = time.monotonic()
            self._emit_ui(
                {
                    "type": "user_message",
                    "text": str(event.get("text") or ""),
                    "stamp": str(event.get("local_time") or ""),
                }
            )
            return

        if etype == "tool_execution_start":
            self._on_tool_start(event, hop)
            return

        if etype == "tool_execution_end":
            self._on_tool_end(event, hop)
            return

        if etype in ("hotfix_delegation_node", "tfc_delegation_node"):
            self._on_delegation(event)
            return

        if etype in ("hotfix_mmu_telemetry", "tfc_mmu_telemetry"):
            aid = str(event.get("agent_id") or ("hop-%d" % hop))
            self._agent_costs[aid] = float(event.get("cost_usd") or 0.0)
            if hop == 0:
                used = int(event.get("prompt_tokens") or event.get("prompt_tokens_est") or 0)
                cap = int(event.get("cap_tokens") or 0)
                turn_cost = sum(self._agent_costs.values())
                self._emit_ui(
                    {
                        "type": "usage",
                        "context_used": used,
                        "context_limit": cap,
                        "turn_cost": turn_cost,
                    }
                )
            return

        if etype == "extension_ui_request":
            self._flush_buffers()
            self._emit_ui(
                {
                    "type": "question",
                    "request_id": event.get("request_id"),
                    "prompt": str(event.get("title") or event.get("prompt") or "Question"),
                    "options": list(event.get("options") or []),
                    "is_plan": bool(event.get("is_plan")),
                    "decline_text": str(event.get("decline_text") or "Not now. Keep going with what I asked."),
                }
            )
            return

        if etype == "hotfix_turn_result":
            self._flush_buffers()
            elapsed = int(round(event.get("elapsed_s") or max(0.0, time.monotonic() - self._turn_started)))
            err = str(event.get("error") or "")
            ok = not bool(err) and not bool(event.get("aborted"))
            status = "Stopped" if event.get("aborted") else ("Error" if err else "Done")
            turn_cost = float(event.get("cost_usd") or sum(self._agent_costs.values()))
            self._emit_ui(
                {
                    "type": "turn_end",
                    "status": status,
                    "duration": elapsed,
                    "turn_cost": turn_cost,
                    "trace_id": str(event.get("trace_id") or event.get("run_id") or ""),
                    "ok": ok,
                    "reply": str(event.get("reply") or ""),
                    "error": err,
                }
            )
            return

        if etype in (
            "hotfix_plan",
            "hotfix_decision",
            "mode_changed",
            "model_changed",
            "thinking_level_changed",
            "theme_changed",
            "harness_switch",
            "workspace_changed",
            "session_changed",
        ):
            self._emit_ui(dict(event))

    def _on_tool_start(self, event, hop):
        """Handle ``tool_execution_start`` and track args for ``tool_execution_end``."""
        name = str(event.get("toolName") or "tool")
        args = event.get("args")
        aid = str(event.get("agent_id") or "")
        tcid = str(event.get("toolCallId") or "")
        self._tool_args[(aid, tcid)] = (name, args)
        if hop == 0:
            self._flush_buffers()
            self._emit_ui({"type": "prose_end"})
        if name in HIDDEN_TOOLS:
            return
        detail = short_args(args)
        if hop > 0 and aid:
            self._emit_ui({"type": "lane_step", "id": aid, "text": "%s %s" % (name, detail)})
            return
        if name not in ("edit", "write"):
            self._emit_ui(
                {
                    "type": "tool_start",
                    "id": tcid or ("%s-%d" % (name, len(self._tool_args))),
                    "name": name,
                    "detail": detail,
                }
            )

    def _on_tool_end(self, event, hop):
        """Handle ``tool_execution_end`` including diff cards, write cards, and errors."""
        aid = str(event.get("agent_id") or "")
        tcid = str(event.get("toolCallId") or "")
        name, args = self._tool_args.pop((aid, tcid), (str(event.get("toolName") or "tool"), None))
        if args is None:
            args = event.get("args")
        if name in HIDDEN_TOOLS:
            return
        result = str(event.get("result") or "")
        path = short_args(args)
        if event.get("isError"):
            failed = _first_line(result)
            if hop > 0 and aid:
                self._emit_ui({"type": "lane_step", "id": aid, "text": "FAIL %s: %s" % (name, failed)})
            else:
                self._emit_ui({"type": "tool_error", "name": name, "detail": path, "error": failed})
            return

        if name == "edit":
            diff_lines = list(edit_diff_lines(args))
            added = sum(1 for k, _ in diff_lines if k == "add")
            removed = sum(1 for k, _ in diff_lines if k == "remove")
            did = tcid or ("diff-%s" % path)
            if diff_lines:
                self._emit_ui({"type": "diff_open", "id": did, "path": path, "added": added, "removed": removed})
                for kind, text in diff_lines:
                    prefix = "+" if kind == "add" else ("-" if kind == "remove" else " ")
                    self._emit_ui({"type": "diff_line", "id": did, "line": prefix + text if not text.startswith(("+", "-", "@")) else text})
                self._emit_ui({"type": "diff_end", "id": did})
            self._emit_ui({"type": "file_changed", "path": path, "added": added, "removed": removed})
            return

        if name == "write" and isinstance(args, dict):
            content = str(args.get("content") or "")
            lines = content.splitlines()
            if content:
                cid = tcid or ("code-%s" % path)
                self._emit_ui({"type": "code_open", "id": cid, "lang": _lang_from_path(path), "title": path})
                self._emit_ui({"type": "code_delta", "id": cid, "delta": "\n".join(lines[:40])})
                self._emit_ui({"type": "code_end", "id": cid})
            self._emit_ui({"type": "file_changed", "path": path, "added": len(lines), "removed": 0})
            return

        if hop == 0 and name not in ("edit", "write"):
            self._emit_ui({"type": "tool_end", "id": tcid, "name": name, "summary": _first_line(result, 80)})

    def _on_delegation(self, event):
        """Translate ``hotfix_delegation_node`` into nested ``lane_open`` / ``lane_close``."""
        run_id = str(event.get("run_id") or "")
        phase = str(event.get("phase") or "")
        marker = (run_id, phase)
        if marker in self._seen_runs:
            return
        self._seen_runs.add(marker)
        role = str(event.get("role") or "specialist")
        if phase == "started":
            self._flush_buffers()
            contract = event.get("contract") or {}
            label = str(contract.get("objective") or event.get("task_id") or run_id)[:100]
            self._emit_ui(
                {
                    "type": "lane_open",
                    "id": run_id,
                    "role": role,
                    "label": label,
                    "parent": event.get("parent_run_id") or None,
                }
            )
        elif phase == "finished":
            self._emit_ui(
                {
                    "type": "lane_close",
                    "id": run_id,
                    "summary": str(event.get("status") or "done"),
                    "duration": int(round(event.get("seconds") or 0)),
                    "actions": int(event.get("actions") or 0),
                }
            )
