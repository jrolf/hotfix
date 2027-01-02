"""Defaults, limits, consent, and the check of settings against the memory budget.

A person can raise a limit. The server refuses any combination whose worst case
would pass the 5 GB ceiling, and any set of lines that is not in rising order.
Saved overrides live in ``server.json`` next to the consent record.
"""

import os

from hotfix_server import store


HARD_CEILING_MB = 5120

DEFAULTS = {
    "control_port": 8791,
    "telegram_api": "https://api.telegram.org",
    "cold_check_seconds": 10,
    "warm_window_seconds": 3600,
    "long_poll_seconds": 25,
    "stale_message_seconds": 600,
    "turn_time_limit_seconds": 600,
    "max_running_turns": 2,
    "max_idle_workers": 2,
    "worker_idle_seconds": 600,
    "worker_cap_mb": 1536,
    "core_reserve_mb": 512,
    "total_cap_mb": 5120,
    "admit_line_mb": 3584,
    "trim_line_mb": 4096,
    "kill_line_mb": 4608,
    "core_recycle_mb": 400,
    "core_kill_mb": 500,
    "queue_per_chat": 5,
    "queue_total": 50,
    "turns_per_chat_per_hour": 30,
    "fail_streak_pause": 3,
    "replies_per_turn": 10,
    "daily_spend_limit_usd": 5.0,
    "log_max_bytes": 5242880,
    "log_keep": 3,
    "ingress_enabled": 0,
    "ingress_port": 8792,
}

# Keys whose values are text, not numbers. Everything else in DEFAULTS is a number.
TEXT_KEYS = ("telegram_api",)
FLAG_KEYS = ("ingress_enabled",)

CONSENT_LINES = [
    "The Hotfix server keeps running after Hotfix Coder closes.",
    "The Hotfix server stops at logout and at reboot.",
    "The Hotfix server is limited to 5 GB of memory.",
    "A paired Telegram account can direct an agent with the same access Hotfix Coder has.",
    "Turn the Hotfix server off with hotfix server down.",
]


def _server_json_path(home_dir=None):
    """Return the path of ``server.json``."""
    return os.path.join(store.server_home(home_dir), "server.json")


def _read_record(home_dir=None):
    """Return the saved ``server.json`` dict, or an empty dict."""
    data = store.read_json(_server_json_path(home_dir), default={})
    if not isinstance(data, dict):
        return {}
    return data


def load(home_dir=None):
    """Return defaults overlaid with any saved overrides.

    Unknown saved keys are kept so ``problems`` can reject them. A missing file
    returns a copy of the defaults.
    """
    values = dict(DEFAULTS)
    record = _read_record(home_dir)
    saved = record.get("settings")
    if isinstance(saved, dict):
        for key, value in saved.items():
            values[key] = value
    return values


def problems(values):
    """Return a list of sentences describing why ``values`` cannot be used.

    An empty list means the settings are valid. Checks cover unknown keys,
    non-positive numbers, the hard ceiling, the worst-case worker sum, the
    order of the memory lines, the cold check interval, and the long poll.
    """
    found = []
    if not isinstance(values, dict):
        return ["Settings must be a dict."]
    for key in values:
        if key not in DEFAULTS:
            found.append("Unknown setting: %s." % key)
    for key, default in DEFAULTS.items():
        if key not in values:
            continue
        value = values[key]
        if key in TEXT_KEYS:
            if not isinstance(value, str) or not value.strip():
                found.append("%s must be a non-empty string." % key)
            continue
        if key in FLAG_KEYS:
            if value not in (0, 1, True, False):
                found.append("%s must be 0 or 1." % key)
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            found.append("%s must be a number." % key)
            continue
        if value <= 0:
            found.append("%s must be a positive number." % key)
    total_cap = values.get("total_cap_mb", DEFAULTS["total_cap_mb"])
    if isinstance(total_cap, (int, float)) and not isinstance(total_cap, bool):
        if total_cap > HARD_CEILING_MB:
            found.append("total_cap_mb cannot be above %s." % HARD_CEILING_MB)
    reserve = values.get("core_reserve_mb", DEFAULTS["core_reserve_mb"])
    turns = values.get("max_running_turns", DEFAULTS["max_running_turns"])
    worker_cap = values.get("worker_cap_mb", DEFAULTS["worker_cap_mb"])
    numbers_ok = True
    for item in (reserve, turns, worker_cap, total_cap):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            numbers_ok = False
    if numbers_ok:
        worst = reserve + turns * worker_cap
        if worst > total_cap:
            found.append(
                "core_reserve_mb plus max_running_turns times worker_cap_mb cannot be above total_cap_mb."
            )
    admit = values.get("admit_line_mb", DEFAULTS["admit_line_mb"])
    trim = values.get("trim_line_mb", DEFAULTS["trim_line_mb"])
    kill = values.get("kill_line_mb", DEFAULTS["kill_line_mb"])
    line_ok = True
    for item in (admit, trim, kill, total_cap):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            line_ok = False
    if line_ok:
        if not (admit < trim < kill < total_cap):
            found.append(
                "Memory lines must rise: admit_line_mb < trim_line_mb < kill_line_mb < total_cap_mb."
            )
    cold = values.get("cold_check_seconds", DEFAULTS["cold_check_seconds"])
    if isinstance(cold, (int, float)) and not isinstance(cold, bool) and cold < 5:
        found.append("cold_check_seconds cannot be below 5.")
    poll = values.get("long_poll_seconds", DEFAULTS["long_poll_seconds"])
    if isinstance(poll, (int, float)) and not isinstance(poll, bool):
        if poll < 5 or poll > 50:
            found.append("long_poll_seconds must be between 5 and 50.")
    return found


def save(updates, home_dir=None):
    """Merge ``updates`` into the saved settings and write them.

    Raises ``ValueError`` with the problem sentences, and writes nothing, when
    the merged values are not valid.
    """
    if not isinstance(updates, dict):
        raise ValueError("Settings updates must be a dict.")
    current = load(home_dir)
    merged = dict(current)
    for key, value in updates.items():
        merged[key] = value
    found = problems(merged)
    if found:
        raise ValueError(" ".join(found))
    record = _read_record(home_dir)
    # Persist only the keys that differ from the defaults, plus any unknown key
    # that somehow survived. After a successful save, unknown keys are gone
    # because problems() would have refused them.
    overrides = {}
    for key, value in merged.items():
        if key not in DEFAULTS or value != DEFAULTS[key]:
            overrides[key] = value
    record["settings"] = overrides
    store.write_json(_server_json_path(home_dir), record)
    return load(home_dir)


def consent(home_dir=None):
    """Return the consent record, or an empty dict when the person has not accepted."""
    record = _read_record(home_dir)
    saved = record.get("consent")
    if not isinstance(saved, dict):
        return {}
    if not saved.get("accepted_at"):
        return {}
    return saved


def record_consent(version, now, home_dir=None):
    """Write the consent record with the Hotfix version and the acceptance time."""
    record = _read_record(home_dir)
    record["consent"] = {
        "accepted_at": store.stamp(now),
        "version": str(version),
    }
    if "settings" not in record:
        record["settings"] = {}
    store.write_json(_server_json_path(home_dir), record)
    return record["consent"]
