"""Step-zero onboarding, local model discovery, connection verification, and error translation.

This module sits purely in ``hotfix_coder`` on top of ``hotfix_harness`` primitives so the
headless ``hotfix_harness`` engine remains untouched while every human-facing terminal surface
(full-screen Textual interface, Rich/plain REPL, 3-pane workbench, ``hotfix setup``, and
one-shot ``hotfix -p`` runs) shares one coherent model-connection and error-recovery brain.

Core responsibilities:

1. Pre-flight readiness (``check_model_readiness``): inspect the active provider and model
   before a turn runs so unconfigured installs never fire doomed unauthenticated HTTP calls or
   pollute session history with raw JSON ``401`` blobs.
2. Policy-respecting local discovery (``list_local_provider_options``): filter catalog and user
   local providers through ``assert_policy_safe_provider`` (honoring ``disallowed_local_backends``
   and ``allowed_local_ports`` in ``settings.json``) and perform fast read-only loopback probes
   to highlight already-running local servers without ever starting or loading a model.
3. Live handshake verification (``verify_provider_connection``): validate pasted API keys and
   local server URLs in ~2 seconds before saving so typos, wrong key prefixes, or offline ports
   are caught immediately inside setup.
4. Universal failure translation (``classify_turn_failure``): convert synthetic ``(No reply:
   the model call to ... failed: ...)`` strings and raw HTTP / socket / missing-secret errors
   into plain-English explanations and concrete recovery actions.
5. Program removal (``run_cli_removal``): ``hotfix uninstall`` drops the uv, Homebrew, pipx,
   or pip install and the ``hotfix`` / ``hfx`` shims while leaving ``~/.hotfix`` in place.
   ``hotfix nuke`` does that and then deletes the data directory. Neither command removes
   ``uv``, the Python runtime, or an editable source checkout.
"""

import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from hotfix_harness.config import (
    assert_policy_safe_provider,
    hotfix_home,
    is_local_host,
    load_config,
    save_user_settings,
)
from hotfix_harness.llm_factory import (
    _resolve_ai_server_key,
    load_models_catalog,
    resolve_model_spec,
)
from hotfix_harness.sovereignty.credentials import save_credential, secrets_file_path
from hotfix_harness.sovereignty.secrets import resolve_secret_with_source


KNOWN_LOCAL_PROVIDERS = ("ai-server-01", "vllm", "sglang", "llamacpp", "ollama")

NO_REPLY_PREFIX = "(No reply: the model call to "
_NO_REPLY_RE = re.compile(
    r"^\(No reply:\s*the model call to\s+([^\s/]+)/(\S+)\s+failed:\s*(.*)\)\s*$",
    re.DOTALL,
)
_HTTP_STATUS_RE = re.compile(r"\bHTTP\s+(\d{3})\b", re.IGNORECASE)
_SECRET_NAME_RE = re.compile(r"\b([A-Z][A-Z0-9_]{2,}_(?:API_KEY|TOKEN|SECRET|KEY))\b")


def uses_runtime_llm_builder(engine):
    """Return True when ``engine`` uses the real network ``session_factory`` LLM builder.

    Unit tests and custom library callers inject fake ``llm_builder`` functions directly into
    ``StrategistSession`` so conversations run offline without API keys. Checking the builder's
    defining module keeps existing offline unit tests hermetic while activating readiness guards
    automatically for every real CLI, REPL, and TUI session built through ``build_session``.
    """
    session = getattr(engine, "session", None)
    builder = getattr(session, "llm_builder", None)
    if builder is None:
        return False
    module_name = str(getattr(builder, "__module__", "") or "")
    return module_name == "hotfix_harness.session_factory"


def provider_secret_slot(provider_id, provider_entry=None):
    """Return the secret slot name (such as ``OPENROUTER_API_KEY``) for ``provider_id``, or ``""``.

    Literal non-placeholder values like ``"local"`` return ``""`` because those OpenAI-compatible
    local servers do not require a stored secret by default.

    Example::

        >>> provider_secret_slot("openrouter", {"apiKey": "$OPENROUTER_API_KEY"})
        'OPENROUTER_API_KEY'
        >>> provider_secret_slot("vllm", {"apiKey": "local"})
        ''
    """
    entry = provider_entry if isinstance(provider_entry, dict) else {}
    raw_ref = str(entry.get("apiKey") or "").strip()
    if raw_ref.startswith("$"):
        return raw_ref.lstrip("$").strip()
    if raw_ref:
        return ""

    prov = str(provider_id or "").strip()
    if prov == "openrouter":
        return "OPENROUTER_API_KEY"
    if prov == "ai-server-01":
        return "AI_SERVER_API_KEY"
    if prov == "ai-server-mbp":
        return "AI_SERVER_MBP_API_KEY"
    return ""


def is_local_provider(provider_id, base_url=""):
    """Return True when ``provider_id`` or ``base_url`` targets a local or LAN OpenAI-compatible server."""
    prov = str(provider_id or "").strip().lower()
    if prov in KNOWN_LOCAL_PROVIDERS:
        return True
    if not base_url:
        return False
    parsed = urllib.parse.urlparse(str(base_url))
    if is_local_host(parsed.hostname):
        return True
    host = str(parsed.hostname or "").lower()
    if host.endswith(".ts.net") or host.startswith("192.168.") or host.startswith("10."):
        return True
    return False


def _resolve_slot(slot_name, env=None, home_dir=None):
    """Resolve ``slot_name`` across secrets.json, env, .env, Keychain, and AI-SERVER helper."""
    clean = str(slot_name or "").lstrip("$").strip()
    if not clean:
        return "", ""
    value, source = resolve_secret_with_source(clean, env=env, home_dir=home_dir)
    if not value and clean == "AI_SERVER_API_KEY":
        helper_val = _resolve_ai_server_key()
        if helper_val:
            return helper_val, "AI-SERVER helper"
    return value, source


def _origin_base(base_url):
    """Return ``scheme://netloc`` for ``base_url`` so ``/health`` can be checked alongside ``/v1``."""
    parsed = urllib.parse.urlparse(str(base_url or "").strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return "%s://%s" % (parsed.scheme, parsed.netloc)


def _http_get_json(url, headers=None, timeout=1.0):
    """Perform a read-only GET request and return ``(status_code, parsed_json_or_none, error_text)``."""
    req_headers = {"Accept": "application/json"}
    if isinstance(headers, dict):
        req_headers.update(headers)
    request = urllib.request.Request(url, headers=req_headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as response:
            status = int(getattr(response, "status", 200) or 200)
            raw = response.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except ValueError:
                payload = None
            return status, payload, ""
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except OSError:
            body = ""
        parsed_err = None
        if body.strip():
            try:
                parsed_err = json.loads(body)
            except ValueError:
                parsed_err = None
        return int(exc.code), parsed_err, body or str(exc)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        return 0, None, str(reason)


def probe_local_endpoint(base_url, api_key="", timeout=0.4):
    """Read-only probe against an OpenAI-compatible local server (never starts or loads models).

    Checks ``<base_url>/models`` (and ``<origin>/health`` when available) under ``timeout`` seconds.
    Returns a plain dict with ``reachable``, ``auth_required``, ``ready``, ``models``, and ``detail``.
    """
    clean_base = str(base_url or "").rstrip("/")
    if not clean_base:
        return {
            "reachable": False,
            "auth_required": False,
            "ready": False,
            "models": [],
            "detail": "No base URL configured.",
        }

    headers = {}
    if api_key:
        headers["Authorization"] = "Bearer %s" % api_key

    models_url = clean_base + "/models"
    status, payload, err_text = _http_get_json(models_url, headers=headers, timeout=timeout)

    detected_models = []
    if status in (401, 403):
        return {
            "reachable": True,
            "auth_required": True,
            "ready": False,
            "models": [],
            "detail": "Server responded with HTTP %d (API key required)." % status,
        }

    if 200 <= status < 300:
        if isinstance(payload, dict):
            data_rows = payload.get("data")
            if isinstance(data_rows, list):
                for row in data_rows:
                    if isinstance(row, dict) and row.get("id"):
                        detected_models.append(str(row["id"]))
        origin = _origin_base(clean_base)
        if origin:
            h_status, h_payload, _ = _http_get_json(origin + "/health", headers=headers, timeout=timeout)
            if 200 <= h_status < 300 and isinstance(h_payload, dict):
                serving = h_payload.get("serving") or {}
                display = serving.get("display_name") or serving.get("model") or ""
                if display and display not in detected_models:
                    detected_models.insert(0, str(display))
                if h_payload.get("inference_ready") is False:
                    return {
                        "reachable": True,
                        "auth_required": False,
                        "ready": False,
                        "models": detected_models,
                        "detail": "Server is running at %s, waiting for a model to be mounted." % clean_base,
                    }
        return {
            "reachable": True,
            "auth_required": False,
            "ready": True,
            "models": detected_models,
            "detail": "Connected to %s." % clean_base,
        }

    origin = _origin_base(clean_base)
    if origin:
        h_status, h_payload, _ = _http_get_json(origin + "/health", headers=headers, timeout=timeout)
        if h_status in (401, 403):
            return {
                "reachable": True,
                "auth_required": True,
                "ready": False,
                "models": [],
                "detail": "Server at %s requires an API key (HTTP %d)." % (clean_base, h_status),
            }
        if 200 <= h_status < 300:
            serving = (h_payload or {}).get("serving") if isinstance(h_payload, dict) else {}
            display = (serving or {}).get("display_name") or ""
            if display:
                detected_models.append(str(display))
            inf_ready = True
            if isinstance(h_payload, dict) and h_payload.get("inference_ready") is False:
                inf_ready = False
            return {
                "reachable": True,
                "auth_required": False,
                "ready": inf_ready,
                "models": detected_models,
                "detail": (
                    "Connected to %s." % clean_base
                    if inf_ready
                    else "Server is running at %s, waiting for a model to be mounted." % clean_base
                ),
            }

    return {
        "reachable": False,
        "auth_required": False,
        "ready": False,
        "models": [],
        "detail": err_text or ("No response from %s." % clean_base),
    }


def list_local_provider_options(config=None, probe=True, timeout=0.35, home_dir=None, cwd=None):
    """Return policy-allowed local model server presets, sorted with live reachable servers first.

    Respects ``disallowed_local_backends`` and ``allowed_local_ports`` from ``config`` so a user
    or workstation policy never sees or probes disallowed local backends.
    """
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    ordered_ids = []
    for pid in KNOWN_LOCAL_PROVIDERS:
        if pid in catalog:
            ordered_ids.append(pid)
    for pid in sorted(catalog.keys()):
        if pid not in ordered_ids:
            entry = catalog.get(pid) or {}
            b_url = entry.get("base_url") or entry.get("baseUrl") or ""
            if is_local_provider(pid, b_url):
                ordered_ids.append(pid)

    options = []
    for pid in ordered_ids:
        entry = catalog.get(pid) or {}
        base_url = str(entry.get("base_url") or entry.get("baseUrl") or "").strip()
        if not base_url and pid == "ai-server-01":
            base_url = "http://localhost:8741/v1"
        models = entry.get("models") or []
        default_mod = str((models[0].get("id") if models else "") or "default").strip()
        try:
            assert_policy_safe_provider(pid, base_url=base_url, model_id=default_mod, config=config)
        except ValueError:
            continue

        slot = provider_secret_slot(pid, entry)
        key_val, key_source = _resolve_slot(slot, home_dir=home_dir) if slot else ("", "")
        probe_info = {
            "reachable": False,
            "auth_required": False,
            "ready": False,
            "models": [],
            "detail": "",
        }
        if probe and base_url:
            probe_info = probe_local_endpoint(base_url, api_key=key_val, timeout=timeout)

        catalog_model_ids = [
            str(m.get("id")).strip()
            for m in models
            if isinstance(m, dict) and str(m.get("id") or "").strip()
        ]
        detected = list(probe_info["models"])
        recommended_model = default_mod
        if pid != "ai-server-01" and detected:
            recommended_model = detected[0]
        elif not recommended_model and detected:
            recommended_model = detected[0]

        options.append({
            "provider": pid,
            "name": str(entry.get("name") or pid),
            "base_url": base_url,
            "default_model": recommended_model,
            "catalog_models": catalog_model_ids,
            "detected_models": detected,
            "secret_slot": slot,
            "key_configured": bool(key_val),
            "key_source": key_source,
            "reachable": bool(probe_info["reachable"]),
            "auth_required": bool(probe_info["auth_required"]),
            "ready": bool(probe_info["ready"]),
            "detail": str(probe_info["detail"] or ""),
        })

    options.sort(
        key=lambda row: (
            not row["ready"],
            not row["reachable"],
            row["provider"] in KNOWN_LOCAL_PROVIDERS and row["provider"] != "ai-server-01",
            row["provider"] != "ai-server-01",
        )
    )
    return options


def provider_readiness_map(config=None, home_dir=None, cwd=None, env=None):
    """Return a zero-network readiness summary per catalog provider for ``ModelPickerModal`` badges.

    Remote providers check secret presence immediately in memory/disk; local providers are labeled
    ``local`` (or ``key set`` when an optional local key is configured) without blocking UI open.
    """
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    summary = {}
    for pid, entry in catalog.items():
        base_url = str((entry or {}).get("base_url") or (entry or {}).get("baseUrl") or "")
        slot = provider_secret_slot(pid, entry)
        local_flag = is_local_provider(pid, base_url)
        if local_flag:
            key_val, key_src = _resolve_slot(slot, env=env, home_dir=home_dir) if slot else ("", "")
            summary[pid] = {
                "ready": True,
                "is_local": True,
                "secret_slot": slot,
                "badge": "local (%s)" % key_src if key_val else "local server",
            }
        elif slot:
            key_val, key_src = _resolve_slot(slot, env=env, home_dir=home_dir)
            summary[pid] = {
                "ready": bool(key_val),
                "is_local": False,
                "secret_slot": slot,
                "badge": "ready" if key_val else ("needs %s" % slot),
            }
        else:
            summary[pid] = {
                "ready": True,
                "is_local": False,
                "secret_slot": "",
                "badge": "ready",
            }
    return summary


def check_model_readiness(engine, probe_local=True, timeout=0.4, home_dir=None, env=None):
    """Inspect whether ``engine``'s active model provider is ready to serve a turn.

    Returns a plain dict with ``ready`` (bool), ``reason`` (``"ready"``, ``"missing_api_key"``,
    or ``"local_unreachable"``), provider/model metadata, ``secret_slot``, and human guidance.
    """
    config = engine.session.config
    cwd = getattr(engine.session, "cwd", None)
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    spec = resolve_model_spec(config, role="strategist")

    provider_id = str(spec.get("provider") or "openrouter")
    model_id = str(spec.get("model") or "")
    base_url = str(spec.get("base_url") or "")
    entry = catalog.get(provider_id) or {}
    provider_label = str(entry.get("name") or provider_id)
    slot = provider_secret_slot(provider_id, entry)
    local_flag = is_local_provider(provider_id, base_url)

    key_val, key_source = _resolve_slot(slot, env=env, home_dir=home_dir) if slot else ("", "")
    if not key_val and spec.get("api_key") and not str(entry.get("apiKey") or "").startswith("$"):
        if str(spec.get("api_key")) != "local":
            key_val = str(spec["api_key"])
            key_source = "models.json"

    if local_flag:
        if not probe_local:
            return {
                "ready": True,
                "reason": "ready",
                "provider": provider_id,
                "provider_name": provider_label,
                "model": model_id,
                "base_url": base_url,
                "is_local": True,
                "secret_slot": slot,
                "secret_source": key_source,
                "headline": "Using local provider %s/%s." % (provider_id, model_id),
                "guidance": "",
            }
        probe_res = probe_local_endpoint(base_url, api_key=key_val, timeout=timeout)
        if probe_res["ready"]:
            return {
                "ready": True,
                "reason": "ready",
                "provider": provider_id,
                "provider_name": provider_label,
                "model": model_id,
                "base_url": base_url,
                "is_local": True,
                "secret_slot": slot,
                "secret_source": key_source,
                "detected_models": probe_res["models"],
                "headline": "Connected to %s (%s)." % (provider_label, base_url),
                "guidance": "",
            }
        if probe_res["auth_required"]:
            needed_slot = slot or "AI_SERVER_API_KEY"
            return {
                "ready": False,
                "reason": "missing_api_key",
                "provider": provider_id,
                "provider_name": provider_label,
                "model": model_id,
                "base_url": base_url,
                "is_local": True,
                "secret_slot": needed_slot,
                "secret_source": "",
                "headline": "Local model server %s requires %s." % (provider_label, needed_slot),
                "guidance": (
                    "Enter %s to authenticate with %s, or switch to OpenRouter / another model."
                    % (needed_slot, base_url)
                ),
            }
        return {
            "ready": False,
            "reason": "local_unreachable",
            "provider": provider_id,
            "provider_name": provider_label,
            "model": model_id,
            "base_url": base_url,
            "is_local": True,
            "secret_slot": slot,
            "secret_source": key_source,
            "headline": "Local model server %s is not reachable at %s." % (provider_label, base_url),
            "guidance": (
                "%s Start or mount your local model server, pick another local endpoint, "
                "or connect OpenRouter." % probe_res["detail"]
            ).strip(),
        }

    if slot and not key_val:
        if provider_id == "openrouter":
            headline = "Connect an AI model to get started (OPENROUTER_API_KEY is not set)."
            guidance = (
                "Paste an OpenRouter API key (from https://openrouter.ai/keys) to unlock the cloud "
                "model catalog, or connect directly to a locally running model server."
            )
        else:
            headline = "API key %s is not set for provider %s." % (slot, provider_label)
            guidance = (
                "Add %s in ~/.hotfix/secrets.json (mode 0600), switch to OpenRouter, "
                "or connect to a local model server." % slot
            )
        return {
            "ready": False,
            "reason": "missing_api_key",
            "provider": provider_id,
            "provider_name": provider_label,
            "model": model_id,
            "base_url": base_url,
            "is_local": False,
            "secret_slot": slot,
            "secret_source": "",
            "headline": headline,
            "guidance": guidance,
        }

    return {
        "ready": True,
        "reason": "ready",
        "provider": provider_id,
        "provider_name": provider_label,
        "model": model_id,
        "base_url": base_url,
        "is_local": False,
        "secret_slot": slot,
        "secret_source": key_source,
        "headline": "Connected to %s/%s." % (provider_id, model_id),
        "guidance": "",
    }


def verify_provider_connection(provider_id, base_url="", api_key="", timeout=3.0):
    """Run a fast live handshake against ``provider_id`` before persisting setup changes.

    Returns ``{"ok": bool, "message": str, "models": list, "network_error": bool, "auth_required": bool}``.
    """
    prov = str(provider_id or "").strip()
    clean_key = str(api_key or "").strip()
    clean_url = str(base_url or "").strip().rstrip("/")

    if prov == "openrouter" or "openrouter.ai" in clean_url:
        if not clean_key:
            return {
                "ok": False,
                "message": "Enter your OpenRouter API key (starts with sk-or-...).",
                "models": [],
                "network_error": False,
                "auth_required": True,
            }
        target_base = clean_url or os.environ.get("OPENROUTER_BASE_URL", "").strip().rstrip("/") or "https://openrouter.ai/api/v1"
        headers = {"Authorization": "Bearer %s" % clean_key}
        status, payload, err_text = _http_get_json(target_base + "/key", headers=headers, timeout=timeout)
        if 200 <= status < 300:
            return {
                "ok": True,
                "message": "OpenRouter key verified.",
                "models": [],
                "network_error": False,
                "auth_required": False,
            }
        if status in (401, 403):
            detail = _extract_clean_error_message(payload, err_text)
            return {
                "ok": False,
                "message": "OpenRouter rejected that key (HTTP %d%s). Check https://openrouter.ai/keys."
                % (status, ": %s" % detail if detail else ""),
                "models": [],
                "network_error": False,
                "auth_required": True,
            }
        if status == 0:
            return {
                "ok": False,
                "message": "Could not reach OpenRouter (%s). Check your internet connection." % err_text,
                "models": [],
                "network_error": True,
                "auth_required": False,
            }
        return {
            "ok": True,
            "message": "Saved key (OpenRouter returned HTTP %d on /key check)." % status,
            "models": [],
            "network_error": False,
            "auth_required": False,
        }

    if is_local_provider(prov, clean_url):
        probe_res = probe_local_endpoint(clean_url, api_key=clean_key, timeout=timeout)
        if probe_res["ready"]:
            models = probe_res["models"]
            suffix = " Serving: %s" % ", ".join(models[:3]) if models else ""
            return {
                "ok": True,
                "message": "Connected to %s.%s" % (clean_url, suffix),
                "models": models,
                "network_error": False,
                "auth_required": False,
            }
        if probe_res["auth_required"]:
            return {
                "ok": False,
                "message": "Local server at %s requires an API key (HTTP 401)." % clean_url,
                "models": [],
                "network_error": False,
                "auth_required": True,
            }
        return {
            "ok": False,
            "message": probe_res["detail"] or ("Could not reach %s." % clean_url),
            "models": probe_res["models"],
            "network_error": not probe_res["reachable"],
            "auth_required": False,
        }

    if not clean_url:
        return {
            "ok": bool(clean_key),
            "message": "Key ready to save." if clean_key else "Enter an API key.",
            "models": [],
            "network_error": False,
            "auth_required": not bool(clean_key),
        }

    headers = {"Authorization": "Bearer %s" % clean_key} if clean_key else {}
    status, payload, err_text = _http_get_json(clean_url + "/models", headers=headers, timeout=timeout)
    if 200 <= status < 300:
        found = []
        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
            for item in payload["data"]:
                if isinstance(item, dict) and item.get("id"):
                    found.append(str(item["id"]))
        return {
            "ok": True,
            "message": "Connected to %s." % clean_url,
            "models": found,
            "network_error": False,
            "auth_required": False,
        }
    if status in (401, 403):
        return {
            "ok": False,
            "message": "Endpoint %s rejected the API key (HTTP %d)." % (clean_url, status),
            "models": [],
            "network_error": False,
            "auth_required": True,
        }
    return {
        "ok": False,
        "message": "Could not verify %s (%s)." % (clean_url, err_text or ("HTTP %d" % status)),
        "models": [],
        "network_error": status == 0,
        "auth_required": False,
    }


def save_custom_local_provider(provider_id, base_url, model_id, name="", api_key_slot="", config=None, home_dir=None):
    """Validate and persist a custom OpenAI-compatible endpoint into ``<HOTFIX_HOME>/models.json``.

    Enforces ``assert_policy_safe_provider`` before writing so user or workstation local-serving
    policies are never bypassed.
    """
    prov = str(provider_id or "local-custom").strip().lower()
    prov = re.sub(r"[^a-z0-9_-]+", "-", prov).strip("-") or "local-custom"
    clean_url = str(base_url or "").strip().rstrip("/")
    if not clean_url:
        raise ValueError("Base URL is required (for example http://localhost:8000/v1).")
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Base URL must start with http:// or https:// (for example http://localhost:8000/v1).")

    mod = str(model_id or "default").strip() or "default"
    assert_policy_safe_provider(prov, base_url=clean_url, model_id=mod, config=config)

    target_home = home_dir or hotfix_home()
    os.makedirs(target_home, exist_ok=True)
    models_path = os.path.join(target_home, "models.json")
    doc = {}
    if os.path.exists(models_path):
        try:
            with open(models_path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                doc = loaded
        except (OSError, ValueError):
            doc = {}

    providers = doc.get("providers")
    if not isinstance(providers, dict):
        providers = {}
        doc["providers"] = providers

    existing = providers.get(prov) if isinstance(providers.get(prov), dict) else {}
    existing_models = list(existing.get("models") or [])
    if not any(isinstance(m, dict) and m.get("id") == mod for m in existing_models):
        existing_models.insert(
            0,
            {
                "id": mod,
                "name": mod,
                "reasoning": True,
                "contextWindow": 32768,
                "maxTokens": 8192,
            },
        )

    api_key_field = ("$%s" % api_key_slot.lstrip("$")) if api_key_slot else "local"
    providers[prov] = {
        "name": str(name or existing.get("name") or ("Local (%s)" % clean_url)),
        "baseUrl": clean_url,
        "api": "openai-completions",
        "apiKey": api_key_field,
        "compat": dict(
            existing.get("compat")
            or {
                "supportsStore": False,
                "supportsDeveloperRole": False,
                "supportsStrictMode": False,
                "supportsUsageInStreaming": True,
                "maxTokensField": "max_tokens",
                "thinkingFormat": "qwen-chat-template",
            }
        ),
        "models": existing_models,
    }

    tmp_path = models_path + ".tmp.%d" % os.getpid()
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")
    os.replace(tmp_path, models_path)
    return {"provider": prov, "model": mod, "base_url": clean_url, "path": models_path}


def _extract_clean_error_message(parsed_json, raw_text):
    """Extract a readable single-sentence message from a JSON error body without raw braces."""
    if isinstance(parsed_json, dict):
        err_obj = parsed_json.get("error")
        if isinstance(err_obj, dict) and err_obj.get("message"):
            return str(err_obj["message"]).strip()
        if isinstance(err_obj, str) and err_obj.strip():
            return err_obj.strip()
        if parsed_json.get("message"):
            return str(parsed_json["message"]).strip()

    text = str(raw_text or "").strip()
    if "{" in text and "}" in text:
        brace_start = text.find("{")
        brace_end = text.rfind("}")
        snippet = text[brace_start : brace_end + 1]
        try:
            embedded = json.loads(snippet)
            extracted = _extract_clean_error_message(embedded, "")
            if extracted:
                return extracted
        except ValueError:
            pass
    first = text.splitlines()[0].strip() if text else ""
    if len(first) > 200:
        return first[:197] + "..."
    return first


def classify_turn_failure(reply="", error="", config=None, cwd=None, home_dir=None, env=None):
    """Translate raw model/API turn failures into plain-English guidance and structured actions.

    Returns ``None`` when the turn completed normally, or a dictionary with:
      - ``kind``: ``"missing_api_key"``, ``"invalid_api_key"``, ``"insufficient_credits"``,
        ``"local_unreachable"``, ``"rate_limited"``, ``"model_unavailable"``, or ``"api_error"``
      - ``title``: short card heading (e.g. ``"Connect an AI Model"`` or ``"API Key Rejected"``)
      - ``summary``: clear plain-English explanation of what went wrong
      - ``steps``: list of concrete, jargon-free remediation steps
      - ``technical``: compact one-line status string without raw JSON blobs
      - ``provider``, ``model``, ``secret_slot``
      - ``actions``: list of ``{"id": ..., "label": ...}`` dicts for interactive UI buttons
    """
    clean_reply = str(reply or "").strip()
    clean_err = str(error or "").strip()

    provider = ""
    model = ""
    raw_detail = ""

    match = _NO_REPLY_RE.match(clean_reply)
    if match:
        provider = match.group(1).strip()
        model = match.group(2).strip()
        raw_detail = match.group(3).strip()
    elif clean_reply.startswith(NO_REPLY_PREFIX):
        raw_detail = clean_reply
    elif clean_err:
        raw_detail = clean_err
    else:
        return None

    cfg = config or {}
    if not provider:
        provider = str(cfg.get("default_provider") or "openrouter")
    if not model:
        model = str(cfg.get("default_model") or "")

    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    entry = catalog.get(provider) or {}
    provider_label = str(entry.get("name") or provider)
    base_url = str(entry.get("base_url") or entry.get("baseUrl") or "")
    if not base_url and provider == "ai-server-01":
        base_url = "http://localhost:8741/v1"
    elif not base_url and provider == "openrouter":
        base_url = "https://openrouter.ai/api/v1"

    slot = provider_secret_slot(provider, entry)
    explicit_secret_match = _SECRET_NAME_RE.search(raw_detail)
    if not slot and explicit_secret_match:
        slot = explicit_secret_match.group(1)

    key_val, key_source = _resolve_slot(slot, env=env, home_dir=home_dir) if slot else ("", "")
    local_flag = is_local_provider(provider, base_url)

    status_match = _HTTP_STATUS_RE.search(raw_detail)
    http_code = int(status_match.group(1)) if status_match else 0
    upstream_msg = _extract_clean_error_message(None, raw_detail)
    lowered = (raw_detail + " " + upstream_msg).lower()

    target_label = "%s/%s" % (provider, model) if model else provider
    sec_path = secrets_file_path(home_dir)

    # 1. Missing or rejected API key (HTTP 401 / 403 or explicit missing-key error)
    is_auth_failure = (
        http_code in (401, 403)
        or "no api key" in lowered
        or "invalid api key" in lowered
        or "missing api key" in lowered
        or "authorization header" in lowered
        or "unauthorized" in lowered
        or "authentication" in lowered
    )
    if is_auth_failure:
        effective_slot = slot or ("OPENROUTER_API_KEY" if provider == "openrouter" else "API_KEY")
        if not key_val:
            kind = "missing_api_key"
            title = "Model Connection Needed"
            if provider == "openrouter":
                summary = (
                    "Hotfix is set to use OpenRouter (%s), and no OPENROUTER_API_KEY is configured yet."
                    % target_label
                )
                steps = [
                    "Connect OpenRouter: get a key at https://openrouter.ai/keys and set OPENROUTER_API_KEY (saved locally in %s with mode 0600)." % sec_path,
                    "Or use a local model instead: connect to a local MLX, vLLM, SGLang, llama.cpp, or Ollama server with zero cloud API key.",
                    "From Terminal anytime: run `hotfix setup` or `hotfix secrets set OPENROUTER_API_KEY`.",
                ]
            else:
                summary = (
                    "Provider %s (%s) requires %s, which is not configured yet."
                    % (provider_label, target_label, effective_slot)
                )
                steps = [
                    "Set %s via the button below, `/keys` (Ctrl+K), or `hotfix secrets set %s`."
                    % (effective_slot, effective_slot),
                    "Or switch to a local model server or OpenRouter via `/setup` or `/model` (Ctrl+P).",
                ]
        else:
            kind = "invalid_api_key"
            title = "API Key Rejected"
            summary = (
                "%s rejected %s (currently loaded from %s). The key may be mistyped, expired, or revoked."
                % (provider_label, effective_slot, key_source or "configuration")
            )
            steps = [
                "Replace %s using `/keys` (Ctrl+K) or `hotfix secrets set %s`."
                % (effective_slot, effective_slot),
                "Or switch to a local model server or another provider via `/setup` or `/model` (Ctrl+P).",
            ]
        actions = [
            {"id": "setup", "label": "Set %s / Setup" % effective_slot, "secret_slot": effective_slot},
            {"id": "local", "label": "Use Local Model"},
            {"id": "model", "label": "Switch Model"},
        ]
        tech = "HTTP %d from %s" % (http_code, target_label) if http_code else ("Auth error from %s" % target_label)
        return {
            "kind": kind,
            "title": title,
            "summary": summary,
            "steps": steps,
            "technical": tech,
            "provider": provider,
            "model": model,
            "secret_slot": effective_slot,
            "actions": actions,
        }

    # 2. Insufficient credits / billing quota (HTTP 402)
    if http_code == 402 or "insufficient credits" in lowered or "credit balance" in lowered:
        effective_slot = slot or "OPENROUTER_API_KEY"
        return {
            "kind": "insufficient_credits",
            "title": "Provider Credits Exhausted",
            "summary": "%s reported insufficient credits for %s." % (provider_label, target_label),
            "steps": [
                "Top up credits on your provider account (https://openrouter.ai/credits for OpenRouter) or switch to another API key with `/keys`.",
                "Or switch to a free/local model server via `/setup` or `/model` (Ctrl+P).",
            ],
            "technical": "HTTP %d from %s: %s" % (http_code or 402, target_label, upstream_msg),
            "provider": provider,
            "model": model,
            "secret_slot": effective_slot,
            "actions": [
                {"id": "local", "label": "Use Local Model"},
                {"id": "setup", "label": "Update %s" % effective_slot, "secret_slot": effective_slot},
                {"id": "model", "label": "Switch Model"},
            ],
        }

    # 3. Local model server offline / connection refused
    is_conn_refused = any(
        marker in lowered
        for marker in (
            "connection refused",
            "errno 61",
            "errno 111",
            "failed to establish",
            "cannot connect",
            "urlopen error",
            "connection reset",
        )
    )
    if local_flag and (is_conn_refused or "timed out" in lowered or http_code == 0):
        return {
            "kind": "local_unreachable",
            "title": "Local Model Server Unreachable",
            "summary": "Hotfix could not reach %s at %s." % (provider_label, base_url or target_label),
            "steps": [
                "Confirm your local model server is running and has a model mounted at %s." % (base_url or provider),
                "Or open `/setup` to pick a live local endpoint or connect OpenRouter instead.",
            ],
            "technical": "%s (%s)" % (target_label, upstream_msg or "connection failed"),
            "provider": provider,
            "model": model,
            "secret_slot": slot,
            "actions": [
                {"id": "retry", "label": "Retry Turn"},
                {"id": "local", "label": "Configure Local Server"},
                {"id": "setup", "label": "Connect OpenRouter"},
            ],
        }

    # 4. Rate limit (HTTP 429)
    if http_code == 429 or "rate limit" in lowered or "too many requests" in lowered:
        return {
            "kind": "rate_limited",
            "title": "Provider Rate Limited",
            "summary": "%s rate-limited the request to %s (HTTP 429)." % (provider_label, target_label),
            "steps": [
                "Wait a few seconds and retry, or switch to another model route with `/model` (Ctrl+P).",
            ],
            "technical": "HTTP 429 from %s" % target_label,
            "provider": provider,
            "model": model,
            "secret_slot": slot,
            "actions": [
                {"id": "retry", "label": "Retry Turn"},
                {"id": "model", "label": "Switch Model"},
            ],
        }

    # 5. Model route not found / unavailable (HTTP 404 or no endpoints)
    if http_code == 404 or "no endpoints found" in lowered or "model not found" in lowered or "does not exist" in lowered:
        return {
            "kind": "model_unavailable",
            "title": "Model Unavailable on Provider",
            "summary": "%s could not find or route model '%s'." % (provider_label, model or target_label),
            "steps": [
                "Pick an available model with `/model` (Ctrl+P), or check which model your local server has mounted via `/setup`.",
            ],
            "technical": "%s: %s" % (target_label, upstream_msg or ("HTTP %d" % http_code)),
            "provider": provider,
            "model": model,
            "secret_slot": slot,
            "actions": [
                {"id": "model", "label": "Switch Model"},
                {"id": "setup", "label": "Open Setup"},
            ],
        }

    # 6. General upstream / network / tool secret failure (cleaned, never raw JSON)
    if explicit_secret_match:
        missing_sec = explicit_secret_match.group(1)
        return {
            "kind": "missing_api_key",
            "title": "Credential Needed: %s" % missing_sec,
            "summary": upstream_msg or ("An operation required %s, which is not configured." % missing_sec),
            "steps": [
                "Set %s with `/keys` (Ctrl+K) or `hotfix secrets set %s`." % (missing_sec, missing_sec),
            ],
            "technical": target_label,
            "provider": provider,
            "model": model,
            "secret_slot": missing_sec,
            "actions": [
                {"id": "setup", "label": "Set %s" % missing_sec, "secret_slot": missing_sec},
            ],
        }

    return {
        "kind": "api_error",
        "title": "Model Request Failed",
        "summary": upstream_msg or ("The call to %s did not complete." % target_label),
        "steps": [
            "Retry the turn, switch models with `/model` (Ctrl+P), or verify your connection with `/setup`.",
        ],
        "technical": ("HTTP %d from %s" % (http_code, target_label)) if http_code else target_label,
        "provider": provider,
        "model": model,
        "secret_slot": slot,
        "actions": [
            {"id": "retry", "label": "Retry Turn"},
            {"id": "model", "label": "Switch Model"},
            {"id": "setup", "label": "Open Setup"},
        ],
    }


def format_plain_failure(failure):
    """Format a ``classify_turn_failure`` dict into clean multi-line terminal text."""
    lines = ["%s: %s" % (failure["title"], failure["summary"])]
    for step in failure.get("steps") or []:
        lines.append("  - %s" % step)
    if failure.get("technical"):
        lines.append("  (%s)" % failure["technical"])
    return "\n".join(lines)


def format_cli_readiness_help(readiness, local_options=None):
    """Format actionable non-interactive CLI instructions when ``hotfix -p`` lacks a model connection."""
    locals_list = local_options if local_options is not None else []
    live_locals = [row for row in locals_list if row.get("ready")]

    lines = [
        "Hotfix is not connected to a ready AI model yet.",
        "  %s" % readiness.get("headline", ""),
        "",
        "How to connect:",
        "  1. Interactive setup wizard (OpenRouter or Local Model):",
        "       hotfix setup",
    ]
    slot = readiness.get("secret_slot") or "OPENROUTER_API_KEY"
    lines.extend([
        "  2. Save %s directly (stored in %s, mode 0600):" % (slot, secrets_file_path()),
        "       hotfix secrets set %s" % slot,
    ])
    if live_locals:
        top = live_locals[0]
        lines.extend([
            "  3. Live local server detected at %s (%s):" % (top["base_url"], top["name"]),
            "       hotfix --provider %s --model %s -p \"your prompt\"" % (top["provider"], top["default_model"]),
        ])
    else:
        lines.extend([
            "  3. Or point at a running OpenAI-compatible local server:",
            "       hotfix --provider ai-server-01 --model default -p \"your prompt\"",
        ])
    return "\n".join(lines)


OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_TOKEN_URL = "https://openrouter.ai/api/v1/auth/keys"
_OAUTH_SUCCESS_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Hotfix Coder</title></head>
<body style="font-family: sans-serif; background: #f7f4ec; color: #1e2430; padding: 48px;">
<h1>Hotfix Coder</h1>
<p>OpenRouter sign-in finished. You can close this tab and return to Hotfix.</p>
</body>
</html>
"""


def generate_pkce_pair():
    """Return a fresh PKCE ``code_verifier`` and S256 ``code_challenge``.

    The verifier stays in process memory until OpenRouter redirects back. It is
    never placed in a URL, log line, or saved file.
    """
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return {
        "code_verifier": verifier,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }


def build_openrouter_auth_url(callback_url, code_challenge, state, key_label="Hotfix Coder"):
    """Build the OpenRouter authorization URL for a localhost PKCE callback."""
    query = urllib.parse.urlencode({
        "callback_url": callback_url,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "key_label": key_label,
        "state": state,
    })
    return "%s?%s" % (OPENROUTER_AUTH_URL, query)


def exchange_openrouter_oauth_code(code, code_verifier, code_challenge_method="S256", opener=None):
    """Exchange an authorization ``code`` for an OpenRouter API key.

    Returns ``{"ok": bool, "key": str, "message": str}``. ``message`` never
    includes the authorization code or the API key.
    """
    payload = json.dumps({
        "code": code,
        "code_verifier": code_verifier,
        "code_challenge_method": code_challenge_method or "S256",
    }).encode("utf-8")
    request = urllib.request.Request(
        OPENROUTER_TOKEN_URL,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    urlopen = opener or urllib.request.urlopen
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "key": "",
            "message": "OpenRouter rejected the sign-in (HTTP %s). Start setup again." % exc.code,
        }
    except Exception:
        return {
            "ok": False,
            "key": "",
            "message": "Could not reach OpenRouter to finish sign-in. Check your network and try again.",
        }
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return {"ok": False, "key": "", "message": "OpenRouter returned an unreadable sign-in response."}
    key = str((body or {}).get("key") or "").strip()
    if not key.startswith("sk-or-"):
        return {"ok": False, "key": "", "message": "OpenRouter did not return an API key."}
    return {"ok": True, "key": key, "message": "OpenRouter connected."}


def activate_openrouter_key(raw_key, engine=None, config=None, home_dir=None):
    """Save ``raw_key`` to the OpenRouter secret slot and select the active model."""
    save_credential("OPENROUTER_API_KEY", raw_key, home_dir=home_dir)
    cfg = engine.session.config if engine is not None else (config or {})
    current_prov = str(cfg.get("default_provider") or "openrouter")
    current_mod = str(cfg.get("default_model") or "z-ai/glm-5.3")
    if current_prov != "openrouter" or not current_mod or current_mod == "default":
        current_prov = "openrouter"
        current_mod = "z-ai/glm-5.3"
    if engine is not None:
        engine.set_model(current_prov, current_mod, persist=True)
    else:
        save_user_settings(
            {"default_provider": current_prov, "default_model": current_mod},
            home_dir=home_dir,
            policy_config=cfg,
        )
    return {"configured": True, "provider": current_prov, "model": current_mod, "message": "OpenRouter connected."}


def run_openrouter_oauth_flow(
    on_status=None,
    timeout=180.0,
    open_browser=True,
    opener=None,
    browser_open=None,
    engine=None,
    config=None,
    home_dir=None,
    cancel_event=None,
):
    """Run localhost OpenRouter OAuth PKCE and save the resulting API key.

    Binds ``127.0.0.1`` on an ephemeral port, opens the OpenRouter consent page,
    waits for ``GET /callback?code=...&state=...``, exchanges the code, and writes
    the key to mode-0600 ``secrets.json``. The returned dict never contains the key.
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer

    pair = generate_pkce_pair()
    state = secrets.token_urlsafe(16)
    captured = {"code": "", "error": "", "done": False}

    class _CallbackHandler(BaseHTTPRequestHandler):
        """One-shot localhost callback. Does not log the request line (it contains the code)."""

        protocol_version = "HTTP/1.0"

        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            query = urllib.parse.parse_qs(parsed.query)
            got_state = (query.get("state") or [""])[0]
            if got_state != state:
                captured["error"] = "state_mismatch"
                captured["done"] = True
                body = b"Sign-in could not be verified. Return to Hotfix and try again."
                self.send_response(400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            captured["code"] = (query.get("code") or [""])[0]
            captured["error"] = (query.get("error") or [""])[0]
            captured["done"] = True
            page = _OAUTH_SUCCESS_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    server.timeout = 0.4
    port = server.server_address[1]
    callback_url = "http://127.0.0.1:%d/callback" % port
    auth_url = build_openrouter_auth_url(callback_url, pair["code_challenge"], state)

    def _serve():
        deadline = time.time() + float(timeout)
        while time.time() < deadline and not captured["done"]:
            if cancel_event is not None and cancel_event.is_set():
                captured["error"] = "cancelled"
                captured["done"] = True
                break
            server.handle_request()
        try:
            server.server_close()
        except Exception:
            pass

    worker = threading.Thread(target=_serve, daemon=True)
    worker.start()
    if on_status:
        on_status(auth_url)
    open_fn = browser_open if browser_open is not None else webbrowser.open
    if open_browser:
        try:
            open_fn(auth_url)
        except Exception:
            if on_status:
                on_status("Could not open a browser. Visit the sign-in URL printed above.")
    worker.join(float(timeout) + 1.0)

    if not captured["code"]:
        if captured["error"] == "cancelled":
            message = "Sign-in cancelled."
        elif captured["error"] == "state_mismatch":
            message = "Sign-in could not be verified. Start setup again."
        elif captured["error"]:
            message = "OpenRouter did not finish sign-in. Start setup again."
        else:
            message = "Sign-in timed out before OpenRouter redirected back."
        return {"configured": False, "provider": "", "model": "", "message": message}

    exchanged = exchange_openrouter_oauth_code(
        captured["code"],
        pair["code_verifier"],
        opener=opener,
    )
    if not exchanged["ok"]:
        return {"configured": False, "provider": "", "model": "", "message": exchanged["message"]}
    return activate_openrouter_key(
        exchanged["key"],
        engine=engine,
        config=config,
        home_dir=home_dir,
    )


def _run_cli_openrouter_paste(engine, config, home_dir, getpass_fn, emit):
    """Prompt for a masked OpenRouter key, verify it, and save it."""
    emit("")
    emit("OpenRouter API Key")
    emit("  Create or copy a key at: https://openrouter.ai/keys")
    emit("  Stored locally in %s (mode 0600, never exposed to chat or shell tools)." % secrets_file_path(home_dir))
    try:
        raw_key = str(getpass_fn("  Paste OPENROUTER_API_KEY (hidden): ") or "").strip()
    except (EOFError, KeyboardInterrupt):
        emit("")
        return {"configured": False, "provider": "", "model": "", "message": "Cancelled."}

    if not raw_key:
        emit("  No key entered; setup cancelled.")
        return {"configured": False, "provider": "", "model": "", "message": "No key entered."}

    check = verify_provider_connection("openrouter", api_key=raw_key)
    if not check["ok"] and not check["network_error"]:
        emit("  ! %s" % check["message"])
        return {"configured": False, "provider": "", "model": "", "message": check["message"]}
    if check["network_error"]:
        emit("  Note: %s Saving key anyway." % check["message"])
    else:
        emit("  %s" % check["message"])

    result = activate_openrouter_key(raw_key, engine=engine, config=config, home_dir=home_dir)
    emit("  Saved OPENROUTER_API_KEY and active model %s/%s." % (result["provider"], result["model"]))
    return result


def run_cli_setup_wizard(
    engine=None,
    config=None,
    cwd=None,
    home_dir=None,
    input_fn=input,
    getpass_fn=getpass.getpass,
    out=None,
):
    """Interactive terminal wizard for ``hotfix setup`` and REPL first-run onboarding.

    Supports both first-class paths:
      - Path 1: OpenRouter API key (masked input, live verification, mode-0600 save)
      - Path 2: Local OpenAI-compatible server (live auto-discovery + presets + custom URL)

    Returns ``{"configured": bool, "provider": str, "model": str}``.
    """
    stream = out or sys.stdout
    cfg = engine.session.config if engine is not None else (config or {})
    work_dir = cwd or (engine.session.cwd if engine is not None else os.getcwd())

    def emit(text=""):
        stream.write(str(text) + "\n")
        stream.flush()

    local_opts = list_local_provider_options(config=cfg, probe=True, home_dir=home_dir, cwd=work_dir)
    live_locals = [row for row in local_opts if row["ready"]]

    emit("")
    emit("Hotfix Model Setup")
    emit("Choose how you want Hotfix to run AI models on this machine:")
    if live_locals:
        top_live = live_locals[0]
        served = (", model: %s" % top_live["detected_models"][0]) if top_live["detected_models"] else ""
        emit("  * Detected live local server: %s at %s%s" % (top_live["name"], top_live["base_url"], served))
    emit("")
    emit("  [1] OpenRouter 1-click browser sign-in (recommended)")
    emit("  [2] OpenRouter paste API key manually")
    emit("  [3] Local Model Server (MLX, vLLM, SGLang, llama.cpp, Ollama, or custom URL)")
    emit("  [4] Cancel")

    try:
        choice = str(input_fn("\nSelect [1/2/3/4] (default 1): ") or "1").strip()
    except (EOFError, KeyboardInterrupt):
        emit("")
        return {"configured": False, "provider": "", "model": ""}

    if choice == "4" or choice.lower() in ("q", "quit", "cancel", "skip"):
        return {"configured": False, "provider": "", "model": ""}

    if choice == "3":
        return _run_cli_local_branch(
            engine=engine,
            config=cfg,
            local_opts=local_opts,
            home_dir=home_dir,
            input_fn=input_fn,
            getpass_fn=getpass_fn,
            emit=emit,
        )

    if choice == "1":
        emit("")
        emit("OpenRouter 1-click sign-in")
        emit("  A browser window will open. Approve Hotfix, then return here.")
        emit("  The key is saved in %s (mode 0600) and is never printed." % secrets_file_path(home_dir))
        result = run_openrouter_oauth_flow(
            on_status=emit,
            timeout=180.0,
            open_browser=True,
            engine=engine,
            config=cfg,
            home_dir=home_dir,
        )
        if not result.get("configured"):
            emit("  %s" % result.get("message", "Sign-in was not completed."))
            emit("  You can retry, or choose [2] to paste a key manually.")
        else:
            emit("  Connected OpenRouter as %s/%s." % (result["provider"], result["model"]))
        return result

    return _run_cli_openrouter_paste(
        engine=engine,
        config=cfg,
        home_dir=home_dir,
        getpass_fn=getpass_fn,
        emit=emit,
    )


def _run_cli_local_branch(engine, config, local_opts, home_dir, input_fn, getpass_fn, emit):
    """Walk the user through selecting or entering a policy-allowed local model endpoint."""
    emit("")
    emit("Local Model Servers (policy-checked):")
    for idx, opt in enumerate(local_opts, start=1):
        badge = "LIVE" if opt["ready"] else ("AUTH NEEDED" if opt["auth_required"] else "offline")
        models_note = ""
        if opt["detected_models"]:
            models_note = " - serving: %s" % ", ".join(opt["detected_models"][:2])
        emit("  [%d] %-28s %-28s [%s]%s" % (idx, opt["name"], opt["base_url"], badge, models_note))
    custom_idx = len(local_opts) + 1
    emit("  [%d] Custom OpenAI-compatible URL (e.g. http://localhost:8000/v1)" % custom_idx)

    try:
        raw_pick = str(input_fn("\nSelect server [1-%d] (default 1): " % custom_idx) or "1").strip()
    except (EOFError, KeyboardInterrupt):
        emit("")
        return {"configured": False, "provider": "", "model": ""}

    if not raw_pick.isdigit() or not (1 <= int(raw_pick) <= custom_idx):
        emit("  Invalid selection.")
        return {"configured": False, "provider": "", "model": ""}

    pick_num = int(raw_pick)
    if pick_num == custom_idx:
        try:
            base_url = str(input_fn("  Base URL (e.g. http://localhost:8000/v1): ") or "").strip()
            probe_res = probe_local_endpoint(base_url, timeout=1.5)
            suggested = probe_res["models"][0] if probe_res["models"] else "default"
            model_id = str(input_fn("  Model ID (default %s): " % suggested) or suggested).strip()
            saved = save_custom_local_provider(
                "local-custom",
                base_url=base_url,
                model_id=model_id,
                config=config,
                home_dir=home_dir,
            )
        except (EOFError, KeyboardInterrupt, ValueError) as exc:
            emit("  Could not configure custom endpoint: %s" % exc)
            return {"configured": False, "provider": "", "model": ""}
        chosen_prov = saved["provider"]
        chosen_mod = saved["model"]
    else:
        chosen = local_opts[pick_num - 1]
        chosen_prov = chosen["provider"]
        suggested_mod = chosen["default_model"]
        if chosen["auth_required"] or (chosen["secret_slot"] and not chosen["ready"] and chosen["reachable"]):
            slot = chosen["secret_slot"] or "AI_SERVER_API_KEY"
            try:
                sec_val = str(getpass_fn("  Enter %s (hidden, Enter to skip): " % slot) or "").strip()
            except (EOFError, KeyboardInterrupt):
                sec_val = ""
            if sec_val:
                save_credential(slot, sec_val, home_dir=home_dir)
        try:
            chosen_mod = str(
                input_fn("  Model ID for %s (default %s): " % (chosen_prov, suggested_mod)) or suggested_mod
            ).strip()
        except (EOFError, KeyboardInterrupt):
            emit("")
            return {"configured": False, "provider": "", "model": ""}
        if not chosen["ready"]:
            emit(
                "  Note: %s is not currently responding at %s. Saved selection so it is ready once started."
                % (chosen["name"], chosen["base_url"])
            )

    try:
        if engine is not None:
            engine.set_model(chosen_prov, chosen_mod, persist=True)
        else:
            save_user_settings(
                {"default_provider": chosen_prov, "default_model": chosen_mod},
                home_dir=home_dir,
                policy_config=config,
            )
    except ValueError as exc:
        emit("  Could not activate %s/%s: %s" % (chosen_prov, chosen_mod, exc))
        return {"configured": False, "provider": "", "model": ""}

    emit("  Active model set to %s/%s." % (chosen_prov, chosen_mod))
    return {"configured": True, "provider": chosen_prov, "model": chosen_mod}


RECOMMENDED_OPENROUTER_MODELS = (
    "deepseek/deepseek-v4.1-flash-1017",
    "z-ai/glm-5.3",
    "qwen/qwen4-35b-a3b",
    "anthropic/claude-sonnet-5.5",
)


def recommended_openrouter_model(models, current_provider="", current_model=""):
    """Pick a fast, reliable default OpenRouter model ID for first-run setup.

    Preserves ``current_model`` when the user is already configured on OpenRouter;
    otherwise prefers the first matching model in ``RECOMMENDED_OPENROUTER_MODELS``
    so new users only need to supply an API key and press Enter.
    """
    available = [str(item.get("id") or "") for item in (models or []) if item.get("id")]
    if str(current_provider or "").strip().lower() == "openrouter" and current_model:
        if not available or str(current_model) in available:
            return str(current_model)
    for preferred in RECOMMENDED_OPENROUTER_MODELS:
        if preferred in available:
            return preferred
    if available:
        return available[0]
    return RECOMMENDED_OPENROUTER_MODELS[0]


def read_clipboard_text(timeout=1.5):
    """Read plain text from the OS clipboard using native platform tools, or return ``""``.

    Supports macOS (``pbpaste``), Windows (PowerShell ``Get-Clipboard``), and Linux
    (``wl-paste``, ``xclip``, ``xsel``) with zero extra Python dependencies.
    """
    if sys.platform == "darwin":
        candidates = [["pbpaste"]]
    elif sys.platform.startswith("win"):
        candidates = [["powershell", "-NoProfile", "-Command", "Get-Clipboard"]]
    else:
        candidates = [
            ["wl-paste", "--no-newline"],
            ["xclip", "-o", "-selection", "clipboard"],
            ["xsel", "-ob"],
        ]

    for cmd in candidates:
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        try:
            proc = subprocess.run(
                [exe] + cmd[1:],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.strip()
    return ""


def detect_clipboard_openrouter_key(read_fn=None):
    """Return a clipboard OpenRouter key if it starts with ``sk-or-``, else ``""``.

    Rejects multi-line or whitespace-containing strings so accidental prose in the
    clipboard is never treated as an API key.
    """
    reader = read_fn or read_clipboard_text
    try:
        text = str(reader() or "").strip()
    except Exception:
        return ""
    if not text or any(ch.isspace() for ch in text):
        return ""
    if text.startswith("sk-or-") and len(text) >= 12:
        return text
    return ""


def detect_install_method(executable_path=None, sys_prefix=None):
    """Classify how ``hotfix-coder`` was installed (``uv``, ``pipx``, ``homebrew``, ``editable``, or ``pip``)."""
    exe = str(executable_path or sys.executable or "").replace("\\", "/")
    prefix = str(sys_prefix or sys.prefix or "").replace("\\", "/")
    combined = (exe + " " + prefix).lower()

    if "/uv/tools/" in combined or "\\uv\\tools\\" in combined:
        return "uv"
    if "/pipx/venvs/" in combined or "\\pipx\\venvs\\" in combined:
        return "pipx"
    if "/cellar/hotfix" in combined or "/homebrew/" in combined:
        return "homebrew"

    # Editable checkouts live inside a source tree with pyproject.toml nearby.
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    repo_candidate = os.path.abspath(os.path.join(pkg_dir, "..", "..", "pyproject.toml"))
    if os.path.isfile(repo_candidate) and ".venv" in combined:
        return "editable"
    return "pip"


def run_cli_update(out=None, run_cmd=None, current_version=""):
    """Upgrade ``hotfix-coder`` using the installer that owns the active environment.

    Detects ``uv tool``, ``pipx``, ``homebrew``, ``editable``, or ``pip`` installations,
    executes the matching upgrade command, and returns a process exit code (0 on success).
    """
    stream = out or sys.stdout
    runner = run_cmd or subprocess.run
    method = detect_install_method()

    def _emit(line):
        stream.write(str(line) + "\n")
        stream.flush()

    if method == "editable":
        _emit("Hotfix is running from an editable development checkout (%s)." % sys.prefix)
        _emit("Update it with: git pull && uv sync --all-packages")
        return 0

    if method == "uv":
        uv_bin = shutil.which("uv")
        if not uv_bin:
            _emit("uv executable not found on PATH. Re-run: curl -fsSL https://hotfixcoder.com/install.sh | sh")
            return 1
        cmd = [uv_bin, "tool", "upgrade", "hotfix-coder"]
    elif method == "pipx":
        pipx_bin = shutil.which("pipx")
        if not pipx_bin:
            _emit("pipx executable not found on PATH. Run: pipx upgrade hotfix-coder")
            return 1
        cmd = [pipx_bin, "upgrade", "hotfix-coder"]
    elif method == "homebrew":
        brew_bin = shutil.which("brew")
        if not brew_bin:
            _emit("Homebrew not found on PATH. Run: brew upgrade hotfix")
            return 1
        cmd = [brew_bin, "upgrade", "hotfix"]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "hotfix-coder"]

    if current_version:
        _emit("Current version: hotfix-coder %s (via %s)" % (current_version, method))
    _emit("Running: %s" % " ".join(cmd))
    try:
        proc = runner(cmd, capture_output=True, text=True)
    except OSError as exc:
        _emit("Update failed to start: %s" % exc)
        return 1

    if proc.stdout:
        _emit(proc.stdout.rstrip())
    if proc.returncode != 0:
        if proc.stderr:
            _emit(proc.stderr.rstrip())
        return int(proc.returncode or 1)
    _emit("Update complete. Run `hotfix --version` to verify the active version.")
    return 0


def run_cli_doctor(config=None, cwd=None, home_dir=None, out=None, current_version=""):
    """Run local environment, PATH, secrets permissions, and model-connection diagnostics.

    Prints a clear checklist and returns 0 when Python, PATH/install, and at least the
    active model route (or a live local server) are healthy, else 1.
    """
    stream = out or sys.stdout

    def _emit(line):
        stream.write(str(line) + "\n")
        stream.flush()

    ok_overall = True
    py_ver = "%d.%d.%d" % (sys.version_info.major, sys.version_info.minor, sys.version_info.micro)
    py_ok = (sys.version_info.major, sys.version_info.minor) >= (3, 12)
    if not py_ok:
        ok_overall = False
    _emit("[%s] Python: %s (%s)" % ("OK" if py_ok else "FAIL", py_ver, sys.executable))

    method = detect_install_method()
    hotfix_bin = shutil.which("hotfix") or ""
    _emit("[%s] CLI on PATH: %s (install method: %s)" % ("OK" if hotfix_bin else "WARN", hotfix_bin or "not found in PATH", method))
    if current_version:
        _emit("[OK] Package version: hotfix-coder %s" % current_version)

    sec_path = secrets_file_path(home_dir)
    if os.path.isfile(sec_path):
        mode = stat.S_IMODE(os.stat(sec_path).st_mode)
        perm_ok = (mode & 0o077) == 0
        if not perm_ok:
            ok_overall = False
        _emit("[%s] Secrets file: %s (mode %04o)" % ("OK" if perm_ok else "WARN", sec_path, mode))
    else:
        _emit("[INFO] Secrets file: %s (not created yet)" % sec_path)

    effective_cwd = cwd or os.getcwd()
    effective_cfg = load_config(cwd=effective_cwd, overrides=config or {})
    dummy_engine = type("_DoctorEngine", (), {"session": type("_DoctorSession", (), {"config": effective_cfg, "cwd": effective_cwd, "llm_builder": None})()})()
    readiness = check_model_readiness(dummy_engine, probe_local=True)
    if readiness.get("ready"):
        _emit("[OK] Active model: %s/%s (%s)" % (readiness["provider"], readiness["model"], readiness.get("headline", "ready")))
    else:
        ok_overall = False
        _emit("[FAIL] Active model: %s/%s - %s" % (readiness["provider"], readiness["model"], readiness.get("headline", "not configured")))
        _emit("       Fix: run `hotfix setup` or `hotfix secrets set OPENROUTER_API_KEY`")

    term_val = os.environ.get("TERM", "")
    colorterm = os.environ.get("COLORTERM", "")
    _emit("[INFO] Terminal: TERM=%s COLORTERM=%s" % (term_val or "(unset)", colorterm or "(unset)"))
    return 0 if ok_overall else 1


# Program removal and user data are different trees. The installer writes the uv tool
# environment, the Homebrew keg, or a pip/pipx environment, plus the ``hotfix`` and ``hfx``
# shims. Credentials and chats live under ``hotfix_home()`` (``~/.hotfix`` unless
# ``$HOTFIX_HOME`` is set) and are never created by the installer. ``uninstall`` drops the
# program and leaves that directory so the next install wakes up on the same keys and
# sessions. ``nuke`` does the uninstall and then deletes the directory.
_REMOVAL_MODES = ("uninstall", "nuke")
_SHIM_NAMES = ("hotfix", "hfx", "hotfix.exe", "hfx.exe")
_PIP_DISTRIBUTIONS = ("hotfix-coder", "hotfix-harness", "hotfix-studio")
_LEFT_IN_PLACE = "Left in place: uv, the Python runtime, shell startup files, and any source checkout."


def _source_checkout_root():
    """Return the workspace root that contains this file, or ``""`` when packaged.

    Walks parents looking for ``pyproject.toml``. An installed wheel under
    ``site-packages`` has no project file nearby, so the result stays empty and a
    later purge cannot mistake the checkout for user data.
    """
    current = os.path.dirname(os.path.abspath(__file__))
    found = ""
    for _ in range(8):
        if os.path.isfile(os.path.join(current, "pyproject.toml")):
            found = current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return found


def _default_brew_cellars(user_home):
    """Return Homebrew cellar paths that mean the ``hotfix`` formula is installed.

    The first two are the standard macOS prefixes. The third lets a hermetic test
    plant a cellar under a temporary home. Callers that pass ``brew_cellars=[]``
    skip this list entirely so a developer machine's real keg is not part of the plan.
    """
    return [
        os.path.join(os.sep, "opt", "homebrew", "Cellar", "hotfix"),
        os.path.join(os.sep, "usr", "local", "Cellar", "hotfix"),
        os.path.join(user_home, "homebrew", "Cellar", "hotfix"),
    ]


def _legacy_tfc_dir(user_home):
    """Return ``<user_home>/.tfc`` when it holds Hotfix settings or secrets, else ``""``.

    The pre-rename client stored the same kind of state in ``~/.tfc``. A directory
    with that name but without those files is left alone.
    """
    legacy = os.path.join(user_home, ".tfc")
    if not os.path.isdir(legacy):
        return ""
    for marker in ("settings.json", "secrets.json"):
        if os.path.isfile(os.path.join(legacy, marker)):
            return legacy
    return ""


def discover_hotfix_footprints(user_home=None, method=None, brew_cellars=None, executable_path=None, sys_prefix=None, editable_checkout=None):
    """Return the install footprints that belong to ``user_home``.

    ``method`` forces the classification (``uv``, ``pipx``, ``homebrew``, ``pip``,
    or ``editable``). When it is omitted, :func:`detect_install_method` reads the
    active interpreter. Filesystem checks stay under ``user_home`` except for the
    optional ``brew_cellars`` list. Pass ``brew_cellars=[]`` from tests so this
    workstation's real ``/opt/homebrew/Cellar/hotfix`` is invisible.

    The returned dict always has the keys ``method``, ``uv``, ``homebrew``, ``pipx``,
    ``pip``, ``editable``, ``checkout``, ``shims``, and ``legacy_tfc``.
    """
    home = os.path.abspath(os.path.expanduser(user_home or "~"))
    detected = method or detect_install_method(executable_path=executable_path, sys_prefix=sys_prefix)

    uv_tool = os.path.join(home, ".local", "share", "uv", "tools", "hotfix-coder")
    pipx_dirs = [
        os.path.join(home, ".local", "pipx", "venvs", "hotfix-coder"),
        os.path.join(home, "Library", "Application Support", "pipx", "venvs", "hotfix-coder"),
    ]
    uv_present = detected == "uv" or os.path.isdir(uv_tool)
    pipx_present = detected == "pipx" or any(os.path.isdir(path) for path in pipx_dirs)

    if brew_cellars is None:
        cellars = _default_brew_cellars(home)
    else:
        cellars = list(brew_cellars)
    brew_present = detected == "homebrew"
    if not brew_present:
        for cellar in cellars:
            if cellar and os.path.isdir(cellar):
                brew_present = True
                break

    checkout = ""
    editable = detected == "editable"
    if editable:
        checkout = editable_checkout or _source_checkout_root()

    local_bin = os.path.join(home, ".local", "bin")
    shims = []
    for name in _SHIM_NAMES:
        path = os.path.join(local_bin, name)
        if os.path.isfile(path) or os.path.islink(path):
            shims.append(path)

    return {
        "method": detected,
        "uv": uv_present,
        "homebrew": brew_present,
        "pipx": pipx_present,
        "pip": detected == "pip",
        "editable": editable,
        "checkout": checkout,
        "shims": shims,
        "legacy_tfc": _legacy_tfc_dir(home),
        "user_home": home,
    }


def plan_hotfix_removal(mode="uninstall", user_home=None, home_dir=None, which_fn=None, **discover_kwargs):
    """Build a removal plan and return it. This function deletes nothing and runs nothing.

    ``mode`` is ``"uninstall"`` (keep ``home_dir``) or ``"nuke"`` (delete ``home_dir``
    and a legacy ``.tfc`` directory when one qualifies). ``home_dir`` defaults to
    :func:`hotfix_harness.config.hotfix_home`. ``which_fn`` resolves ``uv``, ``brew``,
    and ``pipx``; tests pass a function that only knows the binaries they planted.

    Example::

        plan = plan_hotfix_removal(mode="uninstall", method="uv", brew_cellars=[])
        plan["commands"]  # [["/path/to/uv", "tool", "uninstall", "hotfix-coder"]]
    """
    if mode not in _REMOVAL_MODES:
        raise ValueError("mode must be uninstall or nuke")

    footprints = discover_hotfix_footprints(user_home=user_home, **discover_kwargs)
    finder = which_fn or shutil.which
    commands = []
    if footprints["uv"]:
        uv_bin = finder("uv") or "uv"
        commands.append([uv_bin, "tool", "uninstall", "hotfix-coder"])
    if footprints["homebrew"]:
        brew_bin = finder("brew") or "brew"
        commands.append([brew_bin, "uninstall", "hotfix"])
    if footprints["pipx"]:
        pipx_bin = finder("pipx") or "pipx"
        commands.append([pipx_bin, "uninstall", "hotfix-coder"])
    # An editable checkout is the source tree. pip uninstall there would remove the
    # development environment, so ``pip`` is recorded only for a plain pip install.
    if footprints["pip"] and not footprints["editable"]:
        python_bin = discover_kwargs.get("executable_path") or sys.executable
        commands.append([python_bin, "-m", "pip", "uninstall", "-y"] + list(_PIP_DISTRIBUTIONS))

    data_home = os.path.abspath(home_dir) if home_dir else hotfix_home()
    purge_paths = []
    if mode == "nuke":
        purge_paths.append(data_home)
        legacy = footprints["legacy_tfc"]
        if legacy and os.path.realpath(legacy) != os.path.realpath(data_home):
            purge_paths.append(legacy)

    notes = []
    if footprints["editable"] and footprints["checkout"]:
        notes.append("Source checkout left in place: %s" % footprints["checkout"])

    return {
        "mode": mode,
        "method": footprints["method"],
        "commands": commands,
        "shims": list(footprints["shims"]),
        "data_home": data_home,
        "purge": mode == "nuke",
        "purge_paths": purge_paths,
        "checkout": footprints["checkout"],
        "notes": notes,
        "user_home": footprints["user_home"],
    }


def _render_removal_plan(plan):
    """Return the lines a person sees before anything is deleted.

    Paths are included. File contents are not, so a secrets file can be named
    in the plan without its key ever reaching the terminal.
    """
    lines = [
        "Hotfix %s" % plan["mode"],
        "Install method: %s" % plan["method"],
    ]
    if plan["commands"]:
        lines.append("Program removal:")
        for cmd in plan["commands"]:
            lines.append("  %s" % " ".join(cmd))
    else:
        lines.append("Program removal: no packaged install to uninstall")
    if plan["shims"]:
        lines.append("Shims:")
        for shim in plan["shims"]:
            lines.append("  %s" % shim)
    else:
        lines.append("Shims: none")
    if plan["purge"]:
        lines.append("User data to delete:")
        for path in plan["purge_paths"]:
            lines.append("  %s" % path)
    else:
        lines.append("User data kept: %s" % plan["data_home"])
    lines.extend(plan["notes"])
    lines.append(_LEFT_IN_PLACE)
    return lines


def _purge_blocked(path, user_home, checkout):
    """Return True when deleting ``path`` could remove the home, the checkout, or ``/``.

    Children of ``user_home`` such as ``~/.hotfix`` are allowed. ``user_home`` itself
    is not. A path that contains the source checkout is not.
    """
    real = os.path.realpath(path)
    if real == os.path.realpath(os.sep):
        return True
    if user_home and real == os.path.realpath(user_home):
        return True
    if checkout:
        checkout_real = os.path.realpath(checkout)
        if real == checkout_real or real.startswith(checkout_real + os.sep):
            return True
        if checkout_real.startswith(real + os.sep):
            return True
    return False


def _remove_shim(path, checkout):
    """Delete one ``hotfix`` or ``hfx`` shim. Return True when the file was removed.

    The basename must be one of the known shim names. A shim whose real path sits
    inside an editable checkout is left alone so a development ``.venv`` script survives.
    """
    if os.path.basename(path) not in _SHIM_NAMES:
        return False
    if checkout:
        real = os.path.realpath(path)
        checkout_real = os.path.realpath(checkout)
        if real == checkout_real or real.startswith(checkout_real + os.sep):
            return False
    if os.path.lexists(path):
        os.remove(path)
        return True
    return False


def run_cli_removal(mode="uninstall", yes=False, dry_run=False, out=None, run_cmd=None, input_fn=None, isatty_fn=None, **plan_kwargs):
    """Remove Hotfix, optionally deleting user data, and return a process exit code.

    ``uninstall`` keeps the data directory. ``nuke`` deletes it after the program
    removal commands succeed. With no ``yes`` and no ``dry_run``, a terminal asks
    the operator to type the mode name; any other answer exits 2 without changes.
    A non-interactive caller must pass ``yes=True``. ``--dry-run`` prints the plan
    and returns 0.

    ``run_cmd`` replaces :func:`subprocess.run` so tests can record the uninstall
    command without invoking ``uv`` or ``brew`` on the machine. ``home_dir`` and
    ``user_home`` are forwarded to :func:`plan_hotfix_removal` for the same reason.

    Exit codes: ``0`` when the plan is a dry run or the removal finished, ``2`` when
    confirmation was withheld, ``1`` when a command could not start or a purge path
    was refused.
    """
    stream = out or sys.stdout
    plan = plan_hotfix_removal(mode=mode, **plan_kwargs)

    def _emit(line):
        stream.write(str(line) + "\n")
        stream.flush()

    for line in _render_removal_plan(plan):
        _emit(line)

    if dry_run:
        _emit("Dry run. Nothing was removed.")
        return 0

    confirmed = bool(yes)
    if not confirmed:
        interactive = False
        checker = isatty_fn
        if checker is None:
            checker = getattr(sys.stdin, "isatty", lambda: False)
        try:
            interactive = bool(checker())
        except Exception:
            interactive = False
        if interactive:
            reader = input_fn or input
            try:
                typed = reader("Type %s to continue: " % mode)
            except EOFError:
                typed = ""
            confirmed = str(typed or "").strip() == mode
        if not confirmed:
            _emit("Nothing was removed. Re-run with: hotfix %s --yes" % mode)
            return 2

    runner = run_cmd or subprocess.run
    for cmd in plan["commands"]:
        _emit("Running: %s" % " ".join(cmd))
        try:
            proc = runner(cmd, capture_output=True, text=True)
        except OSError as exc:
            _emit("Removal failed to start: %s" % exc)
            _emit("User data kept: %s" % plan["data_home"])
            return 1
        if getattr(proc, "stdout", ""):
            _emit(str(proc.stdout).rstrip())
        if int(getattr(proc, "returncode", 1) or 0) != 0:
            if getattr(proc, "stderr", ""):
                _emit(str(proc.stderr).rstrip())
            _emit("Removal stopped. User data kept: %s" % plan["data_home"])
            return int(proc.returncode or 1)

    for shim in plan["shims"]:
        if _remove_shim(shim, plan["checkout"]):
            _emit("Removed shim: %s" % shim)
        elif os.path.lexists(shim):
            _emit("Left shim in place: %s" % shim)

    if plan["purge"]:
        for path in plan["purge_paths"]:
            if _purge_blocked(path, plan["user_home"], plan["checkout"]):
                _emit("Refused to delete: %s" % path)
                return 1
            if os.path.islink(path):
                _emit("Refused to delete symlink: %s" % path)
                return 1
            if os.path.isdir(path):
                shutil.rmtree(path)
                _emit("Deleted user data: %s" % path)
            else:
                _emit("User data already absent: %s" % path)
    else:
        _emit("User data kept: %s" % plan["data_home"])

    _emit(_LEFT_IN_PLACE)
    return 0

