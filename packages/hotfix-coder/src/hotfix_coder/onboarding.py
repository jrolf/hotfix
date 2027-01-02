"""Terminal onboarding wizard, clipboard, doctor, update, and program removal.

The shared Step-0 handshake (readiness, local probes, live verification, failure
translation, and OpenRouter PKCE) lives in ``hotfix_harness.onboarding`` and is
re-exported here so existing ``hotfix_coder.onboarding`` imports keep working.
This module keeps the pieces that only the terminal client needs: the setup
wizard, clipboard detection, ``hotfix doctor``, ``hotfix update``, and
``hotfix uninstall`` / ``hotfix nuke``.
"""

import getpass
import os
import shutil
import stat
import subprocess
import sys

from hotfix_harness.config import DEFAULT_OPENROUTER_MODEL, hotfix_home, load_config, save_user_settings
from hotfix_harness.sovereignty.credentials import save_credential, secrets_file_path

# Re-export the shared handshake. Callers and tests import these names from
# this module; the definitions live in hotfix_harness.onboarding.
from hotfix_harness.onboarding import (
    KNOWN_LOCAL_PROVIDERS,
    NO_REPLY_PREFIX,
    _NO_REPLY_RE,
    _HTTP_STATUS_RE,
    _SECRET_NAME_RE,
    uses_runtime_llm_builder,
    provider_secret_slot,
    is_local_provider,
    _resolve_slot,
    _origin_base,
    _http_get_json,
    probe_local_endpoint,
    list_local_provider_options,
    provider_readiness_map,
    discover_ready_routes,
    check_model_readiness,
    verify_provider_connection,
    filter_chat_models,
    register_detected_models,
    apply_detected_models,
    refresh_detected_models,
    maybe_refresh_detected_models,
    save_custom_local_provider,
    _extract_clean_error_message,
    classify_turn_failure,
    format_plain_failure,
    format_cli_readiness_help,
    OPENROUTER_AUTH_URL,
    OPENROUTER_TOKEN_URL,
    _OAUTH_SUCCESS_HTML,
    generate_pkce_pair,
    build_openrouter_auth_url,
    exchange_openrouter_oauth_code,
    activate_openrouter_key,
    request_openrouter_oauth_key,
    run_openrouter_oauth_flow,
    RECOMMENDED_OPENROUTER_MODELS,
    recommended_openrouter_model,
    CLOUD_PROVIDER_HELP,
    custom_provider_id,
    custom_secret_slot,
)
from hotfix_harness.certification import (
    certify_model,
    certify_saved_model,
    connect_provider,
    provider_label_from_url,
)
from hotfix_harness.llm_factory import load_models_catalog

# The cloud providers ``hotfix setup`` offers besides OpenRouter, in the same order as the
# Neo V7 add flow. Each id is a harness catalog provider; "custom" is any other
# OpenAI-compatible endpoint, saved under a provider named for its host.
CLI_CLOUD_PROVIDERS = (
    ("anthropic", "Anthropic Claude"),
    ("google", "Google Gemini"),
    ("openai", "OpenAI GPT"),
    ("cerebras", "Cerebras"),
    ("groq", "Groq"),
    ("deepseek", "DeepSeek"),
    ("custom", "Custom OpenAI-compatible endpoint (Z.ai, a company gateway, ...)"),
)

# How many model ids the wizard numbers on screen; any other id can be typed.
CLI_MODEL_CHOICES = 15

# Found connections are lettered so the numbers 1 to 5 stay stable for scripted setups.
CLI_FOUND_CHOICES = 5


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

    model_id = DEFAULT_OPENROUTER_MODEL
    if engine is not None and getattr(engine, "session", None) is not None:
        current_prov = str(engine.session.config.get("default_provider") or "openrouter")
        current_mod = str(engine.session.config.get("default_model") or "")
        if current_prov == "openrouter" and current_mod and current_mod != "default":
            model_id = current_mod
    if not check.get("network_error"):
        connected = _cli_connect_model(
            "openrouter",
            model_id,
            emit,
            api_key=raw_key,
            api_key_slot="OPENROUTER_API_KEY",
            home_dir=home_dir,
            config=config,
        )
        if connected is None:
            return {"configured": False, "provider": "", "model": "", "message": "The model did not answer."}
    result = activate_openrouter_key(raw_key, engine=engine, config=config, home_dir=home_dir)
    if check.get("network_error"):
        emit("  Saved OPENROUTER_API_KEY. The model was not checked because OpenRouter did not answer.")
        return result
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
    env=None,
):
    """Interactive terminal wizard for ``hotfix setup`` and REPL first-run onboarding.

    Paths (the numbers are stable so scripted setups keep working):
      - [1] / [2]: OpenRouter, by browser sign-in or a pasted key
      - [3]: Local OpenAI-compatible server (live auto-discovery + presets + custom URL)
      - [4]: Anthropic, Gemini, OpenAI, DeepSeek, or a custom OpenAI-compatible endpoint,
        in the standard order: key, live check that lists the models, pick, then save

    Connections already usable on this machine are offered first as lettered choices
    (``[a]``, ``[b]``, ...). ``env`` is the environment mapping discovery reads; ``None``
    means the process environment.

    Returns ``{"configured": bool, "provider": str, "model": str}``.
    """
    stream = out or sys.stdout
    cfg = engine.session.config if engine is not None else (config or {})
    work_dir = cwd or (engine.session.cwd if engine is not None else os.getcwd())

    def emit(text=""):
        stream.write(str(text) + "\n")
        stream.flush()

    local_opts = list_local_provider_options(config=cfg, probe=True, home_dir=home_dir, cwd=work_dir)
    found = discover_ready_routes(
        config=cfg,
        home_dir=home_dir,
        cwd=work_dir,
        env=env,
        local_options=local_opts,
    )[:CLI_FOUND_CHOICES]
    found_by_letter = {}
    for index, row in enumerate(found):
        found_by_letter[chr(ord("a") + index)] = row

    emit("")
    emit("Hotfix Model Setup")
    if found_by_letter:
        emit("Already set up on this machine:")
        for letter, row in found_by_letter.items():
            emit("  [%s] %s  %s  (%s)" % (letter, row["provider_name"], row["model"], row["detail"]))
        emit("")
        emit("Or set up a new connection:")
    else:
        emit("Choose how you want Hotfix to run AI models on this machine:")
    emit("")
    emit("  [1] OpenRouter 1-click browser sign-in (recommended)")
    emit("  [2] OpenRouter paste API key manually")
    emit("  [3] Local Model Server (MLX, vLLM, SGLang, llama.cpp, Ollama, or custom URL)")
    emit("  [4] Anthropic, Gemini, OpenAI, DeepSeek, or a custom API endpoint")
    emit("  [5] Cancel")

    default_choice = "a" if found_by_letter else "1"
    if found_by_letter:
        letters = "/".join(found_by_letter)
        prompt = "\nSelect [%s/1/2/3/4/5] (default %s): " % (letters, default_choice)
    else:
        prompt = "\nSelect [1/2/3/4/5] (default 1): "
    try:
        choice = str(input_fn(prompt) or default_choice).strip()
    except (EOFError, KeyboardInterrupt):
        emit("")
        return {"configured": False, "provider": "", "model": ""}

    if choice == "5" or choice.lower() in ("q", "quit", "cancel", "skip"):
        return {"configured": False, "provider": "", "model": ""}

    if choice.lower() in found_by_letter:
        return _run_cli_found_route(engine, cfg, home_dir, found_by_letter[choice.lower()], emit)

    if choice == "4":
        return _run_cli_cloud_branch(
            engine=engine,
            config=cfg,
            home_dir=home_dir,
            input_fn=input_fn,
            getpass_fn=getpass_fn,
            emit=emit,
        )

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
            model_id = result.get("model") or DEFAULT_OPENROUTER_MODEL
            provider_id = result.get("provider") or "openrouter"
            certified = certify_saved_model(provider_id, model_id, home_dir=home_dir, config=cfg)
            if not certified.get("ok"):
                emit("  ! %s" % (certified.get("message") or "The model did not answer."))
                return {"configured": False, "provider": "", "model": "", "message": "The model did not answer."}
            _cli_print_levels(certified, emit)
            emit("  Connected OpenRouter as %s/%s." % (provider_id, model_id))
        return result

    return _run_cli_openrouter_paste(
        engine=engine,
        config=cfg,
        home_dir=home_dir,
        getpass_fn=getpass_fn,
        emit=emit,
    )


def _run_cli_found_route(engine, config, home_dir, row, emit):
    """Connect a route that discovery found: certify its model, then make it the active model.

    The key stays where it was found. ``api_key`` is left empty so ``connect_provider``
    resolves the stored key the same way a real turn does and copies nothing into
    ``secrets.json``. A copy there would outrank the environment and go stale when the
    person rotates the key.
    """
    is_local = row["kind"] == "local"
    emit("")
    emit("Using %s (%s)." % (row["provider_name"], row["detail"]))
    connected = _cli_connect_model(
        row["provider"],
        row["model"],
        emit,
        base_url=row["base_url"] if is_local else "",
        api_key_slot=row["secret_slot"],
        local=is_local,
        home_dir=home_dir,
        config=config,
    )
    if connected is None:
        return {"configured": False, "provider": "", "model": ""}
    return _activate_cli_model(engine, config, home_dir, row["provider"], row["model"], emit)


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
            reduced = provider_label_from_url(base_url)
            typed_name = str(input_fn("  Name for this provider [%s]: " % reduced) or "").strip()
            connected = _cli_connect_model(
                "local-custom",
                model_id,
                emit,
                base_url=base_url,
                name=typed_name or reduced,
                local=True,
                home_dir=home_dir,
                config=config,
            )
            if connected is None:
                return {"configured": False, "provider": "", "model": ""}
            saved = {"provider": connected["provider"], "model": connected["model"]}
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
            slot = chosen["secret_slot"] or "MLX_API_KEY"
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
        elif _cli_connect_model(
            chosen_prov,
            chosen_mod,
            emit,
            base_url=chosen.get("base_url") or "",
            local=True,
            api_key_slot=chosen.get("secret_slot") or "",
            home_dir=home_dir,
            config=config,
        ) is None:
            return {"configured": False, "provider": "", "model": ""}

    return _activate_cli_model(engine, config, home_dir, chosen_prov, chosen_mod, emit)


def _cli_print_levels(result, emit):
    """Print the certified thinking levels, or ``NA`` when none were certified."""
    levels = list(result.get("levels") or [])
    emit("  Thinking levels: %s" % (", ".join(levels) if levels else "NA"))


def _cli_connect_model(provider_id, model_id, emit, api_key="", base_url="", name="", api_key_slot="", local=False, listed_models=None, home_dir=None, config=None):
    """Certify ``model_id`` and save the connection. Returns the result, or ``None`` on failure.

    Nothing is written until the model answers. Setup must not print a saved
    or connected line before this passes.
    """
    emit("  Certifying %s and its thinking levels..." % model_id)
    result = connect_provider(
        provider_id,
        model_id,
        api_key=api_key,
        base_url=base_url,
        name=name,
        api_key_slot=api_key_slot,
        local=local,
        listed_models=listed_models,
        home_dir=home_dir,
        config=config,
    )
    if result.get("ok"):
        _cli_print_levels(result, emit)
        return result
    emit("  ! %s" % (result.get("message") or "The model did not answer."))
    return None


def _activate_cli_model(engine, config, home_dir, provider_id, model_id, emit):
    """Make ``provider_id``/``model_id`` the default model and return the wizard result dict."""
    try:
        if engine is not None:
            engine.set_model(provider_id, model_id, persist=True)
        else:
            save_user_settings(
                {"default_provider": provider_id, "default_model": model_id},
                home_dir=home_dir,
                policy_config=config,
            )
    except ValueError as exc:
        emit("  Could not activate %s/%s: %s" % (provider_id, model_id, exc))
        return {"configured": False, "provider": "", "model": ""}

    emit("  Active model set to %s/%s." % (provider_id, model_id))
    return {"configured": True, "provider": provider_id, "model": model_id}


def _cli_model_choices(provider_id, live_models, home_dir=None):
    """Order the model ids the wizard offers for ``provider_id``.

    Catalog models the key can use come first (the catalog's order is curated, newest
    and recommended first), then the rest of the live list. Without a live list (the
    check was offline, or the provider does not list), the catalog's models.
    """
    entry = load_models_catalog(home_dir=home_dir).get(provider_id) or {}
    catalog_ids = [str(m.get("id")) for m in entry.get("models") or [] if isinstance(m, dict) and m.get("id")]
    live = [str(mid) for mid in live_models or [] if str(mid or "").strip()]
    if not live:
        return catalog_ids
    live_set = set(live)
    ordered = [mid for mid in catalog_ids if mid in live_set]
    for mid in live:
        if mid not in ordered:
            ordered.append(mid)
    return ordered


def _run_cli_cloud_branch(engine, config, home_dir, input_fn, getpass_fn, emit):
    """Connect Anthropic, Gemini, OpenAI, DeepSeek, or a custom OpenAI-compatible endpoint.

    Same order as the Neo V7 add flow: pick the provider, paste the key (Enter keeps a
    saved one), check it live (which also lists the models the key can use), pick a model
    or type any id, then save the connection and key and make the model active. A key
    the provider rejects saves nothing.
    """
    cancelled = {"configured": False, "provider": "", "model": ""}
    emit("")
    emit("Cloud API Providers:")
    for idx, (_pid, label) in enumerate(CLI_CLOUD_PROVIDERS, start=1):
        emit("  [%d] %s" % (idx, label))
    try:
        raw_pick = str(input_fn("\nSelect provider [1-%d] (default 1): " % len(CLI_CLOUD_PROVIDERS)) or "1").strip()
    except (EOFError, KeyboardInterrupt):
        emit("")
        return cancelled
    if not raw_pick.isdigit() or not (1 <= int(raw_pick) <= len(CLI_CLOUD_PROVIDERS)):
        emit("  Invalid selection.")
        return cancelled
    pick_id, pick_label = CLI_CLOUD_PROVIDERS[int(raw_pick) - 1]

    base_url = ""
    if pick_id == "custom":
        try:
            base_url = str(input_fn("  Base URL (e.g. https://api.z.ai/api/paas/v4): ") or "").strip().rstrip("/")
        except (EOFError, KeyboardInterrupt):
            emit("")
            return cancelled
        if not base_url.startswith(("http://", "https://")):
            emit("  The base URL must start with https:// (or http://).")
            return cancelled
        provider_id = custom_provider_id(base_url)
        slot = custom_secret_slot(provider_id)
        reduced = provider_label_from_url(base_url)
        try:
            typed_name = str(input_fn("  Name for this provider [%s]: " % reduced) or "").strip()
        except (EOFError, KeyboardInterrupt):
            emit("")
            return cancelled
        label = typed_name or reduced
    else:
        provider_id = pick_id
        entry = load_models_catalog(home_dir=home_dir).get(provider_id) or {}
        slot = provider_secret_slot(provider_id, entry)
        label, keys_url = CLOUD_PROVIDER_HELP.get(provider_id, (pick_label, ""))
        if keys_url:
            emit("  Create or copy a key at: %s" % keys_url)

    saved_key, _source = _resolve_slot(slot, home_dir=home_dir)
    emit("  Stored locally in %s (mode 0600, never exposed to chat or shell tools)." % secrets_file_path(home_dir))
    prompt = "  Paste %s (hidden%s): " % (slot, ", Enter keeps the saved key" if saved_key else "")
    try:
        raw_key = "".join(str(getpass_fn(prompt) or "").split())
    except (EOFError, KeyboardInterrupt):
        emit("")
        return cancelled
    use_key = raw_key or saved_key
    if not use_key and pick_id != "custom":
        emit("  No key entered; setup cancelled.")
        return cancelled

    check = verify_provider_connection(provider_id, base_url=base_url, api_key=use_key, timeout=8.0)
    if not check["ok"] and not check["network_error"]:
        emit("  ! %s" % check["message"])
        return {"configured": False, "provider": "", "model": "", "message": check["message"]}
    if check["network_error"]:
        emit("  Note: %s Continuing; the key is checked again on the first message." % check["message"])
    else:
        emit("  %s" % check["message"])

    choices = _cli_model_choices(provider_id, check.get("models"), home_dir=home_dir)
    shown = choices[:CLI_MODEL_CHOICES]
    for idx, mid in enumerate(shown, start=1):
        emit("  [%d] %s" % (idx, mid))
    if len(choices) > len(shown):
        emit("  ...and %d more; type any model id." % (len(choices) - len(shown)))
    default_hint = "1" if shown else "none"
    try:
        answer = str(input_fn("  Model [1-%d] or any model id (default %s): " % (len(shown), default_hint)) or "").strip()
    except (EOFError, KeyboardInterrupt):
        emit("")
        return cancelled
    if not answer and shown:
        model_id = shown[0]
    elif answer.isdigit() and 1 <= int(answer) <= len(shown):
        model_id = shown[int(answer) - 1]
    else:
        model_id = answer
    if not model_id:
        emit("  No model chosen; setup cancelled.")
        return cancelled

    # The URL check only proved the endpoint. The model itself has to answer before anything is saved.
    connected = _cli_connect_model(
        provider_id,
        model_id,
        emit,
        api_key=use_key,
        base_url=base_url,
        name=label if pick_id == "custom" else "",
        api_key_slot=slot if use_key else "",
        listed_models=[{"id": mid} for mid in (check.get("models") or [])],
        home_dir=home_dir,
        config=config,
    )
    if connected is None:
        return cancelled
    emit("  Saved %s for %s." % (slot, label) if raw_key else "  Using the saved %s." % slot)
    return _activate_cli_model(engine, config, home_dir, provider_id, model_id, emit)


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


def studio_opt_out_path(home_dir=None):
    """Return the headless marker path (``<HOTFIX_HOME>/no-studio``).

    The marker lives in the data directory, outside the uv tool environment, so
    ``uv tool upgrade`` can replace the tool tree without erasing the preference.
    ``hotfix nuke`` deletes the data directory, which clears the marker and the
    next install includes Studio again.
    """
    return os.path.join(home_dir or hotfix_home(), "no-studio")


def studio_opt_out_enabled(home_dir=None):
    """Return True when the headless marker file exists."""
    return os.path.isfile(studio_opt_out_path(home_dir))


def uv_tool_python(user_home=None):
    """Return the Python inside the uv tool environment for ``hotfix-coder``.

    ``user_home`` defaults to the real account home. Tests pass a temporary
    directory so the recorded uninstall path never points at this workstation.
    """
    home = os.path.abspath(os.path.expanduser(user_home or "~"))
    return os.path.join(home, ".local", "share", "uv", "tools", "hotfix-coder", "bin", "python")


def run_cli_update(out=None, run_cmd=None, current_version="", home_dir=None, user_home=None):
    """Upgrade ``hotfix-coder`` using the installer that owns the active environment.

    Detects ``uv tool``, ``pipx``, ``homebrew``, ``editable``, or ``pip`` installations,
    executes the matching upgrade command, and returns a process exit code (0 on success).

    A uv install that opted out of Studio (``<HOTFIX_HOME>/no-studio``) is upgraded
    and then ``hotfix-studio`` is uninstalled from the tool Python again. The marker
    stays. ``home_dir`` and ``user_home`` let tests point both paths at a temporary
    directory. ``run_cmd`` replaces :func:`subprocess.run`.
    """
    stream = out or sys.stdout
    runner = run_cmd or subprocess.run
    method = detect_install_method()
    drop_studio = method == "uv" and studio_opt_out_enabled(home_dir)

    def _emit(line):
        stream.write(str(line) + "\n")
        stream.flush()

    if method == "editable":
        _emit("Hotfix is running from an editable development checkout (%s)." % sys.prefix)
        _emit("Update it with: git pull && uv sync --all-packages")
        return 0

    uv_bin = ""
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

    # The marker was read before the upgrade. uv puts Studio back because it is
    # a normal dependency, so a headless install has to remove it again.
    if drop_studio:
        tool_python = uv_tool_python(user_home)
        drop_cmd = [uv_bin, "pip", "uninstall", "--python", tool_python, "hotfix-studio"]
        _emit("Running: %s" % " ".join(drop_cmd))
        try:
            drop = runner(drop_cmd, capture_output=True, text=True)
        except OSError as exc:
            _emit("Studio opt-out failed to start: %s" % exc)
            return 1
        if getattr(drop, "stdout", ""):
            _emit(str(drop.stdout).rstrip())
        if int(getattr(drop, "returncode", 1) or 0) != 0:
            if getattr(drop, "stderr", ""):
                _emit(str(drop.stderr).rstrip())
            _emit("Upgrade finished, but Hotfix Studio is still installed.")
            return int(drop.returncode or 1)
        _emit("Studio left uninstalled (headless opt-out).")

    _emit("Update complete. Run `hotfix --version` to verify the active version.")
    return 0


def run_cli_doctor(config=None, cwd=None, home_dir=None, out=None, current_version="", library_drift_fn=None):
    """Run local environment, PATH, secrets permissions, and model-connection diagnostics.

    Prints a clear checklist and returns 0 when Python, the tested libraries,
    PATH/install, and at least the active model route (or a live local server)
    are healthy, else 1. ``library_drift_fn`` replaces the library check in tests.
    """
    stream = out or sys.stdout

    def _emit(line):
        stream.write(str(line) + "\n")
        stream.flush()

    ok_overall = True
    from hotfix_coder.libraries import TESTED_PYTHON, describe_drift, library_drift, tested_libraries

    py_ver = "%d.%d.%d" % (sys.version_info.major, sys.version_info.minor, sys.version_info.micro)
    py_ok = (sys.version_info.major, sys.version_info.minor) >= (3, 12)
    if not py_ok:
        ok_overall = False
        _emit("[FAIL] Python: %s (%s)" % (py_ver, sys.executable))
    elif "%d.%d" % (sys.version_info.major, sys.version_info.minor) != TESTED_PYTHON:
        _emit("[WARN] Python: %s (%s) (Hotfix is tested on Python %s)" % (py_ver, sys.executable, TESTED_PYTHON))
    else:
        _emit("[OK] Python: %s (%s)" % (py_ver, sys.executable))


    drift_fn = library_drift_fn or library_drift
    drift = list(drift_fn() or [])
    library_rows = [row for row in drift if row.get("name") not in ("python", "pins")]
    pin_rows = [row for row in drift if row.get("name") == "pins"]
    if library_rows or pin_rows:
        ok_overall = False
        _emit("[FAIL] Libraries: %s" % " ".join(describe_drift(library_rows + pin_rows)))
        if detect_install_method() == "editable":
            _emit("       Fix: run uv sync --all-packages")
        else:
            _emit("       Fix: run hotfix update")
    else:
        _emit("[OK] Libraries: %s match the tested versions" % len(tested_libraries()))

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
    found = discover_ready_routes(config=effective_cfg, home_dir=home_dir, cwd=effective_cwd)
    if readiness.get("ready"):
        _emit("[OK] Active model: %s/%s (%s)" % (readiness["provider"], readiness["model"], readiness.get("headline", "ready")))
    else:
        ok_overall = False
        _emit("[FAIL] Active model: %s/%s - %s" % (readiness["provider"], readiness["model"], readiness.get("headline", "not configured")))
        if found:
            top = found[0]
            _emit(
                "       Fix: run `hotfix setup` to use %s/%s (%s)"
                % (top["provider"], top["model"], top["detail"])
            )
        else:
            _emit("       Fix: run `hotfix setup` or `hotfix secrets set OPENROUTER_API_KEY`")
    active_provider = str(readiness.get("provider") or "")
    for row in found:
        # The active route is already reported above. Listing it again would look like a second connection.
        if readiness.get("ready") and row.get("provider") == active_provider:
            continue
        _emit("[INFO] Ready to connect: %s/%s (%s)" % (row["provider"], row["model"], row["detail"]))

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
_PIP_DISTRIBUTIONS = ("hotfix-coder", "hotfix-harness", "hotfix-studio", "hotfix-lite")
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

    # The scheduler entry lives in the operating system and would outlive the program.
    from hotfix_harness.routines import waker

    if waker.is_on(plan["data_home"]):
        try:
            waker.turn_off(plan["data_home"])
            _emit("Removed the routines scheduler.")
        except OSError as exc:
            _emit("Could not remove the routines scheduler: %s" % exc)

    # The Hotfix server is a login-session process. Uninstall must stop it
    # before the packages go away, or the keeper would keep running.
    try:
        from hotfix_server import client as server_client
        from hotfix_server import launcher as server_launcher

        if server_client.is_running(plan["data_home"]) or server_launcher.launch_entry_present(plan["data_home"]):
            try:
                if server_client.is_running(plan["data_home"]):
                    server_client.call("POST", "/v1/shutdown", home_dir=plan["data_home"])
            except (server_client.ServerDown, server_client.ServerError, OSError):
                pass
            server_launcher.turn_off(plan["data_home"])
            _emit("Stopped the Hotfix server.")
    except ImportError:
        pass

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

