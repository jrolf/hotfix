"""The NEO-06 parameter surface: every setting that shapes a session, as data.

A profile is a named row of differences from the base. Resolution order is
the base for the session kind (eval or interactive), then the profile's
differences for that kind, then every ``config`` key that starts with
``neo_`` and names a setting. ``neo-06`` itself lists no differences, and
its branch threshold is above 1, so the base never starts a second attempt.

No value in this file names a model or a model family. Tempo is one global
time scale per profile. The three variants share eval frame and clock so
they differ in branch propensity and nothing else.
"""

# Settings the surface owns. Policy keys that are not on this list still
# travel with the base dicts so ``policy_for`` keeps returning a complete
# policy. They are not profile knobs.
SURFACE_SETTINGS = (
    "frame",
    "skills_deck",
    "convergence_clock",
    "clock_write_deadline",
    "clock_write_grace_steps",
    "clock_idle_notice",
    "clock_idle_stop",
    "clock_cap_notice",
    "clock_cap_stop",
    "budget_warn_fraction",
    "max_steps",
    "shell_default_wait_s",
    "shell_wait_cap_s",
    "writable_clones",
    "auto_clone",
    "auto_clone_explore_steps",
    "clone_context",
    "max_parallel_clones",
    "max_clones_per_request",
    "clone_max_steps",
    "clones_at_reply",
    "delegate_wall_fraction",
    "elide_at_fraction",
    "elide_to_fraction",
    "keep_recent_steps",
    "land_write",
    "require_change",
    "protect_baseline_tests",
    "look_before_delegate",
    "read_before_overwrite",
    "ledger_shell_reads",
    "close_sweep",
    "confine_to_workspace",
    "specialists",
    "plan_board",
    "branch_threshold",
    "branch_max_attempts",
    "branch_min_token_fraction",
    "branch_parallel",
    "referee_min_token_fraction",
    "referee_max_steps",
    "doubt_weights",
    "max_reply_tokens",
)

# Starting doubt weights. Every signal is something any coding turn can show.
# Phase 3c may change one weight if a threshold band cannot be met.
DEFAULT_DOUBT_WEIGHTS = {
    "explore_step": 0.05,
    "first_write": 0.15,
    "rewrite": 0.15,
    "failed_run": 0.10,
    "clock_notice": 0.30,
    "close_unchecked": 0.30,
    "close_failing": 0.40,
    "close_self_checked": 0.15,
    "close_multi_file": 0.10,
    "close_existing_test_clean": -0.25,
}

# Shared tempo, headcount, context, and budget defaults. Eval and
# interactive start from these and then apply the session-kind differences.
_SHARED = {
    "skills_deck": "none",
    "convergence_clock": True,
    "clock_write_deadline": 0.35,
    "clock_write_grace_steps": 6,
    "clock_idle_notice": 0.10,
    "clock_idle_stop": 0.15,
    "clock_cap_notice": 0.50,
    "clock_cap_stop": 0.60,
    "budget_warn_fraction": 0.85,
    "shell_default_wait_s": 20,
    "shell_wait_cap_s": 120,
    "writable_clones": True,
    "auto_clone": True,
    "auto_clone_explore_steps": 14,
    "clone_context": "warm",
    "max_parallel_clones": 3,
    "max_clones_per_request": 6,
    "clone_max_steps": 12,
    "delegate_wall_fraction": 0.75,
    "elide_at_fraction": 0.80,
    "elide_to_fraction": 0.50,
    "keep_recent_steps": 6,
    "land_write": True,
    "look_before_delegate": False,
    "read_before_overwrite": False,
    "ledger_shell_reads": False,
    "close_sweep": False,
    "specialists": [],
    "plan_board": False,
    "branch_threshold": 2.0,
    "branch_max_attempts": 1,
    "branch_min_token_fraction": 0.35,
    "branch_parallel": True,
    "referee_min_token_fraction": 0.06,
    "referee_max_steps": 12,
    "doubt_weights": dict(DEFAULT_DOUBT_WEIGHTS),
    "max_reply_tokens": 0,
}

BASE_EVAL = dict(_SHARED)
BASE_EVAL.update({
    "name": "eval",
    "confine_to_workspace": True,
    "scrub_env": True,
    "require_change": True,
    "protect_baseline_tests": True,
    "shell_memory_mb": 2800,
    "shell_firehose_mb": 16,
    "shell_job_wall_s": 600,
    "reap_jobs_at_reply": True,
    "max_steps": 200,
    "neo_force_clones": True,
    "frame": "classic",
    "clones_at_reply": "stop",
    "skills_deck": "none",
    "auto_clone": False,
    "clone_context": "cold",
    "max_reply_tokens": 10000,
    "doubt_weights": dict(DEFAULT_DOUBT_WEIGHTS),
    "specialists": [],
    "branch_parallel": False,  # sequential after the SciCode memory kill
})

BASE_INTERACTIVE = dict(_SHARED)
BASE_INTERACTIVE.update({
    "name": "interactive",
    "confine_to_workspace": False,
    "scrub_env": False,
    "require_change": False,
    "protect_baseline_tests": False,
    "shell_memory_mb": 10240,
    "shell_firehose_mb": 64,
    "shell_job_wall_s": 0,
    "reap_jobs_at_reply": False,
    "max_steps": 200,
    "neo_force_clones": True,
    "frame": "delegate_first",
    "clones_at_reply": "outlive",
    "skills_deck": "all",
    "max_reply_tokens": 0,
    "doubt_weights": dict(DEFAULT_DOUBT_WEIGHTS),
    "specialists": [],
    "branch_parallel": False,
})

# Shared eval tempo for the three variants. They differ only in propensity.
_VARIANT_EVAL = {
    "frame": "lean",
    "clock_write_deadline": 0.20,
    "clock_idle_notice": 0.07,
    "clock_idle_stop": 0.10,
    "clock_cap_notice": 0.25,
    "clock_cap_stop": 0.30,
    "skills_deck": "none",
    "specialists": [],
}

# ``neo-06`` is the base. The three variant rows list only their differences.
# Starting thresholds are replaced after the doubt lab replay.
PROFILES = {
    "neo-06": {"eval": {}, "interactive": {}},
    "neo-06a": {
        "eval": dict(_VARIANT_EVAL, branch_threshold=0.95, branch_max_attempts=2),
        "interactive": {
            "frame": "lean",
            "skills_deck": "spark",
            "branch_threshold": 0.95,
            "branch_max_attempts": 2,
        },
    },
    "neo-06b": {
        "eval": dict(_VARIANT_EVAL, branch_threshold=0.75, branch_max_attempts=2),
        "interactive": {
            "frame": "delegate_first",
            "skills_deck": "flame",
            "branch_threshold": 0.75,
            "branch_max_attempts": 2,
        },
    },
    "neo-06c": {
        "eval": dict(_VARIANT_EVAL, branch_threshold=0.05, branch_max_attempts=3),
        "interactive": {
            "frame": "conductor",
            "skills_deck": "blaze",
            "branch_threshold": 0.05,
            "branch_max_attempts": 3,
        },
    },
}

# Public labels for the three variants. The base has no tier nickname.
VARIANT_LABELS = {
    "neo-06a": "NEO-06A",
    "neo-06b": "NEO-06B",
    "neo-06c": "NEO-06C",
}

# Older config keys that do not follow the ``neo_<setting>`` spelling.
_LEGACY_OVERRIDES = {
    "shell_memory_watchdog_mb": "shell_memory_mb",
    "shell_firehose_kill_mb": "shell_firehose_mb",
    "protect_baseline_tests": "protect_baseline_tests",
    "neo_max_steps": "max_steps",
    "neo_require_change": "require_change",
    "neo_land_write": "land_write",
    "neo_clock": "convergence_clock",
    "neo_look_before_delegate": "look_before_delegate",
    "neo_read_before_overwrite": "read_before_overwrite",
    "neo_ledger_shell_reads": "ledger_shell_reads",
    "neo_close_sweep": "close_sweep",
}


def stamped_profile():
    """Return the profile id stamped into this build, or ``neo-06`` when none is stamped.

    Phase 2 writes ``NEO_PROFILE.json`` beside the package root. Until that
    file exists, every unstamped build is the base.
    """
    try:
        from hotfix_harness.neo.profile_stamp import stamped_profile as read_stamp
    except ImportError:
        return "neo-06"
    return read_stamp()


def resolve_profile(config):
    """Return the profile id for ``config``.

    Order: ``config["neo_profile"]`` if set, else the stamp, else ``neo-06``.
    An unknown id falls back to ``neo-06`` so a mistyped setting cannot invent
    a profile.
    """
    config = config or {}
    named = str(config.get("neo_profile") or "").strip()
    if named:
        if named in PROFILES:
            return named
        return "neo-06"
    stamped = stamped_profile()
    if stamped in PROFILES:
        return stamped
    return "neo-06"


def _session_kind(config):
    """Return ``eval`` or ``interactive`` from ``config["profile"]``."""
    profile = str((config or {}).get("profile") or "eval").lower()
    if profile == "interactive":
        return "interactive"
    return "eval"


def _apply_force_clones(settings, value):
    """Keep the old combined switch working: it sets both clone halves."""
    flag = bool(value)
    settings["neo_force_clones"] = flag
    settings["writable_clones"] = flag
    settings["auto_clone"] = flag


def _copy_value(value):
    """Return a private copy of a list or dict setting."""
    if isinstance(value, list):
        return list(value)
    if isinstance(value, dict):
        return dict(value)
    return value


def resolve_settings(config):
    """Return the merged settings dict for ``config``.

    Order: the base for the session kind, then the profile's differences for
    that kind, then config overrides. ``neo_force_clones`` still sets both
    ``writable_clones`` and ``auto_clone``. A headless ``one_shot`` session
    collects clones at the reply, because nobody is left to follow up.
    """
    config = config or {}
    kind = _session_kind(config)
    if kind == "interactive":
        settings = dict(BASE_INTERACTIVE)
    else:
        settings = dict(BASE_EVAL)
    settings["specialists"] = list(settings.get("specialists") or [])
    settings["doubt_weights"] = dict(settings.get("doubt_weights") or {})
    profile_id = resolve_profile(config)
    differences = (PROFILES.get(profile_id) or {}).get(kind) or {}
    for key, value in differences.items():
        settings[key] = _copy_value(value)
    settings["profile"] = profile_id
    for config_key, setting_key in _LEGACY_OVERRIDES.items():
        if config.get(config_key) is not None:
            settings[setting_key] = config[config_key]
    if config.get("neo_force_clones") is not None:
        _apply_force_clones(settings, config["neo_force_clones"])
    known = set(settings)
    for config_key, value in config.items():
        if value is None:
            continue
        if not str(config_key).startswith("neo_"):
            continue
        setting_key = str(config_key)[4:]
        if setting_key == "profile":
            continue
        if setting_key == "force_clones":
            continue
        if setting_key in known or setting_key in SURFACE_SETTINGS:
            settings[setting_key] = _copy_value(value)
    settings["neo_force_clones"] = bool(settings.get("writable_clones"))
    if config.get("one_shot") and settings["clones_at_reply"] == "outlive":
        settings["clones_at_reply"] = "collect"
    return settings


def setting(policy, name, default=None):
    """Return ``policy[name]`` when present, else ``default``.

    Call this from the kernel modules so a missing key still reads as the
    neo-04b constant.
    """
    if policy and name in policy and policy[name] is not None:
        return policy[name]
    return default
