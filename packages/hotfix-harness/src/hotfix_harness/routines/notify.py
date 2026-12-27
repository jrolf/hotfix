"""Post one desktop notification, or do nothing where that is not possible."""

import json
import shutil
import subprocess
import sys


def notification_argv(title, body, platform=None, which=None):
    """Return the command that posts a notification on this system, or ``[]``."""
    platform = platform or sys.platform
    which = which or shutil.which
    title = " ".join(str(title).split())[:80]
    body = " ".join(str(body).split())[:200]
    if platform == "darwin":
        # A JSON string is also a valid AppleScript string for this text.
        script = "display notification %s with title %s" % (
            json.dumps(body, ensure_ascii=False), json.dumps(title, ensure_ascii=False),
        )
        return ["osascript", "-e", script]
    if platform.startswith("win"):
        quoted = [text.replace("'", "''") for text in (title, body)]
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.Visible = $true; $n.ShowBalloonTip(8000, '%s', '%s', 'Info'); Start-Sleep 8; $n.Dispose()"
            % tuple(quoted)
        )
        return ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script]
    if which("notify-send"):
        return ["notify-send", "--app-name=Hotfix", title, body]
    return []


def post(title, body):
    """Post a notification. A failure is ignored, because the ledger already has the result."""
    argv = notification_argv(title, body)
    if not argv:
        return
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
