"""Thread-safe bridge translating ``SessionEngine`` events into Neo V7 UI event dicts."""

import threading
import time

from hotfix_coder.repl import short_args
from hotfix_coder.rich_repl import edit_diff_lines

# ``suggest_next_steps`` renders as chips under the turn (``hotfix_next_steps``), so its
# tool row would only repeat them.
HIDDEN_TOOLS = frozenset({"_noop", "suggest_next_steps"})
SHELL_TOOLS = frozenset({"bash", "shell", "run_command"})
# Delegation statuses that mean the specialist did not succeed (the lane shows a square,
# not a check). Anything else, including an unknown status, reads as done.
# ``recalled`` comes from a live steer whose side reply stopped the running specialists.
LANE_FAILED_STATUSES = frozenset({"failed", "error", "aborted", "stopped", "timeout", "cancelled", "recalled"})


def lane_note(event):
    """Return the one-line lane step for a V7C specialist event, or ``""`` for other events.

    These are harness interventions inside a running specialist (a reused search, an empty
    handoff asked again, a stop notice, a repeated refusal). They read like tool rows, so
    they stay untranslated the same way tool names and paths do. Example::

        >>> lane_note({"type": "hotfix_search_memo_hit", "tool": "grep", "first_by_role": "scout"})
        'memo hit: grep (already run by scout)'
    """
    etype = str(event.get("type") or "")
    if etype == "hotfix_search_memo_hit":
        return "memo hit: %s (already run by %s)" % (event.get("tool") or "search", event.get("first_by_role") or "a teammate")
    if etype == "hotfix_handoff_reask":
        outcome = "recovered" if event.get("recovered") else "still empty"
        return "empty handoff, asked again: %s" % outcome
    if etype == "hotfix_scout_saturation":
        return "no new paths found, told to return its map"
    if etype == "hotfix_post_green_fuse":
        return "check already passed, told to close"
    if etype == "hotfix_refusal_repeat":
        return "refused again: %s (x%d)" % (event.get("error_code") or "refusal", int(event.get("count") or 2))
    return ""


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
        self._msg_buf = {}
        self._msg_order = []
        self._tool_args = {}
        self._agent_costs = {}
        self._seen_runs = set()
        self._turn_started = 0.0
        self._turn_files = {}
        # Top-level parallel groups the harness opened (``hotfix_parallel_open``) and has
        # not closed yet. Nested fanouts are skipped: their lanes draw inside the parent lane.
        self._open_parallel = set()
        self._listener_attached = False

    # What Neo V7 can draw: ``hotfix_next_steps`` becomes ``NextStepChips``. Declared to the
    # engine on attach so the Strategist only offers chips to a client that shows them.
    CLIENT_CAPABILITIES = ("next_steps",)

    def attach(self):
        """Register the engine listener on mount and declare what this interface can show."""
        if self._engine is not None and not self._listener_attached:
            self._engine.add_listener(self._on_engine_event)
            self._listener_attached = True
            declare = getattr(self._engine, "declare_client_capabilities", None)
            if callable(declare):
                declare(self.CLIENT_CAPABILITIES)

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
            order = list(self._msg_order)
            buf = dict(self._msg_buf)
            self._msg_order.clear()
            self._msg_buf.clear()
        for key in order:
            delta = buf.get(key) or ""
            if not delta:
                continue
            aid, role, hop, channel = key
            if channel == "steer":
                # The strategist's side reply to a live steer streams into the steer
                # card, never into the turn's main prose.
                self._emit_ui({"type": "steer_delta", "delta": delta})
            elif hop == 0 and channel != "thinking":
                self._emit_ui({"type": "prose_delta", "delta": delta})
            elif channel == "thinking":
                self._emit_ui(
                    {
                        "type": "thinking_delta",
                        "agent_id": aid,
                        "role": role,
                        "hop": hop,
                        "delta": delta,
                    }
                )
            else:
                self._emit_ui(
                    {
                        "type": "lane_text",
                        "agent_id": aid,
                        "role": role,
                        "hop": hop,
                        "delta": delta,
                    }
                )

    def _on_engine_event(self, event):
        """Engine callback invoked on whichever thread produced ``event``."""
        if not isinstance(event, dict):
            return
        if event.get("type") == "message_update":
            hop = int(event.get("hop") or 0)
            aid = str(event.get("agent_id") or ("hop-%d" % hop))
            role = str(event.get("role") or ("strategist" if hop == 0 else "specialist"))
            channel = str(event.get("channel") or "text")
            delta = str(event.get("delta") or "")
            if delta:
                key = (aid, role, hop, channel)
                with self._lock:
                    if key not in self._msg_buf:
                        self._msg_order.append(key)
                        self._msg_buf[key] = delta
                    else:
                        self._msg_buf[key] += delta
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

        # Parallel groups follow what the dispatcher actually ran, never the concurrency
        # the model asked for, so a "Parallel" label is always true.
        if etype == "hotfix_parallel_open":
            if not event.get("parent_run_id"):
                group = str(event.get("group") or "")
                self._open_parallel.add(group)
                self._flush_buffers()
                self._emit_ui({"type": "parallel_open", "group": group, "label": ""})
            return

        if etype == "hotfix_parallel_close":
            group = str(event.get("group") or "")
            if group in self._open_parallel:
                self._open_parallel.discard(group)
                self._emit_ui({"type": "parallel_fold", "group": group, "ids": []})
            return

        # Frozen V7 folders still emit hotfix_wave_start. Live language is stage.
        if etype in ("hotfix_stage_start", "hotfix_wave_start"):
            self._flush_buffers()
            self._emit_ui(
                {
                    "type": "stage_start",
                    "stage": int(event.get("stage") or event.get("wave") or 1),
                    "stages": int(event.get("stages") or event.get("waves") or 1),
                    "task_ids": [str(tid) for tid in (event.get("task_ids") or []) if str(tid)],
                }
            )
            return

        note = lane_note(event)
        if note:
            lane_id = str(event.get("run_id") or event.get("agent_id") or "")
            if lane_id:
                self._emit_ui({"type": "lane_step", "id": lane_id, "text": note})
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

        # Live steering: a message sent mid-turn is queued by the engine, applied by the
        # strategist (before its next call, or at once while specialists run), and may
        # get an immediate side reply that can recall the running specialists.
        if etype == "steering_queued":
            self._flush_buffers()
            self._emit_ui({"type": "steer_open", "text": str(event.get("text") or "")})
            return

        if etype == "steering_applied":
            self._emit_ui({"type": "steer_received", "text": str(event.get("text") or "")})
            return

        if etype == "hotfix_steer_reply":
            self._flush_buffers()
            self._emit_ui(
                {
                    "type": "steer_reply_end",
                    "text": str(event.get("text") or ""),
                    "decision": str(event.get("decision") or "continue"),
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
                    "trace_id": str(event.get("event_id") or event.get("trace_id") or event.get("run_id") or ""),
                    "ok": ok,
                    "reply": str(event.get("reply") or ""),
                    "error": err,
                    "suspended": bool(event.get("suspended")),
                }
            )
            return

        if etype in (
            "hotfix_plan",
            "hotfix_decision",
            "hotfix_verifier_gate",
            "hotfix_artifact",
            "hotfix_next_steps",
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
        if name == "delegate_task" and hop == 0:
            # The delegation is drawn as lanes, grouped only when the harness reports a
            # parallel segment (``hotfix_parallel_open``), so the raw row with its contract
            # XML is never shown.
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
        if name == "delegate_task" and hop == 0:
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
                # ``edit_diff_lines`` already prefixes each line ("+ ", "- ", "  ", "..."),
                # and that string is the one diff-line shape every reader accepts
                # (``tokens.diff_line_style``).
                for _kind, text in diff_lines:
                    self._emit_ui({"type": "diff_line", "id": did, "line": text})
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
            # Pass the whole objective; ``LaneCard`` picks its first meaningful line.
            label = str(contract.get("objective") or event.get("task_id") or run_id)[:2000]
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
            status = str(event.get("status") or "done")
            self._emit_ui(
                {
                    "type": "lane_close",
                    "id": run_id,
                    "summary": status,
                    "ok": status.strip().lower() not in LANE_FAILED_STATUSES,
                    "duration": int(round(event.get("seconds") or 0)),
                    "actions": int(event.get("actions") or 0),
                }
            )
