"""Studio UI state and secret bridge via hotfix_harness sovereignty APIs."""

import json
import os

from hotfix_harness.config import (
    assert_policy_safe_provider,
    hotfix_home,
    load_config,
    save_user_settings,
)
from hotfix_harness.sovereignty import (
    delete_secret,
    list_secret_names,
    resolve_secret_with_source,
    set_secret,
)


def studio_dir():
    """Return ``<HOTFIX_HOME>/studio`` creating it when needed."""
    path = os.path.join(hotfix_home(), "studio")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _studio_settings_path():
    return os.path.join(studio_dir(), "settings.json")


def load_studio_settings():
    """Load Studio-specific UI settings (recent workspaces, arena metadata, custom endpoints)."""
    path = _studio_settings_path()
    if not os.path.isfile(path):
        return {
            "recent_workspaces": [],
            "arena_runs": [],
            "custom_endpoints": [],
            "default_harness": "hotfix",
            "default_model": "qwen/qwen4-35b-a3b",
            "default_endpoint_id": "openrouter",
            "turn_timeout_sec": 180,
            "max_turns_per_run": 0,
            "context_cap_tokens": 50000,
            "max_cost_usd": 0.0,
        }
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_studio_settings(settings):
    """Persist Studio UI settings atomically."""
    path = _studio_settings_path()
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, indent=2)
    os.replace(temp, path)
    return settings


def merge_user_config(cwd=None):
    """Merge harness user settings with Studio overlay for catalog and session defaults."""
    base = load_config(cwd=cwd)
    studio = load_studio_settings()
    merged = dict(base)
    for key in (
        "recent_workspaces",
        "custom_endpoints",
        "default_harness",
        "default_model",
        "default_endpoint_id",
        "turn_timeout_sec",
        "max_turns_per_run",
        "context_cap_tokens",
        "max_cost_usd",
    ):
        if key in studio:
            merged[key] = studio[key]
    return merged


def save_merged_user_config(patch, cwd=None):
    """Update Studio settings file with allowed keys."""
    studio = load_studio_settings()
    allowed = (
        "recent_workspaces",
        "arena_runs",
        "custom_endpoints",
        "default_harness",
        "default_model",
        "default_endpoint_id",
        "turn_timeout_sec",
        "max_turns_per_run",
        "context_cap_tokens",
        "max_cost_usd",
    )
    for key in allowed:
        if key in patch:
            studio[key] = patch[key]
    save_studio_settings(studio)
    harness_patch = {}
    for key in ("default_provider", "default_model", "thinking_level"):
        if key in patch:
            harness_patch[key] = patch[key]
    if harness_patch:
        save_user_settings(harness_patch)
    return merge_user_config(cwd=cwd)


def record_recent_workspace(workspace_dir):
    """Push workspace_dir to the front of recent_workspaces (deduped, max 12)."""
    resolved = os.path.abspath(os.path.expanduser(str(workspace_dir or "")))
    cfg = load_studio_settings()
    recent = [p for p in (cfg.get("recent_workspaces") or []) if p != resolved]
    recent.insert(0, resolved)
    cfg["recent_workspaces"] = recent[:12]
    save_studio_settings(cfg)
    return cfg["recent_workspaces"]


def resolve_secret(slot_name):
    """Resolve a secret by canonical name; returns (value, source_label). Value may be empty."""
    value, source = resolve_secret_with_source(str(slot_name or "").strip())
    return value or "", source or ""


def list_secret_status():
    """Return secret names and source labels never echoing values."""
    names = list_secret_names()
    rows = []
    for name in names:
        _, source = resolve_secret_with_source(name)
        rows.append({"name": name, "source": source or "unknown"})
    return rows


def save_vault_secret(name, value):
    """Store a write-only secret under ~/.hotfix/secrets.json (0600)."""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("Secret name is required.")
    set_secret(clean, str(value or ""))
    return {"ok": True, "name": clean}


def delete_vault_secret(name):
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("Secret name is required.")
    delete_secret(clean)
    return {"ok": True, "name": clean}


def validate_endpoint_profile(endpoint):
    """Policy-check a custom endpoint dict before persisting."""
    ep = endpoint if isinstance(endpoint, dict) else {}
    eid = str(ep.get("id") or "").strip()
    base_url = str(ep.get("base_url") or ep.get("baseUrl") or "").strip()
    model_id = str(ep.get("default_model") or "default").strip()
    violations = []
    try:
        assert_policy_safe_provider(eid or "custom", base_url=base_url, model_id=model_id, config=None)
    except ValueError as exc:
        violations.append(str(exc))
    return {"ok": not violations, "violations": violations}


def scratch_arena_meta_path():
    return os.path.join(studio_dir(), "arena_runs.json")


def load_arena_runs():
    path = scratch_arena_meta_path()
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_arena_runs(runs):
    path = scratch_arena_meta_path()
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(runs, handle, indent=2)
    os.replace(temp, path)
    return runs