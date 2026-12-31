"""Policy-compliant ThoughtFlow 0.3.1 LLM, DM, and EMBED factories for TFC V2a.

Reads provider and model definitions from the workspace ``config/models.json`` (plus optional
``<HOTFIX_HOME>/models.json`` overrides), resolves API keys dynamically at runtime without ever
persisting or printing secret values, enforces the workspace model-serving policy, and builds
configured ``thoughtflow.LLM``, ``thoughtflow.DM``, and ``thoughtflow.EMBED`` clients with
role-scoped reasoning effort and output-token ceilings.
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse

from thoughtflow import DM, EMBED, LLM, OpenAICompatibleLLM, OpenRouterLLM

from hotfix_harness.native_chat import AnthropicChatLLM, GeminiChatLLM, OpenAIResponsesLLM

from hotfix_harness.config import (
    DEFAULT_OPENROUTER_MODEL,
    assert_policy_safe_provider,
    hotfix_home,
    is_local_provider,
    normalize_thinking_level,
    packaged_data_dir,
    project_hotfix_dir,
    project_legacy_tfc_dir,
    scaled_budgets,
)


THINKING_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

# Shown when certification found no thinking level that this model accepts.
# ``NA`` is not a level and is never sent to a provider. ``none`` is a real
# level (thinking turned off) and must not be used for this absence.
THINKING_NA = "NA"

# Lowest to highest. Used when a retry may lower thinking and must never raise it.
THINKING_RANK = {
    "NA": 0,
    "none": 0,
    "off": 0,
    "minimal": 1,
    "low": 2,
    "medium": 3,
    "high": 4,
    "xhigh": 5,
    "max": 6,
}

# Default ladder for a model the person has never set. Extra high and max stay
# off this list on purpose: they can burn tokens and send the agent on side quests.
THINKING_LADDER = ("high", "medium", "low")


class CallCeilingExceeded(TimeoutError):
    """Raised when one LLM call outlives its V4a per-call ceiling (Slice B).

    The call is abandoned, never retried: retrying would repeat the same long think. The
    ``MMUAgent`` catches the resulting loop break, discards nothing (a non-streaming call
    has no partial output to keep), and re-enters with a write-best-version-now notice.
    """


class StageDeadlineReached(TimeoutError):
    """Raised before an LLM call when the caller's V4a stage deadline has already passed."""


class TurnCancelled(RuntimeError):
    """Raised when the user's cancel_event interrupts an active LLM call or stream."""


def per_call_ceiling(remaining_s, has_draft, policy=None, prior_aborts=0):
    """Return the V4a per-call wall ceiling in seconds (Slice B).

    One call may use at most ``fraction`` of the time left in its stage, capped at
    ``draft_s`` before the agent has written anything and at ``working_s`` afterwards,
    and never below ``floor_s``. Before the first write, a long call is almost always
    an open-ended think that delays the first artifact; after it, calls are usually
    focused repairs that can afford more room.

    Parameters:
      - ``remaining_s``: seconds left before the active stage deadline, or ``None`` when
        no deadline is bound (the cap alone then applies).
      - ``has_draft``: True once the agent has mutated at least one file.
      - ``policy``: optional dict with ``fraction``, ``draft_s``, ``working_s``,
        ``floor_s``. Missing keys fall back to the V4a defaults (1/3, 45, 90, 15).
      - ``prior_aborts``: consecutive ceiling aborts this agent just suffered. The cap
        grows one step per abort (45s, 90s, 135s before a draft), still bounded by the
        stage share. A flat cap failed in an earlier benchmark run: a SciCode builder whose first
        draft needed more than 45s of reasoning was aborted four times in a row and handed
        off nothing with 268s of build time left. Escalation keeps the first attempt short
        but lets a genuinely hard first draft finish.

    Examples::

        >>> per_call_ceiling(456.0, has_draft=False)   # fresh builder stage
        45.0
        >>> per_call_ceiling(456.0, has_draft=True)
        90.0
        >>> per_call_ceiling(60.0, has_draft=True)     # 1/3 of what is left
        20.0
        >>> per_call_ceiling(9.0, has_draft=True)      # floor
        15.0
        >>> per_call_ceiling(456.0, has_draft=False, prior_aborts=1)   # second try
        90.0
    """
    pol = policy or {}
    fraction = float(pol.get("fraction", 1.0 / 3.0))
    draft_s = float(pol.get("draft_s", 45.0))
    working_s = float(pol.get("working_s", 90.0))
    floor_s = float(pol.get("floor_s", 15.0))

    cap_s = working_s if has_draft else draft_s
    cap_s = cap_s * (1 + max(0, int(prior_aborts or 0)))
    if remaining_s is None:
        return max(floor_s, cap_s)
    share_s = fraction * max(0.0, float(remaining_s))
    return max(floor_s, min(cap_s, share_s))


def ceiling_policy_from_config(config):
    """Build the ``per_call_ceiling`` policy dict from config, or ``None`` when disabled."""
    cfg = config or {}
    if not bool(cfg.get("per_call_ceiling_enabled", True)):
        return None
    stall_s = float(cfg.get("stall_watchdog_seconds", cfg.get("call_ceiling_draft_s", 150)))
    return {
        "fraction": float(cfg.get("call_ceiling_fraction", 0.75)),
        "draft_s": float(cfg.get("call_ceiling_draft_s", stall_s)),
        "working_s": float(cfg.get("call_ceiling_working_s", stall_s)),
        "floor_s": float(cfg.get("call_ceiling_floor_s", 15)),
    }


_MATH_OR_ALGO_MARKERS = (
    "scicode",
    "livecodebench",
    "hamiltonian",
    "eigenvalue",
    "eigenvector",
    "matrix",
    "differential equation",
    "fourier",
    "crystallograph",
    "quantum",
    "dynamic programming",
    "time complexity",
    "o(n log n)",
    "10^9 + 7",
    "10**9 + 7",
    "998244353",
    "integral",
    "polynomial",
    "laplacian",
    "schrodinger",
    "wavefunction",
    "thermodynamic",
    "combinator",
    "graph shortest",
    "dijkstra",
    "segment tree",
    "fenwick",
)


def is_math_or_algo_task(task_text):
    """Return True when ``task_text`` describes a mathematical, scientific, or algorithmic problem.

    On scientific and algorithmic derivations (such as ``scicode`` and ``livecodebench``),
    forcing ``reasoning_effort = 'low'`` after a timeout truncates derivations and causes wrong
    formulas or TLE algorithms. Hotfix V5 preserves full reasoning effort on these tasks.
    """
    lowered = str(task_text or "").lower()
    if not lowered:
        return False
    return any(marker in lowered for marker in _MATH_OR_ALGO_MARKERS)


class ResilientTimeoutLLM:
    """Wrap a live ThoughtFlow ``LLM`` with a hard wall-clock deadline on both ``chat()`` and ``call()``.

    Python's ``http.client`` socket timeout only bounds idle gaps between individual ``recv()``
    packets, so a trickling or half-open upstream stream can otherwise stall indefinitely. This
    wrapper enforces a strict total wall-clock cap per ``chat()`` and ``call()`` invocation,
    retries transient network/5xx/429 errors, and gracefully strips unsupported ``reasoning``
    wire parameters if an upstream endpoint ever rejects them with HTTP 400.

    V4a adds an optional per-stage binding (``bind_stage``). Once bound, every call is
    clipped by the stage deadline (on top of the trial deadline) and by the Slice B
    per-call ceiling, and a ceiling hit raises ``CallCeilingExceeded`` without retrying.

    Known trade-off (measured 2026-12-03, see docs/V4A_DESIGN.md): an abandoned call is
    not cancelled upstream. The worker thread keeps the non-streaming request open, the
    provider finishes generating, and the HARNESS TelemetryProxy records the full tokens.
    A streaming cancel does not stop generation on the pinned route either, and it hides
    the tokens from the proxy, so V4a keeps the thread-timeout abort for accurate costing.
    """

    def __init__(self, inner_llm, wall_timeout_s=180, max_retries=2, deadline_monotonic=None, max_tokens_field="max_tokens"):
        self._inner = inner_llm
        # Callers across the harness pass per-call ``max_tokens``; a provider whose compat
        # block names another field (OpenAI's ``max_completion_tokens``) gets it renamed here,
        # in the one wrapper every live call crosses, instead of at each call site.
        self._max_tokens_field = str(max_tokens_field or "max_tokens")
        self._wall_timeout_s = max(15, int(wall_timeout_s or 180))
        self._max_retries = max(0, int(max_retries or 0))
        self._deadline_monotonic = float(deadline_monotonic) if deadline_monotonic is not None else None
        # V4a stage binding; all ``None`` keeps exact V3c behavior.
        self._stage_deadline_monotonic = None
        self._has_draft_fn = None
        self._prior_aborts_fn = None
        self._ceiling_policy = None
        self._cancel_event = None
        self.last_call_ceiling_s = None

    def bind_cancel_event(self, cancel_event=None):
        """Bind a threading.Event so ``_run_with_deadline`` and streams abort promptly on cancel."""
        self._cancel_event = cancel_event

    def bind_sticky_user(self, sticky_user_id):
        """Attach a sticky replica-routing ``user`` key to ``self._inner.default_params`` when supported."""
        if not sticky_user_id:
            return
        if getattr(self._inner, "_record_memory", None) is not None:
            return
        inner_service = getattr(self._inner, "service", None)
        inner_defaults = getattr(self._inner, "default_params", None)
        if inner_service in ("openai", "openrouter") and isinstance(inner_defaults, dict):
            inner_defaults.setdefault("user", str(sticky_user_id))

    def bind_stage(self, deadline_monotonic=None, has_draft_fn=None, ceiling_policy=None, prior_aborts_fn=None):
        """Bind a V4a stage deadline, a draft probe, and a ceiling policy for later calls.

        Parameters:
          - ``deadline_monotonic``: absolute stage deadline, or ``None`` for trial-only.
          - ``has_draft_fn``: zero-argument callable returning True once the owning agent
            has written a file (``MMUAgent.has_draft``). Picks the draft vs working cap.
          - ``ceiling_policy``: dict from ``ceiling_policy_from_config``, or ``None`` to
            disable per-call ceilings (the V3c ``min(180, remaining - 15)`` rule applies).
          - ``prior_aborts_fn``: zero-argument callable returning the owning agent's count
            of consecutive ceiling aborts (``MMUAgent.consecutive_ceiling_aborts``), which
            escalates the next call's cap.
        """
        self._stage_deadline_monotonic = float(deadline_monotonic) if deadline_monotonic is not None else None
        self._has_draft_fn = has_draft_fn
        self._prior_aborts_fn = prior_aborts_fn
        self._ceiling_policy = dict(ceiling_policy) if ceiling_policy else None

    def _active_deadline(self):
        """Return the earliest of the trial and stage deadlines, or ``None``."""
        candidates = [d for d in (self._deadline_monotonic, self._stage_deadline_monotonic) if d is not None]
        if not candidates:
            return None
        return min(candidates)

    def _effective_budget(self):
        """Return ``(call_timeout_s, max_retries)`` clamped to the active deadlines.

        Without a ceiling policy this is the V3c rule: reasoning models on hard synthesis
        turns legitimately take 90-150s, so the per-call timeout is ``min(180s,
        remaining - 15s)``. With a policy (V4a Slice B) the timeout is the per-call ceiling
        computed against the stage deadline, and never longer than the active deadline
        (stage or trial, whichever is sooner) has left. The ceiling's floor exists so a
        call is worth starting at all; it must not carry a call past a hard deadline.
        """
        timeout_s = float(self._wall_timeout_s)
        retries = int(self._max_retries)
        deadline = self._active_deadline()
        remaining_s = (deadline - time.monotonic()) if deadline is not None else None

        if self._ceiling_policy is not None:
            has_draft = bool(self._has_draft_fn()) if callable(self._has_draft_fn) else False
            prior_aborts = int(self._prior_aborts_fn()) if callable(self._prior_aborts_fn) else 0
            ceiling_s = per_call_ceiling(remaining_s, has_draft, self._ceiling_policy, prior_aborts=prior_aborts)
            timeout_s = min(timeout_s, ceiling_s)
            if remaining_s is not None:
                timeout_s = min(timeout_s, max(1.0, remaining_s))
        elif remaining_s is not None:
            timeout_s = min(180.0, min(timeout_s, max(20.0, remaining_s - 15.0)))

        if remaining_s is not None and remaining_s < 90.0:
            retries = 0
        return timeout_s, retries

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _rename_max_tokens(self, params):
        """Return ``params`` with ``max_tokens`` moved to this provider's output-cap field."""
        if self._max_tokens_field == "max_tokens" or not isinstance(params, dict) or "max_tokens" not in params:
            return params
        renamed = dict(params)
        renamed[self._max_tokens_field] = renamed.pop("max_tokens")
        return renamed

    def _strip_reasoning_param(self, params):
        """Remove ``reasoning`` from ``self._inner.default_params`` and ``params`` on HTTP 400 fallback."""
        inner_defaults = getattr(self._inner, "default_params", None)
        if isinstance(inner_defaults, dict):
            inner_defaults.pop("reasoning", None)
        if isinstance(params, dict) and "reasoning" in params:
            cleaned = dict(params)
            cleaned.pop("reasoning", None)
            return cleaned
        return params

    def _strip_user_param(self, params):
        """Remove ``user`` sticky routing key from ``self._inner.default_params`` and ``params`` on HTTP 400."""
        inner_defaults = getattr(self._inner, "default_params", None)
        if isinstance(inner_defaults, dict):
            inner_defaults.pop("user", None)
        if isinstance(params, dict) and "user" in params:
            cleaned = dict(params)
            cleaned.pop("user", None)
            return cleaned
        return params

    def _run_with_deadline(self, op_label, invoke_fn, params=None):
        """Execute ``invoke_fn(active_params)`` under a wall-clock timeout and transient retry policy."""
        active_params = params
        last_err = None
        stripped_reasoning = False
        stripped_user = False

        stage_deadline = self._stage_deadline_monotonic
        if stage_deadline is not None and time.monotonic() >= stage_deadline:
            raise StageDeadlineReached("LLM %s call refused: the stage deadline has passed." % op_label)

        eff_timeout_s, eff_retries = self._effective_budget()
        max_rate_retries = max(eff_retries, 7) if self._max_retries > 0 else 0
        self.last_call_ceiling_s = eff_timeout_s if self._ceiling_policy is not None else None
        attempt = 0
        while True:
            if self._cancel_event is not None and self._cancel_event.is_set():
                raise TurnCancelled("LLM %s call cancelled by user." % op_label)
            box = {"resp": None, "err": None}

            def _worker():
                try:
                    box["resp"] = invoke_fn(active_params)
                except Exception as exc:
                    box["err"] = exc

            worker = threading.Thread(target=_worker, daemon=True)
            worker.start()
            if self._cancel_event is None:
                worker.join(timeout=float(eff_timeout_s))
            else:
                waited = 0.0
                limit_s = float(eff_timeout_s)
                while worker.is_alive() and waited < limit_s:
                    if self._cancel_event.is_set():
                        raise TurnCancelled("LLM %s call cancelled by user." % op_label)
                    step_s = min(0.25, max(0.01, limit_s - waited))
                    worker.join(timeout=step_s)
                    waited += step_s
            if not worker.is_alive():
                if box["err"] is None:
                    return box["resp"]
                last_err = box["err"]
                err_txt = str(last_err).lower()
                if "budget_exceeded" in err_txt:
                    raise last_err
                if not stripped_reasoning and "400" in err_txt and "reasoning" in err_txt:
                    stripped_reasoning = True
                    active_params = self._strip_reasoning_param(active_params)
                    continue
                if not stripped_user and "400" in err_txt and "user" in err_txt:
                    stripped_user = True
                    active_params = self._strip_user_param(active_params)
                    continue
                is_upstream_rate_limit = any(
                    tok in err_txt for tok in ("429", "rate-limit", "rate limit", "502", "503")
                )
                retryable = is_upstream_rate_limit or any(
                    tok in err_txt
                    for tok in ("timeout", "timed out", "500", "504", "reset", "eof", "incomplete")
                )
                allowed_retries = max_rate_retries if is_upstream_rate_limit else eff_retries
                if not retryable or attempt >= allowed_retries:
                    raise last_err
                sleep_s = (
                    min(30.0, 2.5 * (1.75 ** attempt))
                    if is_upstream_rate_limit
                    else (1.5 * (attempt + 1))
                )
            else:
                if self._ceiling_policy is not None:
                    raise CallCeilingExceeded(
                        "LLM %s call exceeded its %ds per-call ceiling and was abandoned."
                        % (op_label, int(eff_timeout_s))
                    )
                last_err = TimeoutError(
                    "LLM %s call exceeded %ds wall-clock timeout (attempt %d/%d)."
                    % (op_label, int(eff_timeout_s), attempt + 1, eff_retries + 1)
                )
                # Never retry a slow >=60s reasoning timeout: the orphaned HTTP stream is still
                # consuming upstream tokens and retrying doubles latency and cost.
                if eff_timeout_s >= 60.0 or attempt >= eff_retries:
                    raise last_err
                sleep_s = 1.5 * (attempt + 1)
            deadline_now = self._active_deadline()
            if deadline_now is not None:
                rem_now = deadline_now - time.monotonic()
                if rem_now <= 2.0:
                    raise last_err
                sleep_s = min(sleep_s, max(0.5, rem_now - 2.0))
            sleep_until = time.monotonic() + float(sleep_s)
            while time.monotonic() < sleep_until:
                if self._cancel_event is not None and self._cancel_event.is_set():
                    raise TurnCancelled("LLM %s retry cancelled by user." % op_label)
                time.sleep(min(0.25, max(0.0, sleep_until - time.monotonic())))
            attempt += 1
            eff_timeout_s, eff_retries = self._effective_budget()

    def chat(self, messages, tools=None, params=None, on_stream_event=None, **kwargs):
        """Invoke ``self._inner.chat`` under a hard wall-clock deadline with retry.

        When ``stream=True``, drains the lazy ``_chat_stream`` generator inside the deadline
        worker thread (forwarding live chunks through ``on_stream_event``) so streaming calls
        in ``--mode jsonl`` enforce per-call ceilings and retry transient upstream HTTP 429/5xx
        errors instead of returning an unstarted generator outside ``_run_with_deadline``.
        """
        def _invoke_chat(active_params):
            res = self._inner.chat(messages, tools=tools, params=active_params, **kwargs)
            if kwargs.get("stream") and not isinstance(res, dict) and hasattr(res, "__iter__"):
                done_ev = None
                for ev in res:
                    if self._cancel_event is not None and self._cancel_event.is_set():
                        raise TurnCancelled("LLM stream cancelled by user.")
                    if callable(on_stream_event):
                        on_stream_event(ev)
                    if isinstance(ev, dict) and ev.get("type") == "done":
                        done_ev = ev
                return [done_ev] if done_ev is not None else []
            return res

        return self._run_with_deadline(
            "chat",
            _invoke_chat,
            params=self._rename_max_tokens(params),
        )

    def call(self, msg_list, params=None, **kwargs):
        """Invoke ``self._inner.call`` (used by ``THOUGHT``/``DECIDE``) under the same deadline."""
        return self._run_with_deadline(
            "call",
            lambda p: self._inner.call(msg_list, params=p or {}, **kwargs),
            params=self._rename_max_tokens(params),
        )


def _read_dotenv(path):
    """Parse ``KEY=value`` pairs from an untracked dotenv file without echoing values."""
    values = {}
    if not path or not os.path.exists(path):
        return values
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                cleaned = val.strip()
                if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
                    cleaned = cleaned[1:-1]
                values[key.strip()] = cleaned
    except OSError:
        return {}
    return values


def _read_secrets_file(home_dir):
    """Load ``<HOTFIX_HOME>/secrets.json`` when present."""
    secrets_path = os.path.join(home_dir, "secrets.json")
    if not os.path.exists(secrets_path):
        return {}
    try:
        with open(secrets_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}



def _resolve_local_key_helper():
    helper = os.environ.get("HOTFIX_LOCAL_KEY_HELPER", "").strip()
    if not helper or not os.path.isfile(helper) or not os.access(helper, os.X_OK):
        return ""
    try:
        completed = subprocess.run(
            [helper],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if completed.returncode == 0:
            return completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def merge_provider_entry(base, overlay):
    """Return ``overlay`` layered onto ``base`` with the ``models`` lists merged by id.

    Provider fields (``name``, ``baseUrl``, ``apiKey``, ``compat``...) in ``overlay`` win.
    Models are merged rather than replaced. When a model id is in both layers, the overlay
    is applied field by field onto the base entry, so a home record that only adds
    ``certification`` keeps the shipped ``compat``, including an OpenRouter routing pin.
    New ids are appended in overlay order. This is what lets a person save one extra
    OpenRouter model into ``~/.hotfix/models.json`` without hiding every packaged
    OpenRouter model.

    Example::

        >>> merged = merge_provider_entry(
        ...     {"name": "A", "models": [{"id": "x"}, {"id": "y"}]},
        ...     {"name": "B", "models": [{"id": "y", "name": "Y"}, {"id": "z"}]},
        ... )
        >>> merged["name"], [m["id"] for m in merged["models"]]
        ('B', ['x', 'y', 'z'])
    """
    if not isinstance(base, dict):
        return dict(overlay or {})
    if not isinstance(overlay, dict):
        return dict(base)
    merged = dict(base)
    merged.update(overlay)

    base_models = [m for m in (base.get("models") or []) if isinstance(m, dict)]
    overlay_models = [m for m in (overlay.get("models") or []) if isinstance(m, dict)]
    overlay_by_id = {}
    for model in overlay_models:
        overlay_by_id[str(model.get("id") or "")] = model

    combined = []
    seen = set()
    for model in base_models:
        model_id = str(model.get("id") or "")
        overlay_model = overlay_by_id.get(model_id)
        if overlay_model is None:
            combined.append(model)
        else:
            # Field merge, not replacement: a certification-only home entry must
            # not drop shipped compat, cost, or limits.
            merged_model = dict(model)
            merged_model.update(overlay_model)
            combined.append(merged_model)
        seen.add(model_id)
    for model in overlay_models:
        model_id = str(model.get("id") or "")
        if model_id not in seen:
            combined.append(model)
            seen.add(model_id)
    merged["models"] = combined
    return merged


def load_models_catalog(home_dir=None, cwd=None):
    """Load the merged provider catalog from package data, home, and project overrides.

    Layers apply in order (packaged, ``<HOTFIX_HOME>``, ``<cwd>/.hotfix``, legacy
    ``<cwd>/.tfc``). Each later layer is merged onto the earlier one per provider with
    ``merge_provider_entry``, so user files add or override models instead of replacing
    a provider's whole model list.
    """
    providers = {}
    paths = [
        os.path.join(packaged_data_dir(), "models.json"),
        os.path.join(home_dir or hotfix_home(), "models.json"),
        os.path.join(project_hotfix_dir(cwd), "models.json"),
        os.path.join(project_legacy_tfc_dir(cwd), "models.json"),
    ]
    for path in paths:
        if not path or not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
            for key, entry in (doc.get("providers") or {}).items():
                if key in providers:
                    providers[key] = merge_provider_entry(providers[key], entry)
                else:
                    providers[key] = entry
        except (OSError, ValueError):
            continue
    return providers


def resolve_secret(var_name, env=None, home_dir=None):
    """Resolve ``var_name`` via ``~/.hotfix/secrets.json`` -> env -> workspace ``.env`` -> key helper."""
    if not var_name:
        return ""
    clean_name = var_name.lstrip("$")
    source_env = env if env is not None else os.environ

    # Same order as tfc.sovereignty.secrets: the file the credentials screen writes wins.
    secrets = _read_secrets_file(home_dir or hotfix_home(env=source_env))
    if secrets.get(clean_name):
        return str(secrets[clean_name])

    if source_env.get(clean_name):
        return source_env[clean_name]

    dotenv_vals = _read_dotenv(os.path.join(os.getcwd(), ".env"))
    if dotenv_vals.get(clean_name):
        return dotenv_vals[clean_name]

    if clean_name == "MLX_API_KEY":
        return _resolve_local_key_helper()

    # Imported lazily so this module keeps its import graph light; the alias table is owned
    # by the secrets module so both lookup chains agree on GEMINI_API_KEY -> GOOGLE_API_KEY.
    from hotfix_harness.sovereignty.secrets import SECRET_ALIASES

    for alias in SECRET_ALIASES.get(clean_name, ()):
        alias_val = resolve_secret(alias, env=env, home_dir=home_dir)
        if alias_val:
            return alias_val
    return ""


def attach_config_holder(builder, config):
    """Store ``config`` on ``builder._config_holder`` so later calls can see mutations.

    ``make_runtime_llm_builder`` calls this. ``bind_config_holder`` later points
    the same holder at ``session.config``, which is a different dict: the session
    copies its input, and ``set_model`` writes that copy. Without the holder, the
    builder would keep calling the dict from launch (the shipped OpenRouter
    default) while the model chip reads the copy the person just selected.

    Returns the holder dict.
    """
    holder = {"config": config}
    builder._config_holder = holder
    return holder


def bind_config_holder(builder, config, home_dir=None, cwd=None):
    """Point a runtime builder's holder at the live ``config`` dict.

    ``home_dir`` and ``cwd`` travel with the holder so key checks and the
    catalog use the same Hotfix home the session was built with. Builders
    injected by tests have no holder. This returns False and leaves them
    alone, so a scripted client stays the client the test installed.

    Example::

        >>> class B(object):
        ...     pass
        >>> builder = B()
        >>> attach_config_holder(builder, {"default_model": "old"})
        {'config': {'default_model': 'old'}}
        >>> bind_config_holder(builder, {"default_model": "new"}, home_dir="/tmp/hotfix")
        True
        >>> builder._config_holder["config"]["default_model"]
        'new'
    """
    holder = getattr(builder, "_config_holder", None)
    if not isinstance(holder, dict):
        return False
    holder["config"] = config
    holder["home_dir"] = home_dir
    holder["cwd"] = cwd
    return True


def config_from_holder(builder, fallback):
    """Return the dict the builder should resolve, or ``fallback`` when unbound."""
    holder = getattr(builder, "_config_holder", None)
    if isinstance(holder, dict) and isinstance(holder.get("config"), dict):
        return holder["config"]
    return fallback


def provider_base_url(provider_id, provider_entry=None):
    """Return the base URL for a catalog provider, applying the built-in defaults.

    ``OPENROUTER_BASE_URL`` in the environment overrides the OpenRouter URL (used by test
    proxies). ``mlx`` defaults to ``http://localhost:8080/v1``. Native-API providers
    (Anthropic, Gemini) carry their own ``baseUrl`` in the packaged catalog.
    """
    entry = provider_entry if isinstance(provider_entry, dict) else {}
    base_url = entry.get("base_url") or entry.get("baseUrl") or ""
    if provider_id == "openrouter":
        env_or_base = os.environ.get("OPENROUTER_BASE_URL", "").strip()
        if env_or_base:
            return env_or_base
        return base_url or "https://openrouter.ai/api/v1"
    if not base_url and provider_id == "mlx":
        return "http://localhost:8080/v1"
    return base_url


def provider_api(provider_entry=None):
    """Return the wire protocol of a catalog provider entry.

    ``"anthropic-messages"``, ``"google-generative-ai"``, and ``"openai-responses"`` select
    the native adapters in ``native_chat``; everything else (the default ``"openai-completions"``) speaks the
    OpenAI-compatible chat completions protocol.
    """
    entry = provider_entry if isinstance(provider_entry, dict) else {}
    return str(entry.get("api") or "openai-completions")


def _cloud_key_reference(provider_id, provider_entry):
    """Return the catalog key reference for a cloud provider, or ``""`` when it has none.

    A ``$SLOT`` reference is a secret name. A literal value other than ``local``
    is a key stored on the entry itself. Local servers are not handled here.
    """
    raw_ref = str((provider_entry or {}).get("apiKey") or "").strip()
    if raw_ref:
        return raw_ref
    prov = str(provider_id or "").strip()
    if prov == "openrouter":
        return "$OPENROUTER_API_KEY"
    if prov == "mlx":
        return "$MLX_API_KEY"
    return ""


def cloud_provider_has_key(provider_id, provider_entry=None, home_dir=None, env=None):
    """Return True when a cloud provider has a key the session can send.

    ``$SLOT`` is resolved through ``resolve_secret`` (secrets file, environment,
    workspace ``.env``). A literal catalog key counts. The placeholder ``local``
    does not. An empty result means the person has not set this provider up, and
    neither the picker nor a role pin may call it.

    Example: ``cloud_provider_has_key("anthropic", {"apiKey": "$ANTHROPIC_API_KEY"},
    home_dir=home)`` is True only after ``ANTHROPIC_API_KEY`` is saved for that home.
    """
    raw_ref = _cloud_key_reference(provider_id, provider_entry)
    if not raw_ref or raw_ref == "local":
        return False
    if not raw_ref.startswith("$"):
        return True
    return bool(resolve_secret(raw_ref, env=env, home_dir=home_dir))


def user_saved_provider_ids(home_dir=None, cwd=None):
    """Return provider ids the person saved into home or project ``models.json``.

    The packaged catalog is not included. A local server counts as set up when
    its id is in one of these files (the connect flow writes it there). A cloud
    provider listed here still needs a key; saving a model id is not a key.
    """
    ids = set()
    paths = [os.path.join(home_dir or hotfix_home(), "models.json")]
    if cwd:
        paths.append(os.path.join(project_hotfix_dir(cwd), "models.json"))
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            continue
        providers = doc.get("providers") if isinstance(doc, dict) else None
        if not isinstance(providers, dict):
            continue
        for key in providers:
            cleaned = str(key or "").strip()
            if cleaned:
                ids.add(cleaned)
    return ids


def providers_available_to_session(config, home_dir=None, cwd=None, env=None, catalog=None):
    """Return the provider ids the session may offer and call.

    A provider is available when any of these is true:

    - It is the session's current provider (the model chip always has a row,
      and the next call is allowed to use the route the person selected).
    - It is a cloud provider whose key is saved.
    - It is a local server the person saved into ``models.json``.

    Packaged providers with no key stay out. That is what keeps an Anthropic-only
    setup from listing OpenRouter models, and from letting a role pin send the
    turn to OpenRouter.

    Example: with ``config["default_provider"] == "anthropic"`` and only
    ``ANTHROPIC_API_KEY`` saved, the result contains ``"anthropic"`` and omits
    ``"openrouter"``. The current provider is included even before its key check,
    so the row in use never disappears.
    """
    loaded = catalog if isinstance(catalog, dict) else load_models_catalog(home_dir=home_dir, cwd=cwd)
    current = str((config or {}).get("default_provider") or "").strip()
    saved_local = user_saved_provider_ids(home_dir=home_dir, cwd=cwd)
    allowed = set()
    if current:
        allowed.add(current)
    for provider_id, entry in loaded.items():
        base_url = provider_base_url(provider_id, entry if isinstance(entry, dict) else {})
        if is_local_provider(provider_id, base_url):
            if provider_id in saved_local:
                allowed.add(provider_id)
            continue
        if cloud_provider_has_key(provider_id, entry, home_dir=home_dir, env=env):
            allowed.add(provider_id)
    return allowed


def list_catalog_models(home_dir=None, config=None, cwd=None):
    """Return every policy-safe model in the merged catalog as plain dicts, ready for a picker.

    Providers are ordered with ``openrouter`` first, then ``mlx``, followed
    by the rest alphabetically. ``config`` carries the person's
    serving policy (``disallowed_local_backends`` and ``allowed_local_ports``); a model whose
    provider, id, or base URL the policy forbids is left out, so a picker never offers a row
    that ``set_model`` would refuse. ``cwd`` adds the project's ``.hotfix/models.json`` layer.

    Each item has these keys:

    - ``provider``, ``provider_name``, ``id``, ``name``, ``reasoning``
    - ``cost``: per-million-token price dict (``input``, ``output``...), possibly empty
    - ``contextWindow``: declared context window in tokens, or ``0`` when unknown
    - ``base_url``: the endpoint the model is served from
    - ``is_local``: True for local or LAN servers
    - ``api``: the wire protocol (see ``provider_api``)
    - ``pinned_providers``: on OpenRouter, the upstream providers the catalog pins this model
      to (``compat.openRouterRouting.only``, for example ``["z-ai/fp8"]``), else ``[]``
    - ``certified``: True when the merged model entry carries a certification record
    - ``thinking_levels``: the certified levels, or ``[]`` when the model is not certified
    """
    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    preferred = ("openrouter", "mlx")
    ordered_keys = [key for key in preferred if key in catalog]
    for key in sorted(catalog.keys()):
        if key not in ordered_keys:
            ordered_keys.append(key)

    items = []
    for provider_id in ordered_keys:
        entry = catalog.get(provider_id) or {}
        base_url = provider_base_url(provider_id, entry)
        provider_name = entry.get("name") or provider_id
        is_local = is_local_provider(provider_id, base_url)
        api = provider_api(entry)
        for model in entry.get("models") or []:
            model_id = str(model.get("id") or "").strip()
            if not model_id:
                continue
            # A model the provider dropped stays in models.json so a later refresh
            # can bring it back, but the picker must not offer a dead id.
            if model.get("unavailable"):
                continue
            try:
                assert_policy_safe_provider(provider_id, base_url=base_url, model_id=model_id, config=config)
            except ValueError:
                continue
            # Same compat layering as ``resolve_model_spec``: model keys override provider keys.
            compat = dict(entry.get("compat") or {})
            if isinstance(model.get("compat"), dict):
                compat.update(model["compat"])
            routing = compat.get("openRouterRouting") or {}
            pinned = []
            if _is_openrouter_route({"provider": provider_id, "base_url": base_url}) and isinstance(routing, dict):
                pinned = [str(name) for name in routing.get("only") or []]
            certification = model.get("certification") if isinstance(model.get("certification"), dict) else {}
            items.append({
                "provider": provider_id,
                "provider_name": provider_name,
                "id": model_id,
                "name": str(model.get("name") or model_id),
                "reasoning": bool(model.get("reasoning", False)),
                "cost": dict(model.get("cost") or {}),
                "contextWindow": int(model.get("contextWindow") or 0),
                "base_url": base_url,
                "is_local": is_local,
                "api": api,
                "pinned_providers": pinned,
                "certified": bool(certification),
                "thinking_levels": list(certification.get("levels") or []),
            })
    return items


def save_model_connection(
    provider_id,
    model_id,
    base_url="",
    name="",
    api_key_slot="",
    config=None,
    home_dir=None,
    extra=None,
    provider_fields=None,
    keep_existing_fields=(),
):
    """Add (or update) one model under one provider in ``<HOTFIX_HOME>/models.json``.

    This is the single write path behind every "add a model" flow (the Neo V7 add wizard,
    ``hotfix setup``, and custom local servers). It is idempotent: saving the same provider
    and model twice leaves one entry. Because ``load_models_catalog`` merges per model id, a
    saved OpenRouter model appears beside the packaged ones rather than hiding them.

    Parameters:
      - ``provider_id``: catalog provider key (``"openrouter"``, ``"anthropic"``, ``"my-box"``).
      - ``model_id``: the model id the provider expects on the wire.
      - ``base_url``: endpoint for a new custom provider; left untouched when empty.
      - ``name``: display name for the model (defaults to the id).
      - ``api_key_slot``: secret name such as ``MY_BOX_API_KEY``; stored as ``$MY_BOX_API_KEY``.
      - ``config``: serving policy to check before writing (``ValueError`` on a violation).
      - ``extra``: optional dict of extra model fields (``contextWindow``, ``cost``...).
      - ``provider_fields``: optional provider-level fields (``name``, ``api``, ``compat``...)
        written onto the provider entry; ``save_custom_local_provider`` uses this.
      - ``keep_existing_fields``: names in ``provider_fields`` that must not overwrite a value
        the provider entry already has (so a hand-tuned ``compat`` block survives a re-save).

    Returns the path of the file written.

    Example::

        >>> save_model_connection("anthropic", "claude-sonnet-5-5", name="Claude Sonnet 5.5")  # doctest: +SKIP
        '/home/me/.hotfix/models.json'
    """
    prov = str(provider_id or "").strip()
    mod = str(model_id or "").strip()
    if not prov or not mod:
        raise ValueError("A provider and a model id are both required.")
    clean_url = str(base_url or "").strip().rstrip("/")
    assert_policy_safe_provider(prov, base_url=clean_url or None, model_id=mod, config=config)

    home = home_dir or hotfix_home()
    os.makedirs(home, exist_ok=True)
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
    providers = doc.setdefault("providers", {})
    entry = providers.setdefault(prov, {})
    for field, value in (provider_fields or {}).items():
        if field in keep_existing_fields and entry.get(field):
            continue
        entry[field] = value
    if clean_url:
        entry["baseUrl"] = clean_url
        entry.setdefault("name", prov)
    if api_key_slot:
        entry["apiKey"] = "$" + str(api_key_slot).lstrip("$")

    model_entry = {"id": mod, "name": str(name or mod)}
    if isinstance(extra, dict):
        model_entry.update(extra)
    models = [m for m in (entry.get("models") or []) if isinstance(m, dict)]
    replaced = False
    for index, existing in enumerate(models):
        if str(existing.get("id") or "") == mod:
            merged = dict(existing)
            merged.update(model_entry)
            models[index] = merged
            replaced = True
            break
    if not replaced:
        models.append(model_entry)
    entry["models"] = models

    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")
    os.replace(tmp_path, path)
    return path


# Provider fields a frozen harness cannot invent for itself. The installed
# catalog owns them. A home entry that only saved a key and a model list is
# enough for this install, and not enough for a folder that never reads that
# catalog.
_CATALOG_OWNED_FIELDS = ("baseUrl", "api", "apiKey", "name", "compat")


def _read_json_object(path):
    """Return the JSON object at ``path``, or ``None`` when it is missing or unreadable."""
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    return doc


def _write_json_object(path, doc):
    """Write ``doc`` to ``path`` through a sibling temp file, then replace."""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")
    os.replace(tmp_path, path)


def _packaged_field_value(provider_id, packaged_entry, field):
    """Return the packaged value for one catalog-owned field, or empty when there is none.

    ``baseUrl`` falls back to the built-in default for a provider whose packaged
    row has no URL, except OpenRouter: that default reads ``OPENROUTER_BASE_URL``,
    and a test proxy must not be written into the shared catalog.
    """
    value = packaged_entry.get(field)
    if field == "baseUrl" and not value and provider_id != "openrouter":
        value = provider_base_url(provider_id, {})
    if value in (None, "", {}, []):
        return None
    return value


def complete_saved_providers(home_dir=None):
    """Fill packaged connection fields into ``<HOTFIX_HOME>/models.json``.

    A frozen harness reads this home file and its own packaged catalog. It never
    reads the installed catalog. Onboarding often saves only ``apiKey`` and
    ``models`` for a provider this install already knows, which leaves a frozen
    folder with no endpoint. The generic OpenAI-compatible client then sends the
    key to its default host.

    For each provider that is in both the packaged catalog and the home file,
    this writes ``baseUrl``, ``api``, ``apiKey``, ``name``, and ``compat`` when
    the home entry lacks them. A field the person set by hand is left alone. A
    field this function wrote is listed in ``catalogFields``, so a later
    packaged change can refresh the copy instead of being shadowed by it.
    Custom providers that are not in the packaged catalog are not touched.

    Returns True when the home file was rewritten.

    Example::

        >>> complete_saved_providers(home_dir="/tmp/hotfix")  # doctest: +SKIP
        True
    """
    home = home_dir or hotfix_home()
    home_path = os.path.join(home, "models.json")
    home_doc = _read_json_object(home_path)
    if home_doc is None:
        return False
    providers = home_doc.get("providers")
    if not isinstance(providers, dict):
        return False

    packaged_doc = _read_json_object(os.path.join(packaged_data_dir(), "models.json"))
    packaged = (packaged_doc or {}).get("providers")
    if not isinstance(packaged, dict):
        return False

    changed = False
    for provider_id, entry in list(providers.items()):
        if not isinstance(entry, dict):
            continue
        packaged_entry = packaged.get(provider_id)
        if not isinstance(packaged_entry, dict):
            continue
        listed = []
        for name in entry.get("catalogFields") or []:
            cleaned = str(name or "").strip()
            if cleaned:
                listed.append(cleaned)
        owned = set(listed)
        for field in _CATALOG_OWNED_FIELDS:
            present = field in entry and entry.get(field) not in (None, "")
            if present and field not in owned:
                continue
            value = _packaged_field_value(provider_id, packaged_entry, field)
            if value is None:
                continue
            if entry.get(field) != value:
                entry[field] = value
                changed = True
            if field not in owned:
                owned.add(field)
                changed = True
        if owned:
            sorted_fields = sorted(owned)
            if entry.get("catalogFields") != sorted_fields:
                entry["catalogFields"] = sorted_fields
                changed = True

    if not changed:
        return False
    _write_json_object(home_path, home_doc)
    return True


# Custom endpoints saved before Cerebras and Groq were named providers still
# point at these hosts. Resolution treats them as the first-class catalog ids.
_FIRST_CLASS_HOSTS = {
    "api.cerebras.ai": "cerebras",
    "api.groq.com": "groq",
}


def adopt_saved_cloud_provider(provider_id, catalog):
    """Map a saved custom Cerebras or Groq host onto the first-class provider.

    Returns ``(provider_id, entry)``. When the saved provider's base URL host is
    ``api.cerebras.ai`` or ``api.groq.com``, the first-class catalog entry is
    used for compat, API, and packaged models, while the saved key slot and any
    models already registered on the custom entry are kept.

    Example::

        >>> adopt_saved_cloud_provider("cerebras-ai", catalog)  # doctest: +SKIP
        ('cerebras', {'name': 'Cerebras (api.cerebras.ai)', ...})
    """
    pid = str(provider_id or "").strip()
    catalog = catalog if isinstance(catalog, dict) else {}
    entry = dict(catalog.get(pid) or {})
    if pid in ("cerebras", "groq"):
        return pid, entry
    base = provider_base_url(pid, entry)
    host = ""
    try:
        host = (urllib.parse.urlparse(str(base or "")).hostname or "").lower()
    except ValueError:
        host = ""
    adopted = _FIRST_CLASS_HOSTS.get(host)
    if not adopted:
        return pid, entry
    first = dict(catalog.get(adopted) or {})
    merged = merge_provider_entry(first, {"models": list(entry.get("models") or [])})
    if entry.get("apiKey"):
        merged["apiKey"] = entry["apiKey"]
    if entry.get("baseUrl") or entry.get("base_url"):
        merged["baseUrl"] = entry.get("baseUrl") or entry.get("base_url")
    return adopted, merged


def route_fields(provider_id, provider_entry, model_id, home_dir=None):
    """Return the route a real turn and a certification call both use.

    ``provider_entry`` is the merged catalog record for ``provider_id``. The
    return value has ``model_entry``, ``compat``, ``api_key``, ``base_url``,
    and ``api``. Certification builds its requests from this same route, so a
    level that certifies is the level a later turn will send.

    Example::

        >>> route_fields("openrouter", {"baseUrl": "https://openrouter.ai/api/v1", "models": []}, "x")  # doctest: +SKIP
        {'base_url': 'https://openrouter.ai/api/v1', ...}
    """
    entry = provider_entry if isinstance(provider_entry, dict) else {}
    model_entry = {}
    for candidate in entry.get("models") or []:
        if isinstance(candidate, dict) and candidate.get("id") == model_id:
            model_entry = dict(candidate)
            break
    compat = dict(entry.get("compat") or {})
    if isinstance(model_entry.get("compat"), dict):
        compat.update(model_entry["compat"])
    base_url = provider_base_url(provider_id, entry)
    api_key_ref = _cloud_key_reference(provider_id, entry)
    api_key = api_key_ref
    if str(api_key_ref).startswith("$"):
        api_key = resolve_secret(api_key_ref, home_dir=home_dir)
    return {
        "model_entry": model_entry,
        "compat": compat,
        "api_key": api_key,
        "base_url": base_url,
        "api": provider_api(entry),
    }


def resolve_model_spec(config, role=None, provider=None, model=None, thinking=None, home_dir=None, cwd=None):
    """Resolve the concrete provider/model/compat/cost/cap dictionary for ``role`` or explicit args.

    Provider and model precedence, first match wins:

      1. Explicit ``provider`` / ``model`` arguments (CLI flags, a test, a direct call).
      2. ``role_models[role]`` when that role's provider is one this session can call
         (the selected provider, a cloud provider with a saved key, or a saved local
         server). A pin to a provider that is not set up is dropped, so a stale
         OpenRouter pin cannot fire after the person connected only Anthropic.
      3. ``default_provider`` / ``default_model`` on ``config`` (what ``set_model`` writes
         and what the model chip reads).
      4. OpenRouter and ``DEFAULT_OPENROUTER_MODEL`` (DeepSeek V4.1 Flash) when the
         config names neither.

    Precedence for reasoning effort on the eval profile:

      1. Explicit ``thinking`` caller override (such as CLI ``--thinking high``)
      2. Role-specific ``role_models[role]['thinking']``
      3. User-chosen ``default_thinking_level`` (including explicit ``'none'`` when
         ``config['thinking_explicit']`` is True, or any non-``'none'`` level)
      4. Role-scoped ``role_reasoning_effort[role]`` (defaults to ``'low'`` in V2a so
         reasoning models never fall back to unbounded default CoT)

    On the interactive profile, ``resolve_thinking`` picks the level from the
    model's certification record and the per-model ``model_thinking`` map. The
    eval precedence above is left unchanged.
    """
    role_override = {}
    if role and isinstance(config.get("role_models"), dict):
        candidate = config["role_models"].get(role) or {}
        if isinstance(candidate, dict):
            role_override = candidate

    # Drop a role pin the session cannot call before it can override the model
    # the person selected. An explicit provider argument is the caller's choice
    # and is left as-is. Thinking and token fields on the pin still apply.
    pinned_provider = str(role_override.get("provider") or "").strip()
    if not provider and pinned_provider:
        allowed = providers_available_to_session(config, home_dir=home_dir, cwd=cwd)
        if pinned_provider not in allowed:
            role_override = dict(role_override)
            role_override.pop("provider", None)
            role_override.pop("model", None)
            role_override.pop("base_url", None)

    chosen_provider = provider or role_override.get("provider") or config.get("default_provider") or "openrouter"
    chosen_model = model or role_override.get("model") or config.get("default_model") or DEFAULT_OPENROUTER_MODEL

    # Eval keeps the V2a precedence below. Interactive overwrites ``chosen_thinking``
    # after the catalog row is known, because the ladder needs that model's levels.
    interactive = str(config.get("profile") or "eval") == "interactive"
    cfg_default_thinking = normalize_thinking_level(config.get("default_thinking_level")) or "none"
    explicit_thinking = thinking or role_override.get("thinking")
    if explicit_thinking:
        explicit_thinking = normalize_thinking_level(explicit_thinking) or explicit_thinking
    if not explicit_thinking and (cfg_default_thinking != "none" or config.get("thinking_explicit")):
        explicit_thinking = cfg_default_thinking

    role_efforts = config.get("role_reasoning_effort") or {}
    role_effort = role_efforts.get(role) if role else None
    if role_effort:
        role_effort = normalize_thinking_level(role_effort) or role_effort
    chosen_thinking = explicit_thinking or role_effort or cfg_default_thinking

    catalog = load_models_catalog(home_dir=home_dir, cwd=cwd)
    chosen_provider, provider_entry = adopt_saved_cloud_provider(chosen_provider, catalog)
    base_url = role_override.get("base_url") or provider_base_url(chosen_provider, provider_entry)
    if chosen_provider == "openrouter" and os.environ.get("OPENROUTER_BASE_URL", "").strip():
        base_url = os.environ["OPENROUTER_BASE_URL"].strip()

    assert_policy_safe_provider(chosen_provider, base_url=base_url, model_id=chosen_model, config=config)

    route = route_fields(chosen_provider, provider_entry, chosen_model, home_dir=home_dir)
    model_entry = route["model_entry"]
    api_key = route["api_key"]
    # ``base_url`` was already resolved above, including the OpenRouter env override.
    # ``route_fields`` is still the source of the key, the model entry, and compat.

    budgets = scaled_budgets(config)
    role_max_map = config.get("role_max_output_tokens") or {}
    role_cap = int(role_max_map[role]) if (role and role in role_max_map and role_max_map[role]) else 0
    default_ceiling = max(budgets["reply_reserve"], role_cap)
    declared_max_tokens = int(model_entry.get("maxTokens") or default_ceiling)
    if role_cap > 0:
        effective_max_tokens = role_cap
    else:
        effective_max_tokens = min(declared_max_tokens, budgets["reply_reserve"])
    if role_override.get("max_tokens"):
        effective_max_tokens = min(declared_max_tokens, int(role_override["max_tokens"]))

    merged_compat = route["compat"]

    # Interactive levels come only from a certification record. The shipped
    # catalog no longer lists which levels a model has.
    certification = model_entry.get("certification") if isinstance(model_entry.get("certification"), dict) else {}
    thinking_levels = []
    for item in certification.get("levels") or []:
        level = normalize_thinking_level(item)
        if level and level != THINKING_NA:
            thinking_levels.append(level)
    thinking_effective = chosen_thinking
    thinking_reason = ""
    if interactive:
        remembered_map = config.get("model_thinking") or {}
        remembered = None
        if isinstance(remembered_map, dict):
            remembered = remembered_map.get("%s/%s" % (chosen_provider, chosen_model))
        # A caller ``thinking=`` override is treated as the remembered choice for
        # this call, so a one-shot CLI flag still works. The retired global
        # ``default_thinking_level`` is not consulted.
        if thinking:
            remembered = normalize_thinking_level(thinking) or thinking
        resolved = resolve_thinking({"thinking_levels": thinking_levels}, remembered)
        thinking_effective = resolved["level"]
        thinking_reason = resolved["reason"]
        if thinking_effective == THINKING_NA:
            chosen_thinking = "none"
        else:
            chosen_thinking = thinking_effective
        explicit_thinking = chosen_thinking

    spec = {
        "provider": chosen_provider,
        "model": chosen_model,
        "name": model_entry.get("name") or chosen_model,
        "base_url": base_url,
        "api": provider_api(provider_entry),
        "api_key": api_key,
        "compat": merged_compat,
        "reasoning": bool(model_entry.get("reasoning", False)),
        "thinking_level_map": _normalized_thinking_map(model_entry.get("thinkingLevelMap")),
        "thinking": chosen_thinking,
        "explicit_thinking": explicit_thinking,
        "sampling_params": dict(model_entry.get("samplingParams") or {}),
        "cost": dict(model_entry.get("cost") or {}),
        "context_window": int(model_entry.get("contextWindow") or config["per_agent_context_cap_tokens"]),
        "max_tokens": effective_max_tokens,
    }
    if interactive:
        spec["interactive_thinking"] = True
        spec["thinking_levels"] = thinking_levels
        spec["thinking_effective"] = thinking_effective
        spec["thinking_reason"] = thinking_reason
        spec["certified"] = bool(certification)
    return spec


def _normalized_thinking_map(raw):
    """Return a thinkingLevelMap whose keys use the current level spellings.

    User catalog files may still key the map with the retired spelling ``off``.
    Those keys are rewritten to ``none`` so eval lookups keep working.
    """
    mapped = {}
    if not isinstance(raw, dict):
        return mapped
    for key, value in raw.items():
        mapped[normalize_thinking_level(key) or str(key)] = value
    return mapped


def resolve_thinking(spec, remembered):
    """Pick the thinking level that will actually be sent for one model.

    ``spec`` carries ``thinking_levels`` (or ``thinkingLevels``). ``remembered``
    is the level last chosen for this exact model, or nothing. The return value
    is ``{"level": ..., "reason": ...}``. ``level`` is ``NA`` when no thinking
    level is certified for this model. ``NA`` is not a level and is never sent.

    The ladder is high, then medium, then low, then off. Extra high and max are
    never chosen automatically. A remembered level wins when the model supports
    it, including extra high.

    Example::

        >>> resolve_thinking({"thinking_levels": ["low", "medium", "high"]}, None)
        {'level': 'high', 'reason': 'ladder'}
        >>> resolve_thinking({"thinking_levels": []}, "high")
        {'level': 'NA', 'reason': 'no thinking level is certified for this model'}
    """
    levels = list(spec.get("thinking_levels") or spec.get("thinkingLevels") or [])
    if not levels:
        return {"level": THINKING_NA, "reason": "no thinking level is certified for this model"}

    remembered_level = normalize_thinking_level(remembered)
    normalized_levels = []
    for item in levels:
        level = normalize_thinking_level(item)
        if level:
            normalized_levels.append(level)
    levels = normalized_levels
    if remembered_level and remembered_level in levels:
        return {"level": remembered_level, "reason": "remembered"}

    for level in THINKING_LADDER:
        if level in levels:
            return {"level": level, "reason": "ladder"}

    if "none" in levels:
        return {"level": "none", "reason": "ladder"}

    lowest = levels[0]
    for candidate in THINKING_LEVELS:
        if candidate in levels:
            lowest = candidate
            break
    return {"level": lowest, "reason": "cannot be turned off"}


NATIVE_APIS = ("anthropic-messages", "google-generative-ai", "openai-responses")


def _is_openrouter_route(spec):
    """True when ``spec`` is served by OpenRouter (the provider id or an openrouter.ai base URL)."""
    return spec.get("provider") == "openrouter" or "openrouter.ai" in str(spec.get("base_url") or "")


def _takes_effort_param(spec):
    """True when ``spec``'s route takes thinking as a ``reasoning={"effort": ...}`` wire param.

    That is OpenRouter, the native Anthropic, Gemini, and OpenAI Responses adapters (which translate effort
    into their own thinking fields), and OpenAI-compatible providers whose compat block
    says ``thinkingFormat: "reasoning-effort"`` (ThoughtFlow sends ``reasoning_effort``).
    """
    if _is_openrouter_route(spec):
        return True
    if spec.get("api") in NATIVE_APIS:
        return True
    compat = spec.get("compat") or {}
    return compat.get("thinkingFormat") == "reasoning-effort"


def thinking_wire_params(spec, level):
    """Return the thinking fields a real turn sends for ``level`` on ``spec``.

    This is the only place that writes a level onto the wire. Certification
    and interactive turns both call it, so a level that answered is the level
    the next request will send.

    Rules:
    - ``compat.thinkingFormat == "qwen-chat-template"``: ``chat_template_kwargs``
      with ``enable_thinking`` true unless the level is ``none``.
    - OpenRouter, or a native Anthropic / Gemini / OpenAI Responses route:
      ``none`` sends ``reasoning: {"enabled": false}``; any other level sends
      ``reasoning: {"effort": level}``.
    - Everything else (Cerebras, Groq, DeepSeek, a custom cloud endpoint):
      ``reasoning_effort`` set to the level, ``none`` included, plus
      ``reasoning_format`` when compat names one.

    ``NA`` is not a level. Callers must not pass it here.

    Example::

        >>> thinking_wire_params({"provider": "cerebras", "compat": {"thinkingFormat": "reasoning-effort"}}, "none")
        {'reasoning_effort': 'none'}
    """
    level = normalize_thinking_level(level) or str(level or "")
    compat = spec.get("compat") or {}
    if compat.get("thinkingFormat") == "qwen-chat-template":
        return {"chat_template_kwargs": {"enable_thinking": level != "none"}}
    if _is_openrouter_route(spec) or spec.get("api") in NATIVE_APIS:
        if level == "none":
            return {"reasoning": {"enabled": False}}
        return {"reasoning": {"effort": level}}
    params = {"reasoning_effort": level}
    reasoning_format = compat.get("reasoningFormat")
    if reasoning_format:
        params["reasoning_format"] = reasoning_format
    return params


def _eval_native_effort(api, level):
    """Map a thinking level onto the scale eval native adapters used to receive.

    Interactive turns send the level name unchanged. Eval keeps the older
    mapping so a frozen generation's request stays valid: ``minimal`` becomes
    ``low``, ``xhigh`` becomes ``high``, and ``max`` stays ``max`` on Anthropic
    and becomes ``high`` on Gemini and OpenAI.
    """
    level = normalize_thinking_level(level) or str(level or "")
    if level == "minimal":
        return "low"
    if level == "xhigh":
        return "high"
    if level == "max":
        if api == "anthropic-messages":
            return "max"
        return "high"
    return level


def default_call_params(spec):
    """Build default wire parameters (max_tokens, sampling, reasoning effort) for ``spec``.

    The output-token cap goes under ``compat.maxTokensField`` when the provider names one
    (current OpenAI models reject ``max_tokens`` and require ``max_completion_tokens``).
    On OpenRouter, a catalog ``compat.openRouterRouting`` pin (for example
    ``{"only": ["z-ai/fp8"], "allow_fallbacks": false}``) is sent as OpenRouter's
    ``provider`` field, so the request is served by the provider the catalog names instead
    of whichever upstream OpenRouter would otherwise pick.

    Example::

        >>> spec = {"provider": "openrouter", "max_tokens": 4096,
        ...         "compat": {"openRouterRouting": {"only": ["z-ai/fp8"], "allow_fallbacks": False}}}
        >>> default_call_params(spec)
        {'max_tokens': 4096, 'provider': {'only': ['z-ai/fp8'], 'allow_fallbacks': False}}
    """
    compat = spec.get("compat") or {}
    max_field = str(compat.get("maxTokensField") or "max_tokens")
    params = {max_field: spec["max_tokens"]}
    params.update(spec.get("sampling_params") or {})
    routing = compat.get("openRouterRouting")
    if _is_openrouter_route(spec) and isinstance(routing, dict) and routing:
        params["provider"] = dict(routing)
    # Venice wraps the caller's system prompt unless this flag is false.
    if str(spec.get("provider") or "") == "venice":
        params["venice_parameters"] = {"include_venice_system_prompt": False}

    thinking = normalize_thinking_level(spec.get("thinking")) or "none"
    level_map = spec.get("thinking_level_map") or {}
    mapped_thinking = level_map.get(thinking, thinking)
    interactive = bool(spec.get("interactive_thinking"))
    effective = spec.get("thinking_effective") or thinking

    if interactive:
        # Interactive turns send the certified level, or nothing when the
        # model is NA. They do not consult ``reasoning`` or ``thinkingLevelMap``.
        if effective == THINKING_NA:
            return params
        params.update(thinking_wire_params(spec, effective))
        return params

    if spec.get("reasoning"):
        wire_level = mapped_thinking
        if spec.get("api") in NATIVE_APIS and wire_level and wire_level != "none":
            wire_level = _eval_native_effort(spec.get("api"), wire_level)
        if compat.get("thinkingFormat") == "reasoning-effort":
            # Cerebras and Groq take a flat ``reasoning_effort`` string, and
            # ``reasoning_format: parsed`` so thoughts arrive beside the answer.
            if wire_level and wire_level != "none":
                params["reasoning_effort"] = wire_level
            reasoning_format = compat.get("reasoningFormat")
            if reasoning_format:
                params["reasoning_format"] = reasoning_format
        elif _takes_effort_param(spec):
            if wire_level and wire_level != "none":
                params["reasoning"] = {"effort": wire_level}
        elif compat.get("thinkingFormat") == "qwen-chat-template":
            # Binary Qwen template flag activates only when user explicitly requested thinking.
            explicit_t = spec.get("explicit_thinking")
            mapped_explicit = level_map.get(explicit_t, explicit_t) if explicit_t else None
            params["chat_template_kwargs"] = {
                "enable_thinking": bool(mapped_explicit and mapped_explicit != "none")
            }
    return params


def reduced_thinking_params(spec, config, task_text=""):
    """Return per-call parameter overrides after a stall/ceiling abort (Hotfix V5).

    Bounds ``max_tokens`` to ``ceiling_retry_max_tokens`` (default ``10240``). On non-mathematical
    tasks, lowers reasoning effort so a stuck monologue converges cleanly; on mathematical,
    scientific, or algorithmic tasks (``is_math_or_algo_task``) when ``preserve_math_reasoning``
    is enabled, reasoning effort is NEVER downgraded so derivations stay intact.

    Examples::

        >>> spec = {"max_tokens": 32000, "reasoning": True, "base_url": "https://openrouter.ai/api/v1"}
        >>> reduced_thinking_params(spec, {"ceiling_retry_max_tokens": 8000})
        {'max_tokens': 8000, 'reasoning': {'effort': 'low'}}
        >>> reduced_thinking_params(spec, {"ceiling_retry_max_tokens": 10240}, task_text="Solve Hamiltonian eigenvalue")
        {'max_tokens': 10240}
        >>> reduced_thinking_params({"max_tokens": 4000}, {"ceiling_retry_max_tokens": 8000})
        {'max_tokens': 4000}
    """
    cfg = config or {}
    cap = int(cfg.get("ceiling_retry_max_tokens", 10240))
    compat = spec.get("compat") or {}
    max_field = str(compat.get("maxTokensField") or "max_tokens")
    overrides = {max_field: min(int(spec.get("max_tokens") or cap), cap)}
    preserve_math = bool(cfg.get("preserve_math_reasoning", True)) and is_math_or_algo_task(task_text)
    if spec.get("interactive_thinking"):
        # A retry may lower thinking. It must never raise it, and Off stays Off.
        current = normalize_thinking_level(spec.get("thinking_effective") or spec.get("thinking")) or "none"
        current_rank = THINKING_RANK.get(current, 0)
        if current_rank <= 0:
            overrides.update(thinking_wire_params(spec, "none"))
            return overrides
        if not preserve_math:
            retry_level = str(cfg.get("ceiling_retry_reasoning_effort", "low"))
            retry_rank = THINKING_RANK.get(retry_level, THINKING_RANK["low"])
            if retry_rank > current_rank:
                retry_level = current
            # Lower only when the retry level is one this model certified.
            # Otherwise leave the current thinking fields alone.
            certified = list(spec.get("thinking_levels") or [])
            if retry_level in certified and retry_level != current:
                overrides.update(thinking_wire_params(spec, retry_level))
        return overrides
    if spec.get("reasoning") and not preserve_math:
        if _takes_effort_param(spec):
            overrides["reasoning"] = {"effort": str(cfg.get("ceiling_retry_reasoning_effort", "low"))}
        elif compat.get("thinkingFormat") == "qwen-chat-template":
            overrides["chat_template_kwargs"] = {"enable_thinking": False}
    return overrides


def build_raw_llm(spec, params, sock_timeout):
    """Return the unwrapped chat client for ``spec``, with ``params`` as wire defaults.

    Certification uses this client directly so a provider refusal is not hidden
    by ``ResilientTimeoutLLM``, which strips ``reasoning`` after an HTTP 400
    that mentions reasoning. ``build_llm`` calls this and wraps the result.
    """
    if spec.get("api") == "anthropic-messages":
        return AnthropicChatLLM(
            spec["model"],
            key=spec["api_key"],
            base_url=spec.get("base_url") or "",
            default_params=params,
            request_timeout=sock_timeout,
        )
    if spec.get("api") == "google-generative-ai":
        return GeminiChatLLM(
            spec["model"],
            key=spec["api_key"],
            base_url=spec.get("base_url") or "",
            default_params=params,
            request_timeout=sock_timeout,
        )
    if spec.get("api") == "openai-responses":
        return OpenAIResponsesLLM(
            spec["model"],
            key=spec["api_key"],
            base_url=spec.get("base_url") or "",
            default_params=params,
            request_timeout=sock_timeout,
        )
    if spec["provider"] == "openrouter" and "openrouter.ai" in str(spec.get("base_url") or "https://openrouter.ai"):
        # ThoughtFlow stores constructor keyword arguments as wire defaults, so the params
        # are spread here and below. Passing ``default_params=params`` would nest them under
        # a literal "default_params" body field that servers reject (OpenAI, HTTP 400) or
        # silently ignore (OpenRouter), and with it max_tokens, sampling, thinking, and the
        # provider pin.
        return OpenRouterLLM(
            model=spec["model"],
            key=spec["api_key"],
            request_timeout=sock_timeout,
            **params,
        )
    # An empty URL makes the generic client use its default host. That host is
    # not this provider, and the key must not be sent there.
    if not str(spec.get("base_url") or "").strip():
        raise ValueError(
            "Provider %r has no endpoint. Add it with /model or hotfix setup."
            % (spec.get("provider") or "")
        )
    return OpenAICompatibleLLM(
        model=spec["model"],
        base_url=spec["base_url"],
        key=spec["api_key"] or "local",
        request_timeout=sock_timeout,
        **params,
    )


def build_llm(config, role=None, provider=None, model=None, thinking=None, cassette_path=None, home_dir=None, cwd=None):
    """Instantiate a policy-checked ThoughtFlow ``LLM`` (or ``LLM.cassette``) and its spec dict.

    ``home_dir`` and ``cwd`` select the Hotfix home and project catalog layer.
    The runtime builder passes the session's values so a role pin and the
    picker agree on which providers are set up.

    Returns:
        tuple: ``(llm, spec_dict)``.
    """
    spec = resolve_model_spec(
        config,
        role=role,
        provider=provider,
        model=model,
        thinking=thinking,
        home_dir=home_dir,
        cwd=cwd,
    )
    params = default_call_params(spec)

    if cassette_path:
        model_id = "openrouter:%s" % spec["model"] if spec["provider"] == "openrouter" else "openai:%s" % spec["model"]
        live_flag = bool(spec.get("api_key"))
        if spec["base_url"] and spec["provider"] != "openrouter":
            params["base_url"] = spec["base_url"]
        llm = LLM.cassette(
            cassette_path,
            live=live_flag,
            model_id=model_id,
            key=spec.get("api_key") or "replay-only",
            default_params=params,
        )
        return llm, spec

    wall_timeout = int(config.get("llm_call_timeout_seconds") or 90)
    sock_timeout = max(15, wall_timeout - 10)
    # The provider's ``api`` picks the wire protocol: the three native adapters, OpenRouter's
    # own client (pinned routing headers), or the generic OpenAI-compatible client.
    raw_llm = build_raw_llm(spec, params, sock_timeout)
    max_field = str((spec.get("compat") or {}).get("maxTokensField") or "max_tokens")
    wrapped = ResilientTimeoutLLM(raw_llm, wall_timeout_s=wall_timeout, max_retries=2, max_tokens_field=max_field)
    return wrapped, spec


def build_dm(llm, config=None):
    """Return a System-One ``DM`` client backed by ``DM.from_llm(llm)`` generative fallback."""
    if config:
        validate_provider = config.get("decision_provider")
        if validate_provider:
            assert_policy_safe_provider(validate_provider)
    return DM.from_llm(llm)


def build_embed(config):
    """Return a policy-safe ``thoughtflow.EMBED`` client if configured, otherwise ``None``."""
    if not config.get("enable_vector_index", True):
        return None
    provider = config.get("embedding_provider")
    model = config.get("embedding_model")
    if not provider or not model:
        return None

    assert_policy_safe_provider(provider, model_id=model)
    if provider == "openrouter":
        key = resolve_secret("OPENROUTER_API_KEY")
        if not key:
            return None
        return EMBED("openrouter:%s" % model, key=key)
    if provider == "mlx":
        key = resolve_secret("MLX_API_KEY") or "local"
        client = EMBED("openai:%s" % model, key=key)
        client.default_params["base_url"] = "http://localhost:8080/v1"
        return client
    return None


def usage_cost_known(usage, spec):
    """True when a price table or a provider-reported cost existed for this call.

    A stated price of 0 counts as known. A missing table and no provider cost
    is unknown, even though ``price_usage`` still returns 0.0 for the books.
    """
    prices = (spec or {}).get("cost") or {}
    if prices:
        return True
    if isinstance(usage, dict) and usage.get("cost") is not None:
        return True
    return False


def note_cost_knowledge(config, known):
    """Record whether one priced call had a known cost.

    The shared session config holds the counters so every hop can mark an
    unknown call. The engine reads them when the turn ends.
    """
    if not isinstance(config, dict):
        return
    box = config.get("_cost_knowledge")
    if not isinstance(box, dict):
        box = {"calls": 0, "unknown": 0}
        config["_cost_knowledge"] = box
    box["calls"] = int(box.get("calls") or 0) + 1
    if not known:
        box["unknown"] = int(box.get("unknown") or 0) + 1


def cost_knowledge_counts(config):
    """Return ``{"calls", "unknown"}`` from ``config``, or zeros."""
    box = (config or {}).get("_cost_knowledge") if isinstance(config, dict) else None
    if not isinstance(box, dict):
        return {"calls": 0, "unknown": 0}
    return {
        "calls": int(box.get("calls") or 0),
        "unknown": int(box.get("unknown") or 0),
    }


def price_usage(usage, spec):
    """Compute dollar cost from ``usage`` and ``spec['cost']`` per-million-token prices.

    The numeric result is unchanged from earlier releases. Callers that also
    need to know whether the figure is real should call ``usage_cost_known``.
    """
    if not isinstance(usage, dict):
        return 0.0
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    cached = int(usage.get("cached_tokens") or 0)
    fresh = max(prompt - cached, 0)

    prices = (spec or {}).get("cost") or {}
    if prices:
        table_cost = (
            fresh * float(prices.get("input", 0.0))
            + completion * float(prices.get("output", 0.0))
            + cached * float(prices.get("cacheRead", 0.0))
        ) / 1e6
        if table_cost > 0.0:
            return round(table_cost, 6)
        # A stated price of 0 is a known zero, not a missing table.
        if usage.get("cost") is None:
            return 0.0
    if usage.get("cost") is not None:
        return round(float(usage["cost"]), 6)
    return 0.0
