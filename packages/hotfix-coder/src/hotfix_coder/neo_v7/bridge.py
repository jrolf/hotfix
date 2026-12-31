"""Thread-safe bridge translating ``SessionEngine`` events into Neo V7 UI event dicts."""

import threading
import time

from hotfix_coder.neo_v7.kit import write_review_lines
from hotfix_coder.neo_v7.syntax import language_for_path
from hotfix_coder.repl import short_args
from hotfix_coder.rich_repl import edit_diff_lines, interface_tool

# ``suggest_next_steps`` renders as chips under the turn (``hotfix_next_steps``), so its
# tool row would only repeat them.
HIDDEN_TOOLS = frozenset({"_noop", "suggest_next_steps"})
SHELL_TOOLS = frozenset({"bash", "shell", "run_command"})
# Delegation statuses that mean the specialist did not succeed (the lane shows a square,
# not a check). Anything else, including an unknown status, reads as done.
# ``recalled`` comes from a live steer whose side reply stopped the running specialists.
LANE_FAILED_STATUSES = frozenset({"failed", "error", "aborted", "stopped", "timeout", "cancelled", "recalled"})


def _first_line(text, limit=140):
    """Return the first non-empty line of ``text``, truncated to ``limit`` chars."""
    for raw in str(text or "").splitlines():
        clean = raw.strip()
        if clean:
            return clean[:limit]
    return ""


class EngineBridge:
    """Subscribe to ``SessionEngine`` and forward normalized UI dicts to the app thread.

    ``message_update`` text and thinking deltas are buffered off-thread behind a lock
    and drained on a 30ms UI timer so fast token streams never flood Textual's message
    queue. That timer sleeps while the buffer is empty: the delta that makes the buffer
    non-empty calls ``app.wake_drain`` once. All other events are handed whole to ``app.call_from_thread``.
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
        """Flush buffered deltas on the app thread; return False when there were none."""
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
        return bool(order)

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
                    was_empty = not self._msg_order
                    if key not in self._msg_buf:
                        self._msg_order.append(key)
                        self._msg_buf[key] = delta
                    else:
                        self._msg_buf[key] += delta
                # Outside the lock, and only on the empty to non-empty edge, so a
                # fast stream costs one wake-up rather than one per token.
                wake = getattr(self._app, "wake_drain", None)
                if was_empty and callable(wake):
                    try:
                        wake()
                    except RuntimeError:
                        # The app's event loop already closed; nothing left to paint.
                        pass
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
            from hotfix_coder.environment_notice import strip_environment_notice

            self._emit_ui(
                {
                    "type": "user_message",
                    "text": strip_environment_notice(str(event.get("text") or "")),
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
                    "request_id": event.get("request_id") or event.get("id"),
                    "prompt": str(event.get("title") or event.get("prompt") or "Question"),
                    "options": list(event.get("options") or []),
                    "choices": list(event.get("choices") or []),
                    "kind": str(event.get("kind") or "question"),
                    "secret_name": str(event.get("secret_name") or ""),
                    "is_plan": bool(event.get("is_plan") or event.get("kind") == "plan_approval"),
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
            turn_known = event.get("turn_cost_known")
            session_known = event.get("session_cost_known")
            self._emit_ui(
                {
                    "type": "turn_end",
                    "status": status,
                    "duration": elapsed,
                    "turn_cost": turn_cost,
                    "turn_cost_known": True if turn_known is None else bool(turn_known),
                    "session_cost_known": True if session_known is None else bool(session_known),
                    "trace_id": str(event.get("event_id") or event.get("trace_id") or event.get("run_id") or ""),
                    "ok": ok,
                    "reply": str(event.get("reply") or ""),
                    "error": err,
                    "suspended": bool(event.get("suspended")),
                }
            )
            return

        if etype == "hotfix_artifact":
            self._on_artifact(event)
            return

        if etype in (
            "hotfix_plan",
            "hotfix_decision",
            "hotfix_verifier_gate",
            "hotfix_next_steps",
            "hotfix_notice",
            "hotfix_wake",
            "hotfix_launch_offer",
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
        name, args = interface_tool(str(event.get("toolName") or "tool"), event.get("args"))
        aid = str(event.get("agent_id") or "")
        tcid = str(event.get("toolCallId") or "")
        self._tool_args[(aid, tcid)] = (name, args)
        if hop == 0:
            self._flush_buffers()
            self._emit_ui({"type": "prose_end"})
        if name in HIDDEN_TOOLS:
            return
        if name in ("delegate_task", "delegate") and hop == 0:
            # The delegation itself is drawn as lanes (grouped when parallel), so the raw
            # tool row with its contract XML is replaced by a structural event.
            args_d = args if isinstance(args, dict) else {}
            assignments = args_d.get("assignments")
            count = len(assignments) if isinstance(assignments, list) else 1
            self._emit_ui(
                {
                    "type": "delegation_open",
                    "id": tcid or "delegation-%d" % len(self._tool_args),
                    "concurrency": str(args_d.get("concurrency") or "auto"),
                    "count": count,
                }
            )
            return
        detail = short_args(args)
        if hop > 0 and aid:
            self._emit_ui(
                {
                    "type": "lane_step",
                    "id": aid,
                    "text": "%s %s" % (name, detail),
                    "toolCallId": tcid,
                    "toolName": name,
                }
            )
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

    def _on_artifact(self, event):
        """Forward a contract card, or a spill the chat will attach to its command.

        Observation records have a path and a line count, and no title or body.
        Drawing them as cards left only the path on screen. The chat now hangs
        that spill on the lane step or tool row that produced it.
        """
        kind = str(event.get("kind") or "")
        artifact_id = str(event.get("artifact_id") or "")
        if kind == "observation" or artifact_id.startswith("obs_"):
            self._flush_buffers()
            self._emit_ui(
                {
                    "type": "observation_spill",
                    "agent_id": str(event.get("agent_id") or ""),
                    "toolCallId": str(event.get("toolCallId") or ""),
                    "toolName": str(event.get("toolName") or ""),
                    "line_count": event.get("line_count") or 0,
                    "path": str(event.get("path") or ""),
                    "artifact_id": artifact_id,
                    "source": str(event.get("source") or ""),
                    "summary": str(event.get("summary") or ""),
                    "kind": kind or "observation",
                }
            )
            return
        self._emit_ui(dict(event))

    def _on_tool_end(self, event, hop):
        """Handle ``tool_execution_end`` including diff cards, write cards, and errors."""
        aid = str(event.get("agent_id") or "")
        tcid = str(event.get("toolCallId") or "")
        name, args = self._tool_args.pop((aid, tcid), (str(event.get("toolName") or "tool"), None))
        if args is None:
            args = event.get("args")
        if name in HIDDEN_TOOLS:
            return
        if name in ("delegate_task", "delegate") and hop == 0:
            self._emit_ui({"type": "delegation_close", "id": tcid})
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
                # (``syntax.diff_content``).
                for _kind, text in diff_lines:
                    self._emit_ui({"type": "diff_line", "id": did, "line": text})
                self._emit_ui({"type": "diff_end", "id": did})
            self._emit_ui(
                {
                    "type": "file_changed",
                    "path": path,
                    "added": added,
                    "removed": removed,
                    "lines": [text for _kind, text in diff_lines],
                    "replaced": False,
                }
            )
            return

        if name == "write" and isinstance(args, dict):
            content = str(args.get("content") or "")
            lines = content.splitlines()
            if content:
                cid = tcid or ("code-%s" % path)
                self._emit_ui({"type": "code_open", "id": cid, "lang": language_for_path(path), "title": path})
                self._emit_ui({"type": "code_delta", "id": cid, "delta": "\n".join(lines[:40])})
                self._emit_ui({"type": "code_end", "id": cid})
            self._emit_ui(
                {
                    "type": "file_changed",
                    "path": path,
                    "added": len(lines),
                    "removed": 0,
                    "lines": write_review_lines(content),
                    "replaced": True,
                }
            )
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
        if phase in ("queued", "pending"):
            self._flush_buffers()
            contract = event.get("contract") or {}
            label = str(contract.get("objective") or event.get("task_id") or run_id)[:2000]
            self._emit_ui(
                {
                    "type": "lane_open",
                    "id": run_id,
                    "role": role,
                    "label": label,
                    "parent": event.get("parent_run_id") or None,
                    "status": "pending",
                }
            )
        elif phase == "started":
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
