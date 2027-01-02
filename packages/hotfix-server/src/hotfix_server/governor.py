"""Sample process memory and decide which budget actions to take.

On macOS and Linux one ``ps`` call lists every process. On Windows a process
snapshot fills the same rows. The tree under the keeper (or under the core,
when there is no keeper) is the budget. ``decide`` is pure.
"""

import os
import signal
import subprocess
import sys
import time

from hotfix_server import admit
from hotfix_server import store


def parse_ps(text):
    """Turn ``ps -axo pid=,ppid=,rss=`` output into ``{"pid", "ppid", "rss_kb"}`` rows."""
    rows = []
    for raw in str(text or "").splitlines():
        parts = raw.split()
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            rss_kb = int(parts[2])
        except ValueError:
            continue
        rows.append({"pid": pid, "ppid": ppid, "rss_kb": rss_kb})
    return rows


def _windows_table():
    """Return pid, ppid, and rss_kb rows on Windows through the process snapshot."""
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == -1:
        return []
    entry = PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
    rows = []
    ok = kernel32.Process32First(snapshot, ctypes.byref(entry))
    while ok:
        pid = int(entry.th32ProcessID)
        ppid = int(entry.th32ParentProcessID)
        rss_kb = 0
        handle = kernel32.OpenProcess(0x0410, False, pid)
        if handle:
            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                rss_kb = int(counters.WorkingSetSize // 1024)
            kernel32.CloseHandle(handle)
        rows.append({"pid": pid, "ppid": ppid, "rss_kb": rss_kb})
        ok = kernel32.Process32Next(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return rows


def process_table():
    """Return the process table on macOS, Linux, and Windows."""
    if sys.platform.startswith("win"):
        try:
            return _windows_table()
        except Exception:
            return []
    try:
        completed = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,rss="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_ps(completed.stdout)


def descendants(table, root_pid):
    """Return descendant rows of ``root_pid``, deepest first. The root is not included."""
    children = {}
    for row in table or []:
        parent = row.get("ppid")
        children.setdefault(parent, []).append(row)
    found = []

    def walk(pid, depth):
        for child in children.get(pid, []):
            walk(child.get("pid"), depth + 1)
            item = dict(child)
            item["depth"] = depth
            found.append(item)

    walk(int(root_pid), 1)
    found.sort(key=lambda item: item.get("depth") or 0, reverse=True)
    for item in found:
        item.pop("depth", None)
    return found


def tree_rss_mb(table, root_pid):
    """Return resident memory of ``root_pid`` and every descendant, in megabytes."""
    root_pid = int(root_pid)
    total_kb = 0
    for row in table or []:
        if row.get("pid") == root_pid:
            total_kb += row.get("rss_kb") or 0
    for row in descendants(table, root_pid):
        total_kb += row.get("rss_kb") or 0
    return total_kb / 1024.0


def _alive(pid):
    """Return True while ``pid`` is running."""
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


def kill_tree(table, root_pid, grace=3.0):
    """SIGTERM every process in the tree, wait, then SIGKILL survivors."""
    pids = []
    for row in descendants(table, root_pid):
        pids.append(row.get("pid"))
    pids.append(int(root_pid))
    for pid in pids:
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + float(grace)
    while time.time() < deadline:
        still = [pid for pid in pids if _alive(pid)]
        if not still:
            return
        time.sleep(0.05)
    for pid in pids:
        if _alive(pid):
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass


def decide(sample, values):
    """Return the budget actions for one sample.

    Each action is ``{"action", "key", "reason"}``. Order: workers over their
    cap, then the largest worker on the kill line, then every idle worker on
    trim or kill, then one hold, then a core recycle when the core is large
    and no turn is running.
    """
    actions = []
    workers = sample.get("workers") or {}
    worker_cap = values.get("worker_cap_mb", 1536)
    for key, info in workers.items():
        rss = 0
        if isinstance(info, dict):
            rss = info.get("rss_mb") or 0
        if rss > worker_cap:
            actions.append({"action": "kill-worker", "key": key, "reason": "worker-cap"})

    total_mb = sample.get("total_mb") or 0
    rung = admit.ladder(total_mb, values)
    if rung == "kill":
        largest = admit.pick_largest(workers)
        if largest:
            already = False
            for item in actions:
                if item["action"] == "kill-worker" and item["key"] == largest:
                    already = True
            if not already:
                actions.append({"action": "kill-worker", "key": largest, "reason": "kill-line"})

    if rung in ("trim", "kill"):
        idle = []
        for key, info in workers.items():
            if isinstance(info, dict) and not info.get("busy"):
                idle.append((info.get("last_used") or 0, key))
        idle.sort()
        for _used, key in idle:
            actions.append({"action": "end-idle", "key": key, "reason": rung})

    if rung in ("hold", "trim", "kill"):
        actions.append({"action": "hold", "key": "", "reason": rung})

    core_mb = sample.get("core_mb") or 0
    recycle = values.get("core_recycle_mb", 400)
    running = sample.get("running_turns") or 0
    if core_mb > recycle and running == 0:
        actions.append({"action": "recycle-core", "key": "", "reason": "core-recycle"})
    return actions
