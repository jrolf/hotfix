"""Workspace-jailed terminal execution with scrubbed subprocess environments."""

import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import uuid

from hotfix_harness.sovereignty import scrubbed_subprocess_env


class TerminalManager:
    def __init__(self, event_bus):
        self._bus = event_bus
        self._lock = threading.Lock()
        self._proc = None
        self._active_cmd_id = None
        self._cwd = ""
        self._history = []

    def set_workspace(self, workspace_dir):
        resolved = str(Path(workspace_dir).expanduser().resolve())
        with self._lock:
            self._cwd = resolved
            self._history = []

    def get_state(self):
        with self._lock:
            return {
                "cwd": self._cwd,
                "running": self._proc is not None and self._proc.poll() is None,
                "cmd_id": self._active_cmd_id,
                "history": list(self._history[-200:]),
            }

    def clear(self):
        with self._lock:
            self._history = []

    def _append_line(self, stream, text):
        entry = {"ts": time.time(), "stream": stream, "text": text}
        with self._lock:
            self._history.append(entry)
            if len(self._history) > 400:
                self._history = self._history[-400:]
        self._bus.publish("terminal_output", entry)

    def interrupt(self):
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return {"interrupted": False}
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
        except OSError:
            pass
        self._append_line("system", "^C (interrupt sent)")
        return {"interrupted": True}

    def run_command(self, workspace_dir, command_text):
        clean = str(command_text or "").strip()
        if not clean:
            raise ValueError("Command cannot be empty.")
        ws_root = str(Path(workspace_dir).expanduser().resolve())
        with self._lock:
            if not self._cwd:
                self._cwd = ws_root
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("A terminal command is already running. Press Stop first.")
            if clean == "cd" or clean.startswith("cd "):
                target_arg = clean[2:].strip()
                new_dir = Path(ws_root) if not target_arg else (Path(self._cwd) / target_arg).resolve()
                if not new_dir.is_dir():
                    self._append_line("cmd", "$ " + clean)
                    self._append_line("stderr", "cd: no such directory: " + target_arg)
                    return {"ok": True, "cwd": self._cwd, "exit_code": 1}
                self._cwd = str(new_dir)
                self._append_line("cmd", "$ " + clean)
                self._append_line("system", "cwd -> " + self._cwd)
                return {"ok": True, "cwd": self._cwd, "exit_code": 0}
            cmd_id = "term_" + uuid.uuid4().hex[:8]
            self._active_cmd_id = cmd_id
            run_cwd = self._cwd
        self._append_line("cmd", "$ " + clean)
        worker = threading.Thread(target=self._run_worker, args=(cmd_id, clean, run_cwd), daemon=True)
        worker.start()
        return {"ok": True, "cmd_id": cmd_id, "cwd": run_cwd}

    def _run_worker(self, cmd_id, command_text, run_cwd):
        exit_code = -1
        try:
            env = scrubbed_subprocess_env()
            proc = subprocess.Popen(
                ["/bin/zsh", "-lc", command_text],
                cwd=run_cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
            with self._lock:
                self._proc = proc
            for line in proc.stdout:
                self._append_line("stdout", line.rstrip("\n"))
            exit_code = proc.wait()
        except Exception as exc:
            self._append_line("stderr", "Terminal error: " + str(exc))
        finally:
            with self._lock:
                self._proc = None
                self._active_cmd_id = None
            self._bus.publish("terminal_exit", {"cmd_id": cmd_id, "exit_code": exit_code, "cwd": run_cwd})