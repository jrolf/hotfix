"""Managed Reconnaissance CLI Toolchain discovery and ``~/.hotfix/bin`` linking.

Discovers (and symlinks into ``<HOTFIX_HOME>/bin`` when present on the host) the six modern
reconnaissance binaries: ``rg`` (ripgrep), ``fd``, ``ast-grep``, ``jq``, ``tree``, and
``ctags`` (Universal Ctags). Prepends ``<HOTFIX_HOME>/bin`` to ``bash_scoped``'s ``PATH`` and
renders a compact Zone 2 capability line so specialists know which fast CLI tools are live.
"""

import os
import shutil
import subprocess

from hotfix_harness.config import hotfix_home

_TOOLCHAIN_CACHE = {}

_EXTRA_SEARCH_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    os.path.expanduser("~/.cargo/bin"),
    os.path.expanduser("~/.local/bin"),
)


def _find_host_binary(candidates):
    """Locate the first executable matching ``candidates`` across ``PATH`` and common prefixes."""
    for name in candidates:
        found = shutil.which(name)
        if found and os.access(found, os.X_OK):
            return found
        for extra_dir in _EXTRA_SEARCH_DIRS:
            cand = os.path.join(extra_dir, name)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


def _probe_version_line(bin_path, args=("--version",)):
    """Run ``bin_path`` with ``args`` and return the first stdout/stderr line (or ``''``)."""
    if not bin_path:
        return ""
    try:
        proc = subprocess.run(
            [bin_path] + list(args),
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out.splitlines()[0].strip() if out else ""
    except Exception:
        return ""


def ensure_recon_toolchain(home_dir=None, force_refresh=False):
    """Discover modern recon binaries, populate ``<HOTFIX_HOME>/bin`` symlinks, and cache manifest."""
    resolved_home = os.path.abspath(home_dir or hotfix_home())
    if not force_refresh and resolved_home in _TOOLCHAIN_CACHE:
        return _TOOLCHAIN_CACHE[resolved_home]

    bin_dir = os.path.join(resolved_home, "bin")
    try:
        os.makedirs(bin_dir, exist_ok=True)
    except OSError:
        pass

    specs = [
        ("rg", ("rg",), None),
        ("fd", ("fd", "fdfind"), None),
        ("ast-grep", ("ast-grep", "sg"), "ast-grep"),
        ("jq", ("jq",), None),
        ("tree", ("tree",), None),
        ("universal-ctags", ("ctags", "universal-ctags"), "universal ctags"),
    ]

    tools = {}
    for canonical, candidates, required_substr in specs:
        host_path = _find_host_binary(candidates)
        ver = _probe_version_line(host_path) if host_path else ""
        if host_path and required_substr and required_substr not in ver.lower():
            host_path = None
            ver = ""

        link_name = "ctags" if canonical == "universal-ctags" else canonical
        linked_path = os.path.join(bin_dir, link_name)
        if host_path and os.path.isdir(bin_dir):
            try:
                if os.path.islink(linked_path) or os.path.exists(linked_path):
                    if os.path.realpath(linked_path) != os.path.realpath(host_path):
                        os.unlink(linked_path)
                        os.symlink(host_path, linked_path)
                else:
                    os.symlink(host_path, linked_path)
            except OSError:
                linked_path = host_path

        tools[canonical] = {
            "available": bool(host_path),
            "path": linked_path if (host_path and os.path.exists(linked_path)) else host_path,
            "host_path": host_path,
            "version": ver[:80],
        }

    available_names = [name for name, info in tools.items() if info["available"]]
    fallbacks = []
    if not tools["rg"]["available"]:
        fallbacks.append("git-grep/python-regex")
    if not tools["ast-grep"]["available"]:
        fallbacks.append("python-ast")
    if not tools["fd"]["available"]:
        fallbacks.append("os.walk-find")

    manifest = {
        "bin_dir": bin_dir,
        "tools": tools,
        "available": available_names,
        "fallbacks": fallbacks,
    }
    _TOOLCHAIN_CACHE[resolved_home] = manifest
    return manifest


def prepend_toolchain_path(env, home_dir=None):
    """Prepend ``<HOTFIX_HOME>/bin`` (and Homebrew fallback dirs) to ``env['PATH']``."""
    manifest = ensure_recon_toolchain(home_dir=home_dir)
    bin_dir = manifest.get("bin_dir") or ""
    cur_path = str(env.get("PATH") or os.environ.get("PATH") or "/usr/bin:/bin")
    parts = [p for p in cur_path.split(os.pathsep) if p]
    if bin_dir and os.path.isdir(bin_dir) and bin_dir not in parts:
        parts.insert(0, bin_dir)
    env["PATH"] = os.pathsep.join(parts)
    return env


def format_recon_toolchain_header(home_dir=None):
    """Render a single-line Zone 2 summary of available reconnaissance CLI binaries."""
    manifest = ensure_recon_toolchain(home_dir=home_dir)
    avail = manifest.get("available") or []
    fbacks = manifest.get("fallbacks") or []
    avail_txt = ", ".join(avail) if avail else "posix-core"
    if fbacks:
        return "Recon CLI Available: %s (fallbacks active: %s)" % (avail_txt, ", ".join(fbacks))
    return "Recon CLI Available: %s" % avail_txt
