"""One-shot task harness runner with loopback gateway proxy."""

import json
import os
import signal
import subprocess
import tempfile
import threading
import time
import uuid

from hotfix_harness.sovereignty import scrubbed_subprocess_env

from hotfix_studio import catalog, gateway


def _truncate(text, limit=260):
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def kill_process_group(proc, grace_sec=1.0):
    if proc is None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        pass
    if grace_sec > 0:
        try:
            proc.wait(timeout=grace_sec)
            return
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        pass


def build_harness_child_env(proxy_base_url, proxy_token, extra_env=None):
    env = scrubbed_subprocess_env()
    env["OPENAI_API_KEY"] = str(proxy_token)
    env["OPENAI_BASE_URL"] = str(proxy_base_url)
    if extra_env:
        env.update(extra_env)
    return env


def _parse_stream_line(parser_kind, raw_line, parse_state):
    line = str(raw_line or "").strip()
    if not line:
        return None, ""
    if parser_kind == "plain":
        return None, line
    try:
        obj = json.loads(line)
    except ValueError:
        return None, line
    if not isinstance(obj, dict):
        return None, ""
    if obj.get("type") == "text":
        return None, str(obj.get("text") or "")
    if obj.get("type") == "tool":
        return {
            "tool": str(obj.get("tool") or "tool"),
            "action": _truncate(obj.get("action") or ""),
            "ok": not obj.get("is_error"),
        }, ""
    return None, ""


def run_task_once(
    harness_id,
    workspace_dir,
    prompt_text,
    endpoint_id,
    model_id,
    event_bus=None,
    run_state=None,
    user_cfg=None,
    target=None,
    on_step=None,
):
    """Run a one-shot harness command when an executable is available."""
    run_state = run_state if run_state is not None else {}
    user_cfg = user_cfg or {}
    run_id = str(run_state.get("run_id") or ("task_" + uuid.uuid4().hex[:10]))
    timeout_sec = int(user_cfg.get("turn_timeout_sec") or 300)
    max_turns = int(user_cfg.get("max_turns_per_run") or 40)
    max_cost = float(user_cfg.get("max_cost_usd") or 0.0)

    gw = None
    temp_dir = tempfile.mkdtemp(prefix="hotfix_studio_task_")
    reply_chunks = []
    stderr_lines = []
    parse_state = {}
    exit_code = -1
    error_msg = ""
    tool_events = []

    def _record_step(step_item):
        tool_events.append(step_item)
        if on_step is not None:
            on_step(step_item)

    try:
        if target is None:
            target = catalog.resolve_target_spec(endpoint_id, model_id, user_cfg=user_cfg)
        gw, _target = gateway.start_live_gateway(
            endpoint_id=endpoint_id,
            model_id=model_id,
            event_bus=event_bus,
            run_id=run_id,
            max_turns=max_turns,
            max_cost_usd=max_cost,
            request_timeout_sec=min(timeout_sec, 180),
            target=target,
        )
        exe = catalog.resolve_harness_executable(harness_id, user_cfg=user_cfg)
        if not exe:
            raise RuntimeError("Harness '%s' is not installed." % harness_id)
        env = build_harness_child_env(gw.base_url, gw.proxy_token)
        cmd = [exe, str(prompt_text)]
        proc = subprocess.Popen(
            cmd,
            cwd=workspace_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        run_state["proc"] = proc

        def _drain_stderr():
            for err_line in proc.stderr:
                stderr_lines.append(err_line)

        threading.Thread(target=_drain_stderr, daemon=True).start()
        deadline = time.monotonic() + timeout_sec
        for raw_line in proc.stdout:
            if run_state.get("cancel_requested"):
                break
            if time.monotonic() > deadline:
                error_msg = "Task timed out after %ds." % timeout_sec
                kill_process_group(proc)
                break
            tool_ev, text_chunk = _parse_stream_line("plain", raw_line, parse_state)
            if tool_ev is not None:
                _record_step(tool_ev)
            if text_chunk:
                reply_chunks.append(text_chunk)
        try:
            exit_code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            kill_process_group(proc, grace_sec=0.0)
            exit_code = -9
    except Exception as exc:
        error_msg = "%s: %s" % (exc.__class__.__name__, exc)
    finally:
        telemetry = gw.snapshot() if gw is not None else {}
        if gw is not None:
            try:
                gw.stop()
            except Exception:
                pass
        try:
            import shutil

            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

    cancelled = bool(run_state.get("cancel_requested"))
    final_reply = "\n".join(c for c in reply_chunks if str(c).strip()).strip()
    if not final_reply:
        if cancelled:
            final_reply = "Task cancelled."
        elif error_msg:
            final_reply = "Harness error: " + error_msg
        elif exit_code != 0:
            tail = "".join(stderr_lines)[-500:].strip()
            final_reply = "Harness exited with code %d.%s" % (exit_code, ("\n\n" + tail) if tail else "")
        else:
            final_reply = "Task finished (%d tool step(s))." % len(tool_events)

    return {
        "reply": final_reply,
        "exit_code": exit_code,
        "error": error_msg,
        "cancelled": cancelled,
        "tool_events": tool_events,
        "telemetry": telemetry,
    }