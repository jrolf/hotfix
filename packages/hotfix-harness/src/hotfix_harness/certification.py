"""Certify a model and its thinking levels, then save the connection.

One module owns connecting a provider. A provider is connected only when it
has a key (or is a local server) and at least one model that answered the
wake question. Certifying a model always tests the plain request and all
seven thinking levels in the same pass, through the same request builder
real turns use. Nothing is written until a model has answered.

``none`` is a real thinking level. ``NA`` is the only word for "no level
was certified". The wake prompt is unchanged from the earlier setup check.
"""

import concurrent.futures
import json
import os
import time
import urllib.parse

from thoughtflow import ChatError

from hotfix_harness.config import (
    assert_policy_safe_provider,
    hotfix_home,
    is_local_provider,
    save_user_settings,
)
from hotfix_harness.llm_factory import (
    THINKING_LEVELS,
    THINKING_NA,
    build_raw_llm,
    default_call_params,
    load_models_catalog,
    provider_base_url,
    providers_available_to_session,
    route_fields,
    save_model_connection,
)
from hotfix_harness.onboarding import (
    _read_home_models_doc,
    _write_home_models_doc,
    apply_detected_models,
    custom_provider_id,
    custom_secret_slot,
)
from hotfix_harness.sovereignty.credentials import clear_credential, save_credential


# The wake check is the only proof that a chosen model can answer. The prompt
# is fixed so every caller asks the same question. A decent model answers with
# the digits 12 somewhere in its text, even if it adds a few extra words.
WAKE_PROMPT = (
    "This is a simple test to see if you are awake. "
    "Answer this question with only your numeric response: 5 + 7 ="
)
CERTIFY_TOKEN_CAP = 4096
CERTIFY_TIMEOUT = 45.0
CERTIFY_RETRY_DELAY = 1.5

# When several levels send the same request, register one of them. Medium is
# preferred, then high, then low, then the lowest remaining level.
_GROUP_PREFERENCE = ("medium", "high", "low")


def provider_label_from_url(base_url):
    """Return a short display name reduced from a custom endpoint address.

    A leading ``api.`` or ``www.`` is dropped. A port named in the URL is kept.
    Examples: ``https://openrouter.ai/api/v1`` is ``openrouter.ai``,
    ``https://api.z.ai/api/paas/v4`` is ``z.ai``, and
    ``http://localhost:8000/v1`` is ``localhost:8000``.

    Example::

        >>> provider_label_from_url("https://api.z.ai/api/paas/v4")
        'z.ai'
    """
    parsed = urllib.parse.urlparse(str(base_url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("api."):
        host = host[4:]
    elif host.startswith("www."):
        host = host[4:]
    if not host:
        return "custom"
    if parsed.port:
        return "%s:%s" % (host, parsed.port)
    return host


def custom_provider_fields(base_url, name="", api_key_slot="", local=False):
    """Return the provider fields for a custom endpoint.

    The record that certification tests is the record that gets saved. Local
    servers get the OpenAI-compatible defaults that suit MLX, vLLM, and SGLang
    serving Qwen. A typed name always replaces a saved name. With no name, the
    label is the reduced address from ``provider_label_from_url``.
    """
    clean_url = str(base_url or "").strip().rstrip("/")
    label = str(name or "").strip() or provider_label_from_url(clean_url)
    fields = {
        "name": label,
        "api": "openai-completions",
        "apiKey": ("$%s" % api_key_slot.lstrip("$")) if api_key_slot else ("local" if local else ""),
        "baseUrl": clean_url,
    }
    if local:
        fields["compat"] = {
            "supportsStore": False,
            "supportsDeveloperRole": False,
            "supportsStrictMode": False,
            "supportsUsageInStreaming": True,
            "maxTokensField": "max_tokens",
            "thinkingFormat": "qwen-chat-template",
        }
    return fields


def _short_reason(text):
    """Return a failure reason of at most 200 characters."""
    reason = " ".join(str(text or "").split())
    if len(reason) > 200:
        return reason[:197] + "..."
    return reason or "the request failed"


def _reply_text(message):
    """Return the assistant text from a ThoughtFlow chat message."""
    if not isinstance(message, dict):
        return str(message or "")
    content = message.get("content")
    if isinstance(content, str):
        return content
    parts = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
    return "".join(parts)


def _carried_thinking(message):
    """True when the reply carried reasoning text or reasoning tokens."""
    if not isinstance(message, dict):
        return False
    reasoning = message.get("reasoning")
    if isinstance(reasoning, str) and reasoning.strip():
        return True
    if isinstance(reasoning, list) and reasoning:
        return True
    usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
    for key in ("reasoning_tokens", "reasoningTokens", "thinking_tokens"):
        try:
            if int(usage.get(key) or 0) > 0:
                return True
        except (TypeError, ValueError):
            continue
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict):
        try:
            if int(details.get("reasoning_tokens") or 0) > 0:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _is_retryable(exc):
    """True when a failed certification call should be tried once more."""
    if isinstance(exc, ChatError):
        if getattr(exc, "retryable", False):
            return True
        status = getattr(exc, "status", None)
        return status in (429, 500, 502, 503, 504)
    return False


def _route_spec(provider_id, model_id, provider_entry, api_key, base_url, home_dir):
    """Build the route spec certification and a real turn share."""
    route = route_fields(provider_id, provider_entry, model_id, home_dir=home_dir)
    spec = {
        "provider": provider_id,
        "model": model_id,
        "base_url": str(base_url or route.get("base_url") or "").rstrip("/"),
        "api": route.get("api") or (provider_entry or {}).get("api") or "openai-completions",
        "api_key": str(api_key or route.get("api_key") or ""),
        "compat": dict(route.get("compat") or {}),
        "max_tokens": CERTIFY_TOKEN_CAP,
        "interactive_thinking": True,
        "sampling_params": {},
    }
    return spec


def _params_for_level(spec, level):
    """Return the wire params a real turn would send at ``level``, or the plain call."""
    call_spec = dict(spec)
    call_spec["max_tokens"] = CERTIFY_TOKEN_CAP
    call_spec["interactive_thinking"] = True
    if level == THINKING_NA:
        call_spec["thinking"] = THINKING_NA
        call_spec["thinking_effective"] = THINKING_NA
    else:
        call_spec["thinking"] = level
        call_spec["thinking_effective"] = level
    return default_call_params(call_spec)


def _send_wake(spec, params, timeout):
    """Send the wake question once through the raw client. Returns a result dict."""
    llm = build_raw_llm(spec, params, timeout)
    try:
        message = llm.chat([{"role": "user", "content": WAKE_PROMPT}])
    except Exception as exc:
        return {
            "ok": False,
            "retryable": _is_retryable(exc),
            "reason": _short_reason(exc),
            "message": {},
        }
    text = _reply_text(message)
    if "12" not in text:
        return {
            "ok": False,
            "retryable": False,
            "reason": "the reply did not contain 12",
            "message": message if isinstance(message, dict) else {},
        }
    return {
        "ok": True,
        "retryable": False,
        "reason": "",
        "message": message if isinstance(message, dict) else {},
    }


def _send_with_retry(spec, params, timeout):
    """Send one wake call, and retry once after a short pause on a retryable error."""
    result = _send_wake(spec, params, timeout)
    if result["ok"] or not result.get("retryable"):
        return result
    time.sleep(CERTIFY_RETRY_DELAY)
    return _send_wake(spec, params, timeout)


def _pick_group_level(levels):
    """Return the one level to register from a group of identical requests."""
    for preferred in _GROUP_PREFERENCE:
        if preferred in levels:
            return preferred
    ranked = sorted(levels, key=lambda item: THINKING_LEVELS.index(item) if item in THINKING_LEVELS else 99)
    return ranked[0]


def certify_model(provider_id, model_id, provider_entry=None, api_key="", base_url="", home_dir=None, cwd=None, config=None, timeout=CERTIFY_TIMEOUT):
    """Certify one model and every thinking level it accepts.

    ``provider_entry`` is the exact provider record that is saved or about to
    be saved. When it is missing, the merged catalog is read. The plain
    request and the seven level requests go out together. Levels whose
    requests are byte-identical are sent once.

    Returns ``{"ok", "message", "provider", "model", "levels", "plain", "notes"}``.
    ``levels`` is in ``THINKING_LEVELS`` order. ``notes`` maps each level that
    was not certified to a short reason.
    """
    prov = str(provider_id or "").strip()
    mid = str(model_id or "").strip()
    if not prov or not mid:
        return {
            "ok": False,
            "message": "A provider and a model id are both required.",
            "provider": prov,
            "model": mid,
            "levels": [],
            "plain": False,
            "notes": {},
        }
    if provider_entry is None:
        catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
        provider_entry = catalog.get(prov) or {}
    spec = _route_spec(prov, mid, provider_entry, api_key, base_url, home_dir)
    if not spec.get("base_url"):
        return {
            "ok": False,
            "message": "No base URL is known for %s." % prov,
            "provider": prov,
            "model": mid,
            "levels": [],
            "plain": False,
            "notes": {},
        }

    plain_params = _params_for_level(spec, THINKING_NA)
    level_params = {}
    for level in THINKING_LEVELS:
        level_params[level] = _params_for_level(spec, level)

    groups = []
    seen = {}
    for level in THINKING_LEVELS:
        key = json.dumps(level_params[level], sort_keys=True, default=str)
        if key in seen:
            groups[seen[key]].append(level)
        else:
            seen[key] = len(groups)
            groups.append([level])

    jobs = [("plain", plain_params)]
    for group in groups:
        jobs.append((group[0], level_params[group[0]]))

    results = {}
    workers = min(8, len(jobs))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {}
        for name, params in jobs:
            future_map[pool.submit(_send_with_retry, spec, params, timeout)] = name
        for future in concurrent.futures.as_completed(future_map):
            results[future_map[future]] = future.result()

    notes = {}
    certified = []
    plain_result = results.get("plain") or {"ok": False, "reason": "the plain request did not run"}
    plain_ok = bool(plain_result.get("ok"))

    for group in groups:
        representative = group[0]
        outcome = results.get(representative) or {"ok": False, "reason": "the request did not run"}
        if outcome.get("ok") and "none" in group and _carried_thinking(outcome.get("message")):
            outcome = {
                "ok": False,
                "reason": "thinking was not turned off",
                "message": outcome.get("message") or {},
            }
        if outcome.get("ok"):
            chosen = _pick_group_level(group)
            certified.append(chosen)
            for level in group:
                if level != chosen:
                    notes[level] = _short_reason("sends the same request as %s" % chosen)
        else:
            reason = _short_reason(outcome.get("reason"))
            for level in group:
                notes[level] = reason

    ordered = [level for level in THINKING_LEVELS if level in certified]
    if not plain_ok and not ordered:
        reason = _short_reason(plain_result.get("reason"))
        return {
            "ok": False,
            "message": "%s is not functional (%s)." % (mid, reason),
            "provider": prov,
            "model": mid,
            "levels": [],
            "plain": False,
            "notes": notes,
        }
    level_text = ", ".join(ordered) if ordered else THINKING_NA
    return {
        "ok": True,
        "message": "%s is certified. Thinking levels: %s." % (mid, level_text),
        "provider": prov,
        "model": mid,
        "levels": ordered,
        "plain": plain_ok,
        "notes": notes,
    }


def record_certification(provider_id, model_id, result, home_dir=None):
    """Write the certification record onto the home model entry.

    Creates ``{"id": model_id}`` when the home file has no entry. Never writes
    ``name``, so a shipped display name is not overwritten by the id.
    """
    doc, path = _read_home_models_doc(home_dir)
    entry = doc["providers"].setdefault(str(provider_id), {})
    models = [row for row in (entry.get("models") or []) if isinstance(row, dict)]
    found = None
    for row in models:
        if str(row.get("id") or "") == str(model_id):
            found = row
            break
    if found is None:
        found = {"id": str(model_id)}
        models.append(found)
    found["certification"] = {
        "at": int(time.time()),
        "levels": list(result.get("levels") or []),
        "plain": bool(result.get("plain")),
        "notes": dict(result.get("notes") or {}),
    }
    entry["models"] = models
    _write_home_models_doc(doc, path)
    return found["certification"]


def _catalog_holds_model(provider_id, model_id, home_dir=None, cwd=None):
    """True when the merged catalog already has this provider and model."""
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    entry = catalog.get(provider_id) or {}
    for row in entry.get("models") or []:
        if isinstance(row, dict) and str(row.get("id") or "") == str(model_id):
            return True
    return False


def connect_provider(provider_id="", model_id="", api_key="", base_url="", name="", api_key_slot="", local=False, listed_models=None, home_dir=None, cwd=None, config=None):
    """Certify one model, and only then save the provider, the model, and the key.

    Nothing is written until a model has answered, so a failed attempt leaves
    no provider behind. A custom connection with no name is labeled with the
    reduced address. Other listed chat models are recorded as known but not
    certified.
    """
    clean_url = str(base_url or "").strip().rstrip("/")
    prov = str(provider_id or "").strip()
    mid = str(model_id or "").strip()
    if not prov and clean_url:
        prov = custom_provider_id(clean_url, local=local)
    if not prov or not mid:
        return {
            "ok": False,
            "message": "A provider and a model id are both required.",
            "provider": prov,
            "model": mid,
            "levels": [],
        }
    try:
        assert_policy_safe_provider(prov, base_url=clean_url or None, model_id=mid, config=config)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "provider": prov, "model": mid, "levels": []}

    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    existing = catalog.get(prov)
    if isinstance(existing, dict) and existing:
        provider_entry = dict(existing)
        if clean_url:
            provider_entry["baseUrl"] = clean_url
        if str(name or "").strip():
            provider_entry["name"] = str(name).strip()
    else:
        if not clean_url:
            return {
                "ok": False,
                "message": "No base URL is known for %s." % prov,
                "provider": prov,
                "model": mid,
                "levels": [],
            }
        slot = api_key_slot or custom_secret_slot(prov)
        provider_entry = custom_provider_fields(clean_url, name=name, api_key_slot=slot if api_key else "", local=local)

    result = certify_model(
        prov,
        mid,
        provider_entry=provider_entry,
        api_key=api_key,
        base_url=clean_url or provider_entry.get("baseUrl") or "",
        home_dir=home_dir,
        cwd=cwd,
        config=config,
    )
    if not result.get("ok"):
        return result

    # The merged catalog entry includes every packaged model. Writing that
    # list into the home file would copy shipped rows the person never saved.
    provider_fields = {}
    for key, value in provider_entry.items():
        if key == "models":
            continue
        provider_fields[key] = value
    if not _catalog_holds_model(prov, mid, home_dir=home_dir, cwd=cwd):
        save_model_connection(
            prov,
            mid,
            base_url=clean_url or provider_entry.get("baseUrl") or "",
            name=mid,
            api_key_slot=api_key_slot,
            config=config,
            home_dir=home_dir,
            provider_fields=provider_fields,
        )
    elif clean_url or str(name or "").strip():
        save_model_connection(
            prov,
            mid,
            base_url=clean_url,
            api_key_slot=api_key_slot,
            config=config,
            home_dir=home_dir,
            provider_fields={
                key: provider_entry[key]
                for key in ("name", "baseUrl")
                if key in provider_entry and (key != "name" or str(name or "").strip())
            },
        )

    record_certification(prov, mid, result, home_dir=home_dir)
    slot = str(api_key_slot or "").strip()
    if not slot and api_key:
        slot = custom_secret_slot(prov)
    if api_key and slot:
        save_credential(slot, api_key, home_dir=home_dir)

    rows = list(listed_models or [])
    if rows:
        apply_detected_models(
            prov,
            rows,
            home_dir=home_dir,
            config=config,
            base_url=clean_url,
            api_key_slot=slot,
        )
    return {
        "ok": True,
        "message": result.get("message") or "",
        "provider": prov,
        "model": mid,
        "levels": list(result.get("levels") or []),
        "plain": bool(result.get("plain")),
        "notes": dict(result.get("notes") or {}),
    }


def certify_saved_model(provider_id, model_id, home_dir=None, cwd=None, config=None):
    """Certify an already connected route and record the result.

    A failed rerun returns the failure and leaves the previous record untouched.
    """
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    entry = catalog.get(str(provider_id) or "") or {}
    result = certify_model(
        provider_id,
        model_id,
        provider_entry=entry,
        home_dir=home_dir,
        cwd=cwd,
        config=config,
    )
    if result.get("ok"):
        record_certification(provider_id, model_id, result, home_dir=home_dir)
    return result


def certify_provider(provider_id, home_dir=None, cwd=None, config=None):
    """Certify each home-file model of ``provider_id``, one model after another."""
    doc, _path = _read_home_models_doc(home_dir)
    entry = (doc.get("providers") or {}).get(str(provider_id) or "") or {}
    results = []
    for row in entry.get("models") or []:
        if not isinstance(row, dict):
            continue
        model_id = str(row.get("id") or "").strip()
        if not model_id:
            continue
        results.append(certify_saved_model(provider_id, model_id, home_dir=home_dir, cwd=cwd, config=config))
    return results


def _drop_model_thinking(provider_id, model_id, home_dir=None):
    """Remove remembered thinking keys for one model, or for a whole provider."""
    home = home_dir or hotfix_home()
    path = os.path.join(home, "settings.json")
    current = {}
    try:
        with open(path, encoding="utf-8") as handle:
            current = json.load(handle)
    except (OSError, ValueError):
        current = {}
    remembered = dict(current.get("model_thinking") or {})
    if model_id:
        remembered.pop("%s/%s" % (provider_id, model_id), None)
    else:
        prefix = str(provider_id) + "/"
        for key in list(remembered):
            if str(key).startswith(prefix):
                remembered.pop(key, None)
    save_user_settings({"model_thinking": remembered}, home_dir=home_dir)


def remove_model(provider_id, model_id, home_dir=None, cwd=None, config=None):
    """Delete the home model entry and its remembered thinking level.

    A shipped model goes back to "not certified". The packaged catalog row
    stays, because the field merge still carries it.
    """
    doc, path = _read_home_models_doc(home_dir)
    entry = (doc.get("providers") or {}).get(str(provider_id) or "")
    if isinstance(entry, dict):
        models = [row for row in (entry.get("models") or []) if isinstance(row, dict)]
        entry["models"] = [row for row in models if str(row.get("id") or "") != str(model_id)]
        _write_home_models_doc(doc, path)
    _drop_model_thinking(provider_id, model_id, home_dir=home_dir)
    return {"ok": True, "message": "Removed %s/%s." % (provider_id, model_id)}


def remove_provider(provider_id, home_dir=None, cwd=None, config=None):
    """Delete the home provider entry, clear its key slot, and drop its thinking keys."""
    doc, path = _read_home_models_doc(home_dir)
    entry = (doc.get("providers") or {}).pop(str(provider_id) or "", None) or {}
    _write_home_models_doc(doc, path)
    slot = ""
    api_key_ref = str(entry.get("apiKey") or "")
    if api_key_ref.startswith("$"):
        slot = api_key_ref[1:]
    if not slot:
        catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
        packaged = catalog.get(str(provider_id) or "") or {}
        ref = str(packaged.get("apiKey") or "")
        if ref.startswith("$"):
            slot = ref[1:]
    if slot:
        clear_credential(slot, home_dir=home_dir)
    _drop_model_thinking(provider_id, "", home_dir=home_dir)
    return {"ok": True, "message": "Removed %s." % provider_id}


def list_connections(home_dir=None, cwd=None, config=None, env=None):
    """Return the providers available to the session, with certification state.

    Each provider has ``id``, ``name``, ``base_url``, ``is_local``,
    ``certified`` (true when any model has a record), and ``models``.
    """
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    allowed = providers_available_to_session(config or {}, home_dir=home_dir, cwd=cwd, env=env, catalog=catalog)
    rows = []
    for provider_id in sorted(allowed):
        entry = catalog.get(provider_id) or {}
        base_url = provider_base_url(provider_id, entry)
        models = []
        any_certified = False
        for model in entry.get("models") or []:
            if not isinstance(model, dict):
                continue
            model_id = str(model.get("id") or "").strip()
            if not model_id or model.get("unavailable"):
                continue
            certification = model.get("certification") if isinstance(model.get("certification"), dict) else {}
            certified = bool(certification)
            if certified:
                any_certified = True
            models.append({
                "id": model_id,
                "name": str(model.get("name") or model_id),
                "certified": certified,
                "levels": list(certification.get("levels") or []),
                "at": certification.get("at"),
                "notes": dict(certification.get("notes") or {}),
            })
        rows.append({
            "id": provider_id,
            "name": str(entry.get("name") or provider_id),
            "base_url": base_url,
            "is_local": is_local_provider(provider_id, base_url),
            "certified": any_certified,
            "models": models,
        })
    return rows


def _split_target(raw):
    """Split ``provider/model`` on the first slash."""
    text = str(raw or "").strip()
    if "/" not in text:
        return text, ""
    provider, model = text.split("/", 1)
    return provider, model


def connections_command(argv, home_dir=None, cwd=None, config=None):
    """Text surface for listing, showing, certifying, and removing connections.

    ``list`` (the default), ``show <provider>/<model>``,
    ``certify <provider>[/<model>]``, and ``remove <provider>[/<model>]``.
    The first slash splits provider from model.
    """
    args = [str(item) for item in (argv or []) if str(item).strip()]
    action = args[0] if args else "list"
    target = args[1] if len(args) > 1 else ""
    if action in ("list", ""):
        rows = list_connections(home_dir=home_dir, cwd=cwd, config=config)
        if not rows:
            return "No connections."
        lines = []
        for row in rows:
            state = "certified" if row["certified"] else "not certified"
            lines.append("%s  %s  %s" % (row["id"], row["name"], state))
            for model in row["models"]:
                if model["certified"]:
                    levels = ", ".join(model["levels"]) if model["levels"] else THINKING_NA
                else:
                    levels = "not certified"
                lines.append("  %s  %s" % (model["id"], levels))
        return "\n".join(lines)
    if action == "show":
        provider, model = _split_target(target)
        if not provider or not model:
            return "Usage: connections show <provider>/<model>"
        for row in list_connections(home_dir=home_dir, cwd=cwd, config=config):
            if row["id"] != provider:
                continue
            for item in row["models"]:
                if item["id"] != model:
                    continue
                levels = ", ".join(item["levels"]) if item["levels"] else (THINKING_NA if item["certified"] else "not certified")
                return "%s/%s  %s" % (provider, model, levels)
        return "No connection %s/%s." % (provider, model)
    if action == "certify":
        provider, model = _split_target(target)
        if not provider:
            return "Usage: connections certify <provider>[/<model>]"
        if model:
            result = certify_saved_model(provider, model, home_dir=home_dir, cwd=cwd, config=config)
            return result.get("message") or ("certified" if result.get("ok") else "certification failed")
        results = certify_provider(provider, home_dir=home_dir, cwd=cwd, config=config)
        if not results:
            return "No saved models for %s." % provider
        return "\n".join(item.get("message") or "" for item in results)
    if action == "remove":
        provider, model = _split_target(target)
        if not provider:
            return "Usage: connections remove <provider>[/<model>]"
        if model:
            return remove_model(provider, model, home_dir=home_dir, cwd=cwd, config=config)["message"]
        return remove_provider(provider, home_dir=home_dir, cwd=cwd, config=config)["message"]
    return "Usage: connections [list|show|certify|remove]"
