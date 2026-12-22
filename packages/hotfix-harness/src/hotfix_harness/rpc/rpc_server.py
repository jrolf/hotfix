"""JSONL ``stdin``/``stdout`` RPC server implementing Studio Protocol v2 (Layer 1 + Layer 2).

V4b: the server is a thin encoder over ``tfc.conversation.SessionEngine``. The engine owns
turns, the follow-up queue, abort, questions, modes, and durable sessions; this module
only maps engine events to Pi / Studio JSONL records and commands to engine calls.
"""

import json
import os
import sys
import threading

from hotfix_harness import __version__
from hotfix_harness.config import merge_config
from hotfix_harness.conversation import MODES, SessionEngine
from hotfix_harness.llm_factory import THINKING_LEVELS, resolve_model_spec
from hotfix_harness.sovereignty.secrets import scrubbed_subprocess_env
from hotfix_harness.rpc.protocol_v2 import (
    PROTOCOL_V2,
    encode_rpc_line,
    format_pi_assistant_message,
    format_pi_delta_event,
    format_pi_tool_result,
    format_pi_user_message,
    format_session_stats,
)
from hotfix_harness.tools.bash_scoped import _execute_scrubbed_shell


class StudioRPCServer:
    """Bridges one ``SessionEngine`` (and its ``StrategistSession``) to Pi Studio over JSONL.

    ``sessions_dir`` turns on durable sessions (``list_sessions`` / ``load_session``);
    ``run_stdio_rpc_server`` passes ``<HOTFIX_HOME>/sessions``. Tests pass a temp folder.
    """

    def __init__(self, session, out_stream=None, session_name="", sessions_dir=None, engine=None):
        self.session = session
        self.engine = engine or SessionEngine(session, sessions_dir=sessions_dir)
        self.out_stream = out_stream or sys.stdout
        self.session_name = str(session_name or "")
        self._write_lock = threading.Lock()
        self._tool_count = 0

        self.engine.add_listener(self._on_internal_event)

    def _safe_strategist_spec(self):
        """Resolve current strategist model spec, falling back to ``llm_builder`` in unit tests."""
        try:
            return resolve_model_spec(self.session.config, role="strategist")
        except Exception:
            _, spec = self.session.llm_builder(role="strategist")
            return {
                "provider": (spec or {}).get("provider") or self.session.config.get("default_provider", "local"),
                "model": (spec or {}).get("model") or self.session.config.get("default_model", "default"),
                "name": (spec or {}).get("name") or (spec or {}).get("model") or "default",
            }

    def emit(self, record):
        """Thread-safely write one JSONL event/response line to ``out_stream``."""
        line = encode_rpc_line(record)
        with self._write_lock:
            self.out_stream.write(line)
            self.out_stream.flush()

    def respond(self, command, data=None, success=True, error=None):
        """Send a Pi-compatible ``response`` record echoing ``command['id']``."""
        rec = {
            "type": "response",
            "command": command.get("type"),
            "id": command.get("id"),
            "success": bool(success),
        }
        if success:
            rec["data"] = data if data is not None else {}
        else:
            rec["error"] = str(error or "Command failed")
        self.emit(rec)

    def _on_internal_event(self, ev):
        """Map ``StrategistSession`` telemetry onto both Layer 1 Pi and Layer 2 Studio v2 events."""
        if ev.get("_legacy_alias"):
            return
        etype = ev.get("type")

        if etype == "agent_start":
            self.emit({"type": "agent_start"})
            self.emit({"type": "message_start", "message": {"role": "assistant", "content": []}})
            return

        if etype == "message_update":
            # Stream Hop 0 Strategist text/thinking to main chat; Specialist streams update Layer 2.
            if int(ev.get("hop") or 0) == 0:
                self.emit(format_pi_delta_event(ev.get("delta", ""), channel=ev.get("channel", "text")))
            return

        if etype == "tool_execution_start":
            self._tool_count += 1
            self.emit({
                "type": "tool_execution_start",
                "toolCallId": ev.get("toolCallId") or ("tc_%d" % self._tool_count),
                "toolName": ev.get("toolName") or "tool",
                "args": ev.get("args") or {},
                "hop": ev.get("hop", 0),
                "role": ev.get("role", "strategist"),
            })
            return

        if etype == "tool_execution_end":
            self.emit({
                "type": "tool_execution_end",
                "toolCallId": ev.get("toolCallId") or "",
                "toolName": ev.get("toolName") or "tool",
                "isError": bool(ev.get("isError")),
                "result": format_pi_tool_result(ev.get("result", "")),
                "hop": ev.get("hop", 0),
                "role": ev.get("role", "strategist"),
            })
            return

        if etype == "agent_settled":
            # Layer 1 message_end + agent_settled are emitted from ``tfc_turn_result``.
            return

        if etype in ("hotfix_user_message", "tfc_user_message"):
            user_msg = format_pi_user_message(ev.get("text") or "")
            self.emit({"type": "message_start", "message": user_msg})
            self.emit({"type": "message_end", "message": user_msg})
            return

        if etype in ("hotfix_turn_result", "tfc_turn_result"):
            if ev.get("error"):
                self.emit({"type": "studio_notice", "level": "error", "text": "Run error: %s" % ev["error"]})
            asst_msg = format_pi_assistant_message(
                ev.get("reply") or "",
                model_spec=self._safe_strategist_spec(),
                cost_usd=float(ev.get("turn_cost_usd") or 0.0),
            )
            self.emit({"type": "message_end", "message": asst_msg})
            self.emit({
                "type": "agent_settled",
                "aborted": bool(ev.get("aborted") or ev.get("error")),
                "suspended": bool(ev.get("suspended")),
                "mode": ev.get("mode") or self.session.mode,
                "changedFiles": list(ev.get("changed_files") or []),
                "metrics": ev.get("metrics") or {},
            })
            return

        # Forward Layer 2 cognitive events; mirror ``hotfix_*`` names to legacy ``tfc_*`` for Studio v2.
        self._emit_layer2(ev)

    def _emit_layer2(self, ev):
        """Emit one cognitive event and a legacy ``tfc_*`` alias when the payload uses ``hotfix_*``."""
        clean = {k: v for k, v in ev.items() if not str(k).startswith("_")}
        self.emit(clean)
        typ = clean.get("type")
        if isinstance(typ, str) and typ.startswith("hotfix_"):
            legacy = dict(clean)
            legacy["type"] = "tfc_" + typ[len("hotfix_") :]
            self.emit(legacy)

    def _pi_messages(self):
        """Return the visible transcript (derived from session memory) as Pi message records."""
        spec = self._safe_strategist_spec()
        records = []
        for msg in self.engine.visible_messages():
            if msg["role"] == "user":
                records.append(format_pi_user_message(msg["content"]))
            else:
                records.append(format_pi_assistant_message(msg["content"], model_spec=spec))
        return records

    def handle_command(self, command):
        """Handle one parsed JSONL command dict."""
        kind = command.get("type")

        if kind == "prompt":
            msg = str(command.get("message") or "").strip()
            if not msg:
                self.respond(command, success=False, error="Empty prompt message.")
                return
            self.respond(command, self.engine.submit(msg))
            return

        if kind == "abort":
            self.engine.abort()
            self.respond(command, {"aborted": True})
            return

        if kind == "clear_queue":
            self.respond(command, {"steering": self.engine.clear_queue(), "followUp": []})
            return

        if kind == "new_session":
            try:
                session_id = self.engine.new_session()
            except RuntimeError as exc:
                self.respond(command, success=False, error=str(exc))
                return
            self.respond(command, {"reset": True, "sessionId": session_id})
            return

        if kind == "set_mode":
            try:
                mode = self.engine.set_mode(command.get("mode"))
            except ValueError as exc:
                self.respond(command, success=False, error=str(exc))
                return
            self.respond(command, {"mode": mode})
            return

        if kind == "list_sessions":
            rows = []
            for row in self.engine.list_sessions():
                rows.append({
                    "sessionId": row["session_id"],
                    "title": row["title"],
                    "mode": row["mode"],
                    "turns": row["turns"],
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                })
            self.respond(command, {"sessions": rows, "current": self.session.session_id})
            return

        if kind == "load_session":
            target = str(command.get("sessionId") or command.get("session_id") or "").strip()
            try:
                meta = self.engine.load_session(target)
            except (OSError, RuntimeError, ValueError) as exc:
                self.respond(command, success=False, error="Could not load session %r: %s" % (target, exc))
                return
            self.respond(command, {
                "sessionId": meta["session_id"],
                "title": meta["title"],
                "mode": self.session.mode,
                "messages": self._pi_messages(),
            })
            return

        if kind == "get_state":
            spec = self._safe_strategist_spec()
            engine_state = self.engine.state()
            self.respond(command, {
                "protocol": PROTOCOL_V2,
                "engine": "tfc-v3",
                "harness": "tfc-v4b",
                "version": __version__,
                "sessionId": engine_state["sessionId"],
                "title": engine_state["title"],
                "mode": engine_state["mode"],
                "modes": list(MODES),
                "mode_catalog": engine_state["mode_catalog"],
                "profile": engine_state["profile"],
                "isStreaming": engine_state["running"],
                "suspended": engine_state["suspended"],
                "model": {"provider": spec["provider"], "id": spec["model"], "name": spec["name"]},
                "thinkingLevel": self.engine.thinking_view()["thinking_effective"],
                "sessionName": self.session_name,
                "autoCompactionEnabled": True,
                "steeringMode": "one-at-a-time",
                "followUpMode": "one-at-a-time",
                "tfcConfig": {
                    "per_agent_context_cap_tokens": self.session.config.get("per_agent_context_cap_tokens"),
                    "soft_epoch_watermark_ratio": self.session.config.get("soft_epoch_watermark_ratio"),
                    "max_delegation_hops": self.session.config.get("max_delegation_hops"),
                    "force_strategist_delegation": self.session.config.get("force_strategist_delegation"),
                    "role_models": self.session.config.get("role_models") or {},
                },
            })
            return

        if kind == "get_session_stats":
            user_count = sum(1 for m in self.engine.visible_messages() if m["role"] == "user")
            self.respond(
                command,
                format_session_stats(self.session, user_count, self._tool_count),
            )
            return

        if kind == "get_messages":
            self.respond(command, {"messages": self._pi_messages()})
            return

        if kind == "set_model":
            prov = command.get("provider")
            mod = command.get("modelId") or command.get("model")
            try:
                self.session.config = merge_config(self.session.config, {
                    "default_provider": prov,
                    "default_model": mod,
                })
                spec = resolve_model_spec(self.session.config, role="strategist")
                self.respond(command, {"model": {"provider": spec["provider"], "id": spec["model"]}})
            except ValueError as exc:
                self.respond(command, success=False, error=str(exc))
            return

        if kind == "set_thinking_level":
            lvl = str(command.get("level") or "medium")
            try:
                saved = self.engine.set_thinking_level(lvl)
            except ValueError as exc:
                self.respond(command, success=False, error=str(exc))
                return
            self.respond(command, {"thinkingLevel": saved})
            return

        if kind == "get_available_thinking_levels":
            view = self.engine.thinking_view()
            levels = list(view.get("thinking_levels") or [])
            profile = str(getattr(self.engine.session, "profile", "") or self.engine.session.config.get("profile") or "")
            if profile != "interactive" and not levels:
                levels = list(THINKING_LEVELS)
            self.respond(command, {"levels": levels})
            return

        if kind == "set_session_name":
            self.session_name = str(command.get("name") or "")[:80]
            self.emit({"type": "session_info_changed", "name": self.session_name})
            self.respond(command, {"name": self.session_name})
            return

        if kind == "bash":
            cmd_str = str(command.get("command") or "")
            code, out = _execute_scrubbed_shell(cmd_str, cwd=self.session.cwd, timeout=120)
            self.respond(command, {"exitCode": code, "output": out})
            return

        if kind == "extension_ui_response":
            val = command.get("value") if "value" in command else command.get("confirmed")
            if not self.session.memory.is_suspended():
                self.respond(command, success=False, error="No question is waiting for an answer.")
                return
            try:
                self.respond(command, self.engine.answer(val, request_id=command.get("id")))
            except ValueError as exc:
                self.respond(command, success=False, error=str(exc))
            return

        # ---------------- Layer 2 Studio Protocol v2 RPC Commands ----------------
        if kind == "get_work_graph":
            self.respond(command, {"graph": self.session.work_graph.record()})
            return

        if kind == "list_harnesses":
            from hotfix_harness.config import list_tfc_harnesses

            self.respond(
                command,
                {"harnesses": list_tfc_harnesses(home_dir=getattr(self.session, "home_dir", None))},
            )
            return

        if kind == "switch_harness":
            target_id = str(command.get("target") or command.get("version") or "").strip()
            try:
                res = self.engine.switch_harness(target_id)
                self.respond(command, res)
            except (ValueError, RuntimeError) as exc:
                self.respond(command, success=False, error=str(exc))
            return

        if kind == "get_specialist_trace":
            run_id = str(command.get("run_id") or "").strip()
            matched = [r for r in self.session.gateway.completed_runs if r.get("run_id") == run_id]
            trace_path = matched[-1].get("trace_path") if matched else os.path.join(
                self.session.gateway.traces_dir,
                "%s.json" % os.path.basename(run_id),
            )
            traces_root = os.path.realpath(self.session.gateway.traces_dir)
            resolved_trace = os.path.realpath(trace_path) if trace_path else ""
            if (
                not resolved_trace
                or not (resolved_trace == traces_root or resolved_trace.startswith(traces_root + os.sep))
                or not os.path.isfile(resolved_trace)
            ):
                self.respond(command, success=False, error="Trace not found for run_id %r." % run_id)
                return
            try:
                with open(resolved_trace, "r", encoding="utf-8") as handle:
                    trace_data = json.load(handle)
                self.respond(command, {"run_id": run_id, "trace": trace_data})
            except (OSError, ValueError) as exc:
                self.respond(command, success=False, error=str(exc))
            return

        if kind == "get_artifact":
            aid = str(command.get("artifact_id") or "").strip()
            meta = self.session.artifact_store.get_meta(aid)
            if meta is None:
                self.respond(command, success=False, error="Unknown artifact_id %r." % aid)
                return
            start_line = int(command.get("start_line") or 1)
            max_lines = min(500, int(command.get("max_lines") or 200))
            sliced = self.session.artifact_store.read_lines(aid, start_line=start_line, limit=max_lines)
            self.respond(command, {"meta": meta, "slice": {"text": sliced, "start_line": start_line, "limit": max_lines}})
            return

        if kind == "update_config":
            patch = command.get("patch") or {}
            try:
                self.session.config = merge_config(self.session.config, patch)
                self.session.gateway.config = dict(self.session.config)
                self.respond(command, {"config": self.session.config})
            except ValueError as exc:
                self.respond(command, success=False, error=str(exc))
            return

        if kind == "undo_task":
            tid = str(command.get("task_id") or "").strip()
            res = self.session.work_graph.undo_task(tid)
            if res.get("ok"):
                self.respond(command, res)
            else:
                self.respond(command, success=False, error=res.get("error") or "Undo failed.")
            return

        # ---------------- Layer 3 Studio Protocol v3 RPC Commands ----------------
        if kind == "import_scan":
            from hotfix_harness.ext.importer import scan_external_configs

            scope = str(command.get("scope") or "both")
            self.respond(command, scan_external_configs(cwd=self.session.cwd, scope=scope))
            return

        if kind == "import_apply":
            from hotfix_harness.ext.importer import apply_import

            scope = str(command.get("scope") or "both")
            force = bool(command.get("force", False))
            kinds = command.get("kinds")
            self.respond(command, apply_import(cwd=self.session.cwd, scope=scope, force=force, kinds=kinds))
            return

        if kind == "import_diff":
            from hotfix_harness.ext.importer import diff_imports

            scope = str(command.get("scope") or "both")
            self.respond(command, diff_imports(cwd=self.session.cwd, scope=scope))
            return

        if kind == "get_extensions":
            record = self.session.introspect_extensions() if hasattr(self.session, "introspect_extensions") else {}
            self.respond(command, record)
            return

        if kind == "approve_capability":
            proposal_id = str(command.get("proposal_id") or "").strip()
            if hasattr(self.session, "approve_capability_ui"):
                res = self.session.approve_capability_ui(proposal_id)
                self.respond(command, res, success=bool(res.get("ok")), error=res.get("error"))
            else:
                self.respond(command, success=False, error="Capability approval not initialized.")
            return

        if kind == "get_team_config":
            from hotfix_harness.team import export_team_config

            cfg = export_team_config(
                cwd=self.session.cwd,
                home_dir=self.session.home_dir,
                trusted=self.session.trusted,
                team_config=self.session.team_config,
                delta=False,
            )
            self.respond(command, {"team": cfg, "hermetic": bool(getattr(self.session, "hermetic_team", False))})
            return

        if kind == "export_team_config":
            from hotfix_harness.team import export_team_config

            delta = bool(command.get("delta", False))
            cfg = export_team_config(
                cwd=self.session.cwd,
                home_dir=self.session.home_dir,
                trusted=self.session.trusted,
                team_config=self.session.team_config,
                delta=delta,
            )
            self.respond(command, {"team": cfg, "delta": delta})
            return

        # Graceful ack for minor Pi commands (compact, set_steering_mode, set_follow_up_mode, etc.)
        self.respond(command, {})


def run_stdio_rpc_server(
    cwd,
    config,
    session_id="default",
    session_name="",
    in_stream=None,
    out_stream=None,
    team_config=None,
    hermetic_team=False,
    sessions_dir=None,
    resume=None,
):
    """Instantiate ``StrategistSession`` and serve Studio Protocol v2/v3 JSONL until ``in_stream`` EOF.

    ``sessions_dir`` defaults to ``<HOTFIX_HOME>/sessions``. ``resume`` is a session id to
    reopen before serving, ``"latest"`` for the newest one in this workspace, or None.
    """
    from hotfix_harness.session_factory import build_session as _build_session
    from hotfix_harness.conversation.store import default_sessions_dir

    # Ensure child subprocess env lookup stays clean.
    _ = scrubbed_subprocess_env
    cancel_ev = threading.Event()
    session = _build_session(
        cwd=cwd,
        config=config,
        session_id=session_id,
        cancel_event=cancel_ev,
        stream_events=True,
        team_config=team_config,
        hermetic_team=hermetic_team,
    )
    server = StudioRPCServer(
        session=session,
        out_stream=out_stream or sys.stdout,
        session_name=session_name,
        sessions_dir=sessions_dir or default_sessions_dir(),
    )
    if resume:
        from hotfix_harness.session_factory import resolve_resume_target

        try:
            target = resolve_resume_target(server.engine, resume)
        except ValueError:
            target = ""
        if target:
            server.engine.load_session(target)

    reader = in_stream or sys.stdin
    for raw_line in reader:
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            cmd = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(cmd, dict):
            server.handle_command(cmd)
    return 0
