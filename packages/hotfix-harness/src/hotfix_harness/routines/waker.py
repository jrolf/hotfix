"""The one entry in the operating system that wakes Hotfix each minute.

macOS gets a LaunchAgent, Linux a systemd user timer (or a crontab line where systemd
is absent), and Windows a Task Scheduler task. Every schedule lives in Hotfix's own
files, so this entry is written once and never changes when a routine does.

The functions that build text take every fact as an argument, so all three systems can
be checked from any one of them. ``turn_on`` and ``turn_off`` apply the result.
"""

import hashlib
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time

from hotfix_harness.routines import store


CRON_MARK = "# hotfix routines"


def label(home_dir):
    """Return the entry's name. A home other than ``~/.hotfix`` gets its own, so two never collide."""
    if os.path.realpath(home_dir) == os.path.realpath(os.path.expanduser("~/.hotfix")):
        return "com.hotfix.routines"
    digest = hashlib.sha256(os.path.realpath(home_dir).encode("utf-8")).hexdigest()[:8]
    return "com.hotfix.routines.%s" % digest


def entry_facts(home_dir=None):
    """Return what the entry needs to know about this install, as a plain dict."""
    home_dir = home_dir or os.path.dirname(store.routines_home())
    environment = {"HOTFIX_HOME": home_dir, "PATH": os.environ.get("PATH", "")}
    # A source checkout is found through PYTHONPATH. An installed Hotfix has none.
    if os.environ.get("PYTHONPATH"):
        environment["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return {
        "label": label(home_dir),
        "argv": [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tick.py")],
        "environment": environment,
        "log": os.path.join(home_dir, "routines", "tick.log"),
    }


def launch_agent(facts):
    """Return the LaunchAgent plist text for macOS."""
    document = {
        "Label": facts["label"],
        "ProgramArguments": facts["argv"],
        "EnvironmentVariables": facts["environment"],
        "StartInterval": 60,
        "RunAtLoad": True,
        "ProcessType": "Background",
        # Without this, launchd ends every run the tick started as soon as the tick exits.
        "AbandonProcessGroup": True,
        "StandardOutPath": facts["log"],
        "StandardErrorPath": facts["log"],
    }
    return plistlib.dumps(document).decode("utf-8")


def _systemd_quote(text):
    """Return ``text`` quoted for a systemd unit file."""
    return '"%s"' % str(text).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def systemd_units(facts):
    """Return ``(service text, timer text)`` for a systemd user timer."""
    lines = ["[Unit]", "Description=Hotfix routines", "", "[Service]", "Type=oneshot",
             # Runs the tick started keep going after it exits.
             "KillMode=process"]
    for name in sorted(facts["environment"]):
        lines.append("Environment=%s" % _systemd_quote("%s=%s" % (name, facts["environment"][name])))
    lines.append("ExecStart=%s" % " ".join(_systemd_quote(part) for part in facts["argv"]))
    service = "\n".join(lines) + "\n"
    timer = (
        "[Unit]\nDescription=Hotfix routines, every minute\n\n"
        "[Timer]\nOnCalendar=*-*-* *:*:00\nAccuracySec=5s\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    return service, timer


def crontab_line(facts):
    """Return the crontab line for a Linux system without systemd."""
    settings = ["%s=%s" % (name, shlex.quote(facts["environment"][name])) for name in sorted(facts["environment"])]
    command = " ".join(settings + [shlex.quote(part) for part in facts["argv"]])
    # cron reads an unescaped percent sign as a line break.
    return "* * * * * %s >> %s 2>&1 %s %s" % (
        command.replace("%", "\\%"), shlex.quote(facts["log"]), CRON_MARK, facts["label"],
    )


def with_crontab_line(current, facts, wanted):
    """Return a crontab with this entry added, replaced, or (``wanted`` False) removed."""
    ending = "%s %s" % (CRON_MARK, facts["label"])
    kept = [line for line in str(current or "").splitlines() if not line.endswith(ending)]
    if wanted:
        kept.append(crontab_line(facts))
    return "\n".join(kept) + "\n" if kept else ""


def windows_script(facts):
    """Return the VBScript that runs the tick with no window at all."""
    lines = ['Set shell = CreateObject("WScript.Shell")']
    for name in sorted(facts["environment"]):
        value = facts["environment"][name].replace('"', '""')
        lines.append('shell.Environment("PROCESS")("%s") = "%s"' % (name, value))
    command = " ".join('""%s""' % part for part in facts["argv"])
    lines.append('shell.Run "%s", 0, False' % command)
    return "\r\n".join(lines) + "\r\n"


def windows_argv(facts, script_path):
    """Return the ``schtasks`` command that runs ``script_path`` each minute."""
    return [
        "schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "1",
        "/TN", facts["label"], "/TR", 'wscript.exe "%s"' % script_path,
    ]


# ------------------------------------------------------------------ applying it


def _run(argv, input_text=None):
    """Run one system command and raise ``OSError`` with its own words when it fails."""
    done = subprocess.run(argv, input=input_text, capture_output=True, text=True)
    if done.returncode != 0:
        words = (done.stderr or done.stdout or "").strip() or "exit code %d" % done.returncode
        raise OSError("%s: %s" % (argv[0], words))
    return done.stdout


def _write(path, text):
    """Write ``text`` to ``path``, creating its folder."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _agent_path(facts):
    """Return where the macOS LaunchAgent lives."""
    return os.path.expanduser("~/Library/LaunchAgents/%s.plist" % facts["label"])


def _unit_folder():
    """Return the systemd user unit folder."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "systemd", "user")


def _has_systemd():
    """Return True when this Linux session has a systemd user manager."""
    if not shutil.which("systemctl"):
        return False
    probe = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True)
    return probe.returncode == 0


def _current_crontab():
    """Return this person's crontab, empty when there is none."""
    done = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def _apply(facts, home_dir):
    """Install the entry for this system and return the file that shows it is there, or ``""``."""
    if sys.platform == "darwin":
        path = _agent_path(facts)
        domain = "gui/%d" % os.getuid()
        # An older copy must be unloaded first, and it is fine when there is none.
        subprocess.run(["launchctl", "bootout", "%s/%s" % (domain, facts["label"])], capture_output=True)
        _write(path, launch_agent(facts))
        for attempt in range(5):
            try:
                _run(["launchctl", "bootstrap", domain, path])
                return path
            except OSError:
                # Unloading finishes a moment after ``bootout`` returns.
                if attempt == 4:
                    raise
                time.sleep(0.5)
    elif sys.platform.startswith("win"):
        script = os.path.join(home_dir, "routines", "tick.vbs")
        _write(script, windows_script(facts))
        _run(windows_argv(facts, script))
        return script
    elif _has_systemd():
        service, timer = systemd_units(facts)
        _write(os.path.join(_unit_folder(), facts["label"] + ".service"), service)
        _write(os.path.join(_unit_folder(), facts["label"] + ".timer"), timer)
        _run(["systemctl", "--user", "daemon-reload"])
        _run(["systemctl", "--user", "enable", "--now", facts["label"] + ".timer"])
        return os.path.join(_unit_folder(), facts["label"] + ".timer")
    else:
        _run(["crontab", "-"], with_crontab_line(_current_crontab(), facts, True))
    return ""


def turn_on(home_dir=None):
    """Install the per-minute entry and remember how it was built. Raises ``OSError`` when it cannot."""
    facts = entry_facts(home_dir)
    folder = facts["environment"]["HOTFIX_HOME"]
    os.makedirs(os.path.join(folder, "routines"), exist_ok=True)

    path = _apply(facts, folder)

    def _change(state):
        state["entry"] = {"argv": facts["argv"], "label": facts["label"], "path": path}
        state["asked"] = True

    store.update_scheduler(_change, home_dir)


def turn_off(home_dir=None):
    """Remove the per-minute entry. It is fine when there is none."""
    facts = entry_facts(home_dir)
    folder = facts["environment"]["HOTFIX_HOME"]
    if sys.platform == "darwin":
        subprocess.run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), facts["label"])], capture_output=True)
        paths = [_agent_path(facts)]
    elif sys.platform.startswith("win"):
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", facts["label"]], capture_output=True)
        paths = [os.path.join(folder, "routines", "tick.vbs")]
    else:
        if shutil.which("systemctl"):
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", facts["label"] + ".timer"], capture_output=True,
            )
        if shutil.which("crontab"):
            current = _current_crontab()
            wanted = with_crontab_line(current, facts, False)
            if wanted != current:
                _run(["crontab", "-"], wanted)
        paths = [os.path.join(_unit_folder(), facts["label"] + ending) for ending in (".service", ".timer")]
    for path in paths:
        if os.path.exists(path):
            os.remove(path)
    store.update_scheduler(lambda state: state.pop("entry", None), home_dir)


def is_on(home_dir=None):
    """Return True when the per-minute entry was installed from this home and is still there.

    An uninstall script or a person can delete the entry without telling Hotfix. The
    interface then runs due routines itself, and offers to turn the scheduler on again.
    """
    entry = store.load_scheduler(home_dir).get("entry")
    if not entry:
        return False
    return not entry.get("path") or os.path.exists(entry["path"])


def refresh(home_dir=None):
    """Reinstall the entry when an upgrade moved this Hotfix. Return True when it did.

    An installed entry names a Python and a file. A package upgrade can move both, and
    the old entry would then wake nothing.
    """
    entry = store.load_scheduler(home_dir).get("entry")
    if not is_on(home_dir) or entry.get("argv") == entry_facts(home_dir)["argv"]:
        return False
    if all(os.path.exists(part) for part in entry.get("argv") or []):
        # The other install still works, so two installs do not fight over the entry.
        return False
    turn_on(home_dir)
    return True


def last_check(home_dir=None):
    """Return seconds since the tick last ran, or ``None``."""
    path = os.path.join(store.routines_home(home_dir), "last_check")
    try:
        return max(0.0, time.time() - os.path.getmtime(path))
    except OSError:
        return None
