"""The operating-system entry that keeps the keeper alive for this login.

The functions that build text take every fact as an argument, so each system
can be checked from any one of them. ``turn_on`` and ``turn_off`` apply the
result. The macOS plist lives under the server home, never in
``~/Library/LaunchAgents``, so it vanishes at logout and reboot.
"""

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time

from hotfix_server import store


def label(home_dir):
    """Return the entry name. A home other than ``~/.hotfix`` gets an 8 character suffix."""
    if home_dir is None:
        home_dir = store.hotfix_home()
    default_home = os.path.expanduser("~/.hotfix")
    if os.path.realpath(home_dir) == os.path.realpath(default_home):
        return "com.hotfix.server"
    digest = hashlib.sha256(os.path.realpath(home_dir).encode("utf-8")).hexdigest()[:8]
    return "com.hotfix.server.%s" % digest


def entry_facts(home_dir, worker_argv, python=None):
    """Return the facts the launch entry needs, as a plain dict."""
    if home_dir is None:
        home_dir = store.hotfix_home()
    python = python or sys.executable
    environment = {
        "HOTFIX_HOME": home_dir,
        "PATH": os.environ.get("PATH", ""),
        "HOTFIX_SERVER_WORKER": json.dumps(list(worker_argv or [])),
    }
    if os.environ.get("PYTHONPATH"):
        environment["PYTHONPATH"] = os.environ["PYTHONPATH"]
    log_path = os.path.join(store.server_home(home_dir), "logs", "keeper.log")
    return {
        "label": label(home_dir),
        "argv": [python, "-m", "hotfix_server.keeper"],
        "environment": environment,
        "log": log_path,
    }


def launch_agent(facts):
    """Return the LaunchAgent plist text for macOS."""
    document = {
        "Label": facts["label"],
        "ProgramArguments": facts["argv"],
        "EnvironmentVariables": facts["environment"],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Standard",
        "StandardOutPath": facts["log"],
        "StandardErrorPath": facts["log"],
    }
    return plistlib.dumps(document).decode("utf-8")


def systemd_run_argv(facts):
    """Return the ``systemd-run`` command for a transient user unit."""
    argv = [
        "systemd-run",
        "--user",
        "--unit",
        facts["label"],
        "--collect",
        "-p",
        "Restart=on-failure",
        "-p",
        "MemoryMax=5G",
    ]
    for name in sorted(facts["environment"]):
        argv.append("--setenv")
        argv.append("%s=%s" % (name, facts["environment"][name]))
    argv.extend(facts["argv"])
    return argv


def _launch_dir(home_dir):
    """Return ``<server home>/launch``."""
    return os.path.join(store.server_home(home_dir), "launch")


def _plist_path(home_dir, facts):
    """Return the plist path under the server home."""
    return os.path.join(_launch_dir(home_dir), "%s.plist" % facts["label"])


def _has_systemd():
    """Return True when a systemd user manager answers."""
    if not shutil.which("systemctl"):
        return False
    probe = subprocess.run(
        ["systemctl", "--user", "show-environment"],
        capture_output=True,
    )
    return probe.returncode == 0


def _start_detached(facts, home_dir):
    """Start the keeper in its own session and save its pid."""
    log_path = facts["log"]
    folder = os.path.dirname(log_path)
    os.makedirs(folder, exist_ok=True)
    os.makedirs(_launch_dir(home_dir), exist_ok=True)
    env = dict(os.environ)
    env.update(facts["environment"])
    options = {}
    if sys.platform.startswith("win"):
        options["creationflags"] = 0x08000000 | 0x00000200
    else:
        options["start_new_session"] = True
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            facts["argv"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            env=env,
            **options
        )
    store.write_json(
        os.path.join(_launch_dir(home_dir), "launch.json"),
        {"kind": "detached", "pid": proc.pid, "label": facts["label"]},
    )
    return proc.pid


def turn_on(home_dir, facts):
    """Start the keeper for this system and return ``launchd``, ``systemd``, or ``detached``."""
    os.makedirs(store.server_home(home_dir), exist_ok=True)
    os.makedirs(_launch_dir(home_dir), exist_ok=True)
    os.makedirs(os.path.join(store.server_home(home_dir), "logs"), exist_ok=True)

    if sys.platform == "darwin":
        domain = "gui/%d" % os.getuid()
        subprocess.run(
            ["launchctl", "bootout", "%s/%s" % (domain, facts["label"])],
            capture_output=True,
        )
        path = _plist_path(home_dir, facts)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(launch_agent(facts))
        last_error = None
        for attempt in range(5):
            try:
                completed = subprocess.run(
                    ["launchctl", "bootstrap", domain, path],
                    capture_output=True,
                    text=True,
                )
                if completed.returncode == 0:
                    store.write_json(
                        os.path.join(_launch_dir(home_dir), "launch.json"),
                        {"kind": "launchd", "label": facts["label"], "path": path},
                    )
                    return "launchd"
                last_error = completed.stderr or completed.stdout
            except OSError as exc:
                last_error = str(exc)
            if attempt < 4:
                time.sleep(0.5)
        # Fall through to a detached keeper when launchd refuses the plist.
        _start_detached(facts, home_dir)
        return "detached"

    if sys.platform.startswith("linux") and _has_systemd():
        completed = subprocess.run(
            systemd_run_argv(facts),
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            store.write_json(
                os.path.join(_launch_dir(home_dir), "launch.json"),
                {"kind": "systemd", "label": facts["label"]},
            )
            return "systemd"

    _start_detached(facts, home_dir)
    return "detached"


def _terminate_pid(pid):
    """Ask ``pid`` to stop, then kill it if it stays."""
    if not pid:
        return
    try:
        os.kill(int(pid), 15)
    except OSError:
        return
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            os.kill(int(pid), 0)
        except OSError:
            return
        time.sleep(0.1)
    try:
        os.kill(int(pid), 9)
    except OSError:
        pass


def turn_off(home_dir):
    """Stop the keeper and delete the files in ``launch/``."""
    facts_label = label(home_dir)
    launch_info = store.read_json(
        os.path.join(_launch_dir(home_dir), "launch.json"),
        default={},
    )
    if sys.platform == "darwin":
        subprocess.run(
            ["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), facts_label)],
            capture_output=True,
        )
    elif sys.platform.startswith("linux") and shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "stop", facts_label],
            capture_output=True,
        )
    pid = None
    if isinstance(launch_info, dict):
        pid = launch_info.get("pid")
    runtime = store.read_json(
        os.path.join(store.server_home(home_dir), "runtime.json"),
        default={},
    )
    if not pid and isinstance(runtime, dict):
        pid = runtime.get("keeper_pid")
    _terminate_pid(pid)
    folder = _launch_dir(home_dir)
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            if os.path.isdir(path):
                continue
            os.remove(path)
        except OSError:
            pass


def launch_entry_present(home_dir):
    """Return True when a launch file or a saved launch record exists."""
    folder = _launch_dir(home_dir)
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    return bool(names)
