"""The job table: every shell command and every clone is a job with an id, an owner, and a receipt.

A job is a plain dict with ``job_id``, ``kind``, ``owner``, ``subject``,
``status``, ``log_path``, ``exit_code``, ``receipt``, ``delivered``, and
``backgrounded``. A slow command is never killed for being slow. A command
dies only for memory, firehose output, cancel, session close, or the eval wall.
"""

import atexit
import os
import signal
import subprocess
import threading
import time
import weakref

from hotfix_harness.neo.policy import eval_shell_argv


TICK_S = 0.5
KILL_GRACE_S = 2.0
HEAD_BYTES = 4000
TAIL_BYTES = 8000
LATEST_CHARS = 160
FINISHED = ("done", "failed", "killed", "stopped")

_TABLES = weakref.WeakSet()


def _close_all_tables():
    """Kill every live job in every table at interpreter exit."""
    for table in list(_TABLES):
        table.close()


atexit.register(_close_all_tables)


def process_group_rss_mb(pgid):
    """Return the resident memory in MB of every process in group ``pgid`` (0.0 when unknown).

    ``ps -A -o pgid=,rss=`` works the same on macOS and Linux, unlike ``ps -g``.
    """
    try:
        out = subprocess.run(
            ["ps", "-A", "-o", "pgid=,rss="],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    total_kb = 0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        if parts[0] == str(pgid) and parts[1].isdigit():
            total_kb += int(parts[1])
    return total_kb / 1024.0


class JobTable:
    """Own every job of one session: start, watch, wait, stop, and hand out notices.

    ``policy`` supplies ``shell_memory_mb``, ``shell_firehose_mb`` and
    ``shell_job_wall_s`` (0 means no wall cap). ``log_dir`` holds one log file
    per shell job and must be outside the workspace so eval diffs stay clean.

    Example::

        table = JobTable("/tmp/neo-logs", policy_for({"profile": "eval"}))
        job = table.start_shell("owner", "sleep 1; echo hi", cwd, env)
        table.wait(job["job_id"], 5)
        table.output_text(job["job_id"])   # "hi\\n"
    """

    def __init__(self, log_dir, policy):
        self.log_dir = log_dir
        self.policy = policy
        self.jobs = {}
        self._runtime = {}
        self._owner_cancel = {}
        self._counter = 0
        self._cond = threading.Condition(threading.RLock())
        self._supervisor = None
        self._closed = False
        _TABLES.add(self)

    # ------------------------------------------------------------------ creation

    def _new_job(self, kind, owner, subject, paths=None):
        """Register and return a fresh running job dict (caller holds the lock)."""
        self._counter += 1
        job_id = "j%d" % self._counter
        job = {
            "job_id": job_id,
            "kind": kind,
            "owner": owner,
            "subject": subject,
            "paths": list(paths or []),
            "status": "running",
            "started_s": time.time(),
            "elapsed_s": 0.0,
            "latest": "",
            "log_path": "",
            "exit_code": None,
            "reason": "",
            "receipt": None,
            "delivered": False,
            "backgrounded": False,
        }
        self.jobs[job_id] = job
        return job

    def register_owner(self, owner, cancel_event):
        """Remember ``owner``'s cancel event so the supervisor can stop its jobs on cancel."""
        with self._cond:
            self._owner_cancel[owner] = cancel_event

    def start_shell(self, owner, command, cwd, env):
        """Start ``command`` as a shell job owned by ``owner`` and return the job dict.

        A command identical to one the same owner already has running returns
        that job instead of starting a second copy (models often re-issue a slow
        command they think was lost). ``pipefail`` keeps ``pytest | head`` honest.
        """
        with self._cond:
            for job in self.jobs.values():
                same = job["kind"] == "shell" and job["owner"] == owner and job["subject"] == command
                if same and job["status"] == "running":
                    return job
            job = self._new_job("shell", owner, command)
            os.makedirs(self.log_dir, exist_ok=True)
            job["log_path"] = os.path.join(self.log_dir, "%s.log" % job["job_id"])
            log_handle = open(job["log_path"], "wb")
            try:
                proc = subprocess.Popen(
                    eval_shell_argv(self.policy, command, cwd, env),
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                log_handle.write(("Could not start command: %s\n" % exc).encode("utf-8"))
                log_handle.close()
                job["status"] = "failed"
                job["exit_code"] = 127
                job["reason"] = "spawn failed"
                return job
            runtime = {
                "proc": proc,
                "pgid": proc.pid,
                "bytes": 0,
                "log": log_handle,
                "kill_reason": "",
                "kill_status": "",
            }
            self._runtime[job["job_id"]] = runtime
            reader = threading.Thread(target=self._read_output, args=(job, runtime), daemon=True)
            reader.start()
            self._ensure_supervisor()
            return job

    def start_agent(self, owner, subject, run_fn, cancel_event, paths=None):
        """Run ``run_fn()`` (which returns a receipt dict) in a thread as an agent job.

        ``cancel_event`` is the clone's own cancel; ``stop`` and ``close`` set it.
        The receipt's ``status`` becomes the job status.
        """
        with self._cond:
            job = self._new_job("agent", owner, subject, paths)
            self._runtime[job["job_id"]] = {"cancel": cancel_event}

        def _run():
            try:
                receipt = run_fn(job["job_id"])
            except Exception as exc:  # a clone crash becomes a failed receipt, never a dead turn
                receipt = {
                    "job_id": job["job_id"],
                    "status": "failed",
                    "outcome": "Clone crashed: %s: %s" % (type(exc).__name__, exc),
                    "files_read": [],
                    "files_changed": [],
                    "cost": {"seconds": 0.0, "usd": 0.0, "calls": 0},
                }
            with self._cond:
                job["receipt"] = receipt
                job["status"] = receipt.get("status") if receipt.get("status") in FINISHED else "done"
                job["elapsed_s"] = round(time.time() - job["started_s"], 1)
                job["latest"] = str(receipt.get("outcome") or "")[:LATEST_CHARS]
                self._cond.notify_all()

        threading.Thread(target=_run, daemon=True).start()
        return job

    # ------------------------------------------------------------------ watching

    def _read_output(self, job, runtime):
        """Copy the process output to the log file and track size and latest line."""
        proc = runtime["proc"]
        fd = proc.stdout.fileno()
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            runtime["log"].write(chunk)
            runtime["log"].flush()
            runtime["bytes"] += len(chunk)
            lines = [line.strip() for line in chunk.decode("utf-8", "replace").splitlines() if line.strip()]
            if lines:
                job["latest"] = lines[-1][:LATEST_CHARS]
        exit_code = proc.wait()
        proc.stdout.close()
        runtime["log"].close()
        with self._cond:
            job["exit_code"] = exit_code
            job["elapsed_s"] = round(time.time() - job["started_s"], 1)
            if job["status"] == "running":
                if runtime["kill_status"]:
                    job["status"] = runtime["kill_status"]
                    job["reason"] = runtime["kill_reason"]
                elif exit_code == 0:
                    job["status"] = "done"
                else:
                    job["status"] = "failed"
            self._cond.notify_all()

    def _ensure_supervisor(self):
        """Start the single supervisor thread when the first shell job starts."""
        if self._supervisor is not None and self._supervisor.is_alive():
            return
        self._supervisor = threading.Thread(target=self._supervise, daemon=True)
        self._supervisor.start()

    def _supervise(self):
        """Every half second, kill shell jobs that broke a cap; exit when none are running."""
        tick = 0
        while not self._closed:
            time.sleep(TICK_S)
            tick += 1
            with self._cond:
                live = [job for job in self.jobs.values() if job["kind"] == "shell" and job["status"] == "running"]
            if not live:
                return
            for job in live:
                reason = self._cap_reason(job, check_memory=(tick % 2 == 0))
                if reason:
                    self._kill(job["job_id"], reason)

    def _cap_reason(self, job, check_memory):
        """Return why ``job`` must die now, or ``""``."""
        runtime = self._runtime.get(job["job_id"]) or {}
        if not runtime.get("proc"):
            return ""
        cancel = self._owner_cancel.get(job["owner"])
        if cancel is not None and cancel.is_set():
            return "owner cancelled"
        firehose_mb = float(self.policy["shell_firehose_mb"])
        if runtime["bytes"] > firehose_mb * 1024 * 1024:
            return "output exceeded %d MB" % firehose_mb
        wall_s = float(self.policy.get("shell_job_wall_s") or 0)
        if wall_s and time.time() - job["started_s"] > wall_s:
            return "ran longer than the %d s job cap" % wall_s
        if check_memory:
            rss_mb = process_group_rss_mb(runtime["pgid"])
            if rss_mb > float(self.policy["shell_memory_mb"]):
                return "memory %.0f MB exceeded the %d MB cap" % (rss_mb, self.policy["shell_memory_mb"])
        return ""

    def _kill(self, job_id, reason, status="killed"):
        """Send SIGTERM to the job's process group, then SIGKILL after a grace period.

        ``status`` is what the job becomes once the process is gone: ``killed``
        for a cap the supervisor enforced, ``stopped`` for a deliberate stop.
        """
        runtime = self._runtime.get(job_id) or {}
        proc = runtime.get("proc")
        if proc is None or proc.poll() is not None:
            return
        runtime["kill_reason"] = reason
        runtime["kill_status"] = status
        try:
            os.killpg(runtime["pgid"], signal.SIGTERM)
        except OSError:
            return
        deadline = time.time() + KILL_GRACE_S
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.05)
        if proc.poll() is None:
            try:
                os.killpg(runtime["pgid"], signal.SIGKILL)
            except OSError:
                pass

    # ------------------------------------------------------------------ queries

    def get(self, job_id):
        """Return the job dict for ``job_id`` with a fresh ``elapsed_s``, or ``None``."""
        with self._cond:
            job = self.jobs.get(str(job_id or ""))
            if job is not None and job["status"] == "running":
                job["elapsed_s"] = round(time.time() - job["started_s"], 1)
            return job

    def list(self, owner=None, kind=None, running_only=False):
        """Return job dicts filtered by owner, kind, and liveness, oldest first."""
        out = []
        with self._cond:
            for job in self.jobs.values():
                if owner is not None and job["owner"] != owner:
                    continue
                if kind is not None and job["kind"] != kind:
                    continue
                if running_only and job["status"] != "running":
                    continue
                if job["status"] == "running":
                    job["elapsed_s"] = round(time.time() - job["started_s"], 1)
                out.append(job)
        return out

    def wait(self, job_id, wait_s, cancel=None):
        """Block until the job finishes, ``wait_s`` passes, or ``cancel`` is set; return the job."""
        deadline = time.time() + max(0.0, float(wait_s or 0))
        with self._cond:
            job = self.jobs.get(job_id)
            while job is not None and job["status"] == "running":
                remaining = deadline - time.time()
                if remaining <= 0 or (cancel is not None and cancel.is_set()):
                    break
                self._cond.wait(min(0.1, remaining))
        return self.get(job_id)

    def take_notices(self, owner):
        """Return finished, undelivered jobs of ``owner`` and mark them delivered."""
        out = []
        with self._cond:
            for job in self.jobs.values():
                if job["owner"] == owner and job["status"] in FINISHED and not job["delivered"]:
                    job["delivered"] = True
                    out.append(job)
        return out

    def output_text(self, job_id):
        """Return the model-facing output of a shell job: whole when small, head and tail when large."""
        job = self.jobs.get(job_id)
        if job is None or not job["log_path"] or not os.path.isfile(job["log_path"]):
            return ""
        size = os.path.getsize(job["log_path"])
        with open(job["log_path"], "rb") as handle:
            if size <= HEAD_BYTES + TAIL_BYTES:
                return handle.read().decode("utf-8", "replace")
            head = handle.read(HEAD_BYTES).decode("utf-8", "replace")
            handle.seek(size - TAIL_BYTES)
            tail = handle.read().decode("utf-8", "replace")
        skipped = size - HEAD_BYTES - TAIL_BYTES
        marker = "\n[... %d bytes elided; full log: %s ...]\n" % (skipped, job["log_path"])
        return head + marker + tail

    # ------------------------------------------------------------------ stopping

    def stop(self, job_id, reason="stopped"):
        """Stop one job: kill a shell job's process group, or cancel an agent job. Return the job."""
        job = self.get(job_id)
        if job is None or job["status"] != "running":
            return job
        runtime = self._runtime.get(job_id) or {}
        if job["kind"] == "agent":
            # The clone stops at its next cancel check; give it the same grace as a process group.
            runtime["cancel"].set()
            return self.wait(job_id, KILL_GRACE_S)
        self._kill(job_id, reason, status="stopped")
        return self.wait(job_id, KILL_GRACE_S)

    def stop_owner(self, owner, reason):
        """Stop every running job of ``owner``; return how many were stopped."""
        live = self.list(owner=owner, running_only=True)
        for job in live:
            self.stop(job["job_id"], reason)
        return len(live)

    def close(self):
        """Stop every running job (session close or interpreter exit)."""
        for job in self.list(running_only=True):
            self.stop(job["job_id"], "session closed")
        self._closed = True
