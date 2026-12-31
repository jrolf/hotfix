"""Platform probes for the Hyperlog recorder.

Every probe returns a value, or a dict with ``ok`` false and a named
``error``. A missing tool is a recorded gap, never a silent hole. The
recorder imports this module by path, so it uses only the standard library.

macOS memory comes from ``proc_pid_rusage`` through ``ctypes``. That call
returns resident size and physical footprint in about 0.02 ms, which is why
footprint can be sampled every 250 ms without waiting on the ``footprint``
command. Linux reads ``/proc``. Other platforms report process sampling as
unavailable and still let the rest of the record continue.
"""

import ctypes
import os
import subprocess
import sys
import time


# Darwin ``rusage_info_v2``. The uuid is 16 bytes, then the counters below.
# ``ri_phys_footprint`` is the number Activity Monitor calls Memory.
_RUSAGE_INFO_V2 = 2


class _RUsageInfoV2(ctypes.Structure):
    """The Darwin ``rusage_info_v2`` layout used by ``proc_pid_rusage``."""

    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
        ("ri_child_user_time", ctypes.c_uint64),
        ("ri_child_system_time", ctypes.c_uint64),
        ("ri_child_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_child_interrupt_wkups", ctypes.c_uint64),
        ("ri_child_pageins", ctypes.c_uint64),
        ("ri_child_elapsed_abstime", ctypes.c_uint64),
        ("ri_diskio_bytesread", ctypes.c_uint64),
        ("ri_diskio_byteswritten", ctypes.c_uint64),
    ]


_LIBPROC = None


def _libproc():
    """Return the Darwin libproc handle, or ``None`` when it cannot be loaded."""
    global _LIBPROC
    if _LIBPROC is not None:
        return _LIBPROC
    if sys.platform != "darwin":
        return None
    try:
        _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    except OSError:
        _LIBPROC = False
    return _LIBPROC or None


def platform_name():
    """Return ``macos``, ``linux``, ``windows``, or the raw ``sys.platform``."""
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform.startswith("win"):
        return "windows"
    return sys.platform


def process_sampling_available():
    """Return True when this platform can list processes and read memory."""
    return platform_name() in ("macos", "linux")


def unavailable(reason):
    """Return the standard failed-probe record."""
    return {"ok": False, "error": str(reason)}


def read_text(path):
    """Return the text of ``path``, or ``""`` when it cannot be read."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def macos_rusage(pid):
    """Return resident bytes, footprint bytes, and CPU nanoseconds for ``pid``.

    Example::

        macos_rusage(os.getpid())["footprint_bytes"] > 0
    """
    lib = _libproc()
    if lib is None:
        return unavailable("proc_pid_rusage is not available")
    info = _RUsageInfoV2()
    rc = lib.proc_pid_rusage(int(pid), _RUSAGE_INFO_V2, ctypes.byref(info))
    if rc != 0:
        return unavailable("proc_pid_rusage failed for pid %s" % pid)
    return {
        "ok": True,
        "resident_bytes": int(info.ri_resident_size),
        "footprint_bytes": int(info.ri_phys_footprint),
        "cpu_ns": int(info.ri_user_time) + int(info.ri_system_time),
        "source": "proc_pid_rusage",
    }


def parse_ps_table(text):
    """Parse ``ps -axo pid=,ppid=,pgid=,rss=,pcpu=,state=,command=`` output.

    ``rss`` from ``ps`` is kilobytes. The returned rows store bytes.
    """
    rows = []
    for line in str(text or "").splitlines():
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        if not parts[0].isdigit() or not parts[1].isdigit() or not parts[2].isdigit():
            continue
        rss_kb = parts[3] if parts[3].isdigit() else "0"
        rows.append({
            "pid": int(parts[0]),
            "ppid": int(parts[1]),
            "pgid": int(parts[2]),
            "rss_bytes": int(rss_kb) * 1024,
            "cpu_percent": _float_or_zero(parts[4]),
            "state": parts[5],
            "command": parts[6],
        })
    return rows


def _float_or_zero(text):
    """Return ``text`` as a float, or ``0.0`` when it is not a number."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return 0.0


def list_processes_macos(ps_text=None):
    """Return the macOS process table. ``ps_text`` replaces the live ``ps`` in tests."""
    if ps_text is None:
        try:
            completed = subprocess.run(
                ["ps", "-axo", "pid=,ppid=,pgid=,rss=,pcpu=,state=,command="],
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return unavailable("ps failed: %s" % exc)
        if completed.returncode != 0 and not (completed.stdout or "").strip():
            return unavailable("ps exited %s" % completed.returncode)
        ps_text = completed.stdout
    return {"ok": True, "processes": parse_ps_table(ps_text), "source": "ps"}


def parse_proc_status(text):
    """Parse Linux ``/proc/<pid>/status`` into the fields Hyperlog stores."""
    fields = {
        "rss_bytes": 0,
        "vms_bytes": 0,
        "swap_bytes": 0,
        "threads": 0,
        "state": "",
        "ppid": 0,
        "name": "",
    }
    for line in str(text or "").splitlines():
        if line.startswith("Name:"):
            fields["name"] = line.split(":", 1)[1].strip()
        elif line.startswith("State:"):
            fields["state"] = line.split(":", 1)[1].strip()
        elif line.startswith("PPid:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                fields["ppid"] = int(parts[1])
        elif line.startswith("VmRSS:"):
            fields["rss_bytes"] = _kb_field(line)
        elif line.startswith("VmSize:"):
            fields["vms_bytes"] = _kb_field(line)
        elif line.startswith("VmSwap:"):
            fields["swap_bytes"] = _kb_field(line)
        elif line.startswith("Threads:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                fields["threads"] = int(parts[1])
    return fields


def parse_smaps_rollup(text):
    """Parse Linux ``smaps_rollup`` and return PSS and swap in bytes."""
    pss = 0
    swap = 0
    for line in str(text or "").splitlines():
        if line.startswith("Pss:"):
            pss = _kb_field(line)
        elif line.startswith("Swap:"):
            swap = _kb_field(line)
    return {"pss_bytes": pss, "swap_bytes": swap}


def _kb_field(line):
    """Return the kilobyte value on a ``/proc`` line, as bytes."""
    parts = line.split()
    if len(parts) >= 2 and parts[1].isdigit():
        return int(parts[1]) * 1024
    return 0


def read_cmdline_linux(pid, proc_root="/proc"):
    """Return the command line of ``pid``, with NULs turned into spaces."""
    raw = read_text(os.path.join(proc_root, str(pid), "cmdline"))
    if raw:
        return raw.replace("\x00", " ").strip()
    return read_text(os.path.join(proc_root, str(pid), "comm")).strip()


def list_processes_linux(proc_root="/proc"):
    """Return the Linux process table from ``/proc``."""
    rows = []
    try:
        names = os.listdir(proc_root)
    except OSError as exc:
        return unavailable("cannot list %s: %s" % (proc_root, exc))
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        status = parse_proc_status(read_text(os.path.join(proc_root, name, "status")))
        command = read_cmdline_linux(pid, proc_root=proc_root) or status["name"]
        rows.append({
            "pid": pid,
            "ppid": status["ppid"],
            "pgid": 0,
            "rss_bytes": status["rss_bytes"],
            "cpu_percent": 0.0,
            "state": status["state"],
            "command": command,
            "threads": status["threads"],
            "swap_bytes": status["swap_bytes"],
        })
    rows.sort(key=lambda row: row["pid"])
    return {"ok": True, "processes": rows, "source": "/proc"}


def list_processes(ps_text=None, proc_root="/proc"):
    """Return the process table for this platform, or a named failure."""
    name = platform_name()
    if name == "macos":
        return list_processes_macos(ps_text=ps_text)
    if name == "linux":
        return list_processes_linux(proc_root=proc_root)
    return unavailable("process sampling is not available on this platform")


def memory_for_pid(pid, status_text=None, smaps_text=None):
    """Return resident and footprint bytes for one pid.

    On macOS, footprint is ``ri_phys_footprint``. On Linux, footprint is PSS
    plus swap when ``smaps_rollup`` can be read, otherwise RSS plus ``VmSwap``.
    """
    name = platform_name()
    if name == "macos" and status_text is None:
        return macos_rusage(pid)
    if name == "linux" or status_text is not None:
        status = parse_proc_status(status_text if status_text is not None else read_text("/proc/%s/status" % pid))
        rollup = parse_smaps_rollup(
            smaps_text if smaps_text is not None else read_text("/proc/%s/smaps_rollup" % pid)
        )
        footprint = status["rss_bytes"] + status["swap_bytes"]
        source = "/proc/status"
        if rollup["pss_bytes"] or rollup["swap_bytes"]:
            footprint = rollup["pss_bytes"] + rollup["swap_bytes"]
            source = "/proc/smaps_rollup"
        return {
            "ok": True,
            "resident_bytes": status["rss_bytes"],
            "footprint_bytes": footprint,
            "pss_bytes": rollup["pss_bytes"],
            "swap_bytes": rollup["swap_bytes"] or status["swap_bytes"],
            "threads": status["threads"],
            "cpu_ns": 0,
            "source": source,
        }
    return unavailable("process memory is not available on this platform")


def parse_vm_stat(text, page_size=4096):
    """Return available bytes from macOS ``vm_stat`` output.

    Available memory is free + inactive + speculative + purgeable pages.
    Darwin "unused" pages stay small even when several GB are reclaimable.
    """
    pages = {
        "free": 0,
        "inactive": 0,
        "speculative": 0,
        "purgeable": 0,
    }
    for line in str(text or "").splitlines():
        lowered = line.lower()
        number = _last_int(line)
        if "pages free" in lowered:
            pages["free"] = number
        elif "pages inactive" in lowered:
            pages["inactive"] = number
        elif "pages speculative" in lowered:
            pages["speculative"] = number
        elif "pages purgeable" in lowered:
            pages["purgeable"] = number
        elif "page size of" in lowered and number:
            page_size = number
    available = (pages["free"] + pages["inactive"] + pages["speculative"] + pages["purgeable"]) * page_size
    return {"available_bytes": available, "page_size": page_size, "pages": pages}


def _last_int(line):
    """Return the last integer on ``line``, or 0."""
    digits = ""
    for char in reversed(line):
        if char.isdigit():
            digits = char + digits
        elif digits:
            break
    return int(digits) if digits else 0


def parse_swapusage(text):
    """Return swap used bytes from ``sysctl vm.swapusage`` output."""
    used = 0
    marker = "used ="
    blob = str(text or "")
    index = blob.find(marker)
    if index < 0:
        return 0
    rest = blob[index + len(marker):].strip()
    number = ""
    for char in rest:
        if char.isdigit() or char == ".":
            number += char
        elif number:
            break
    if not number:
        return 0
    value = float(number)
    unit = rest[len(number):].strip()[:1].upper()
    scale = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}.get(unit, 1)
    return int(value * scale)


def parse_meminfo(text):
    """Return available memory and swap from Linux ``/proc/meminfo``."""
    values = {}
    for line in str(text or "").splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        values[key] = _kb_field(key + ": " + rest)
    swap_total = values.get("SwapTotal", 0)
    swap_free = values.get("SwapFree", 0)
    return {
        "available_bytes": values.get("MemAvailable", values.get("MemFree", 0)),
        "swap_used_bytes": max(0, swap_total - swap_free),
        "ram_bytes": values.get("MemTotal", 0),
    }


def machine_memory(vm_stat_text=None, swap_text=None, meminfo_text=None):
    """Return machine available memory, swap, and RAM, or a named failure."""
    name = platform_name()
    ram = physical_ram_bytes()
    if name == "macos":
        if vm_stat_text is None:
            vm_stat_text = _command_text(["vm_stat"])
        if swap_text is None:
            swap_text = _command_text(["sysctl", "-n", "vm.swapusage"])
        if vm_stat_text is None:
            return unavailable("vm_stat failed")
        parsed = parse_vm_stat(vm_stat_text)
        return {
            "ok": True,
            "available_bytes": parsed["available_bytes"],
            "swap_used_bytes": parse_swapusage(swap_text or ""),
            "ram_bytes": ram,
            "source": "vm_stat+sysctl",
        }
    if name == "linux":
        text = meminfo_text if meminfo_text is not None else read_text("/proc/meminfo")
        if not text:
            return unavailable("cannot read /proc/meminfo")
        parsed = parse_meminfo(text)
        if not parsed["ram_bytes"]:
            parsed["ram_bytes"] = ram
        parsed["ok"] = True
        parsed["source"] = "/proc/meminfo"
        return parsed
    return {
        "ok": False,
        "error": "machine memory is not available on this platform",
        "ram_bytes": ram,
        "available_bytes": 0,
        "swap_used_bytes": 0,
    }


def physical_ram_bytes():
    """Return physical RAM in bytes, or 0 when the platform cannot say."""
    name = platform_name()
    if name == "macos":
        text = _command_text(["sysctl", "-n", "hw.memsize"])
        if text and text.strip().isdigit():
            return int(text.strip())
        return 0
    if name == "linux":
        parsed = parse_meminfo(read_text("/proc/meminfo"))
        return parsed["ram_bytes"]
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page = os.sysconf("SC_PAGE_SIZE")
        return int(pages) * int(page)
    except (ValueError, OSError, AttributeError):
        return 0


def _command_text(argv, timeout=2):
    """Return stdout of ``argv``, or ``None`` when the command fails."""
    try:
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def open_files(pid):
    """Return open file paths for ``pid``, or a named failure.

    Paths only. File contents are never read.
    """
    name = platform_name()
    if name == "linux":
        folder = "/proc/%s/fd" % pid
        found = []
        try:
            names = os.listdir(folder)
        except OSError as exc:
            return unavailable("cannot list %s: %s" % (folder, exc))
        for entry in names:
            try:
                found.append(os.readlink(os.path.join(folder, entry)))
            except OSError:
                continue
        return {"ok": True, "paths": found, "source": folder}
    if name == "macos":
        try:
            completed = subprocess.run(
                ["lsof", "-nP", "-p", str(pid), "-Fn"],
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return unavailable("lsof failed: %s" % exc)
        paths = []
        for line in (completed.stdout or "").splitlines():
            if line.startswith("n"):
                paths.append(line[1:])
        if completed.returncode != 0 and not paths:
            err = (completed.stderr or "").strip() or ("lsof exited %s" % completed.returncode)
            return unavailable(err)
        return {"ok": True, "paths": paths, "source": "lsof"}
    return unavailable("open files are not available on this platform")


def process_cwd(pid):
    """Return the working directory of ``pid``, or ``""`` when it cannot be read."""
    if platform_name() == "linux":
        try:
            return os.readlink("/proc/%s/cwd" % pid)
        except OSError:
            return ""
    if platform_name() == "macos":
        try:
            completed = subprocess.run(
                ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        for line in (completed.stdout or "").splitlines():
            if line.startswith("n"):
                return line[1:]
    return ""


def thread_count(pid, status_text=None):
    """Return the thread count for ``pid``, or 0 when unknown."""
    if platform_name() == "linux" or status_text is not None:
        status = parse_proc_status(status_text if status_text is not None else read_text("/proc/%s/status" % pid))
        return status["threads"]
    return 0


def monotonic_ms(started):
    """Return milliseconds since ``started`` from ``time.monotonic``."""
    return int((time.monotonic() - started) * 1000)
