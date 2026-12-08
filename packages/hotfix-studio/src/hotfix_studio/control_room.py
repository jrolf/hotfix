"""Read-only local compute and provider readiness probes for the Control Room."""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

from hotfix_harness.sovereignty import resolve_secret_with_source, redact_object

from hotfix_studio import vault_bridge


MLX_LOCAL_PORT = int(os.environ.get("HOTFIX_MLX_PORT", "8741") or "8741")
OLLAMA_PORT = int(os.environ.get("HOTFIX_OLLAMA_PORT", "11434") or "11434")


def http_json(url, headers=None, timeout=2.0):
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def run_text(args, timeout=5):
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return done.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def mlx_local_status():
    """Probe local MLX serving endpoint /health on loopback (default port 8741)."""
    url = "http://127.0.0.1:%d/health" % MLX_LOCAL_PORT
    health = http_json(url)
    if health is None:
        return {"reachable": False, "port": MLX_LOCAL_PORT}
    serving = health.get("serving") or {}
    return {
        "reachable": True,
        "port": MLX_LOCAL_PORT,
        "ready": bool(health.get("inference_ready")),
        "model": serving.get("display_name") or "",
        "backend": serving.get("backend") or "",
        "context_limit": serving.get("context_limit"),
    }


def ollama_resident_warning():
    """Monitor-only: warn when Ollama is running and holding models in RAM."""
    process_found = bool(run_text(["pgrep", "-f", "ollama serve"]).strip())
    status = http_json("http://127.0.0.1:%d/api/ps" % OLLAMA_PORT, timeout=1.0)
    loaded = []
    total_bytes = 0
    if status:
        for model in status.get("models", []):
            loaded.append(model.get("name"))
            total_bytes += model.get("size", 0)
    return {
        "running": process_found or status is not None,
        "loaded": loaded,
        "loaded_gb": round(total_bytes / 1e9, 1),
        "warning": bool(loaded),
    }


def memory_status():
    """Return RAM and swap heuristics (macOS vm_stat when available)."""
    total = int(run_text(["sysctl", "-n", "hw.memsize"]).strip() or 0)
    vm = run_text(["vm_stat"])
    if not vm:
        return {"total_gb": 0.0, "used_gb": 0.0, "level": "unknown"}
    page_match = re.search(r"page size of (\d+) bytes", vm)
    page = int(page_match.group(1)) if page_match else 16384

    def pages(label):
        match = re.search(r"^%s:\s+(\d+)\." % re.escape(label), vm, re.M)
        return int(match.group(1)) if match else 0

    used_pages = pages("Pages active") + pages("Pages wired down") + pages("Pages occupied by compressor")
    swap = run_text(["sysctl", "-n", "vm.swapusage"])
    swap_used = re.search(r"used = ([\d.]+)([MG])", swap)

    def gigabytes(match):
        if not match:
            return 0.0
        value = float(match.group(1))
        return value if match.group(2) == "G" else value / 1024

    swap_used_gb = gigabytes(swap_used)
    level = "ok" if swap_used_gb < 2 else ("warn" if swap_used_gb < 8 else "high")
    return {
        "total_gb": round(total / 1e9, 1),
        "used_gb": round(used_pages * page / 1e9, 1),
        "swap_used_gb": round(swap_used_gb, 1),
        "level": level,
    }


def provider_credentials_status():
    """Return key presence booleans and source labels, never secret values."""
    names = [
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "AI_SERVER_API_KEY",
        "BRAVE_API_KEY",
    ]
    rows = []
    for name in names:
        _, source = resolve_secret_with_source(name)
        found = bool(source and source != "missing")
        rows.append({"name": name, "found": found, "source": source if found else ""})
    return rows


def snapshot():
    """Aggregate control room picture (read-only)."""
    return redact_object(
        {
            "mlx_local": mlx_local_status(),
            "ollama": ollama_resident_warning(),
            "memory": memory_status(),
            "credentials": provider_credentials_status(),
            "vault_secrets": vault_bridge.list_secret_status(),
            "time": time.time(),
        }
    )