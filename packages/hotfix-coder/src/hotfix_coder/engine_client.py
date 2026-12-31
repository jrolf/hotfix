"""Engine client: run any harness generation under the installed interface.

``open_engine`` is the one way the interface gets an engine for a named harness. The installed generation is an ordinary in-process ``SessionEngine``. Every other one is a ``RemoteEngine``: the same members, served by ``engine_host.py`` in a child process that imports only that generation's folder. Two packages both named ``hotfix_harness`` cannot share a process, which is why the boundary is a process.

``RemoteEngine`` offers only the members the hosted generation has, so the interface's existing ``hasattr`` guards keep working for older trees. ``open_engine`` wraps ``submit`` so the agent receives a hidden environment notice; the child host cannot import this package.

Threads: a reader thread takes lines off the pipe and wakes the caller waiting for each reply. A separate dispatcher thread calls event listeners. They must not be the same thread: the interface's listener blocks until its UI thread is free, and the UI thread may itself be blocked waiting for a reply that only the reader can deliver.

The protocol is documented in ``engine_host.py``.
"""

import json
import os
import queue
import subprocess
import sys
import threading

from hotfix_coder.engine_host import build_engine


HOST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine_host.py")

# A first start imports a whole harness tree; anything slower than this is stuck.
HELLO_TIMEOUT_S = 60.0
# How long a closing host gets before it is terminated.
CLOSE_WAIT_S = 3.0


class SessionView:
    """The read-only fields of a hosted engine's session.

    Holds ``config``, ``cwd``, ``home_dir``, ``session_id``, ``mode``, and an
    ``llm_builder`` placeholder whose ``__module__`` matches the real builder's,
    so ``uses_runtime_llm_builder`` answers as it would in process. The child
    sends a new record whenever any of them changes.
    """

    def __init__(self):
        self.config = {}
        self.cwd = None
        self.home_dir = None
        self.session_id = ""
        self.mode = ""
        self.llm_builder = None

    def update(self, record):
        """Replace every field from a session record sent by the host."""
        self.config = record.get("config") or {}
        self.cwd = record.get("cwd")
        self.home_dir = record.get("home_dir")
        self.session_id = record.get("session_id") or ""
        self.mode = record.get("mode") or ""

        def llm_builder(*_args, **_kwargs):
            raise RuntimeError("The model client lives in the harness process.")

        llm_builder.__module__ = record.get("llm_builder_module") or ""
        self.llm_builder = llm_builder


class RemoteEngine:
    """A ``SessionEngine`` stand-in backed by an engine host.

    Attributes:
        session: a ``SessionView`` of the hosted session.
        harness: ``{"id", "label", "version"}`` of the harness actually running;
            ``open_engine`` adds ``path``, the folder it imports from.

    Example::

        engine = open_engine("neo-01a", cwd="/path/to/repo")
        engine.add_listener(print)
        engine.submit("What does this repo do?")
        engine.close()
    """

    def __init__(self, generation_id, reader, writer, request, process=None,
                 expected_harness_id="", timeout=HELLO_TIMEOUT_S):
        """Send ``request`` to a host and wait for its hello.

        Args:
            generation_id: the id the person chose; it names the running harness.
            reader: text stream of protocol lines from the host.
            writer: text stream of protocol lines to the host.
            request: the init record ``build_engine`` accepts.
            process: the host's ``Popen``, when there is one to wait for.
            expected_harness_id: when set, the host must report this ``HARNESS_ID``.
                A forged experiment build reports its parent generation's id, so
                it is left empty there.
            timeout: seconds to wait for the hello.

        Raises:
            ValueError: the harness could not start, took too long, or is not the
                one that was asked for. The host is closed first.
        """
        self.session = SessionView()
        self.harness = {"id": generation_id, "label": generation_id.upper(), "version": ""}
        self._reader = reader
        self._writer = writer
        self._process = process
        self._members = frozenset()
        self._listeners = []
        self._events = queue.Queue()
        self._pending = {}
        self._next_id = 0
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._greeting = None
        self._greeted = threading.Event()
        self._turn_open = False
        self._closing = False
        # Empty while the harness is alive; afterwards the reason shown to the person.
        self.stopped = ""
        # The conversation this harness is known to have on disk. It is what is
        # safe to resume once the process is gone and can no longer be asked.
        self.saved_session_id = ""
        self._resumed = bool(request.get("resume"))

        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._deliver, daemon=True).start()
        self._send(request)
        try:
            self._accept_greeting(expected_harness_id, timeout)
        except ValueError:
            self.close()
            raise

    def _accept_greeting(self, expected_harness_id, timeout):
        """Wait for the hello record and take identity, members, and session from it."""
        label = self.harness["label"]
        if not self._greeted.wait(timeout):
            raise ValueError("The %s harness did not start in time." % label)
        greeting = self._greeting
        if greeting is None:
            raise ValueError("The %s harness stopped while starting." % label)
        if "failed" in greeting:
            raise ValueError(greeting["failed"])

        hello = greeting["hello"]
        reported = hello.get("harness_id") or ""
        if expected_harness_id and reported != expected_harness_id:
            # The wrong tree was imported. Refuse rather than run a mislabeled harness.
            raise ValueError("Asked for %s but %s answered." % (expected_harness_id, reported or "an unnamed harness"))

        self.harness["label"] = hello.get("harness_generation") or label
        self.harness["version"] = hello.get("version") or ""
        self.session.update(hello.get("session") or {})
        self._members = frozenset(hello.get("members") or ())
        if self._resumed:
            self.saved_session_id = self.session.session_id

    def __getattr__(self, name):
        """Return a forwarding callable for members the hosted engine has."""
        # Read through ``__dict__`` so a half-built object cannot recurse here.
        if name not in self.__dict__.get("_members", ()):
            raise AttributeError(name)

        def forward(*args, **kwargs):
            return self._call(name, args, kwargs)

        return forward

    def add_listener(self, fn):
        """Register ``fn(event_dict)`` for the hosted engine's events; return ``fn``."""
        self._listeners.append(fn)
        return fn

    def remove_listener(self, fn):
        """Stop delivering events to ``fn``."""
        if fn in self._listeners:
            self._listeners.remove(fn)

    def is_running(self):
        """Return whether a turn is running; a stopped harness is never running.

        A real method because the interface polls it: after the host dies this
        must answer rather than raise.
        """
        if self.stopped:
            return False
        return bool(self._call("is_running", (), {}))

    def close(self):
        """Hang up, give the host a moment to finish, then make sure it is gone."""
        with self._lock:
            self._closing = True
        try:
            self._writer.close()
        except (OSError, ValueError):
            pass
        if self._process is None:
            return
        try:
            self._process.wait(timeout=CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            self._process.terminate()
            try:
                self._process.wait(timeout=CLOSE_WAIT_S)
            except subprocess.TimeoutExpired:
                self._process.kill()

    def _call(self, name, args, kwargs):
        """Send one call and block until its reply or until the harness stops."""
        slot = {"done": threading.Event(), "reply": None}
        with self._lock:
            if self.stopped:
                raise RuntimeError(self.stopped)
            self._next_id += 1
            request_id = self._next_id
            self._pending[request_id] = slot

        _hyperlog_mark("call_sent", call=name, id=request_id)
        self._send({"id": request_id, "call": name, "args": list(args), "kwargs": kwargs})
        slot["done"].wait()
        _hyperlog_mark("reply_received", call=name, id=request_id)

        reply = slot["reply"]
        if reply is None:
            raise RuntimeError(self.stopped)
        if reply.get("ok"):
            return reply.get("value")
        # Callers distinguish a bad request (``ValueError``) from everything else.
        error_class = ValueError if reply.get("error_type") == "ValueError" else RuntimeError
        raise error_class(reply.get("error") or "")

    def _send(self, record):
        """Write one protocol line; a broken pipe marks the harness stopped."""
        line = json.dumps(record, default=str) + "\n"
        try:
            with self._write_lock:
                self._writer.write(line)
                self._writer.flush()
        except (OSError, ValueError):
            self._mark_stopped()

    def _read(self):
        """Reader thread: route every line until the host closes its end."""
        try:
            for line in iter(self._reader.readline, ""):
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                self._route(record)
        except (OSError, ValueError):
            pass
        self._mark_stopped()

    def _route(self, record):
        """Hand one record to whoever is waiting for it."""
        if "event" in record:
            event = record["event"]
            kind = event.get("type")
            if kind == "hotfix_user_message":
                self._turn_open = True
            elif kind == "hotfix_turn_result":
                self._turn_open = False
                # The engine saves a finished turn before it reports it.
                self.saved_session_id = self.session.session_id
            elif kind == "session_changed" and event.get("title"):
                # Only a saved conversation that was just loaded has a title.
                self.saved_session_id = str(event.get("sessionId") or "")
            self._events.put(event)
        elif "session" in record:
            self.session.update(record["session"])
        elif "hello" in record or "failed" in record:
            self._greeting = record
            self._greeted.set()
        elif "id" in record:
            with self._lock:
                slot = self._pending.pop(record["id"], None)
            if slot is not None:
                slot["reply"] = record
                slot["done"].set()

    def _mark_stopped(self):
        """Record that the host is gone and release everyone waiting on it.

        When it went away on its own, listeners are told: a running turn is
        ended with an error so the interface never waits on it, and an idle
        session gets a notice.
        """
        with self._lock:
            if self.stopped:
                return
            self.stopped = "The %s harness stopped." % self.harness["label"]
            _hyperlog_mark("host_stopped", reason=self.stopped)
            waiting = list(self._pending.values())
            self._pending.clear()
            unexpected = not self._closing and bool(self._members)

        for slot in waiting:
            slot["done"].set()
        self._greeted.set()

        if unexpected and self._turn_open:
            self._events.put({"type": "hotfix_turn_result", "error": self.stopped, "reply": ""})
        elif unexpected:
            self._events.put({"type": "hotfix_notice", "text": self.stopped})
        self._events.put(None)

    def _deliver(self):
        """Dispatcher thread: call listeners in event order."""
        while True:
            event = self._events.get()
            if event is None:
                return
            for listener in list(self._listeners):
                try:
                    listener(event)
                except Exception:
                    # One broken listener must not stop the stream, and writing to
                    # the terminal here would draw over the interface.
                    pass


def _hyperlog_mark(name, **facts):
    """Write one Hyperlog mark from the interface process. A no-op when recording is off."""
    if not os.environ.get("HOTFIX_HYPERLOG_DIR"):
        return
    try:
        from hotfix_coder.hyperlog.probe import mark
    except ImportError:
        return
    mark(name, **facts)


def spawn_host(pythonpath, log_path):
    """Start an engine host that imports from ``pythonpath`` first; return its ``Popen``.

    The host gets its own process session so the terminal's Ctrl+C and hangup
    signals cannot kill the harness under the interface; it exits when its stdin
    closes. Its stderr, including anything the harness prints, goes to ``log_path``.
    """
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = pythonpath + (os.pathsep + existing if existing else "")

    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, HOST_PATH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            env=env,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        )
    _hyperlog_mark("host_spawned", pid=process.pid, log_path=log_path)
    return process


def open_engine(generation_id, cwd, overrides=None, resume="", session_id="default", sessions_dir=""):
    """Return a ready engine for ``generation_id`` in ``cwd``.

    Args:
        generation_id: a registered generation (``hfx-v8d``, ``neo-01a``) or a
            verified forged build (``hotfix-0.6.1-exp``).
        cwd: the workspace.
        overrides: launch settings without ``INTERACTIVE_CONFIG``.
        resume: a session id to continue, ``"latest"``, or ``""`` for a new one.
        session_id: the id of a new session.
        sessions_dir: where sessions are saved, or ``""`` for the person's chat History.

    Returns:
        An in-process ``SessionEngine`` for the installed generation, otherwise a
        ``RemoteEngine``.

    Raises:
        ValueError: the target cannot run here or could not start.
    """
    from hotfix_harness import HARNESS_ID
    from hotfix_harness.config import hotfix_home, load_config
    from hotfix_harness.generations import is_generation_id, prepare_generation_route, resolve_launch_build

    request = {
        "cwd": cwd,
        "overrides": dict(overrides or {}),
        "resume": resume or "",
        "session_id": session_id,
        "sessions_dir": sessions_dir or "",
    }

    choice = resolve_launch_build(requested=generation_id)
    if choice["error"]:
        raise ValueError(choice["error"])
    wanted = choice["id"]
    from hotfix_harness.generations import installed_is_selectable

    if wanted == HARNESS_ID and installed_is_selectable():
        engine, _identity = build_engine(request)
    else:
        build = choice["build"]
        if build is None:
            raise ValueError("%s cannot be run inside this interface." % generation_id)

        # Complete the shared catalog and refuse a route this folder cannot reach
        # before the child starts. A refusal leaves the current harness in place.
        config = load_config(cwd=cwd, overrides=request["overrides"])
        problem = prepare_generation_route(build, config, cwd=cwd)
        if problem:
            raise ValueError(problem)

        log_path = os.path.join(hotfix_home(), "logs", "engine-host-%s.log" % wanted)
        process = spawn_host(build["pythonpath"], log_path)
        engine = RemoteEngine(
            wanted,
            process.stdout,
            process.stdin,
            request,
            process=process,
            expected_harness_id=wanted if is_generation_id(wanted) else "",
        )
        engine.harness["path"] = build["pythonpath"]

    # The child host cannot import hotfix_coder, so the notice is attached here,
    # before submit reaches the in-process or hosted harness.
    from hotfix_coder.environment_notice import wrap_engine_submit

    return wrap_engine_submit(engine)
