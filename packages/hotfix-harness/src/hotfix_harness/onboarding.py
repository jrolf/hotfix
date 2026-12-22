"""Shared model onboarding, local discovery, connection checks, and failure translation.

These helpers are pure Python standard library plus ``hotfix_harness`` itself, so both
``hotfix-coder`` and ``hotfix-studio`` can run the same Step-0 handshake without a
second copy of the logic. The terminal client re-exports every public name from
``hotfix_coder.onboarding`` so existing imports keep working.

The functions here never start a model server. Local probes are read-only GETs.
API keys are accepted as arguments and saved only by the caller that already decided
to persist them (``activate_openrouter_key`` and ``save_custom_local_provider``).
"""

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from hotfix_harness.config import (
    DEFAULT_OPENROUTER_MODEL,
    KNOWN_LOCAL_PROVIDERS,
    assert_policy_safe_provider,
    hotfix_home,
    is_local_host,
    is_local_provider,
    load_config,
    packaged_data_dir,
    save_user_settings,
)
from hotfix_harness.llm_factory import (
    _resolve_ai_server_key,
    load_models_catalog,
    provider_base_url,
    resolve_model_spec,
    save_model_connection,
)
from hotfix_harness.sovereignty.credentials import save_credential, secrets_file_path
from hotfix_harness.sovereignty.secrets import resolve_secret_with_source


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
        # ``/models`` wants a key, but ``/health`` is usually open (AI-SERVER-01 serves it
        # without auth). Reading it lets the message say whether a model is even mounted,
        # so a person does not paste a key only to discover the server is empty.
        detail = "Server at %s needs an API key (HTTP %d)." % (clean_base, status)
        health_models = []
        origin = _origin_base(clean_base)
        if origin:
            h_status, h_payload, _ = _http_get_json(origin + "/health", headers=headers, timeout=timeout)
            if 200 <= h_status < 300 and isinstance(h_payload, dict):
                serving = h_payload.get("serving") or {}
                display = serving.get("display_name") or serving.get("model") or ""
                if display:
                    health_models.append(str(display))
                if h_payload.get("inference_ready") is False:
                    detail = (
                        "Server at %s needs an API key (HTTP %d), and no model is mounted yet."
                        % (clean_base, status)
                    )
        return {
            "reachable": True,
            "auth_required": True,
            "ready": False,
            "models": health_models,
            "detail": detail,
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
    # A caller-supplied home wins (tests, a workspace switch). Otherwise use the
    # session's home so the readiness check and the model call see the same keys.
    resolved_home = home_dir if home_dir is not None else getattr(engine.session, "home_dir", None)
    catalog = load_models_catalog(home_dir=resolved_home, cwd=cwd)
    spec = resolve_model_spec(
        config,
        role="strategist",
        home_dir=resolved_home,
        cwd=cwd,
    )

    provider_id = str(spec.get("provider") or "openrouter")
    model_id = str(spec.get("model") or "")
    base_url = str(spec.get("base_url") or "")
    entry = catalog.get(provider_id) or {}
    provider_label = str(entry.get("name") or provider_id)
    slot = provider_secret_slot(provider_id, entry)
    local_flag = is_local_provider(provider_id, base_url)

    key_val, key_source = _resolve_slot(slot, env=env, home_dir=resolved_home) if slot else ("", "")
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


def custom_provider_id(base_url, local=False):
    """Derive a stable catalog provider id from a custom endpoint's address.

    Saving the same address twice lands on the same provider, and two different endpoints
    never overwrite each other. Cloud endpoints are named for their host (``api.z.ai`` is
    ``z-ai``); local ones for host and port (``http://localhost:8000/v1`` is ``local-8000``).

    Example::

        >>> custom_provider_id("https://api.z.ai/api/paas/v4")
        'z-ai'
        >>> custom_provider_id("http://localhost:8000/v1", local=True)
        'local-8000'
    """
    parsed = urllib.parse.urlparse(str(base_url or "").strip())
    host = (parsed.hostname or "custom").lower()
    if local:
        if host in ("localhost", "127.0.0.1", "::1"):
            raw = "local-%s" % (parsed.port or "custom")
        else:
            raw = "local-%s-%s" % (host, parsed.port or "")
    else:
        if host.startswith("api."):
            host = host[4:]
        raw = host
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-") or "custom"


def custom_secret_slot(provider_id):
    """The secret name a custom endpoint's key is saved under.

    Example::

        >>> custom_secret_slot("z-ai")
        'Z_AI_API_KEY'
    """
    return re.sub(r"[^A-Z0-9]+", "_", str(provider_id).upper()).strip("_") + "_API_KEY"


CLOUD_PROVIDER_HELP = {
    "anthropic": ("Anthropic", "https://console.anthropic.com/settings/keys"),
    "google": ("Google Gemini", "https://aistudio.google.com/apikey"),
    "openai": ("OpenAI", "https://platform.openai.com/api-keys"),
    "cerebras": ("Cerebras", "https://cloud.cerebras.ai/"),
    "groq": ("Groq", "https://console.groq.com/keys"),
    "deepseek": ("DeepSeek", "https://platform.deepseek.com/api_keys"),
}


# Detection re-runs at most this often when the model picker opens. A Refresh row
# in the picker (WP-07) calls ``refresh_detected_models`` with no age gate.
DETECT_MAX_AGE_SECONDS = 24 * 60 * 60

# Substrings that mark a listed id as something other than a chat model. Speech,
# embedding, guard, and moderation endpoints show up on the same /models list as
# the chat models a person can actually talk to.
_NON_CHAT_MARKERS = (
    "whisper",
    "tts",
    "embed",
    "embedding",
    "guard",
    "moderation",
    "orpheus",
    "speech",
    "transcri",
    "prompt-guard",
    "llama-guard",
)


def _model_id_of(row):
    """Return the model id from a provider row dict or a bare id string."""
    if isinstance(row, dict):
        return str(row.get("id") or "").strip()
    return str(row or "").strip()


def filter_chat_models(rows):
    """Keep chat models from a provider ``/models`` answer and drop the rest.

    ``rows`` may be bare ids or dicts. Each kept item is a dict with at least
    ``id``. Speech, guard, embedding, and moderation ids are dropped so a short
    list of chat models can be registered without asking the person to pick.

    Example::

        >>> [row["id"] for row in filter_chat_models(["gpt-oss-120b", "whisper-large"])]
        ['gpt-oss-120b']
    """
    kept = []
    seen = set()
    for row in rows or []:
        model_id = _model_id_of(row)
        if not model_id or model_id in seen:
            continue
        lowered = model_id.lower()
        skip = False
        for marker in _NON_CHAT_MARKERS:
            if marker in lowered:
                skip = True
                break
        if skip:
            continue
        seen.add(model_id)
        if isinstance(row, dict):
            item = dict(row)
            item["id"] = model_id
            kept.append(item)
        else:
            kept.append({"id": model_id})
    return kept


def _with_chat_models(result):
    """Filter a successful verify result down to chat models and keep the full rows.

    ``models`` stays a list of ids so existing callers keep working. ``model_rows``
    holds the provider's own dicts (context and output limits when the provider
    sent them) for ``register_detected_models``.
    """
    if not isinstance(result, dict) or not result.get("ok"):
        return result
    rows = result.get("model_rows")
    if rows is None:
        rows = result.get("models") or []
    chat = filter_chat_models(rows)
    out = dict(result)
    out["model_rows"] = chat
    out["models"] = [row["id"] for row in chat]
    return out


def _verify_result(ok, message, models=None, network_error=False, auth_required=False, model_rows=None):
    """Build the plain result dict every ``verify_provider_connection`` branch returns."""
    result = {
        "ok": bool(ok),
        "message": message,
        "models": list(models or []),
        "network_error": bool(network_error),
        "auth_required": bool(auth_required),
    }
    if model_rows is not None:
        result["model_rows"] = list(model_rows)
    if ok:
        return _with_chat_models(result)
    return result


def _verify_native_cloud(prov, clean_url, clean_key, timeout):
    """Verify an Anthropic or Gemini key by listing models (free, no tokens spent).

    Returns the same dict as ``verify_provider_connection``; ``models`` holds the ids the key
    can use, newest first as the provider lists them, so the add flow can offer them.
    """
    label, keys_url = CLOUD_PROVIDER_HELP[prov]
    if not clean_key:
        return _verify_result(False, "Enter your %s API key (from %s)." % (label, keys_url), auth_required=True)
    if prov == "anthropic":
        url = (clean_url or "https://api.anthropic.com") + "/v1/models?limit=100"
        headers = {"x-api-key": clean_key, "anthropic-version": "2023-06-01"}
    else:
        url = (clean_url or "https://generativelanguage.googleapis.com/v1beta") + "/models?pageSize=200"
        headers = {"x-goog-api-key": clean_key}
    status, payload, err_text = _http_get_json(url, headers=headers, timeout=timeout)
    if 200 <= status < 300 and isinstance(payload, dict):
        found_rows = []
        if prov == "anthropic":
            for row in payload.get("data") or []:
                if isinstance(row, dict) and row.get("id"):
                    found_rows.append(dict(row))
        else:
            for row in payload.get("models") or []:
                if not isinstance(row, dict):
                    continue
                if "generateContent" not in (row.get("supportedGenerationMethods") or []):
                    continue
                name = str(row.get("name") or "")
                if name.startswith("models/gemini"):
                    item = dict(row)
                    item["id"] = name.split("/", 1)[1]
                    found_rows.append(item)
        found = [str(row.get("id") or "") for row in found_rows]
        return _verify_result(
            True,
            "%s key verified. %d models available." % (label, len(found)),
            models=found,
            model_rows=found_rows,
        )
    if status in (400, 401, 403):
        detail = _extract_clean_error_message(payload, err_text)
        return _verify_result(
            False,
            "%s rejected that key (HTTP %d%s). Check it at %s." % (label, status, ": %s" % detail if detail else "", keys_url),
            auth_required=True,
        )
    if status == 0:
        return _verify_result(
            False,
            "Could not reach %s (%s). Check your internet connection." % (label, err_text),
            network_error=True,
        )
    return _verify_result(False, "%s returned HTTP %d while checking the key." % (label, status))


def verify_provider_connection(provider_id, base_url="", api_key="", timeout=3.0):
    """Run a fast live handshake against ``provider_id`` before persisting setup changes.

    Every branch lists models where the provider allows it, so a successful check doubles
    as the model list the add flow shows. ``base_url`` may be empty for catalog providers;
    the catalog's URL is used. Messages are plain sentences a person can act on.

    Returns ``{"ok": bool, "message": str, "models": list, "network_error": bool, "auth_required": bool}``.
    """
    prov = str(provider_id or "").strip()
    clean_key = str(api_key or "").strip()
    clean_url = str(base_url or "").strip().rstrip("/")

    if prov in ("anthropic", "google"):
        return _verify_native_cloud(prov, clean_url, clean_key, timeout)
    if not clean_url and prov:
        catalog_entry = load_models_catalog().get(prov) or {}
        clean_url = str(provider_base_url(prov, catalog_entry) or "").rstrip("/")
    if prov in CLOUD_PROVIDER_HELP and not clean_key:
        label, keys_url = CLOUD_PROVIDER_HELP[prov]
        return _verify_result(False, "Enter your %s API key (from %s)." % (label, keys_url), auth_required=True)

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
            # The key is good; the model list is a separate public call. If it fails the
            # add flow still works from the packaged catalog and a typed id.
            m_status, m_payload, _ = _http_get_json(target_base + "/models", headers=headers, timeout=timeout)
            found_rows = []
            if 200 <= m_status < 300 and isinstance(m_payload, dict):
                for item in m_payload.get("data") or []:
                    if isinstance(item, dict) and item.get("id"):
                        found_rows.append(dict(item))
            found = [str(item.get("id") or "") for item in found_rows]
            return _with_chat_models({
                "ok": True,
                "message": "OpenRouter key verified.",
                "models": found,
                "model_rows": found_rows,
                "network_error": False,
                "auth_required": False,
            })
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
        return _with_chat_models({
            "ok": True,
            "message": "Saved key (OpenRouter returned HTTP %d on /key check)." % status,
            "models": [],
            "network_error": False,
            "auth_required": False,
        })

    if is_local_provider(prov, clean_url):
        probe_res = probe_local_endpoint(clean_url, api_key=clean_key, timeout=timeout)
        if probe_res["ready"]:
            models = probe_res["models"]
            suffix = " Serving: %s" % ", ".join(models[:3]) if models else ""
            return _with_chat_models({
                "ok": True,
                "message": "Connected to %s.%s" % (clean_url, suffix),
                "models": models,
                "network_error": False,
                "auth_required": False,
            })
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
        found_rows = []
        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
            for item in payload["data"]:
                if isinstance(item, dict) and item.get("id"):
                    found_rows.append(dict(item))
        found = [str(item.get("id") or "") for item in found_rows]
        return _with_chat_models({
            "ok": True,
            "message": "Connected to %s." % clean_url,
            "models": found,
            "model_rows": found_rows,
            "network_error": False,
            "auth_required": False,
        })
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
    # Local servers get the OpenAI-compatible defaults that suit MLX, vLLM, and SGLang
    # serving Qwen; an existing provider keeps whatever compat block it already has.
    provider_fields = {
        "name": str(name or ("Local (%s)" % clean_url)),
        "api": "openai-completions",
        "apiKey": ("$%s" % api_key_slot.lstrip("$")) if api_key_slot else "local",
        "compat": {
            "supportsStore": False,
            "supportsDeveloperRole": False,
            "supportsStrictMode": False,
            "supportsUsageInStreaming": True,
            "maxTokensField": "max_tokens",
            "thinkingFormat": "qwen-chat-template",
        },
    }
    models_path = save_model_connection(
        prov,
        mod,
        base_url=clean_url,
        config=config,
        home_dir=home_dir,
        extra={"reasoning": True, "contextWindow": 32768, "maxTokens": 8192},
        provider_fields=provider_fields,
        keep_existing_fields=("compat",) if name else ("compat", "name"),
    )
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
                    "Set %s via the button below, Settings, Keys, or `/keys`, or `hotfix secrets set %s`."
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
                "Replace %s using Settings, Keys, or `/keys`, or `hotfix secrets set %s`."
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
                "Set %s with Settings, Keys, or `/keys`, or `hotfix secrets set %s`." % (missing_sec, missing_sec),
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
    current_mod = str(cfg.get("default_model") or DEFAULT_OPENROUTER_MODEL)
    if current_prov != "openrouter" or not current_mod or current_mod == "default":
        current_prov = "openrouter"
        current_mod = DEFAULT_OPENROUTER_MODEL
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


RECOMMENDED_OPENROUTER_MODELS = (
    DEFAULT_OPENROUTER_MODEL,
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


def _read_home_models_doc(home_dir=None):
    """Return the home ``models.json`` document, or an empty providers dict."""
    home = home_dir or hotfix_home()
    path = os.path.join(home, "models.json")
    doc = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            doc = {}
    if not isinstance(doc, dict):
        doc = {}
    if not isinstance(doc.get("providers"), dict):
        doc["providers"] = {}
    return doc, path


def _write_home_models_doc(doc, path):
    """Write ``doc`` to ``path`` through a temp file so a crash cannot truncate it."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")
    os.replace(tmp_path, path)


def _packaged_models_by_id(provider_id):
    """Return packaged catalog models for ``provider_id``, keyed by id.

    Price and thinking levels come from this map when a detected id is already
    known. The home overlay is not read here, so a person's earlier save cannot
    hide the packaged price.
    """
    path = os.path.join(packaged_data_dir(), "models.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return {}
    providers = doc.get("providers") if isinstance(doc, dict) else {}
    entry = (providers or {}).get(provider_id) or {}
    known = {}
    for model in entry.get("models") or []:
        if isinstance(model, dict) and model.get("id"):
            known[str(model["id"])] = model
    return known


def _limits_from_provider_row(row):
    """Pull context window and output cap from a provider model row when present."""
    extra = {}
    if not isinstance(row, dict):
        return extra
    context = (
        row.get("contextWindow")
        or row.get("context_window")
        or row.get("context_length")
        or row.get("max_context_length")
        or row.get("inputTokenLimit")
    )
    output = (
        row.get("maxTokens")
        or row.get("max_tokens")
        or row.get("max_completion_tokens")
        or row.get("max_output_tokens")
        or row.get("outputTokenLimit")
    )
    try:
        if context:
            extra["contextWindow"] = int(context)
    except (TypeError, ValueError):
        pass
    try:
        if output:
            extra["maxTokens"] = int(output)
    except (TypeError, ValueError):
        pass
    return extra


def register_detected_models(
    provider_id,
    rows,
    home_dir=None,
    config=None,
    base_url="",
    api_key_slot="",
    mark_missing=True,
):
    """Save each detected chat model under ``provider_id`` in home ``models.json``.

    Context and output limits come from the provider row when it sent them.
    Price, thinking levels, display name, and reasoning come from the packaged
    catalog when the id is known there. An unknown id is still saved and still
    works. When ``mark_missing`` is true, a model already saved for this provider
    that is absent from ``rows`` is marked ``unavailable: true`` and is never
    deleted. ``last_detected`` is stamped on the provider entry.

    Returns the list of registered ids.

    Example::

        >>> register_detected_models("cerebras", [{"id": "gpt-oss-120b"}])  # doctest: +SKIP
        ['gpt-oss-120b']
    """
    from hotfix_harness.llm_factory import save_model_connection

    prov = str(provider_id or "").strip()
    if not prov:
        raise ValueError("A provider id is required.")
    chat = filter_chat_models(rows)
    known = _packaged_models_by_id(prov)
    live_ids = []
    for row in chat:
        model_id = row["id"]
        extra = _limits_from_provider_row(row)
        packaged = known.get(model_id) or {}
        name = str(packaged.get("name") or row.get("name") or model_id)
        if packaged.get("cost"):
            extra["cost"] = dict(packaged["cost"])
        if "thinkingLevels" in packaged:
            extra["thinkingLevels"] = list(packaged.get("thinkingLevels") or [])
        if "reasoning" in packaged:
            extra["reasoning"] = bool(packaged.get("reasoning"))
        if packaged.get("thinkingLevelMap"):
            extra["thinkingLevelMap"] = dict(packaged["thinkingLevelMap"])
        if "contextWindow" not in extra and packaged.get("contextWindow"):
            extra["contextWindow"] = int(packaged["contextWindow"])
        if "maxTokens" not in extra and packaged.get("maxTokens"):
            extra["maxTokens"] = int(packaged["maxTokens"])
        extra["unavailable"] = False
        save_model_connection(
            prov,
            model_id,
            base_url=base_url,
            name=name,
            api_key_slot=api_key_slot,
            config=config,
            home_dir=home_dir,
            extra=extra,
        )
        # Unknown ids have no catalog levels. Probe each candidate once and
        # write whatever the provider accepted. Known ids already took the
        # packaged list above.
        if model_id not in known:
            detected = detect_thinking_levels(
                prov,
                model_id,
                base_url=base_url,
                home_dir=home_dir,
            )
            if detected is not None:
                extra["thinkingLevels"] = list(detected)
                extra["reasoning"] = bool(detected)
                save_model_connection(
                    prov,
                    model_id,
                    base_url=base_url,
                    name=name,
                    api_key_slot=api_key_slot,
                    config=config,
                    home_dir=home_dir,
                    extra=extra,
                )
        live_ids.append(model_id)

    doc, path = _read_home_models_doc(home_dir)
    entry = doc["providers"].setdefault(prov, {})
    if mark_missing:
        live_set = set(live_ids)
        models = [m for m in (entry.get("models") or []) if isinstance(m, dict)]
        for model in models:
            model_id = str(model.get("id") or "")
            if model_id and model_id not in live_set:
                model["unavailable"] = True
        entry["models"] = models
    entry["last_detected"] = int(time.time())
    _write_home_models_doc(doc, path)
    return live_ids


def apply_detected_models(
    provider_id,
    rows,
    home_dir=None,
    config=None,
    base_url="",
    api_key_slot="",
):
    """Register a short detected list, or only mark dropped models on a long one.

    Seven or fewer chat models are all registered. More than seven (OpenRouter
    has hundreds) leaves registration to the picking step, and still marks a
    previously saved model unavailable when the provider no longer lists it.
    An empty list writes nothing: the provider did not name any chat models.

    Returns the filtered chat rows.
    """
    chat = filter_chat_models(rows)
    if not chat:
        return chat
    if len(chat) <= 7:
        register_detected_models(
            provider_id,
            chat,
            home_dir=home_dir,
            config=config,
            base_url=base_url,
            api_key_slot=api_key_slot,
            mark_missing=True,
        )
        return chat
    # Long lists stay on the picking step. Still record that detection ran, and
    # mark a saved model the provider dropped, without registering hundreds of ids.
    doc, path = _read_home_models_doc(home_dir)
    entry = doc["providers"].setdefault(str(provider_id), {})
    live_set = set(row["id"] for row in chat)
    models = [m for m in (entry.get("models") or []) if isinstance(m, dict)]
    changed = False
    for model in models:
        model_id = str(model.get("id") or "")
        if model_id and model_id not in live_set and not model.get("unavailable"):
            model["unavailable"] = True
            changed = True
        elif model_id in live_set and model.get("unavailable"):
            model["unavailable"] = False
            changed = True
    if changed:
        entry["models"] = models
    entry["last_detected"] = int(time.time())
    _write_home_models_doc(doc, path)
    return chat


def _provider_key_and_url(provider_id, home_dir=None, api_key="", base_url=""):
    """Return ``(api_key, base_url, api, compat)`` for a catalog provider."""
    from hotfix_harness.llm_factory import (
        load_models_catalog,
        provider_api,
        provider_base_url,
        resolve_secret,
        _cloud_key_reference,
    )

    catalog = load_models_catalog(home_dir=home_dir)
    entry = catalog.get(provider_id) or {}
    url = str(base_url or provider_base_url(provider_id, entry) or "").rstrip("/")
    key = str(api_key or "").strip()
    if not key:
        ref = _cloud_key_reference(provider_id, entry)
        if str(ref).startswith("$"):
            key = resolve_secret(ref, home_dir=home_dir)
        elif ref and ref != "local":
            key = str(ref)
    return key, url, provider_api(entry), dict(entry.get("compat") or {})


def _http_post_stream(url, headers, body, timeout):
    """POST JSON and return ``(status, error_text)``. A 2xx stream counts as success.

    The body is read only far enough to confirm the provider started answering.
    A non-2xx response is read in full so the provider's error text can be shown.
    """
    raw_body = json.dumps(body).encode("utf-8")
    req_headers = {"Accept": "text/event-stream, application/json", "Content-Type": "application/json"}
    if isinstance(headers, dict):
        req_headers.update(headers)
    request = urllib.request.Request(url, data=raw_body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as response:
            status = int(getattr(response, "status", 200) or 200)
            # Drain a little so the connection can close cleanly; the content is unused.
            response.read(256)
            return status, ""
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", "replace")
        except OSError:
            err_body = ""
        parsed = None
        if err_body.strip():
            try:
                parsed = json.loads(err_body)
            except ValueError:
                parsed = None
        detail = _extract_clean_error_message(parsed, err_body)
        return int(exc.code), detail or err_body or str(exc)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        return 0, str(reason)


DETECT_CANDIDATE_LEVELS = ("none", "low", "medium", "high", "xhigh")


def _http_post_read(url, headers, body, timeout):
    """POST JSON and return ``(status, error_text, response_text)``.

    Unlike ``_http_post_stream``, the success body is read in full so a thinking
    probe can see whether the provider returned reasoning tokens or thought text.
    """
    raw_body = json.dumps(body).encode("utf-8")
    req_headers = {"Accept": "text/event-stream, application/json", "Content-Type": "application/json"}
    if isinstance(headers, dict):
        req_headers.update(headers)
    request = urllib.request.Request(url, data=raw_body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as response:
            status = int(getattr(response, "status", 200) or 200)
            text = response.read().decode("utf-8", "replace")
            return status, "", text
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", "replace")
        except OSError:
            err_body = ""
        parsed = None
        if err_body.strip():
            try:
                parsed = json.loads(err_body)
            except ValueError:
                parsed = None
        detail = _extract_clean_error_message(parsed, err_body)
        return int(exc.code), detail or err_body or str(exc), err_body
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        return 0, str(reason), ""


def _response_shows_thinking(text):
    """True when a probe body carries reasoning tokens or thought text."""
    raw = str(text or "")
    if not raw.strip():
        return False
    lowered = raw.lower()
    if "reasoning_content" in lowered or "reasoning_tokens" in lowered:
        # A zero count is not thinking. Any positive count is.
        if '"reasoning_tokens": 0' in lowered or '"reasoning_tokens":0' in lowered:
            if "reasoning_content" not in lowered and '"thinking"' not in lowered:
                return False
        return True
    if '"thinking"' in lowered or "thought" in lowered:
        return True
    if '"reasoning"' in lowered and '"reasoning": ""' not in lowered and '"reasoning":""' not in lowered:
        return True
    return False


def _detect_request(api, compat, model_id, level, url, key):
    """Return ``(endpoint, headers, body)`` for one thinking-level probe call."""
    token_field = str((compat or {}).get("maxTokensField") or "max_tokens")
    if api == "anthropic-messages":
        endpoint = url.rstrip("/") + "/v1/messages"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        body = {
            "model": model_id,
            "max_tokens": 8,
            "stream": True,
            "messages": [{"role": "user", "content": "ping"}],
        }
        if level == "none":
            return endpoint, headers, body
        body["thinking"] = {"type": "enabled", "budget_tokens": 1024}
        return endpoint, headers, body
    if api == "google-generative-ai":
        endpoint = url.rstrip("/") + "/models/%s:streamGenerateContent" % model_id
        headers = {"x-goog-api-key": key}
        generation = {"maxOutputTokens": 8}
        if level == "none":
            if str(model_id).startswith("gemini-2"):
                generation["thinkingConfig"] = {"thinkingBudget": 0, "includeThoughts": False}
        else:
            generation["thinkingConfig"] = {"thinkingLevel": level, "includeThoughts": True}
        body = {
            "contents": [{"parts": [{"text": "ping"}]}],
            "generationConfig": generation,
        }
        return endpoint, headers, body
    endpoint = url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer %s" % key} if key else {}
    body = {
        "model": model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "stream": True,
        token_field: 8,
    }
    thinking_format = str((compat or {}).get("thinkingFormat") or "")
    if thinking_format == "reasoning-effort":
        body["reasoning_effort"] = "none" if level == "none" else level
        reasoning_format = (compat or {}).get("reasoningFormat")
        if reasoning_format:
            body["reasoning_format"] = reasoning_format
    elif thinking_format == "qwen-chat-template":
        body["chat_template_kwargs"] = {"enable_thinking": level != "none"}
    elif level == "none":
        body["reasoning"] = {"enabled": False}
    else:
        body["reasoning"] = {"effort": level}
    return endpoint, headers, body


def detect_thinking_levels(provider_id, model_id, api_key="", base_url="", timeout=8.0, home_dir=None):
    """Probe which thinking levels ``model_id`` accepts.

    One small call is made per candidate (``none``, ``low``, ``medium``, ``high``,
    ``xhigh``). A level is recorded when the provider returns HTTP 200. ``none``
    is recorded only when that call also came back with no reasoning tokens and
    no thought text.

    Returns the list of accepted levels, or ``None`` when the provider could not
    be reached at all (so the caller can leave levels unset).

    Example::

        >>> detect_thinking_levels("groq", "openai/gpt-oss-20b")  # doctest: +SKIP
        ['low', 'medium', 'high']
    """
    prov = str(provider_id or "").strip()
    mid = str(model_id or "").strip()
    if not prov or not mid:
        return None
    key, url, api, compat = _provider_key_and_url(prov, home_dir=home_dir, api_key=api_key, base_url=base_url)
    if not url:
        return None

    accepted = []
    reached = False
    for level in DETECT_CANDIDATE_LEVELS:
        endpoint, headers, body = _detect_request(api, compat, mid, level, url, key)
        status, _err, text = _http_post_read(endpoint, headers, body, timeout)
        if status == 0:
            if not reached:
                return None
            continue
        reached = True
        if not (200 <= status < 300):
            continue
        if level == "none" and _response_shows_thinking(text):
            continue
        accepted.append(level)
    if not reached:
        return None
    return accepted


# The wake check is the only proof that a chosen model can answer. A reachable
# URL or a saved key is not enough: setup used to say "connected" after that
# handshake, and the first chat turn then failed because the model id was wrong
# or the endpoint returned no text. The prompt is fixed so every caller asks
# the same question. A decent model answers with the digits 12 somewhere in
# its text, even if it adds a few extra words.
WAKE_PROMPT = (
    "This is a simple test to see if you are awake. "
    "Answer this question with only your numeric response: 5 + 7 ="
)
WAKE_TOKEN_CAP = 64
WAKE_TIMEOUT = 20.0


def _wake_request(api, compat, model_id, url, key):
    """Return ``(endpoint, headers, body)`` for one non-stream wake call.

    Thinking is turned off where the dialect allows it, so the short output
    budget is spent on the answer rather than on reasoning. The body is not
    streamed: the wake check needs the model's text, not merely a 2xx start.
    """
    token_field = str((compat or {}).get("maxTokensField") or "max_tokens")
    if api == "anthropic-messages":
        endpoint = url.rstrip("/") + "/v1/messages"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        body = {
            "model": model_id,
            "max_tokens": WAKE_TOKEN_CAP,
            "messages": [{"role": "user", "content": WAKE_PROMPT}],
        }
        return endpoint, headers, body
    if api == "google-generative-ai":
        endpoint = url.rstrip("/") + "/models/%s:generateContent" % model_id
        headers = {"x-goog-api-key": key}
        generation = {"maxOutputTokens": WAKE_TOKEN_CAP}
        if str(model_id).startswith("gemini-2"):
            generation["thinkingConfig"] = {"thinkingBudget": 0, "includeThoughts": False}
        body = {
            "contents": [{"parts": [{"text": WAKE_PROMPT}]}],
            "generationConfig": generation,
        }
        return endpoint, headers, body
    if api == "openai-responses":
        endpoint = url.rstrip("/") + "/responses"
        headers = {"Authorization": "Bearer %s" % key} if key else {}
        body = {
            "model": model_id,
            "input": WAKE_PROMPT,
            "max_output_tokens": WAKE_TOKEN_CAP,
            "store": False,
            "reasoning": {"effort": "none"},
        }
        return endpoint, headers, body
    endpoint = url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer %s" % key} if key else {}
    body = {
        "model": model_id,
        "messages": [{"role": "user", "content": WAKE_PROMPT}],
        token_field: WAKE_TOKEN_CAP,
    }
    thinking_format = str((compat or {}).get("thinkingFormat") or "")
    if thinking_format == "reasoning-effort":
        body["reasoning_effort"] = "none"
        reasoning_format = (compat or {}).get("reasoningFormat")
        if reasoning_format:
            body["reasoning_format"] = reasoning_format
    elif thinking_format == "qwen-chat-template":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    elif thinking_format:
        body["reasoning"] = {"enabled": False}
    return endpoint, headers, body


def _response_objects(raw):
    """Return the JSON objects in a provider body, including SSE ``data:`` lines.

    A gateway may answer with one JSON document, a JSON array, or an event
    stream even when the request did not ask for a stream. Non-JSON lines are
    skipped so a stray comment cannot hide the model's text.
    """
    text = str(raw or "").strip()
    if not text:
        return []
    if text[:1] in ("{", "["):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
    objects = []
    for line in text.splitlines():
        piece = line.strip()
        if piece.startswith("data:"):
            piece = piece[5:].strip()
        if not piece or piece == "[DONE]":
            continue
        try:
            parsed = json.loads(piece)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            objects.append(parsed)
    return objects


def _collect_text(parts, value):
    """Append plain text from a string, or from a list of strings and ``text`` parts."""
    if isinstance(value, str):
        if value:
            parts.append(value)
        return
    if not isinstance(value, list):
        return
    for item in value:
        if isinstance(item, str) and item:
            parts.append(item)
        elif isinstance(item, dict):
            _collect_text(parts, item.get("text"))


def wake_reply_text(raw):
    """Return the model text carried by a wake-check body.

    Only assistant content is collected: OpenAI ``message`` or ``delta``
    content, Anthropic ``content`` text, Gemini candidate parts, and Responses
    ``output_text``. Usage counters, ids, and the raw envelope are ignored,
    because those fields can contain the digits ``12`` even when the model
    returned no answer.
    """
    parts = []
    for obj in _response_objects(raw):
        _collect_text(parts, obj.get("output_text"))
        for choice in obj.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            _collect_text(parts, choice.get("text"))
            message = choice.get("message")
            if isinstance(message, dict):
                _collect_text(parts, message.get("content"))
            delta = choice.get("delta")
            if isinstance(delta, dict):
                _collect_text(parts, delta.get("content"))
        content = obj.get("content")
        if isinstance(content, str):
            _collect_text(parts, content)
        else:
            for block in content or []:
                if isinstance(block, dict):
                    if block.get("type") in (None, "text", "output_text"):
                        _collect_text(parts, block.get("text"))
                else:
                    _collect_text(parts, block)
        delta = obj.get("delta")
        if isinstance(delta, dict):
            _collect_text(parts, delta.get("text"))
        for candidate in obj.get("candidates") or []:
            if not isinstance(candidate, dict):
                continue
            content = candidate.get("content")
            if isinstance(content, dict):
                _collect_text(parts, content.get("parts"))
        for item in obj.get("output") or []:
            if isinstance(item, dict):
                _collect_text(parts, item.get("content"))
                _collect_text(parts, item.get("text"))
    return "".join(parts)


def probe_model(provider_id, model_id, api_key="", base_url="", timeout=WAKE_TIMEOUT, home_dir=None, config=None):
    """Ask ``model_id`` the wake question and register it only when the reply contains ``12``.

    The user message is ``WAKE_PROMPT``. The output cap is ``WAKE_TOKEN_CAP``
    tokens, enough for a short sentence if the model ignores the request to
    answer with digits only. Success requires the extracted model text to
    contain the consecutive digits ``12``. Extra words are allowed. A 2xx
    response with empty text, or with text that never says 12, is a failure
    and writes nothing.

    ``api_key`` and ``base_url`` may be passed before the provider is saved,
    which is how a custom endpoint is checked. On success the model is saved
    through ``register_detected_models``.

    Returns ``{"ok": bool, "message": str}``.

    Example::

        >>> probe_model("groq", "openai/gpt-oss-20b")  # doctest: +SKIP
        {'ok': True, 'message': 'openai/gpt-oss-20b answered.'}
    """
    prov = str(provider_id or "").strip()
    mid = str(model_id or "").strip()
    if not prov or not mid:
        return {"ok": False, "message": "A provider and a model id are both required."}
    key, url, api, compat = _provider_key_and_url(prov, home_dir=home_dir, api_key=api_key, base_url=base_url)
    if not url:
        return {"ok": False, "message": "No base URL is known for %s." % prov}

    endpoint, headers, body = _wake_request(api, compat, mid, url, key)
    status, err_text, raw = _http_post_read(endpoint, headers, body, timeout)
    if not (200 <= status < 300):
        if status == 0:
            return {"ok": False, "message": "Could not reach %s (%s)." % (prov, err_text)}
        return {"ok": False, "message": err_text or ("%s returned HTTP %d." % (prov, status))}

    reply = wake_reply_text(raw)
    if "12" not in reply:
        return {
            "ok": False,
            "message": "%s did not answer the wake check with 12." % mid,
        }
    register_detected_models(
        prov,
        [{"id": mid}],
        home_dir=home_dir,
        config=config,
        base_url=base_url,
        mark_missing=False,
    )
    return {"ok": True, "message": "%s answered." % mid}


def refresh_detected_models(
    provider_id,
    api_key="",
    base_url="",
    home_dir=None,
    config=None,
    timeout=3.0,
):
    """Re-list ``provider_id`` and apply detection (register a short list, mark drops).

    Used by the picker's Refresh row and by the once-a-day quiet refresh. Returns
    the verify result, with ``models`` already filtered to chat ids.
    """
    check = verify_provider_connection(provider_id, base_url=base_url, api_key=api_key, timeout=timeout)
    if not check.get("ok"):
        return check
    rows = check.get("model_rows") or check.get("models") or []
    apply_detected_models(
        provider_id,
        rows,
        home_dir=home_dir,
        config=config,
        base_url=base_url,
    )
    return check


def maybe_refresh_detected_models(
    provider_id,
    api_key="",
    base_url="",
    home_dir=None,
    config=None,
    timeout=3.0,
    max_age=DETECT_MAX_AGE_SECONDS,
):
    """Refresh ``provider_id`` only when ``last_detected`` is older than ``max_age``.

    A missing stamp counts as stale, so the first picker open after this change
    runs detection once. Returns the refresh result, or ``{"ok": True, "skipped": True}``.
    """
    doc, _path = _read_home_models_doc(home_dir)
    entry = (doc.get("providers") or {}).get(provider_id) or {}
    last = entry.get("last_detected") or 0
    try:
        last = int(last)
    except (TypeError, ValueError):
        last = 0
    if last and (time.time() - last) < float(max_age):
        return {"ok": True, "skipped": True, "models": []}
    return refresh_detected_models(
        provider_id,
        api_key=api_key,
        base_url=base_url,
        home_dir=home_dir,
        config=config,
        timeout=timeout,
    )
