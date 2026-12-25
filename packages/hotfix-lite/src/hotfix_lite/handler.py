"""Serverless handler for one Hotfix harness generation.

The adapter sits beside the harness. It does not edit a frozen generation. It
asks the generation for a session through the API that generation already has,
points writable state at ``HOTFIX_HOME``, and returns a plain dict.
"""

import os


def prepare_runtime(event):
    """Set the writable home and workspace for one invocation.

    ``event`` may name ``hotfix_home`` and ``cwd``. Missing values use
    ``/tmp/hotfix`` and ``/tmp/workspace``. Both directories are created.
    """
    home = str(event.get("hotfix_home") or os.environ.get("HOTFIX_HOME") or "/tmp/hotfix")
    cwd = str(event.get("cwd") or "/tmp/workspace")
    os.makedirs(home, exist_ok=True)
    os.makedirs(cwd, exist_ok=True)
    os.environ["HOTFIX_HOME"] = home
    os.environ["TFC_HOME"] = home
    return home, cwd


def serverless_config(event, context=None):
    """Return the session config for one serverless invocation.

    The eval profile is the closest existing switch: it confines the trial and
    does not leave interactive jobs running after the reply. A remaining-time
    budget, when the runtime provides one, becomes the trial wall.
    """
    config = {
        "profile": "eval",
        "bare": True,
    }
    remaining = None
    if context is not None and hasattr(context, "get_remaining_time_in_millis"):
        remaining = context.get_remaining_time_in_millis()
    if remaining:
        config["trial_wall_seconds"] = max(1, int(remaining / 1000) - 2)
    if event.get("model"):
        config["default_model"] = event.get("model")
    if event.get("provider"):
        config["default_provider"] = event.get("provider")
    return config


def handler(event, context=None):
    """Run one harness turn and return a plain result dict.

    ``event`` is a dict with ``prompt`` and optional ``cwd``, ``model``,
    ``provider``, and ``hotfix_home``. ``context`` is the serverless runtime
    context when one exists. The return value always includes ``ok``.
    """
    event = event or {}
    home, cwd = prepare_runtime(event)
    prompt = str(event.get("prompt") or "")
    if not prompt:
        return {"ok": False, "error": "prompt is required", "home": home, "cwd": cwd}

    from hotfix_harness.config import load_config
    from hotfix_harness.session_factory import build_session

    config = load_config(cwd=cwd)
    config.update(serverless_config(event, context=context))
    session = build_session(cwd, config, session_id=str(event.get("session") or "serverless"), home_dir=home)
    result = session.run_turn(prompt)
    return {
        "ok": True,
        "home": home,
        "cwd": cwd,
        "result": result,
    }
