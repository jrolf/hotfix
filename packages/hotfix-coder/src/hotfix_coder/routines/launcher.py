"""Make ``hotfix`` in an agent's shell mean this install.

A hosted harness runs with its own folder first on ``PYTHONPATH``, and a machine can
hold several installs of Hotfix. An agent that types ``hotfix routines list`` must
reach the install that is hosting it, so a small launcher that names this Python and
these paths goes first on the shell's ``PATH``.
"""

import os
import shlex
import sys


def launcher_text(python, pythonpath, home_dir, windows=False):
    """Return the launcher script for one install."""
    if windows:
        return (
            "@echo off\r\n"
            "set \"PYTHONPATH=%s\"\r\n"
            "set \"HOTFIX_HOME=%s\"\r\n"
            "\"%s\" -m hotfix_coder %%*\r\n" % (pythonpath, home_dir, python)
        )
    path_line = "export PYTHONPATH=%s" % shlex.quote(pythonpath) if pythonpath else "unset PYTHONPATH"
    return "#!/bin/sh\n%s\nexport HOTFIX_HOME=%s\nexec %s -m hotfix_coder \"$@\"\n" % (
        path_line, shlex.quote(home_dir), shlex.quote(python),
    )


def prepare_agent_shell(client_id):
    """Put the launcher first on ``PATH`` and name the window an agent's proposals belong to.

    Every process started from here inherits both. ``client_id`` is ``"headless"`` when
    no window can show a card.
    """
    from hotfix_harness.config import hotfix_home
    from hotfix_harness.routines.store import routines_home

    windows = sys.platform.startswith("win")
    folder = os.path.join(routines_home(), "bin")
    path = os.path.join(folder, "hotfix.cmd" if windows else "hotfix")
    text = launcher_text(sys.executable, os.environ.get("PYTHONPATH", ""), hotfix_home(), windows)
    try:
        os.makedirs(folder, exist_ok=True)
        # Each install writes its own text, so only touch the file when it differs.
        current = ""
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", newline="") as handle:
                current = handle.read()
        if current != text:
            temp_path = "%s.%d" % (path, os.getpid())
            with open(temp_path, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            os.chmod(temp_path, 0o755)
            os.replace(temp_path, path)
    except OSError:
        # A read-only home keeps Hotfix working; only the agent's shortcut is lost.
        return
    parts = [part for part in os.environ.get("PATH", "").split(os.pathsep) if part and part != folder]
    os.environ["PATH"] = os.pathsep.join([folder] + parts)
    os.environ["HOTFIX_CLIENT_ID"] = client_id
