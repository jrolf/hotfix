"""Harness, model, and endpoint catalog for Hotfix Studio."""

import json
import os
import shutil

from hotfix_harness.config import assert_policy_safe_provider, hotfix_home
from hotfix_harness.llm_factory import list_catalog_models, load_models_catalog, resolve_model_spec

from hotfix_studio import vault_bridge


SESSION_PROTOCOLS = {
    "hotfix": "jsonl",
    "pi": "jsonl",
    "qwen-code": "acp",
    "claude-code": "task",
    "codex": "task",
    "opencode": "task",
    "aider": "task",
    "goose": "task",
    "zcode": "task",
    "mini-swe-agent": "task",
}


HARNESS_DEFINITIONS = [
    {
        "id": "hotfix",
        "name": "Hotfix Harness",
        "group": "Hotfix",
        "protocol": "jsonl",
        "summary": "Native Hotfix conversational engine via JSONL RPC (Layer 1 + Layer 2 Studio events).",
    },
    {
        "id": "pi",
        "name": "Pi Coding Agent",
        "group": "Open-Source Harnesses",
        "protocol": "jsonl",
        "summary": "Pi agent in JSONL RPC mode when the pi CLI is on PATH.",
    },
    {
        "id": "qwen-code",
        "name": "Qwen Code",
        "group": "Open-Source Harnesses",
        "protocol": "acp",
        "summary": "Qwen Code via Agent Client Protocol (JSON-RPC 2.0 stdio).",
    },
    {
        "id": "claude-code",
        "name": "Claude Code",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "One-shot task runs through the loopback telemetry gateway.",
    },
    {
        "id": "codex",
        "name": "Codex CLI",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "OpenAI Codex CLI task harness.",
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "OpenCode terminal agent.",
    },
    {
        "id": "aider",
        "name": "Aider",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "Aider diff-editing CLI.",
    },
    {
        "id": "goose",
        "name": "Goose",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "Block goose agent CLI.",
    },
    {
        "id": "zcode",
        "name": "ZCode",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "ZCode agent CLI.",
    },
    {
        "id": "mini-swe-agent",
        "name": "Mini-SWE-Agent",
        "group": "Task Harnesses",
        "protocol": "task",
        "summary": "Mini SWE bash-first agent.",
    },
]

TASK_EXECUTABLE_ENV = {
    "claude-code": "HOTFIX_CLAUDE_CODE_BIN",
    "codex": "HOTFIX_CODEX_BIN",
    "opencode": "HOTFIX_OPENCODE_BIN",
    "aider": "HOTFIX_AIDER_BIN",
    "goose": "HOTFIX_GOOSE_BIN",
    "zcode": "HOTFIX_ZCODE_BIN",
    "mini-swe-agent": "HOTFIX_MINI_SWE_BIN",
    "qwen-code": "HOTFIX_QWEN_CODE_BIN",
    "pi": "HOTFIX_PI_BIN",
}


def resolve_harness_executable(harness_id, user_cfg=None):
    """Return an executable path for harness_id or empty string when not installed."""
    hid = str(harness_id or "").strip().lower()
    if hid == "hotfix":
        return None
    env_key = TASK_EXECUTABLE_ENV.get(hid, "")
    if env_key:
        override = os.environ.get(env_key, "").strip()
        if override and os.path.isfile(override) and os.access(override, os.X_OK):
            return override
    names = {
        "pi": "pi",
        "qwen-code": "qwen",
        "claude-code": "claude",
        "codex": "codex",
        "opencode": "opencode",
        "aider": "aider",
        "goose": "goose",
        "zcode": "zcode",
        "mini-swe-agent": "mini",
    }
    return shutil.which(names.get(hid, hid)) or ""


def harness_health(harness_id, user_cfg=None):
    hid = str(harness_id or "").strip().lower()
    if hid == "hotfix":
        return {"installed": True, "path": "python -m hotfix_harness --mode rpc"}
    exe = resolve_harness_executable(hid, user_cfg=user_cfg)
    return {"installed": bool(exe), "path": exe or ""}


def _read_custom_endpoints(user_cfg):
    cfg = user_cfg or vault_bridge.merge_user_config()
    items = cfg.get("custom_endpoints") or []
    clean = []
    for item in items:
        if isinstance(item, dict) and item.get("id"):
            clean.append(item)
    return clean


def resolve_target_spec(endpoint_id, model_id, user_cfg=None):
    """Resolve upstream base URL, API key, model, and optional OpenRouter routing."""
    cfg = user_cfg or vault_bridge.merge_user_config()
    eid = str(endpoint_id or cfg.get("default_endpoint_id") or "openrouter").strip()
    mid = str(model_id or cfg.get("default_model") or "").strip()
    providers = load_models_catalog()
    custom = _read_custom_endpoints(cfg)
    for ep in custom:
        if ep.get("id") == eid:
            base_url = str(ep.get("base_url") or "").rstrip("/")
            if not base_url.endswith("/v1"):
                base_url = base_url + "/v1" if base_url else base_url
            slot = str(ep.get("api_key_slot") or "OPENROUTER_API_KEY")
            key, _ = vault_bridge.resolve_secret(slot)
            return {
                "endpoint_id": eid,
                "endpoint_name": ep.get("name") or eid,
                "base_url": base_url,
                "api_key": key,
                "model_id": mid or ep.get("default_model") or "default",
                "provider_pin": "",
            }
    if eid in providers:
        body = providers[eid]
        base_url = str(body.get("base_url") or body.get("baseUrl") or "").rstrip("/")
        if base_url and not base_url.endswith("/v1"):
            base_url = base_url + "/v1"
        api_key_ref = str(body.get("apiKey") or body.get("api_key") or "")
        slot = api_key_ref.lstrip("$") if api_key_ref.startswith("$") else "OPENROUTER_API_KEY"
        key, _ = vault_bridge.resolve_secret(slot)
        spec = resolve_model_spec(cfg, provider=eid, model=mid)
        model_row = None
        for row in body.get("models") or []:
            if str(row.get("id")) == (spec.get("model") or mid):
                model_row = row
                break
        routing = None
        cost = None
        if model_row:
            routing = model_row.get("openRouterRouting") or model_row.get("openrouter_routing")
            cost = model_row.get("cost")
        return {
            "endpoint_id": eid,
            "endpoint_name": body.get("name") or eid,
            "base_url": base_url,
            "api_key": key,
            "model_id": spec.get("model") or mid,
            "openRouterRouting": routing,
            "cost": cost,
            "provider_pin": (routing or {}).get("order", [""])[0] if isinstance(routing, dict) else "",
        }
    raise ValueError("Unknown endpoint id: %s" % eid)


def build_public_catalog(user_cfg=None, probe_local=True):
    """Catalog payload for /api/bootstrap (no secret values)."""
    cfg = user_cfg or vault_bridge.merge_user_config()
    models = list_catalog_models(home_dir=hotfix_home())
    harnesses = []
    for row in HARNESS_DEFINITIONS:
        health = harness_health(row["id"], user_cfg=cfg)
        harnesses.append({**row, "health": health})
    endpoints = []
    providers = load_models_catalog()
    for pid, body in providers.items():
        try:
            assert_policy_safe_provider(pid, base_url=body.get("base_url") or body.get("baseUrl"))
        except ValueError:
            continue
        endpoints.append(
            {
                "id": pid,
                "name": body.get("name") or pid,
                "kind": "builtin",
                "base_url": body.get("base_url") or body.get("baseUrl") or "",
            }
        )
    for ep in _read_custom_endpoints(cfg):
        endpoints.append(
            {
                "id": ep.get("id"),
                "name": ep.get("name") or ep.get("id"),
                "kind": "custom_openai",
                "base_url": ep.get("base_url") or "",
            }
        )
    mlx = {"reachable": False}
    if probe_local:
        from hotfix_studio import control_room

        mlx = control_room.mlx_local_status()
    return {
        "harnesses": harnesses,
        "models": models,
        "endpoints": endpoints,
        "defaults": {
            "harness_id": cfg.get("default_harness") or "hotfix",
            "model_id": cfg.get("default_model") or "qwen/qwen4-35b-a3b",
            "endpoint_id": cfg.get("default_endpoint_id") or "openrouter",
        },
        "mlx_local": mlx,
        "secrets": vault_bridge.list_secret_status(),
    }